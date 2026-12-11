"""REST API for v6.5 Closed-Loop Shopfloor Optimization (QC & Cycle-Time Calibration)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.cam_5ax import quoting_rates_v2_path
from app.api.cam_sop import list_all_sop_recipes, sops_dir_for_settings
from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user, require_engineer
from app.schemas.calibration import (
    CalibrationApplyRequest,
    CalibrationAuditRecord,
    CalibrationDashboard,
    CycleTimeLogCreate,
    CycleTimeLogRecord,
)
from app.services.shopfloor_calibration import (
    apply_calibration_proposal,
    build_calibration_dashboard,
)

router = APIRouter(prefix="/api/calibration", tags=["calibration"])


@router.get("/dashboard", response_model=CalibrationDashboard)
async def get_calibration_dashboard(
    request: Request,
    days: int = Query(default=90, ge=1, le=3650),
) -> CalibrationDashboard:
    pipeline = _pipeline(request)
    store = _store(request)
    settings = pipeline.s
    rates_path = quoting_rates_v2_path(settings)
    recipes = list_all_sop_recipes(settings)
    return await build_calibration_dashboard(
        settings=settings,
        store=store,
        pipeline=pipeline,
        rates_path=rates_path,
        recipes=recipes,
        days=days,
    )


@router.post("/cycle-logs", response_model=CycleTimeLogRecord, status_code=201)
async def log_actual_cycle_time(
    request: Request,
    body: CycleTimeLogCreate,
    user: TailscaleUser = Depends(get_current_user),
) -> CycleTimeLogRecord:
    job = await _require_job(request, body.job_id)
    store = _store(request)
    row = await store.add_cycle_log(
        job_id=body.job_id,
        cam_task_id=body.cam_task_id,
        setup_index=body.setup_index,
        machine_class=body.machine_class,
        material_group=body.material_group,
        estimated_cycle_sec=body.estimated_cycle_sec,
        actual_cycle_sec=body.actual_cycle_sec,
        actual_setup_min=body.actual_setup_min,
        operator=user.login or "operator",
        notes=body.notes,
    )
    est = float(row["estimated_cycle_sec"])
    act = float(row["actual_cycle_sec"])
    ratio = round(act / max(est, 1e-6), 3)
    return CycleTimeLogRecord(
        id=row["id"],
        job_id=row["job_id"],
        job_filename=job.get("filename"),
        cam_task_id=row.get("cam_task_id"),
        setup_index=int(row["setup_index"]),
        machine_class=str(row["machine_class"]),
        material_group=str(row["material_group"]),
        estimated_cycle_sec=est,
        actual_cycle_sec=act,
        actual_setup_min=row.get("actual_setup_min"),
        ratio=ratio,
        error_pct=round((ratio - 1.0) * 100.0, 1),
        operator=str(row.get("operator") or "operator"),
        notes=str(row.get("notes") or ""),
        recorded_at=str(row["recorded_at"]),
    )


@router.post("/apply", response_model=CalibrationAuditRecord)
async def apply_calibration(
    request: Request,
    body: CalibrationApplyRequest,
    user: TailscaleUser = Depends(require_engineer),
) -> CalibrationAuditRecord:
    pipeline = _pipeline(request)
    store = _store(request)
    settings = pipeline.s
    try:
        return await apply_calibration_proposal(
            body,
            settings=settings,
            store=store,
            rates_path=quoting_rates_v2_path(settings),
            sops_dir=sops_dir_for_settings(settings),
            applied_by=user.login or "engineer",
        )
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
