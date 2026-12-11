"""Unified 3-Tier Hybrid CAM REST API + Fusion Bridge pull-queue & tool sync (SPEC_V3_5 §7)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user, require_engineer
from app.services.cam.base import CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.cam.cam_router import (
    CAMConfig,
    CAMOrchestrator,
    CAMRecommendation,
    load_cam_config,
    save_cam_config,
)
from app.services.cam.tier3_fusion_adapter import Tier3FusionAdapter, fusion_templates_dir, list_fusion_templates
from app.services.cam.tools_sync import export_fusion_tool_library, sync_to_freecad_toolbits

router = APIRouter(prefix="/api", tags=["cam"])


def _cam(request: Request) -> CAMOrchestrator:
    orch = getattr(request.app.state, "cam", None)
    if orch is None:
        orch = CAMOrchestrator(_pipeline(request).s, _store(request), _pipeline(request))
        request.app.state.cam = orch
    return orch


def _fusion(request: Request) -> Tier3FusionAdapter:
    return _cam(request).get_backend(CAMBackendId.FUSION_BRIDGE)  # type: ignore[return-value]


def _task_to_result(row: dict[str, Any]) -> CAMResult:
    return CAMResult(
        task_id=row["id"],
        job_id=row["job_id"],
        setup_index=row["setup_index"],
        backend=CAMBackendId(row["backend"]),
        status=row["status"],
        nc_filename=row.get("nc_filename"),
        project_filename=row.get("project_filename"),
        estimated_cycle_sec=row.get("estimated_cycle_sec"),
        tools_used=row.get("tools_used") or [],
        warnings=row.get("warnings") or [],
        error_message=row.get("error_message"),
    )


# --------------------------------------------------------------------------- #
# Health, Config & Recommendations
# --------------------------------------------------------------------------- #


@router.get("/cam/health")
async def cam_health(request: Request) -> dict[str, CAMHealthStatus]:
    health = await _cam(request).health_all()
    return {bid.value: st for bid, st in health.items()}


@router.get("/cam/config", response_model=CAMConfig)
async def get_cam_config(request: Request) -> CAMConfig:
    return load_cam_config(_pipeline(request).s)


@router.put("/cam/config", response_model=CAMConfig)
async def put_cam_config(
    request: Request,
    body: CAMConfig,
    user: TailscaleUser = Depends(require_engineer),
) -> CAMConfig:
    del user
    save_cam_config(_pipeline(request).s, body)
    return body


@router.get("/jobs/{job_id}/cam/recommend", response_model=CAMRecommendation)
async def recommend_cam(
    request: Request,
    job_id: str,
    setup_index: int = Query(default=1, ge=1),
) -> CAMRecommendation:
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    v = job["current_version"]
    if v and pipeline.spec_path(job_id, v).exists():
        spec = pipeline.load_spec(job_id, v)
        return await _cam(request).recommend(spec, setup_index=setup_index)

    inv_path = pipeline.job_dir(job_id) / "dual_input" / "step_inventory.json"
    if inv_path.is_file():
        inv = json.loads(inv_path.read_text(encoding="utf-8"))
        dfm_3d = await _store(request).get_dfm_3d_report(job_id)
        return await _cam(request).recommend_for_dual_input(inv, dfm_3d, setup_index=setup_index)

    tm_plan_path = pipeline.job_dir(job_id) / "turn_mill" / "setup_plan.json"
    if tm_plan_path.is_file():
        tm_plan = json.loads(tm_plan_path.read_text(encoding="utf-8"))
        op2_tm_path = pipeline.job_dir(job_id) / "turn_mill" / "op2_part_spec.json"
        if setup_index >= 2 and op2_tm_path.is_file():
            from app.schemas.part_spec import PartSpec

            op2_spec = PartSpec.model_validate_json(op2_tm_path.read_text(encoding="utf-8"))
            return await _cam(request).recommend(op2_spec, setup_index=1)
        return await _cam(request).recommend_for_dual_input(
            {"rotational_hint": True, "faces": []},
            {"rotational_hint": True, "requires_5_axis": False, "findings": []},
            setup_index=setup_index,
        )

    raise HTTPException(409, "Job heeft nog geen geldig PartSpec of Dual-Input STEP-inventaris.")


# --------------------------------------------------------------------------- #
# Unified CAM Run, Task List & Artifact Downloads
# --------------------------------------------------------------------------- #


class CAMRunBody(BaseModel):
    setup_index: int = Field(default=1, ge=1)
    backend: CAMBackendId
    machine_profile_id: str
    strategy_preset: str = Field(default="standard", pattern=r"^(standard|adaptive_rough_finish|surface_3d)$")
    fusion_template_name: str | None = None
    allow_placeholder_tools: bool = False


@router.post("/jobs/{job_id}/cam/run", response_model=CAMResult)
async def run_cam_task(
    request: Request,
    job_id: str,
    body: CAMRunBody,
    user: TailscaleUser = Depends(get_current_user),
) -> CAMResult:
    await _require_job(request, job_id)
    req = CAMRequest(job_id=job_id, **body.model_dump())
    return await _cam(request).run(req, created_by=user.login)


@router.get("/jobs/{job_id}/cam/tasks")
async def list_cam_tasks(request: Request, job_id: str) -> list[dict[str, Any]]:
    await _require_job(request, job_id)
    rows = await _store(request).list_cam_tasks(job_id)
    out = []
    for r in rows:
        res = _task_to_result(r).model_dump(mode="json")
        res["machine_profile_id"] = r["machine_profile_id"]
        res["strategy_preset"] = r["strategy_preset"]
        res["fusion_template_name"] = r.get("fusion_template_name")
        res["created_by"] = r["created_by"]
        res["created_at"] = r["created_at"]
        res["completed_at"] = r.get("completed_at")
        res["started_at"] = r.get("started_at")  # v6.1 live view: run time without the queue wait
        res["nc_download_url"] = (
            f"/api/jobs/{job_id}/cam/tasks/{r['id']}/artifact/nc" if r.get("nc_filename") else None
        )
        res["project_download_url"] = (
            f"/api/jobs/{job_id}/cam/tasks/{r['id']}/artifact/project" if r.get("project_filename") else None
        )
        out.append(res)
    return out


@router.get("/jobs/{job_id}/cam/tasks/{task_id}/artifact/{kind}")
async def download_cam_artifact(
    request: Request,
    job_id: str,
    task_id: str,
    kind: str,
    inline: bool = False,
) -> FileResponse:
    if kind not in ("nc", "project", "verify", "verify_png"):
        raise HTTPException(404, "Artifact kind moet 'nc', 'project', 'verify' of 'verify_png' zijn.")
    await _require_job(request, job_id)
    row = await _store(request).get_cam_task(task_id)
    if not row or row["job_id"] != job_id:
        raise HTTPException(404, "CAM-taak niet gevonden.")
    fname = {"nc": row.get("nc_filename"), "project": row.get("project_filename"),
             "verify": "nc_verify.json", "verify_png": "nc_verify.png"}[kind]
    if not fname:
        raise HTTPException(404, f"Geen {kind}-bestand beschikbaar voor deze taak.")
    path = _pipeline(request).job_dir(job_id) / "cam" / task_id / Path(fname).name
    if not path.is_file():
        raise HTTPException(404, "CAM-bestand ontbreekt op schijf.")
    # every Fusion run writes cam_op1_fusion.f3d: the download carries the time it was made (local time).
    # NC files keep their name - the TNC program name must match BEGIN PGM.
    download_name = path.name
    if kind == "project":
        download_name = _stamped_name(path.name, row.get("completed_at") or row.get("created_at"))
    media = {"nc": "text/plain; charset=utf-8", "verify": "application/json", "verify_png": "image/png"}.get(
        kind, "application/octet-stream")
    return FileResponse(
        path,
        media_type=media,
        filename=download_name,
        content_disposition_type="inline" if inline else "attachment",
        headers={"Cache-Control": "no-cache"},
    )


# --------------------------------------------------------------------------- #
# Tier 3 — Fusion 360 Bridge Queue, Templates & Heartbeat
# --------------------------------------------------------------------------- #


@router.get("/cam/fusion/templates")
async def get_fusion_templates(request: Request) -> dict[str, Any]:
    s = _pipeline(request).s
    return {
        "templates_dir": str(fusion_templates_dir(s)),
        "templates": list_fusion_templates(s),
    }


@router.get("/cam/fusion/templates/{filename}")
async def download_fusion_template(request: Request, filename: str) -> FileResponse:
    safe = Path(filename).name
    path = fusion_templates_dir(_pipeline(request).s) / safe
    if not path.is_file():
        raise HTTPException(404, "Fusion template niet gevonden.")
    return FileResponse(path, media_type="application/octet-stream", filename=safe)


class FusionHeartbeatBody(BaseModel):
    worker_id: str = "fusion_bridge_default"
    status: str = Field(default="IDLE", pattern=r"^(IDLE|BUSY)$")
    version: str | None = None
    hostname: str | None = None
    capabilities: dict[str, Any] = Field(default_factory=dict)


@router.post("/cam/fusion/heartbeat")
async def fusion_heartbeat(request: Request, body: FusionHeartbeatBody) -> dict[str, Any]:
    return await _fusion(request).record_heartbeat(
        worker_id=body.worker_id,
        status=body.status,
        version=body.version,
        hostname=body.hostname,
        capabilities=body.capabilities,
    )


@router.get("/cam/fusion/queue/next")
async def fusion_queue_next(request: Request, worker_id: str = Query(default="fusion_bridge_default")):
    del worker_id
    payload = await _fusion(request).claim_next_task()
    if payload is None:
        return Response(status_code=204)
    return JSONResponse(payload)


@router.post("/cam/fusion/queue/{task_id}/complete", response_model=CAMResult)
async def fusion_queue_complete(
    request: Request,
    task_id: str,
    warnings_json: str = Form(default="[]"),
    holder_collisions_json: str = Form(default="[]"),
    setup_cycle_times_json: str = Form(default="{}"),
    estimated_cycle_sec: str | None = Form(default=None),
    project_file: UploadFile | None = File(default=None),
    nc_file: UploadFile | None = File(default=None),
) -> CAMResult:
    try:
        warnings = json.loads(warnings_json) if warnings_json else []
        if not isinstance(warnings, list):
            warnings = [str(warnings)]
    except json.JSONDecodeError:
        warnings = []

    try:
        holder_collisions = json.loads(holder_collisions_json) if holder_collisions_json else []
        if not isinstance(holder_collisions, list):
            holder_collisions = []
    except json.JSONDecodeError:
        holder_collisions = []

    try:
        setup_cycle_times = json.loads(setup_cycle_times_json) if setup_cycle_times_json else {}
        if not isinstance(setup_cycle_times, dict):
            setup_cycle_times = {}
    except json.JSONDecodeError:
        setup_cycle_times = {}

    cycle_val: float | None = None
    if estimated_cycle_sec not in (None, ""):
        try:
            cycle_val = float(estimated_cycle_sec)
        except ValueError:
            cycle_val = None

    proj_bytes = await project_file.read() if project_file else None
    nc_bytes = await nc_file.read() if nc_file else None

    try:
        return await _fusion(request).complete_task(
            task_id,
            project_bytes=proj_bytes,
            project_filename=project_file.filename if project_file else None,
            nc_bytes=nc_bytes,
            nc_filename=nc_file.filename if nc_file else None,
            estimated_cycle_sec=cycle_val,
            warnings=[str(w) for w in warnings],
            holder_collisions=holder_collisions,
            setup_cycle_times=setup_cycle_times,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


class FusionFailBody(BaseModel):
    error_message: str
    traceback: str | None = None


@router.post("/cam/fusion/queue/{task_id}/progress", status_code=204)
async def fusion_queue_progress(request: Request, task_id: str) -> Response:
    """v6.1 live view: the add-in reports its stage and per-operation state while Fusion generates."""
    row = await _store(request).get_cam_task(task_id)
    if not row:
        raise HTTPException(404, "CAM-taak niet gevonden.")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "JSON verwacht") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON-object verwacht")
    body["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    d = _pipeline(request).job_dir(row["job_id"]) / "cam" / task_id
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "progress.json.tmp"
    tmp.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "progress.json")
    return Response(status_code=204)


@router.get("/jobs/{job_id}/cam/tasks/{task_id}/progress")
async def cam_task_progress(request: Request, job_id: str, task_id: str) -> dict:
    await _require_job(request, job_id)
    p = _pipeline(request).job_dir(job_id) / "cam" / task_id / "progress.json"
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ensure_fixture_glb(step_path: Path, glb_path: Path) -> bool:
    """Convert a fixture STEP (vise or softjaws) to a cached preview GLB for NcBackplot."""
    if not step_path.is_file():
        return False
    if glb_path.is_file() and glb_path.stat().st_mtime >= step_path.stat().st_mtime:
        return True
    try:
        from build123d import import_step

        from app.services.verifier import export_glb

        shape = import_step(str(step_path))
        export_glb(shape, glb_path, tolerance=0.08, angular_tolerance=0.25)
        return glb_path.is_file()
    except Exception:  # noqa: BLE001
        return False


@router.get("/jobs/{job_id}/cam/tasks/{task_id}/backplot")
async def cam_task_backplot(request: Request, job_id: str, task_id: str) -> dict:
    """The posted program as a playable 3-axis / 3+2 / 5-axis tool path (TNC-style graphics in the UI)."""
    import asyncio
    import json

    from app.services.cam.nc_verify import backplot

    job = await _require_job(request, job_id)
    row = await _store(request).get_cam_task(task_id)
    if not row or row["job_id"] != job_id or not row.get("nc_filename"):
        raise HTTPException(404, "Geen NC-programma voor deze taak.")
    jd = _pipeline(request).job_dir(job_id)
    cam_dir = jd / "cam" / task_id
    path = cam_dir / Path(row["nc_filename"]).name
    if not path.is_file():
        raise HTTPException(404, "NC-bestand ontbreekt op schijf.")
    text = path.read_text(encoding="utf-8", errors="replace")
    out = await asyncio.to_thread(backplot, text)
    out["blocks"] = text.splitlines()
    out["filename"] = path.name

    # Attach optional 3D fixture GLB (Op 1 CNC vise or Op 2 softjaws) for visual collision inspection
    v = int(job.get("current_version") or 1)
    vdir = jd / "versions" / f"v{v}"
    fix_glb_url: str | None = None
    setup_idx = int(row.get("setup_index") or 1)
    if setup_idx >= 2:
        sj_dir = vdir / "softjaws"
        if sj_dir.is_dir():
            jaws_steps = sorted(sj_dir.glob("*.step"))
            if jaws_steps:
                jaws_glb = jaws_steps[0].with_suffix(".glb")
                if await asyncio.to_thread(_ensure_fixture_glb, jaws_steps[0], jaws_glb):
                    fix_glb_url = f"/api/jobs/{job_id}/artifacts/versions/v{v}/softjaws/{jaws_glb.name}"
    if fix_glb_url is None:
        vise_step = vdir / "fixtures" / "fixture_vise.step"
        if not vise_step.is_file():
            vise_step = vdir / "fixtures" / "fixture_vise_3plus2.step"
        if vise_step.is_file():
            vise_glb = vise_step.with_suffix(".glb")
            if await asyncio.to_thread(_ensure_fixture_glb, vise_step, vise_glb):
                fix_glb_url = f"/api/jobs/{job_id}/artifacts/versions/v{v}/fixtures/{vise_glb.name}"
    out["fixture_glb_url"] = fix_glb_url

    # Attach cached NC verification findings (gouges, fixture collisions, rapids) for 3D overlay markers
    verify_p = cam_dir / "nc_verify.json"
    if verify_p.is_file():
        try:
            vdata = json.loads(verify_p.read_text(encoding="utf-8"))
            out["verify"] = {
                "status": vdata.get("status"),
                "engine": vdata.get("engine"),
                "gouges": vdata.get("gouges") or [],
                "fixture_collisions": vdata.get("fixture_collisions") or [],
                "rapids_in_material": vdata.get("rapids_in_material") or [],
                "max_gouge_mm": vdata.get("max_gouge_mm", 0.0),
                "max_leftover_mm": vdata.get("max_leftover_mm", 0.0),
            }
        except Exception:  # noqa: BLE001
            out["verify"] = None
    else:
        out["verify"] = None

    return out


@router.post("/cam/fusion/queue/{task_id}/fail", response_model=CAMResult)
async def fusion_queue_fail(request: Request, task_id: str, body: FusionFailBody) -> CAMResult:
    try:
        return await _fusion(request).fail_task(task_id, body.error_message, body.traceback)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


# --------------------------------------------------------------------------- #
# Tool Library Exporters (Single Source of Truth: tools.json)
# --------------------------------------------------------------------------- #


@router.get("/tools/export/fusion.json")
async def export_tools_fusion(request: Request) -> Response:
    payload = export_fusion_tool_library(_pipeline(request).s)
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pdf_to_step_fusion_tools.json"'},
    )


@router.post("/tools/sync-freecad")
async def sync_tools_freecad(
    request: Request,
    user: TailscaleUser = Depends(get_current_user),
) -> dict[str, Any]:
    del user
    return sync_to_freecad_toolbits(_pipeline(request).s)


def _stamped_name(name: str, iso: str | None) -> str:
    """cam_op1_fusion.f3d + 2026-11-29T19:31:00+00:00 -> cam_op1_fusion_2026-11-29_2031.f3d (server local time)."""
    if not iso:
        return name
    try:
        t = dt.datetime.fromisoformat(str(iso)).astimezone()
    except ValueError:
        return name
    p = Path(name)
    return f"{p.stem}_{t:%Y-%m-%d_%H%M}{p.suffix}"
