"""Shopfloor Kiosk API & Tailscale current-user identity endpoint (SPEC_V3_0 §6 & §8)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.api.jobs import _artifact_urls, _pipeline, _store
from app.auth_tailscale import TailscaleUser, get_current_user

router = APIRouter(prefix="/api", tags=["kiosk"])


@router.get("/auth/me", response_model=TailscaleUser)
async def auth_me(user: TailscaleUser = Depends(get_current_user)) -> TailscaleUser:
    return user


@router.get("/kiosk/jobs")
async def kiosk_jobs(
    request: Request,
    q: str = Query(default="", description="Filter op job_id, onderdeelnummer, bestandsnaam, klant of order"),
    limit: int = Query(default=60, ge=1, le=200),
) -> list[dict]:
    """Compact list of active and approved jobs optimized for the Shopfloor Kiosk tablet view."""
    pipeline = _pipeline(request)
    store = _store(request)
    jobs = await store.list_jobs(limit=limit)
    needle = q.strip().lower()

    out: list[dict] = []
    for j in jobs:
        if j["status"] == "failed":
            continue
        haystack = " ".join(
            str(x or "")
            for x in (
                j["id"],
                j.get("part_number"),
                j["filename"],
                j.get("customer"),
                j.get("order_ref"),
                j.get("revision"),
            )
        ).lower()
        if needle and needle not in haystack:
            continue

        job_id = j["id"]
        v = j["current_version"]
        nc_list = await store.list_nc_artifacts(job_id)
        qc_list = await store.list_qc_sessions(job_id)
        qc_status = qc_list[0]["overall_status"] if qc_list else "NOT_STARTED"

        part_name = j["filename"]
        material = None
        if v and pipeline.spec_path(job_id, v).exists():
            try:
                spec = pipeline.load_spec(job_id, v)
                part_name = spec.part_name or j["filename"]
                material = spec.material
            except Exception:  # noqa: BLE001
                pass

        out.append({
            "job_id": job_id,
            "filename": j["filename"],
            "part_name": part_name,
            "part_number": j.get("part_number"),
            "revision": j.get("revision"),
            "material": material,
            "customer": j.get("customer"),
            "order_ref": j.get("order_ref"),
            "status": j["status"],
            "verified_at": j.get("verified_at"),
            "current_version": v,
            "updated_at": j["updated_at"],
            "nc_count": len(nc_list),
            "latest_nc_id": nc_list[0]["id"] if nc_list else None,
            "qc_status": qc_status,
            "qc_session_count": len(qc_list),
            "artifacts": _artifact_urls(pipeline, job_id, v) if v else {},
        })
    return out
