"""REST API for v4.8 5-Axis Accessibility, Multi-Setup Fusion Handoff & Multi-Machine Quoting v2 (SPEC_V4_8 §6)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user
from app.config import Settings
from app.schemas.dual_input import StepGeometryInventory
from app.schemas.multi_setup_5ax import (
    AccessibilityReport,
    HolderCollisionFinding,
    KinematicConfig,
    MultiMachineQuoteRequest,
    MultiMachineQuoteResult,
    MultiSetupHandoffStatus,
    MultiSetupPlan,
)
from app.services.cam.base import CAMBackendId
from app.services.cam_5ax.accessibility import analyze_5ax_accessibility
from app.services.cam_5ax.handoff_evaluator import evaluate_handoff
from app.services.cam_5ax.multi_setup_planner import build_multi_setup_plan, build_quote_request_from_plan
from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote, load_quoting_rates
from app.services.dual_input.step_inspector import inspect_step_geometry
from app.services.pipeline import _write_text_atomic
from app.services.shop_config import DEFAULTS_DIR

router = APIRouter(prefix="/api", tags=["cam_5ax"])

QUOTING_RATES_V2_FILE = "quoting_rates_v2.json"


def quoting_rates_v2_path(settings: Settings) -> Path:
    direct = settings.data_dir / QUOTING_RATES_V2_FILE
    if direct.is_file():
        return direct
    cfg = settings.data_dir / "config" / QUOTING_RATES_V2_FILE
    if cfg.is_file():
        return cfg
    direct.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEFAULTS_DIR / QUOTING_RATES_V2_FILE, direct)
    return direct


def _c5_dir(request: Request, job_id: str) -> Path:
    d = _pipeline(request).job_dir(job_id) / "cam_5ax"
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _ensure_step_inventory(request: Request, job: dict[str, Any]) -> StepGeometryInventory:
    """Return cached `StepGeometryInventory` or inspect the job's STEP on demand."""
    pipeline = _pipeline(request)
    job_id = job["id"]
    jd = pipeline.job_dir(job_id)

    for candidate in (jd / "dual_input" / "step_inventory.json", jd / "cam_5ax" / "step_inventory.json"):
        if candidate.is_file():
            return StepGeometryInventory.model_validate_json(candidate.read_text(encoding="utf-8"))

    v = job.get("current_version") or 1
    step_path = jd / "original.step"
    if not step_path.is_file():
        step_path = jd / "versions" / f"v{v}" / "model.step"
    if not step_path.is_file():
        step_path = jd / "model.step"
    if not step_path.is_file():
        raise HTTPException(409, "Geen STEP-bestand beschikbaar voor 5-assige bereikbaarheidsanalyse.")

    inv = await asyncio.to_thread(inspect_step_geometry, step_path)
    _write_text_atomic(_c5_dir(request, job_id) / "step_inventory.json", inv.model_dump_json(indent=1))
    return inv


def _resolve_part_meta(request: Request, job: dict[str, Any]) -> tuple[str, str, int]:
    """Return `(part_name, material, critical_qc_features)` across prismatic, dual_input, and turn_mill jobs."""
    pipeline = _pipeline(request)
    job_id = job["id"]
    jd = pipeline.job_dir(job_id)
    v = job.get("current_version") or 1

    if job.get("current_version") and pipeline.spec_path(job_id, v).exists():
        spec = pipeline.load_spec(job_id, v)
        crit = sum(1 for f in spec.features if getattr(f, "tolerance", None) or getattr(f, "thread", None))
        return spec.part_name or job["filename"], spec.material or "AlMgSi1 (6082-T6)", max(2, crit)

    fam_p = jd / "family" / "family_meta.json"
    if fam_p.is_file():
        fm = json.loads(fam_p.read_text(encoding="utf-8"))
        return fm.get("part_name") or job["filename"], fm.get("material") or "AlMgSi1 (6082-T6)", 5

    tm_p = jd / "turn_mill" / "part_spec_v3.json"
    if tm_p.is_file():
        tm = json.loads(tm_p.read_text(encoding="utf-8"))
        crit = len(tm.get("turn_threads") or []) + len(tm.get("polar_patterns") or []) + 2
        return tm.get("part_name") or job["filename"], tm.get("material") or "42CrMo4", max(2, crit)

    ann_p = jd / "dual_input" / "pdf_annotations.json"
    if ann_p.is_file():
        ann = json.loads(ann_p.read_text(encoding="utf-8"))
        return ann.get("part_name") or job["filename"], ann.get("material") or "AlSi1MgMn (6061-T6)", max(2, len(ann.get("callouts") or []))

    return job["filename"], "AlMgSi1 (6082-T6)", 4


def _has_softjaws_step(request: Request, job: dict[str, Any]) -> bool:
    jd = _pipeline(request).job_dir(job["id"])
    v = job.get("current_version") or 1
    sj_dir = jd / "versions" / f"v{v}" / "softjaws"
    return sj_dir.is_dir() and any(sj_dir.glob("*.step"))


async def _load_or_compute_accessibility(
    request: Request,
    job: dict[str, Any],
    kinematics: KinematicConfig | None = None,
    force_recompute: bool = False,
) -> AccessibilityReport:
    store = _store(request)
    job_id = job["id"]
    if not force_recompute:
        row = await store.get_accessibility_report(job_id)
        if row:
            return AccessibilityReport(
                job_id=job_id,
                kinematic_profile_id=row["kinematic_profile_id"],
                recommended_route=row["recommended_machine_class"],
                setup_count_3ax=row["setup_count_3ax"],
                setup_count_5ax=row["setup_count_5ax"],
                requires_5ax_simultaneous=row["requires_5ax_simultaneous"],
                rotational_hint=row["rotational_hint"],
                orientations=row["orientations"],
                simultaneous_5ax_face_indices=row["simultaneous_5ax_face_indices"],
                unreachable_face_indices=row["unreachable_face_indices"],
                notes=row["notes"],
            )

    inv = await _ensure_step_inventory(request, job)
    dfm_3d = await store.get_dfm_3d_report(job_id)
    undercut_faces: list[int] = []
    if dfm_3d:
        for f in dfm_3d.get("findings") or []:
            if f.get("category") == "undercut":
                undercut_faces.extend(int(fi) for fi in (f.get("face_indices") or []))

    rep = analyze_5ax_accessibility(
        job_id=job_id,
        inventory=inv,
        kinematics=kinematics or KinematicConfig(),
        dfm_undercut_face_indices=undercut_faces,
    )
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.save_accessibility_report(
        job_id=job_id,
        kinematic_profile_id=rep.kinematic_profile_id,
        recommended_machine_class=rep.recommended_route.value,
        setup_count_3ax=rep.setup_count_3ax,
        setup_count_5ax=rep.setup_count_5ax,
        requires_5ax_simultaneous=rep.requires_5ax_simultaneous,
        rotational_hint=rep.rotational_hint,
        orientations=[o.model_dump(mode="json") for o in rep.orientations],
        simultaneous_faces=rep.simultaneous_5ax_face_indices,
        unreachable_faces=rep.unreachable_face_indices,
        notes=rep.notes,
        created_at=now_iso,
    )
    return rep


# --------------------------------------------------------------------------- #
# REST Endpoints (SPEC_V4_8 §6)
# --------------------------------------------------------------------------- #


@router.get("/quoting-rates-v2")
async def get_quoting_rates_v2(request: Request) -> dict[str, Any]:
    return load_quoting_rates(quoting_rates_v2_path(_pipeline(request).s))


class AccessibilityRunBody(BaseModel):
    kinematics: KinematicConfig = Field(default_factory=KinematicConfig)


@router.post("/jobs/{job_id}/accessibility", response_model=AccessibilityReport)
async def run_accessibility_analysis(
    request: Request,
    job_id: str,
    body: AccessibilityRunBody | None = None,
) -> AccessibilityReport:
    job = await _require_job(request, job_id)
    kin = body.kinematics if body else KinematicConfig()
    return await _load_or_compute_accessibility(request, job, kinematics=kin, force_recompute=True)


@router.get("/jobs/{job_id}/accessibility", response_model=AccessibilityReport)
async def get_accessibility_analysis(request: Request, job_id: str) -> AccessibilityReport:
    job = await _require_job(request, job_id)
    row = await _store(request).get_accessibility_report(job_id)
    if not row:
        raise HTTPException(404, "Geen 5-assige bereikbaarheidsanalyse gevonden voor deze job.")
    return await _load_or_compute_accessibility(request, job, force_recompute=False)


class MultiSetupPlanBody(BaseModel):
    prefer_turnmill_cy: bool = False
    kinematics: KinematicConfig | None = None


@router.post("/jobs/{job_id}/multi-setup/plan", response_model=MultiSetupPlan)
async def plan_multi_setup(
    request: Request,
    job_id: str,
    body: MultiSetupPlanBody | None = None,
) -> MultiSetupPlan:
    job = await _require_job(request, job_id)
    acc = await _load_or_compute_accessibility(
        request,
        job,
        kinematics=body.kinematics if (body and body.kinematics) else None,
        force_recompute=bool(body and body.kinematics),
    )
    part_name, material, _ = _resolve_part_meta(request, job)
    dfm_3d = await _store(request).get_dfm_3d_report(job_id)
    plan = build_multi_setup_plan(
        job_id=job_id,
        part_name=part_name,
        material=material,
        accessibility=acc,
        has_softjaws=_has_softjaws_step(request, job),
        dfm_3d=dfm_3d,
        prefer_turnmill_cy=bool(body and body.prefer_turnmill_cy),
    )
    _write_text_atomic(_c5_dir(request, job_id) / "multi_setup_plan.json", plan.model_dump_json(indent=1))
    return plan


@router.get("/jobs/{job_id}/multi-setup")
async def get_multi_setup_state(request: Request, job_id: str) -> dict[str, Any]:
    await _require_job(request, job_id)
    store = _store(request)
    plan_p = _c5_dir(request, job_id) / "multi_setup_plan.json"
    plan = json.loads(plan_p.read_text(encoding="utf-8")) if plan_p.is_file() else None
    handoffs = await store.list_multi_setup_handoffs(job_id)
    latest = handoffs[0] if handoffs else None
    f3d_url = None
    if latest and latest.get("cam_task_id") and latest.get("f3d_filename"):
        f3d_url = f"/api/jobs/{job_id}/cam/tasks/{latest['cam_task_id']}/artifact/project"
    return {
        "job_id": job_id,
        "plan": plan,
        "latest_handoff": {**latest, "f3d_download_url": f3d_url} if latest else None,
        "handoffs": handoffs,
    }


class SendMultiSetupFusionBody(BaseModel):
    plan: MultiSetupPlan | None = None
    machine_profile_id: str = "hh_tnc640_5ax"
    prefer_turnmill_cy: bool = False


@router.post("/jobs/{job_id}/multi-setup/send-to-fusion", response_model=MultiSetupHandoffStatus, status_code=201)
async def send_multi_setup_to_fusion(
    request: Request,
    job_id: str,
    body: SendMultiSetupFusionBody | None = None,
    user: TailscaleUser = Depends(get_current_user),
) -> MultiSetupHandoffStatus:
    """Enqueue a linked multi-setup `.f3d` handoff task for Tier-3 Fusion Bridge v2."""
    job = await _require_job(request, job_id)
    store = _store(request)
    req_body = body or SendMultiSetupFusionBody()

    acc = await _load_or_compute_accessibility(request, job, force_recompute=False)
    dfm_3d = await store.get_dfm_3d_report(job_id)

    plan = req_body.plan
    if plan is None:
        plan_p = _c5_dir(request, job_id) / "multi_setup_plan.json"
        if plan_p.is_file():
            plan = MultiSetupPlan.model_validate_json(plan_p.read_text(encoding="utf-8"))
        else:
            part_name, material, _ = _resolve_part_meta(request, job)
            plan = build_multi_setup_plan(
                job_id=job_id,
                part_name=part_name,
                material=material,
                accessibility=acc,
                has_softjaws=_has_softjaws_step(request, job),
                dfm_3d=dfm_3d,
                prefer_turnmill_cy=req_body.prefer_turnmill_cy,
            )

    _write_text_atomic(_c5_dir(request, job_id) / "multi_setup_plan.json", plan.model_dump_json(indent=1))

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    task_id = "cam_" + uuid.uuid4().hex[:12]
    handoff_id = "hof_" + uuid.uuid4().hex[:12]
    primary_tmpl = plan.setups[0].fusion_template_name if plan.setups else None

    # v6.1: indexed (3+2) setups get real toolpaths - per setup and orientation the operations the add-in builds
    # (written BEFORE the task is queued: the add-in may claim it at once)
    if any(st.process == "milling_3plus2" for st in plan.setups):
        from app.services.cam.tools_sync import export_fusion_tool_library
        from app.services.cam_5ax.fusion_3plus2 import build_3plus2_payload
        from app.services.nc_planner import get_machine_profile

        settings = _pipeline(request).s
        lib = export_fusion_tool_library(settings, profile=get_machine_profile(settings, req_body.machine_profile_id))
        cam_dir = _pipeline(request).job_dir(job_id) / "cam" / task_id
        cam_dir.mkdir(parents=True, exist_ok=True)
        _write_text_atomic(cam_dir / "fusion_extra_payload.json",
                           json.dumps(build_3plus2_payload(plan, lib), indent=1, ensure_ascii=False))

    await store.create_cam_task(
        task_id=task_id,
        job_id=job_id,
        setup_index=1,
        backend=CAMBackendId.FUSION_BRIDGE.value,
        machine_profile_id=req_body.machine_profile_id,
        strategy_preset="surface_3d" if acc.requires_5ax_simultaneous else "adaptive_rough_finish",
        fusion_template_name=primary_tmpl,
        status="QUEUED",
        created_by=user.login,
        created_at=now_iso,
    )

    eval_status = evaluate_handoff(
        handoff_id=handoff_id,
        job_id=job_id,
        plan=plan,
        accessibility=acc,
        collisions=[],
        dfm_3d=dfm_3d,
        base_status="PLANNED",
    )

    await store.create_multi_setup_handoff(
        handoff_id=handoff_id,
        job_id=job_id,
        cam_task_id=task_id,
        status=eval_status.status,
        can_auto_release_nc=eval_status.can_auto_release_nc,
        plan=plan.model_dump(mode="json"),
        collisions=[],
        checklist=[c.model_dump(mode="json") for c in eval_status.checklist],
        created_at=now_iso,
    )
    return eval_status


class ApproveHandoffBody(BaseModel):
    checked_item_ids: list[str] = Field(default_factory=list)
    notes: str | None = None


@router.post("/jobs/{job_id}/multi-setup/{handoff_id}/approve", response_model=MultiSetupHandoffStatus)
async def approve_multi_setup_handoff(
    request: Request,
    job_id: str,
    handoff_id: str,
    body: ApproveHandoffBody | None = None,
    user: TailscaleUser = Depends(get_current_user),
) -> MultiSetupHandoffStatus:
    """CAM programmer verifies the 5-minute Fusion simulation checklist -> transitions status to APPROVED."""
    await _require_job(request, job_id)
    store = _store(request)
    row = await store.get_multi_setup_handoff(handoff_id)
    if not row or row["job_id"] != job_id:
        raise HTTPException(404, f"Multi-setup handoff '{handoff_id}' niet gevonden voor job '{job_id}'.")

    checked_set = set((body.checked_item_ids if body else []) or [])
    updated_checklist = []
    for item in row["checklist"]:
        it = dict(item)
        it["checked"] = True if (not checked_set or it["item_id"] in checked_set) else bool(it.get("checked"))
        updated_checklist.append(it)

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.update_multi_setup_handoff(
        handoff_id,
        status="APPROVED",
        can_auto_release_nc=True,
        checklist=updated_checklist,
        approved_by=user.login,
        approved_at=now_iso,
    )

    return MultiSetupHandoffStatus(
        handoff_id=handoff_id,
        job_id=job_id,
        status="APPROVED",
        can_auto_release_nc=True,
        f3d_filename=row.get("f3d_filename"),
        collisions=[HolderCollisionFinding.model_validate(c) for c in row["collisions"]],
        checklist=updated_checklist,
        approved_by=user.login,
        approved_at=now_iso,
    )


class QuoteV2RunBody(BaseModel):
    request_override: MultiMachineQuoteRequest | None = None
    material: str | None = None
    quantity_breaks: list[int] | None = None
    prefer_turnmill_cy: bool = False


@router.post("/jobs/{job_id}/quote-v2", response_model=MultiMachineQuoteResult)
async def compute_quote_v2_endpoint(
    request: Request,
    job_id: str,
    body: QuoteV2RunBody | None = None,
    user: TailscaleUser = Depends(get_current_user),
) -> MultiMachineQuoteResult:
    """Compute & persist a v4.8 Multi-Machine Quote v2 (auto-incorporates Fusion CAM-verified cycle times)."""
    job = await _require_job(request, job_id)
    store = _store(request)
    pipeline = _pipeline(request)
    rates = load_quoting_rates(quoting_rates_v2_path(pipeline.s))

    req_body = body or QuoteV2RunBody()
    if req_body.request_override is not None:
        q_req = req_body.request_override.model_copy(update={"job_id": job_id})
    else:
        inv = await _ensure_step_inventory(request, job)
        acc = await _load_or_compute_accessibility(request, job, force_recompute=False)
        part_name, default_mat, crit_qc = _resolve_part_meta(request, job)
        mat = (req_body.material or "").strip() or default_mat
        dfm_3d = await store.get_dfm_3d_report(job_id)

        plan_p = _c5_dir(request, job_id) / "multi_setup_plan.json"
        if plan_p.is_file():
            plan = MultiSetupPlan.model_validate_json(plan_p.read_text(encoding="utf-8"))
            if req_body.material:
                plan = plan.model_copy(update={"material": mat})
        else:
            plan = build_multi_setup_plan(
                job_id=job_id,
                part_name=part_name,
                material=mat,
                accessibility=acc,
                has_softjaws=_has_softjaws_step(request, job),
                dfm_3d=dfm_3d,
                prefer_turnmill_cy=req_body.prefer_turnmill_cy,
            )

        # Pull any CAM-verified per-setup cycle times from latest completed handoff
        handoffs = await store.list_multi_setup_handoffs(job_id)
        cam_cycles = handoffs[0].get("setup_cycle_times") if handoffs else None
        q_req = build_quote_request_from_plan(
            plan,
            inv,
            critical_qc_features=crit_qc,
            setup_cycle_times_sec=cam_cycles,
            quantity_breaks=req_body.quantity_breaks,
        )
        # v6.0a: attach Layer-0 secondary process attributes when PartSpec exists
        v_cur = job.get("current_version") or 1
        if job.get("current_version") and pipeline.spec_path(job_id, v_cur).exists():
            try:
                spec_cur = pipeline.load_spec(job_id, v_cur)
                if spec_cur.process_attributes:
                    q_req = q_req.model_copy(
                        update={
                            "process_attributes": [p.model_dump(mode="json") for p in spec_cur.process_attributes]
                        }
                    )
            except Exception:  # noqa: BLE001
                pass

    res = calculate_multi_machine_quote(q_req, rates=rates)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    await store.save_quote_v2(
        job_id=job_id,
        source=res.source,
        material=res.material,
        currency=res.currency,
        breakdown=res.model_dump(mode="json"),
        quantity_breaks=[qb.model_dump(mode="json") for qb in res.quantity_breaks],
        created_by=user.login,
        created_at=now_iso,
    )
    return res


@router.get("/jobs/{job_id}/quote-v2", response_model=MultiMachineQuoteResult)
async def get_quote_v2_endpoint(request: Request, job_id: str) -> MultiMachineQuoteResult:
    await _require_job(request, job_id)
    row = await _store(request).get_latest_quote_v2(job_id)
    if not row:
        raise HTTPException(404, "Geen Multi-Machine Offerte v2 gevonden voor deze job.")
    return MultiMachineQuoteResult.model_validate(row["breakdown"])
