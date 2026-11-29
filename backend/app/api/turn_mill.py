"""REST API for v4.5 Turn-Mill, Rotational CAD/CAM, ISO Turning NC & PDF Intake (SPEC_V4_5 §7)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.jobs import MAX_UPLOAD_BYTES, _detail, _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user
from app.config import Settings
from app.schemas.part_spec import CircularPattern, Hole, OuterProfile, PartSpec, StepCut, Stock
from app.schemas.part_spec_v3 import (
    PartSpecV3,
    PolarPattern,
    PolarPatternFeature,
    ProfileValidationResult,
    ProfileVertex,
    RevolveProfile,
    StockSpecV3,
    StockType,
    TurnGroove,
    TurnThread,
    WrenchFlat,
)
from app.services.pipeline import _write_text_atomic
from app.services.turn_mill.profile_validator import validate_revolve_profile
from app.services.turn_mill.rotational_qc import build_rotational_qc_plan
from app.services.turn_mill.turn_mill_compiler import compile_turn_mill
from app.services.turn_mill.turn_mill_planner import (
    TurnMillSetupPlan,
    load_lathe_profiles,
    plan_turn_mill_setups,
)
from app.services.turn_mill.turning_planner import (
    TurningNCResult,
    TurningSafetyError,
    generate_turning_nc,
)

router = APIRouter(prefix="/api", tags=["turn_mill"])


def _tm_dir(request: Request, job_id: str) -> Path:
    d = _pipeline(request).job_dir(job_id) / "turn_mill"
    d.mkdir(parents=True, exist_ok=True)
    return d


def synthesize_op2_milling_spec(spec: PartSpecV3, val: ProfileValidationResult) -> PartSpec | None:
    """Synthesize a v2.0 PartSpec for Op 2 milling/drilling/tapping (Heidenhain / ISO NC skeleton)."""
    if not spec.requires_milling_ops:
        return None

    max_od = max(val.max_od_mm, 10.0)
    total_len = max(val.total_length_mm, 5.0)
    features: list[Any] = []

    for pat in spec.polar_patterns:
        if pat.orientation != "axial" or not pat.pcd_mm:
            continue
        f = pat.feature
        # Convert from center-based PCD into bottom_left_top_face coords (center = (max_od/2, max_od/2))
        cx = round(max_od / 2.0, 4)
        cy = round(max_od / 2.0, 4)
        nominal_d = f.diameter_mm
        if f.thread_spec:
            m = re.match(r"M\s*(\d+(?:\.\d+)?)", f.thread_spec.strip(), re.I)
            if m:
                nominal_d = float(m.group(1))
        features.append(
            Hole(
                id=pat.id,
                face="top" if pat.face != "back" else "bottom",
                center_x=cx,
                center_y=cy,
                diameter=nominal_d,
                depth=None if f.through_all else (f.depth_mm or total_len),
                through_all=f.through_all,
                thread=f.thread_spec,
                thread_depth=None if f.through_all else f.depth_mm,
                tolerance=f.iso_fit,
                pattern=CircularPattern(
                    radius=round(pat.pcd_mm / 2.0, 4),
                    count=pat.count,
                    start_angle_deg=pat.start_angle_deg,
                    sweep_deg=pat.span_angle_deg,
                ),
            )
        )

    for wf in spec.wrench_flats:
        sw_half = wf.across_flats_mm / 2.0
        half_od = max_od / 2.0
        depth = max(1.0, abs(wf.z_end_mm - wf.z_start_mm))
        if sw_half < half_od - 0.1:
            features.append(
                StepCut(
                    id=f"{wf.id}_A",
                    face="top",
                    x_min=0.0,
                    x_max=round(half_od - sw_half, 3),
                    y_min=0.0,
                    y_max=max_od,
                    depth=min(depth, total_len),
                    corner_radius=0.0,
                )
            )
            features.append(
                StepCut(
                    id=f"{wf.id}_B",
                    face="top",
                    x_min=round(half_od + sw_half, 3),
                    x_max=max_od,
                    y_min=0.0,
                    y_max=max_od,
                    depth=min(depth, total_len),
                    corner_radius=0.0,
                )
            )

    if not features:
        return None

    return PartSpec(
        schema_version="2.0",
        part_name=f"{spec.part_name}_OP2_MILL",
        part_number=spec.part_number,
        revision=spec.revision,
        material=spec.material,
        general_tolerance=spec.general_tolerance,
        datum_origin="bottom_left_top_face",
        stock=Stock(length_x=max_od, width_y=max_od, thickness_z=total_len),
        outer_profile=OuterProfile(type="rectangle", corner_radius=0.0),
        features=features,
    )


def _extract_turn_mill_from_text_fallback(text: str, filename: str) -> PartSpecV3:
    """Deterministic text-layer parser for rotational drawings when LLM is offline/mocked."""
    stem = Path(filename).stem
    mat_m = re.search(r"Material\s*[:\-]\s*([^\n\r]+)", text, re.I)
    material = mat_m.group(1).strip()[:60] if mat_m else "AlMgSi1 (6082-T6)"

    # Detect diameters with optional ISO fits (e.g. Ø20 g6, Ø66.6 H7, Ø150)
    diam_matches = re.findall(r"[ØøDd]\s*(\d+(?:[.,]\d+)?)\s*([A-Za-z]{1,2}\d{1,2})?", text)
    diams: list[tuple[float, str | None]] = []
    for d_str, fit in diam_matches:
        val_d = float(d_str.replace(",", "."))
        if 3.0 <= val_d <= 800.0:
            diams.append((val_d, fit or None))

    len_m = re.search(r"\bL\s*[=:]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    total_len = float(len_m.group(1).replace(",", ".")) if len_m else 80.0
    total_len = max(10.0, min(total_len, 600.0))

    # Detect PCD bolt circle (e.g. 5x M14x1.5 PCD 112)
    pcd_m = re.search(
        r"(\d+)\s*[xX×]\s*(?:(M\d+(?:[.,]\d+)?(?:x\d+(?:[.,]\d+)?)?)|[Øø]\s*(\d+(?:[.,]\d+)?))\s*.*?PCD\s*[Øø]?\s*(\d+(?:[.,]\d+)?)",
        text,
        re.I,
    )
    polar_patterns: list[PolarPattern] = []
    if pcd_m:
        cnt = int(pcd_m.group(1))
        thr = pcd_m.group(2)
        dia = float(pcd_m.group(3).replace(",", ".")) if pcd_m.group(3) else 10.0
        pcd = float(pcd_m.group(4).replace(",", "."))
        if thr:
            m_t = re.match(r"M(\d+(?:\.\d+)?)(?:x(\d+(?:\.\d+)?))?", thr, re.I)
            if m_t:
                nom = float(m_t.group(1))
                pitch = float(m_t.group(2)) if m_t.group(2) else 1.5
                dia = round(max(2.0, nom - pitch), 2)
        polar_patterns.append(
            PolarPattern(
                id="pat_1",
                orientation="axial",
                face="front",
                count=cnt,
                pcd_mm=pcd,
                z_mm=0.0,
                feature=PolarPatternFeature(feature_type="hole", diameter_mm=dia, through_all=True, thread_spec=thr),
            )
        )

    # Detect wrench flats (SW17, SW 24)
    sw_m = re.search(r"\bSW\s*(\d+(?:[.,]\d+)?)", text, re.I)
    wrench_flats: list[WrenchFlat] = []
    if sw_m:
        sw_val = float(sw_m.group(1).replace(",", "."))
        wrench_flats.append(
            WrenchFlat(
                id="flat_1",
                kind="two_flats",
                across_flats_mm=sw_val,
                z_start_mm=round(-total_len * 0.6, 2),
                z_end_mm=round(-total_len * 0.95, 2),
            )
        )

    # Detect external thread (e.g. M20x1.5) not belonging to a polar bolt circle
    turn_threads: list[TurnThread] = []
    for tm in re.finditer(r"(?<![xX×]\s)\b(M(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?))", text, re.I):
        if polar_patterns and polar_patterns[0].feature.thread_spec and tm.group(1).lower() == polar_patterns[0].feature.thread_spec.lower():
            continue
        nom = float(tm.group(2))
        pitch = float(tm.group(3))
        if nom >= 10.0:
            turn_threads.append(
                TurnThread(
                    id=f"thr_{len(turn_threads) + 1}",
                    location="od",
                    thread_spec=f"M{nom:g}x{pitch:g}",
                    nominal_diameter_mm=nom,
                    pitch_mm=pitch,
                    z_start_mm=0.0,
                    z_end_mm=round(-min(25.0, total_len * 0.35), 2),
                )
            )
            break

    # Partition bore (uppercase ISO fit like H7 or smallest diam when flange/PCD present) vs OD steps
    id_vertices: list[ProfileVertex] = []
    od_diams: list[tuple[float, str | None]] = []
    for d, fit in diams:
        if fit and fit[0].isupper() and not id_vertices:
            id_vertices = [
                ProfileVertex(r_mm=round(d / 2.0, 4), z_mm=0.0, iso_fit=fit, roughness_ra=0.8),
                ProfileVertex(r_mm=round(d / 2.0, 4), z_mm=-total_len),
            ]
        else:
            od_diams.append((d, fit))

    # Deduplicate & sort OD steps ascending from front to back (avoids invalid undercuts)
    unique_od: dict[float, str | None] = {}
    for d, fit in od_diams:
        if id_vertices and d <= 2.0 * id_vertices[0].r_mm + 4.0:
            continue
        if d not in unique_od or (fit and not unique_od[d]):
            unique_od[d] = fit
    sorted_od = sorted(unique_od.items(), key=lambda x: x[0])

    if not sorted_od:
        default_od = max(40.0, (polar_patterns[0].pcd_mm + 38.0) if polar_patterns and polar_patterns[0].pcd_mm else 30.0)
        sorted_od = [(round(default_od * 0.67, 2), None), (round(default_od, 2), None)]
    elif len(sorted_od) == 1:
        d0, f0 = sorted_od[0]
        od_vertices = [
            ProfileVertex(r_mm=round(d0 / 2.0, 4), z_mm=0.0, iso_fit=f0),
            ProfileVertex(r_mm=round(d0 / 2.0, 4), z_mm=-total_len, iso_fit=f0),
        ]
    if len(sorted_od) >= 2:
        # Keep top 2 primary steps for clean monotonic revolve contour
        s0_d, s0_f = sorted_od[0]
        s1_d, s1_f = sorted_od[-1]
        z_step = round(-total_len * 0.5, 2)
        od_vertices = [
            ProfileVertex(r_mm=round(s0_d / 2.0, 4), z_mm=0.0, edge_break_kind="chamfer", edge_break_mm=1.0),
            ProfileVertex(r_mm=round(s0_d / 2.0, 4), z_mm=z_step, iso_fit=s0_f),
            ProfileVertex(r_mm=round(s1_d / 2.0, 4), z_mm=z_step),
            ProfileVertex(r_mm=round(s1_d / 2.0, 4), z_mm=-total_len, iso_fit=s1_f),
        ]

    max_od = max(2.0 * v.r_mm for v in od_vertices)
    stock = StockSpecV3(
        stock_type=StockType.TUBE if id_vertices else StockType.CYLINDER,
        outer_diameter_mm=round(max_od + 5.0, 1),
        inner_diameter_mm=round(max(0.0, 2.0 * id_vertices[0].r_mm - 6.0), 1) if id_vertices else None,
        length_mm=round(total_len + 29.0, 1),
    )

    return PartSpecV3(
        part_name=stem,
        material=material,
        stock=stock,
        revolve_profile=RevolveProfile(od_vertices=od_vertices, id_vertices=id_vertices),
        turn_threads=turn_threads,
        polar_patterns=polar_patterns,
        wrench_flats=wrench_flats,
    )


async def _extract_turn_mill_pdf_spec(
    pdf_path: Path,
    job_dir: Path,
    settings: Settings,
    llm: Any,
    filename: str,
) -> PartSpecV3:
    """Extract `PartSpecV3` from a rotational 2D drawing PDF (LLM vision when enabled, else text fallback)."""
    import pymupdf

    from app.services.deepseek_client import MockDeepSeekClient

    doc = pymupdf.open(pdf_path)
    try:
        full_text = "\n".join(page.get_text("text") or "" for page in doc)
    finally:
        doc.close()

    if llm is None or isinstance(llm, MockDeepSeekClient) or not settings.llm_enabled:
        return _extract_turn_mill_from_text_fallback(full_text, filename)

    # Online LLM path: strict PartSpecV3 JSON extraction with RADIUS convention reminder
    try:
        from app.services.pdf_parser import parse_pdf

        digest = await asyncio.to_thread(parse_pdf, pdf_path, job_dir / "extraction", settings.render_dpi)
        schema_json = json.dumps(PartSpecV3.model_json_schema(), indent=1)
        prompt = (
            "You are a CNC turning/turn-mill engineering extractor. Extract a valid PartSpecV3 JSON object "
            "from the rotational 2D drawing. CRITICAL RULES:\n"
            "1. All RevolveProfile points MUST use RADIUS `r_mm = diameter / 2.0` (NEVER diameter).\n"
            "2. Front finished face is Z = 0.0; part extends into NEGATIVE Z (Z = -length).\n"
            "3. Preserve exact ISO fits (g6, h6, H7), threads (M20x1.5), grooves, polar_patterns (PCD) & wrench_flats (SW).\n"
            f"JSON Schema:\n{schema_json}\n\nPDF Text Layer:\n{full_text[:6000]}"
        )
        raw = await llm._chat_json(
            settings.deepseek_vision_model,
            prompt,
            images=[digest.full_sheet_png] if hasattr(digest, "full_sheet_png") and digest.full_sheet_png else [],
        )
        return PartSpecV3.model_validate(raw)
    except Exception:  # noqa: BLE001
        return _extract_turn_mill_from_text_fallback(full_text, filename)


async def _compile_and_persist_turn_mill(
    request: Request,
    *,
    job_id: str,
    spec: PartSpecV3,
    lathe_profile_id: str = "lathe_fanuc_2ax",
) -> dict[str, Any]:
    pipeline = _pipeline(request)
    store = _store(request)
    jd = pipeline.job_dir(job_id)
    tm_dir = _tm_dir(request, job_id)
    vdir = jd / "versions" / "v1"
    vdir.mkdir(parents=True, exist_ok=True)

    step_path = vdir / "model.step"
    glb_path = vdir / "preview.glb"

    try:
        comp = await asyncio.to_thread(
            compile_turn_mill,
            spec,
            out_step=step_path,
            out_glb=glb_path,
            settings=pipeline.s,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    setup_plan: TurnMillSetupPlan = plan_turn_mill_setups(
        spec,
        lathe_profile_id=lathe_profile_id,
        settings=pipeline.s,
        validation=comp.validation,
    )

    _write_text_atomic(tm_dir / "part_spec_v3.json", spec.model_dump_json(indent=1))
    _write_text_atomic(tm_dir / "validation.json", comp.validation.model_dump_json(indent=1))
    _write_text_atomic(tm_dir / "setup_plan.json", setup_plan.model_dump_json(indent=1))

    # Synthesize optional Op 2 milling PartSpec v2.0 for Heidenhain/ISO Op 2 drilling/milling NC
    op2_spec = synthesize_op2_milling_spec(spec, comp.validation)
    op2_path = tm_dir / "op2_part_spec.json"
    if op2_spec is not None:
        _write_text_atomic(op2_path, op2_spec.model_dump_json(indent=1))
    elif op2_path.is_file():
        op2_path.unlink()

    # Sync rotational QC plan preview
    qc_plan = build_rotational_qc_plan(spec, job_id=job_id, version=1)
    _write_text_atomic(tm_dir / "qc_plan.json", qc_plan.model_dump_json(indent=1))

    await store.update_job(
        job_id,
        input_mode="turn_mill",
        status="ready",
        stage="ready",
        progress=1.0,
        current_version=1,
        part_number=spec.part_number,
        revision=spec.revision,
        message=(
            f"Turn-Mill STEP gereed: Ø{comp.measured_od_mm:g} × L{comp.measured_length_mm:g} mm · "
            f"{len(setup_plan.steps)} opspanning(en) ({setup_plan.route})"
        ),
        error=None,
    )
    await store.add_event(job_id, "ready", "Turn-Mill compilatie voltooid", 1.0)

    return {
        "job_id": job_id,
        "is_valid": comp.is_valid,
        "solid_count": comp.solid_count,
        "volume_mm3": comp.volume_mm3,
        "measured_od_mm": comp.measured_od_mm,
        "measured_length_mm": comp.measured_length_mm,
        "colored_faces": comp.colored_faces,
        "warnings": comp.warnings,
        "validation": comp.validation.model_dump(mode="json"),
        "setup_plan": setup_plan.model_dump(mode="json"),
        "part_spec_v3": spec.model_dump(mode="json"),
        "qc_items_count": len(qc_plan.items),
        "has_op2_milling_spec": op2_spec is not None,
        "step_url": f"/api/jobs/{job_id}/artifacts/model.step?version=1",
        "glb_url": f"/api/jobs/{job_id}/artifacts/preview.glb?version=1",
    }


# --------------------------------------------------------------------------- #
# REST Endpoints (SPEC_V4_5 §7)
# --------------------------------------------------------------------------- #


@router.get("/lathes")
async def list_lathe_profiles(request: Request) -> dict[str, Any]:
    lib = load_lathe_profiles(_pipeline(request).s)
    return lib.model_dump(mode="json")


class ValidateProfileBody(BaseModel):
    revolve_profile: RevolveProfile
    lathe_profile_id: str = "lathe_fanuc_2ax"


@router.post("/turn-mill/validate-profile", response_model=ProfileValidationResult)
async def validate_profile_endpoint(request: Request, body: ValidateProfileBody) -> ProfileValidationResult:
    lib = load_lathe_profiles(_pipeline(request).s)
    prof = next((p for p in lib.profiles if p.id == body.lathe_profile_id), lib.profiles[0])
    return validate_revolve_profile(
        body.revolve_profile,
        chuck_grip_mm=prof.default_chuck_grip_mm,
        face_allowance_mm=prof.default_face_allowance_mm,
        parting_blade_mm=prof.default_parting_blade_mm,
    )


class TurnMillCreateBody(BaseModel):
    part_spec_v3: PartSpecV3
    lathe_profile_id: str = "lathe_fanuc_2ax"


@router.post("/jobs/turn-mill", status_code=201)
async def create_turn_mill_job(request: Request, body: TurnMillCreateBody) -> dict[str, Any]:
    """Create and immediately compile a Turn-Mill job from a `PartSpecV3` payload."""
    store = _store(request)
    pipeline = _pipeline(request)
    job = await store.create_job(f"{body.part_spec_v3.part_name}.turnmill.json")
    compiled = await _compile_and_persist_turn_mill(
        request,
        job_id=job["id"],
        spec=body.part_spec_v3,
        lathe_profile_id=body.lathe_profile_id,
    )
    job_row = await store.get_job(job["id"])
    return {**_detail(pipeline, job_row), **compiled}


@router.post("/jobs/from-turn-mill-pdf", status_code=201)
async def upload_turn_mill_pdf(
    request: Request,
    file: UploadFile = File(...),
    lathe_profile_id: str = Form(default="lathe_fanuc_2ax"),
) -> dict[str, Any]:
    """Extract `PartSpecV3` from a rotational 2D drawing PDF and compile STEP + SetupPlan."""
    name = Path(file.filename or "rotational.pdf").name
    pdf_bytes = await file.read()
    if len(pdf_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Bestand groter dan 50 MB.")
    if pdf_bytes[:5] != b"%PDF-":
        raise HTTPException(415, "Ongeldig PDF-bestand (%PDF- header ontbreekt).")

    store = _store(request)
    pipeline = _pipeline(request)
    job = await store.create_job(name)
    jd = pipeline.job_dir(job["id"])
    jd.mkdir(parents=True, exist_ok=True)
    pdf_path = jd / "original.pdf"
    pdf_path.write_bytes(pdf_bytes)

    await store.add_event(job["id"], "parsing_pdf", f"Turn-Mill PDF '{name}' analyseren", 0.25)
    spec = await _extract_turn_mill_pdf_spec(pdf_path, jd, pipeline.s, pipeline.llm, name)
    compiled = await _compile_and_persist_turn_mill(
        request,
        job_id=job["id"],
        spec=spec,
        lathe_profile_id=lathe_profile_id,
    )
    job_row = await store.get_job(job["id"])
    return {**_detail(pipeline, job_row), **compiled}


@router.get("/jobs/{job_id}/turn-mill/state")
async def get_turn_mill_state(request: Request, job_id: str) -> dict[str, Any]:
    await _require_job(request, job_id)
    tm_dir = _tm_dir(request, job_id)
    spec_p = tm_dir / "part_spec_v3.json"
    if not spec_p.is_file():
        raise HTTPException(404, "Geen Turn-Mill PartSpecV3 beschikbaar voor deze job.")
    val_p = tm_dir / "validation.json"
    plan_p = tm_dir / "setup_plan.json"
    nc_files = sorted(p.name for p in tm_dir.glob("*.nc"))
    return {
        "job_id": job_id,
        "part_spec_v3": json.loads(spec_p.read_text(encoding="utf-8")),
        "validation": json.loads(val_p.read_text(encoding="utf-8")) if val_p.is_file() else None,
        "setup_plan": json.loads(plan_p.read_text(encoding="utf-8")) if plan_p.is_file() else None,
        "has_op2_milling_spec": (tm_dir / "op2_part_spec.json").is_file(),
        "nc_files": [
            {"filename": fn, "download_url": f"/api/jobs/{job_id}/turn-mill/nc/{fn}"}
            for fn in nc_files
        ],
    }


class TurnMillCompileBody(BaseModel):
    part_spec_v3: PartSpecV3 | None = None
    lathe_profile_id: str = "lathe_fanuc_2ax"


@router.post("/jobs/{job_id}/turn-mill/compile")
async def compile_turn_mill_job(
    request: Request,
    job_id: str,
    body: TurnMillCompileBody,
) -> dict[str, Any]:
    await _require_job(request, job_id)
    spec = body.part_spec_v3
    if spec is None:
        spec_p = _tm_dir(request, job_id) / "part_spec_v3.json"
        if not spec_p.is_file():
            raise HTTPException(400, "Geef part_spec_v3 mee of sla eerst een Turn-Mill profiel op.")
        spec = PartSpecV3.model_validate_json(spec_p.read_text(encoding="utf-8"))
    return await _compile_and_persist_turn_mill(
        request,
        job_id=job_id,
        spec=spec,
        lathe_profile_id=body.lathe_profile_id,
    )


class TurningNCRequest(BaseModel):
    lathe_profile_id: str = "lathe_fanuc_2ax"
    pgm_number: str = Field(default="2001", pattern=r"^\d{1,5}$")
    allow_small_bore_override: bool = False


@router.post("/jobs/{job_id}/turn-mill/nc", response_model=TurningNCResult)
async def generate_turn_mill_nc_endpoint(
    request: Request,
    job_id: str,
    body: TurningNCRequest,
    user: TailscaleUser = Depends(get_current_user),
) -> TurningNCResult:
    await _require_job(request, job_id)
    tm_dir = _tm_dir(request, job_id)
    spec_p = tm_dir / "part_spec_v3.json"
    if not spec_p.is_file():
        raise HTTPException(409, "Compileer eerst een PartSpecV3 voordat draai-NC wordt gegenereerd.")
    spec = PartSpecV3.model_validate_json(spec_p.read_text(encoding="utf-8"))

    try:
        res = generate_turning_nc(
            spec,
            lathe_profile_id=body.lathe_profile_id,
            settings=_pipeline(request).s,
            pgm_number=body.pgm_number,
            allow_small_bore_override=body.allow_small_bore_override,
        )
    except TurningSafetyError as exc:
        raise HTTPException(
            422,
            detail={"errors": exc.errors, "warnings": exc.warnings},
        ) from exc

    out_path = tm_dir / res.filename
    out_path.write_text(res.code, encoding="utf-8")

    # Record in nc_artifacts audit table as well
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await _store(request).add_nc_artifact(
        job_id=job_id,
        setup_index=1,
        machine_profile_id=res.machine_profile_id,
        dialect=res.dialect,
        filename=res.filename,
        warnings=res.warnings,
        created_by=user.login,
        created_at=now_iso,
    )
    res.download_url = f"/api/jobs/{job_id}/turn-mill/nc/{res.filename}"
    return res


@router.get("/jobs/{job_id}/turn-mill/nc/{filename}")
async def download_turn_mill_nc(request: Request, job_id: str, filename: str) -> FileResponse:
    await _require_job(request, job_id)
    safe = Path(filename).name
    path = _tm_dir(request, job_id) / safe
    if not path.is_file():
        raise HTTPException(404, "Draai-NC bestand niet gevonden.")
    return FileResponse(
        path,
        media_type="text/plain; charset=utf-8",
        filename=safe,
        headers={"Cache-Control": "no-cache"},
    )
