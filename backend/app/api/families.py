"""REST API for v5.0 Parametric 3D Product Families, AI Parameter Intake & Local FEM Pre-Check (SPEC_V5_0 §6)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ValidationError

from app.api.cam_5ax import quoting_rates_v2_path
from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user
from app.config import Settings
from app.schemas.dual_input import StepGeometryInventory
from app.schemas.multi_setup_5ax import KinematicConfig, RecommendedMachineRoute
from app.schemas.product_families import (
    FEM_MANDATORY_DISCLAIMER,
    FamilyId,
    FamilyIntakeResult,
    FemPrecheckReport,
    FlangeHubParams,
    InvoluteGearSplineParams,
    MonoblockWheelParams,
    OpenImpellerParams,
)
from app.services.cam_5ax.accessibility import analyze_5ax_accessibility
from app.services.cam_5ax.handoff_evaluator import evaluate_handoff
from app.services.cam_5ax.multi_setup_planner import (
    build_multi_setup_plan,
    build_quote_request_from_plan,
)
from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote, load_quoting_rates
from app.services.families import DEFAULT_FAMILY_REGISTRY
from app.services.families.family_intake import (
    DEFAULT_FAMILY_PRESETS,
    run_family_parameter_intake,
)
from app.services.families.fem_runner import probe_fem_engines, run_fem_precheck
from app.services.families.invariants import (
    DEFAULT_ETRTO_PATH,
    FamilyParamsUnion,
    load_etrto_data,
    run_analytical_stress_precheck,
)
from app.services.pipeline import _write_text_atomic
from app.services.shop_config import DEFAULTS_DIR

router = APIRouter(prefix="/api", tags=["families"])

ETRTO_FILE = "etrto_rim_profiles.json"


def etrto_profiles_path(settings: Settings) -> Path:
    direct = settings.data_dir / ETRTO_FILE
    if direct.is_file():
        return direct
    if DEFAULT_ETRTO_PATH.is_file():
        return DEFAULT_ETRTO_PATH
    direct.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEFAULTS_DIR / ETRTO_FILE, direct)
    return direct


def _get_family_or_404(family_id: str):
    try:
        return DEFAULT_FAMILY_REGISTRY.get(family_id)
    except (ValueError, KeyError) as exc:
        raise HTTPException(404, f"Onbekende productfamilie: {family_id}") from exc


def _parse_family_params(family_id: FamilyId, raw: dict[str, Any]) -> FamilyParamsUnion:
    fam = _get_family_or_404(family_id.value)
    try:
        return fam.parse_params(raw)
    except ValidationError as exc:
        raise HTTPException(422, detail=json.loads(exc.json(include_url=False))) from exc


def _parse_saved_family_params(family_id: str, raw: dict[str, Any]) -> FamilyParamsUnion:
    fid = FamilyId(family_id)
    if fid == FamilyId.PRECISION_FLANGE_HUB:
        return FlangeHubParams.model_validate(raw)
    if fid == FamilyId.MONOBLOCK_WHEEL:
        return MonoblockWheelParams.model_validate(raw)
    if fid == FamilyId.INVOLUTE_GEAR_SPLINE:
        return InvoluteGearSplineParams.model_validate(raw)
    return OpenImpellerParams.model_validate(raw)


# --------------------------------------------------------------------------- #
# 1. List Registered Families, Presets & FEM Engine Health
# --------------------------------------------------------------------------- #


@router.get("/families")
async def list_families(request: Request) -> dict[str, Any]:
    """List all registered deterministic product families, JSON schemas, ETRTO presets & FEM engine status."""
    settings = _pipeline(request).s
    etrto = load_etrto_data(etrto_profiles_path(settings))
    fem_status = probe_fem_engines(settings)

    items: list[dict[str, Any]] = []
    for meta in DEFAULT_FAMILY_REGISTRY.list_metadata():
        fid = FamilyId(meta["family_id"])
        items.append(
            {
                **meta,
                "default_params": DEFAULT_FAMILY_PRESETS[fid],
            }
        )

    return {
        "families": items,
        "etrto_profiles": etrto,
        "fem_engines": fem_status,
        "fem_disclaimer": FEM_MANDATORY_DISCLAIMER,
    }


# --------------------------------------------------------------------------- #
# 2. AI Parameter Intake (ZERO-AI CAD CODE: JSON params + missing_params ONLY)
# --------------------------------------------------------------------------- #


@router.post("/families/{family_id}/intake", response_model=FamilyIntakeResult)
async def intake_family_params(request: Request, family_id: str) -> FamilyIntakeResult:
    """Translate free customer email/RFQ text (or optional sketch upload) into strict family JSON params."""
    fam = _get_family_or_404(family_id)
    pipeline = _pipeline(request)
    llm = getattr(request.app.state, "llm", None)

    ctype = (request.headers.get("content-type") or "").lower()
    text = ""
    tmp_img: Path | None = None

    try:
        if "multipart/form-data" in ctype:
            form = await request.form()
            text = str(form.get("text") or "")
            up = form.get("file")
            if up is not None and hasattr(up, "read"):
                raw_bytes = await up.read()  # type: ignore[union-attr]
                if raw_bytes:
                    suffix = Path(getattr(up, "filename", "sketch.png") or "sketch.png").suffix or ".png"
                    fd, tmp_name = tempfile.mkstemp(prefix="fam_sketch_", suffix=suffix)
                    Path(tmp_name).write_bytes(raw_bytes)
                    import os

                    os.close(fd)
                    tmp_img = Path(tmp_name)
        else:
            payload = await request.json()
            if isinstance(payload, dict):
                text = str(payload.get("text") or "")

        return await run_family_parameter_intake(
            fam.family_id,
            text,
            settings=pipeline.s,
            llm=llm,
            sketch_image_path=tmp_img,
        )
    finally:
        if tmp_img and tmp_img.is_file():
            try:
                tmp_img.unlink()
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# 3. Fast Deterministic Invariant Check + <10ms Analytical Stress Preview
# --------------------------------------------------------------------------- #


@router.post("/families/{family_id}/validate")
async def validate_family_params(request: Request, family_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic engineering invariants + fast analytical stress pre-estimator (< 10 ms)."""
    fam = _get_family_or_404(family_id)
    settings = _pipeline(request).s
    params = _parse_family_params(fam.family_id, body)
    inv = fam.validate_invariants(params)
    etrto = load_etrto_data(etrto_profiles_path(settings))
    analytical = run_analytical_stress_precheck("preview", params, etrto_data=etrto)
    return {
        "invariants": inv.model_dump(mode="json"),
        "analytical_preview": analytical.model_dump(mode="json"),
    }


# --------------------------------------------------------------------------- #
# 4. Deterministic Build -> Job + Watertight STEP + XCAF + GLB + QC + v4.8
# --------------------------------------------------------------------------- #


@router.post("/families/{family_id}/build")
async def build_family_part(
    request: Request,
    family_id: str,
    body: dict[str, Any],
    user: TailscaleUser = Depends(get_current_user),
) -> dict[str, Any]:
    """INVARIANTS FIRST -> HTTP 422 on violation; otherwise deterministically compile STEP, XCAF, GLB, QC & v4.8."""
    fam = _get_family_or_404(family_id)
    pipeline = _pipeline(request)
    store = _store(request)
    params = _parse_family_params(fam.family_id, body)

    # HARD CONSTRAINT 2: INVARIANTS FIRST — reject with HTTP 422 BEFORE creating a job or touching OCCT
    inv = fam.validate_invariants(params)
    if not inv.is_valid:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invariant_violation",
                "message": "Geometrische invariant-validatie mislukt; CAD-kernel niet aangeroepen.",
                "invariants": inv.model_dump(mode="json"),
            },
        )

    part_name = getattr(params, "part_name", fam.family_id.value)
    job = await store.create_job(f"{part_name}.step")
    job_id = job["id"]
    jd = pipeline.job_dir(job_id)
    fam_dir = jd / "family"
    vdir = jd / "versions" / "v1"
    c5_dir = jd / "cam_5ax"
    dual_dir = jd / "dual_input"
    for d in (fam_dir, vdir, c5_dir, dual_dir):
        d.mkdir(parents=True, exist_ok=True)

    try:
        build_res = await asyncio.to_thread(fam.build_step, params, job_id, fam_dir)
    except ValueError as exc:
        await store.update_job(job_id, status="failed", stage="failed", error=str(exc))
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        await store.update_job(job_id, status="failed", stage="failed", error=str(exc))
        raise HTTPException(500, f"Deterministische familie-compilatie mislukt: {exc}") from exc

    # Copy canonical artifacts into versions/v1/ & dual_input/ & cam_5ax/ for seamless cross-version support
    src_step = fam_dir / build_res.step_filename
    src_glb = fam_dir / (build_res.glb_filename or "preview.glb")
    if src_step.is_file():
        shutil.copyfile(src_step, vdir / "model.step")
    if src_glb.is_file():
        shutil.copyfile(src_glb, vdir / "preview.glb")
    if (fam_dir / "face_map.json").is_file():
        shutil.copyfile(fam_dir / "face_map.json", dual_dir / "face_map.json")
    if (fam_dir / "step_inventory.json").is_file():
        shutil.copyfile(fam_dir / "step_inventory.json", dual_dir / "step_inventory.json")
        shutil.copyfile(fam_dir / "step_inventory.json", c5_dir / "step_inventory.json")

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.save_family_build(
        build_id=build_res.build_id,
        job_id=job_id,
        family_id=fam.family_id.value,
        params=params.model_dump(mode="json"),
        invariants=inv.model_dump(mode="json"),
        step_filename=build_res.step_filename,
        glb_filename=build_res.glb_filename,
        created_by=user.login,
        created_at=now,
    )

    # Link directly with v4.8 Accessibility, Multi-Setup Plan & Quote v2 (deterministic, < 50 ms)
    quote_v2_summary: dict[str, Any] | None = None
    multi_setup_summary: dict[str, Any] | None = None
    inv_path = c5_dir / "step_inventory.json"
    if inv_path.is_file():
        try:
            step_inv = StepGeometryInventory.model_validate_json(inv_path.read_text(encoding="utf-8"))
            acc_report = analyze_5ax_accessibility(job_id=job_id, inventory=step_inv, kinematics=KinematicConfig())
            # Ensure wheel/swept impeller 5-axis flag aligns cleanly with family metadata
            fam_meta_p = fam_dir / "family_meta.json"
            fam_meta = json.loads(fam_meta_p.read_text(encoding="utf-8")) if fam_meta_p.is_file() else {}
            if fam_meta.get("requires_5ax_simultaneous"):
                acc_report.requires_5ax_simultaneous = True
                acc_report.recommended_route = RecommendedMachineRoute.LATHE_PLUS_5AX
            await store.save_accessibility_report(
                job_id=job_id,
                kinematic_profile_id=acc_report.kinematic_profile_id,
                recommended_machine_class=acc_report.recommended_route.value,
                setup_count_3ax=acc_report.setup_count_3ax,
                setup_count_5ax=acc_report.setup_count_5ax,
                requires_5ax_simultaneous=acc_report.requires_5ax_simultaneous,
                rotational_hint=acc_report.rotational_hint,
                orientations=[o.model_dump(mode="json") for o in acc_report.orientations],
                simultaneous_faces=acc_report.simultaneous_5ax_face_indices,
                unreachable_faces=acc_report.unreachable_face_indices,
                notes=acc_report.notes,
                created_at=now,
            )
            ms_plan = build_multi_setup_plan(
                job_id=job_id,
                part_name=part_name,
                material=params.material,
                accessibility=acc_report,
            )
            eval_res = evaluate_handoff(
                handoff_id="pending",
                job_id=job_id,
                plan=ms_plan,
                accessibility=acc_report,
                collisions=[],
                base_status="PLANNED",
            )
            handoff_row = await store.create_multi_setup_handoff(
                job_id=job_id,
                status="PLANNED",
                can_auto_release_nc=eval_res.can_auto_release_nc,
                plan=ms_plan.model_dump(mode="json"),
                collisions=[],
                checklist=[c.model_dump(mode="json") for c in eval_res.checklist],
                created_at=now,
            )
            multi_setup_summary = {
                "handoff_id": handoff_row["id"],
                "route": acc_report.recommended_route.value,
                "setup_count": len(ms_plan.setups),
                "requires_cam_human_review": ms_plan.requires_cam_human_review,
            }

            rates = load_quoting_rates(quoting_rates_v2_path(pipeline.s))
            q_req = build_quote_request_from_plan(
                ms_plan,
                step_inv,
                critical_qc_features=5,
            )
            q_res = calculate_multi_machine_quote(q_req, rates=rates)
            await store.save_quote_v2(
                job_id=job_id,
                source=q_res.source,
                material=q_res.material,
                currency=q_res.currency,
                breakdown=q_res.model_dump(mode="json"),
                quantity_breaks=[qb.model_dump(mode="json") for qb in q_res.quantity_breaks],
                created_by=user.login,
                created_at=now,
            )
            b1 = next((b for b in q_res.quantity_breaks if b.quantity == 1), q_res.quantity_breaks[0])
            quote_v2_summary = {
                "unit_price_qty1_eur": b1.unit_price_eur,
                "total_cycle_minutes": q_res.total_cycle_minutes_per_part,
                "source": q_res.source,
            }
        except Exception as exc:  # noqa: BLE001
            import logging

            logging.getLogger(__name__).warning("v4.8 auto-link skipped for family job %s: %s", job_id, exc)

    # Save immediate analytical FEM pre-check baseline (< 1 ms)
    etrto = load_etrto_data(etrto_profiles_path(pipeline.s))
    fem_baseline = run_analytical_stress_precheck(job_id, params, etrto_data=etrto)
    await store.save_fem_report(
        job_id=job_id,
        family_id=fam.family_id.value,
        method=fem_baseline.method,
        material=fem_baseline.material,
        load_case=fem_baseline.load_case.model_dump(mode="json"),
        max_von_mises_mpa=fem_baseline.max_von_mises_mpa,
        yield_strength_mpa=fem_baseline.yield_strength_mpa,
        min_safety_factor=fem_baseline.min_safety_factor,
        required_safety_factor=fem_baseline.required_safety_factor,
        max_displacement_mm=fem_baseline.max_displacement_mm,
        verdict=fem_baseline.verdict,
        stress_glb_filename=fem_baseline.stress_glb_filename,
        recommendations=fem_baseline.recommendations,
        disclaimer=FEM_MANDATORY_DISCLAIMER,
        created_at=now,
    )

    qc_plan_path = fam_dir / "family_qc_plan.json"
    qc_items_count = len(json.loads(qc_plan_path.read_text(encoding="utf-8")).get("items", [])) if qc_plan_path.is_file() else 0

    await store.update_job(
        job_id,
        input_mode="parametric_family",
        status="ready",
        stage="ready",
        progress=1.0,
        current_version=1,
        message=(
            f"Productfamilie '{fam.display_name}' gereed · "
            f"{build_res.bbox_mm[0]:g}×{build_res.bbox_mm[1]:g}×{build_res.bbox_mm[2]:g} mm · "
            f"Route {build_res.recommended_route} · FEM {fem_baseline.verdict} (SF {fem_baseline.min_safety_factor})"
        ),
        error=None,
    )
    await store.add_event(job_id, "ready", f"Deterministische familie '{fam.family_id.value}' gecompileerd", 1.0)

    return {
        "build": build_res.model_dump(mode="json"),
        "job_id": job_id,
        "invariants": inv.model_dump(mode="json"),
        "qc_items_count": qc_items_count,
        "multi_setup": multi_setup_summary,
        "quote_v2": quote_v2_summary,
        "fem_precheck": fem_baseline.model_dump(mode="json"),
        "step_url": f"/api/jobs/{job_id}/artifacts/model.step?version=1",
        "glb_url": f"/api/jobs/{job_id}/artifacts/preview.glb?version=1",
    }


# --------------------------------------------------------------------------- #
# 5. Local Headless FEM Pre-Check (Gmsh + CalculiX ccx OR Analytical Fallback)
# --------------------------------------------------------------------------- #


class FemPrecheckBody(BaseModel):
    prefer_calculix: bool = True
    params_override: dict[str, Any] | None = None


@router.post("/jobs/{job_id}/fem-precheck")
async def run_job_fem_precheck(
    request: Request,
    job_id: str,
    body: FemPrecheckBody | None = None,
) -> dict[str, Any]:
    """Run local Gmsh+CalculiX FEM (or automatic transparent analytical fallback) and persist `fem_reports`."""
    await _require_job(request, job_id)
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)

    fb = await store.get_latest_family_build(job_id)
    if fb is None:
        raise HTTPException(
            409,
            "Deze job is niet gegenereerd via een v5.0 productfamilie; kies een productfamilie voor FEM pre-check.",
        )

    raw_params = dict(fb["params"])
    if body and body.params_override:
        raw_params.update(body.params_override)
    params = _parse_saved_family_params(fb["family_id"], raw_params)

    step_path = jd / "versions" / "v1" / "model.step"
    if not step_path.is_file():
        step_path = jd / "family" / fb["step_filename"]
    work_dir = jd / "fem_work"
    stress_glb_out = jd / "fem_stress.glb"

    prefer_ccx = body.prefer_calculix if body is not None else True
    report: FemPrecheckReport = await asyncio.to_thread(
        run_fem_precheck,
        job_id=job_id,
        params=params,
        step_path=step_path if step_path.is_file() else None,
        work_dir=work_dir,
        stress_glb_out=stress_glb_out,
        settings=pipeline.s,
        prefer_calculix=prefer_ccx,
    )
    # Enforce mandatory non-removable disclaimer
    report.disclaimer = FEM_MANDATORY_DISCLAIMER

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.save_fem_report(
        job_id=job_id,
        family_id=report.family_id.value if report.family_id else fb["family_id"],
        method=report.method,
        material=report.material,
        load_case=report.load_case.model_dump(mode="json"),
        max_von_mises_mpa=report.max_von_mises_mpa,
        yield_strength_mpa=report.yield_strength_mpa,
        min_safety_factor=report.min_safety_factor,
        required_safety_factor=report.required_safety_factor,
        max_displacement_mm=report.max_displacement_mm,
        verdict=report.verdict,
        stress_glb_filename=report.stress_glb_filename,
        recommendations=report.recommendations,
        disclaimer=FEM_MANDATORY_DISCLAIMER,
        created_at=now,
    )
    _write_text_atomic(jd / "fem_report.json", report.model_dump_json(indent=1))

    return {
        "report": report.model_dump(mode="json"),
        "stress_glb_url": (
            f"/api/jobs/{job_id}/artifacts/{report.stress_glb_filename}"
            if report.stress_glb_filename
            else None
        ),
        "fem_engines": probe_fem_engines(pipeline.s),
    }


@router.get("/jobs/{job_id}/fem-precheck")
async def get_job_fem_precheck(request: Request, job_id: str) -> dict[str, Any]:
    """Fetch the latest persisted `FemPrecheckReport` for a job."""
    await _require_job(request, job_id)
    pipeline = _pipeline(request)
    store = _store(request)
    row = await store.get_latest_fem_report(job_id)
    if row is None:
        raise HTTPException(404, "Nog geen FEM pre-check rapport beschikbaar voor deze job.")

    report = FemPrecheckReport(
        job_id=row["job_id"],
        family_id=FamilyId(row["family_id"]) if row.get("family_id") else None,
        method=row["method"],
        material=row["material"],
        load_case=row["load_case"],
        max_von_mises_mpa=row["max_von_mises_mpa"],
        yield_strength_mpa=row["yield_strength_mpa"],
        min_safety_factor=row["min_safety_factor"],
        required_safety_factor=row.get("required_safety_factor") or 2.0,
        max_displacement_mm=row["max_displacement_mm"],
        verdict=row["verdict"],
        stress_glb_filename=row.get("stress_glb_filename"),
        recommendations=row.get("recommendations") or [],
        disclaimer=FEM_MANDATORY_DISCLAIMER,
    )
    return {
        "report": report.model_dump(mode="json"),
        "stress_glb_url": (
            f"/api/jobs/{job_id}/artifacts/{report.stress_glb_filename}"
            if report.stress_glb_filename
            else None
        ),
        "fem_engines": probe_fem_engines(pipeline.s),
    }
