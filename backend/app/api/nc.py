"""REST API for CNC machine profiles & deterministic NC skeleton generation (SPEC_V3_0 §8)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, get_current_user, require_engineer
from app.schemas.machine_profile import MachineProfileLibrary
from app.schemas.nc_program import NCArtifactSummary, NCGenerateRequest, NCProgramResult
from app.schemas.part_spec import DFMReport
from app.services.nc_generator import NCSafetyError, build_nc_result, generate_nc_skeleton
from app.services.nc_planner import get_machine_profile, load_machine_profiles, save_machine_profiles

router = APIRouter(prefix="/api", tags=["nc"])


def _nc_dir(request: Request, job_id: str) -> Path:
    return _pipeline(request).job_dir(job_id) / "nc"


@router.get("/machines")
async def list_machines(request: Request) -> dict:
    lib = load_machine_profiles(_pipeline(request).s)
    return lib.model_dump(mode="json")


@router.put("/machines")
async def update_machines(
    request: Request,
    body: MachineProfileLibrary,
    user: TailscaleUser = Depends(require_engineer),
) -> dict:
    del user
    save_machine_profiles(_pipeline(request).s, body)
    return body.model_dump(mode="json")


@router.post("/jobs/{job_id}/nc/generate", response_model=NCProgramResult)
async def generate_nc(
    request: Request,
    job_id: str,
    body: NCGenerateRequest,
    user: TailscaleUser = Depends(get_current_user),
) -> NCProgramResult:
    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    store = _store(request)

    v = body.version or job["current_version"]
    op2_tm_path = pipeline.job_dir(job_id) / "turn_mill" / "op2_part_spec.json"
    if v and pipeline.spec_path(job_id, v).exists():
        spec = pipeline.load_spec(job_id, v)
    elif op2_tm_path.is_file():
        from app.schemas.part_spec import PartSpec

        spec = PartSpec.model_validate_json(op2_tm_path.read_text(encoding="utf-8"))
    else:
        raise HTTPException(409, "Job heeft nog geen geldig PartSpec.")

    profile = get_machine_profile(pipeline.s, body.machine_profile_id)
    if profile is None:
        raise HTTPException(404, f"Machineprofiel '{body.machine_profile_id}' niet gevonden.")

    rp = pipeline.job_dir(job_id) / "versions" / f"v{v}" / "dfm_report.json"
    report = DFMReport.model_validate_json(rp.read_text(encoding="utf-8")) if rp.exists() else None

    try:
        filename, code, plan = generate_nc_skeleton(
            spec,
            profile,
            job_id=job_id,
            setup_index=body.setup_index,
            settings=pipeline.s,
            report=report,
            allow_placeholder_tools=body.allow_placeholder_tools,
            preset_number=body.preset_number,
            work_offset=body.work_offset,
            created_by=user.login,
        )
    except NCSafetyError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": "NC-veiligheidscontrole mislukt", "errors": exc.errors, "warnings": exc.warnings},
        ) from exc

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    nc_dir = _nc_dir(request, job_id)
    rec = await store.add_nc_artifact(
        job_id=job_id,
        setup_index=body.setup_index,
        machine_profile_id=profile.id,
        dialect=profile.dialect,
        filename=filename,
        warnings=plan.safety.warnings,
        created_by=user.login,
        created_at=now_iso,
    )
    stored_path = nc_dir / f"{rec['id']}_{filename}"
    stored_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = stored_path.with_name(f".{stored_path.name}.tmp")
    tmp.write_bytes(code.encode("utf-8"))  # byte-exact (no Windows newline translation)
    tmp.replace(stored_path)

    # Enqueue nc.generated webhook if webhooks module is present
    try:
        from app.services.webhooks import emit_webhook_event

        await emit_webhook_event(
            pipeline.s,
            store,
            "nc.generated",
            {
                "job_id": job_id,
                "artifact_id": rec["id"],
                "setup_index": body.setup_index,
                "machine_profile_id": profile.id,
                "dialect": profile.dialect,
                "filename": filename,
                "created_by": user.login,
            },
        )
    except Exception:  # noqa: BLE001
        pass

    return build_nc_result(
        artifact_id=rec["id"],
        job_id=job_id,
        profile=profile,
        filename=filename,
        code=code,
        plan=plan,
        created_by=user.login,
        created_at=now_iso,
    )


@router.get("/jobs/{job_id}/nc", response_model=list[NCArtifactSummary])
async def list_job_nc(request: Request, job_id: str) -> list[NCArtifactSummary]:
    await _require_job(request, job_id)
    rows = await _store(request).list_nc_artifacts(job_id)
    return [
        NCArtifactSummary(
            id=r["id"],
            job_id=r["job_id"],
            setup_index=r["setup_index"],
            machine_profile_id=r["machine_profile_id"],
            dialect=r["dialect"],
            filename=r["filename"],
            warnings=r["warnings"],
            created_by=r["created_by"],
            created_at=r["created_at"],
            download_url=f"/api/jobs/{job_id}/nc/{r['id']}/download",
        )
        for r in rows
    ]


@router.get("/jobs/{job_id}/nc/{artifact_id}/download")
async def download_nc_artifact(request: Request, job_id: str, artifact_id: str) -> FileResponse:
    await _require_job(request, job_id)
    rec = await _store(request).get_nc_artifact(artifact_id)
    if not rec or rec["job_id"] != job_id:
        raise HTTPException(404, "NC-artifact niet gevonden.")
    path = _nc_dir(request, job_id) / f"{rec['id']}_{rec['filename']}"
    if not path.is_file():
        raise HTTPException(404, "NC-bestand ontbreekt op schijf.")
    return FileResponse(
        path,
        media_type="text/plain; charset=utf-8",
        filename=rec["filename"],
        headers={"Cache-Control": "no-cache"},
    )
