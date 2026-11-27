"""REST API for watch-folder status, webhook management & ERP work-order export (SPEC_V3_0 §8)."""

from __future__ import annotations

import datetime as dt
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from app.api.jobs import _pipeline, _require_job, _store
from app.auth_tailscale import TailscaleUser, require_engineer
from app.schemas.erp_export import (
    IngestedFileRecord,
    WatchfolderStatus,
    WebhookConfig,
    WebhookConfigFile,
    WebhookDeliveryRecord,
    WebhookTestRequest,
)
from app.services.erp_export import build_erp_payload, serialize_erp_csv, serialize_erp_xml
from app.services.watchfolder import inbox_dirs
from app.services.webhooks import deliver_one, load_webhooks, save_webhooks

router = APIRouter(prefix="/api", tags=["integrations"])


def _safe_stem(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text or "export").strip("_") or "export"


# --------------------------------------------------------------------------- #
# Watch-folder status
# --------------------------------------------------------------------------- #


@router.get("/integrations/watchfolder/status", response_model=WatchfolderStatus)
async def watchfolder_status(request: Request, limit: int = Query(20, ge=1, le=200)) -> WatchfolderStatus:
    pipeline = _pipeline(request)
    store = _store(request)
    wf = getattr(request.app.state, "watchfolder", None)
    dirs = inbox_dirs(pipeline.s)
    counts = wf.status_counts() if wf else {
        "incoming_count": sum(1 for p in dirs["incoming"].rglob("*") if p.is_file()),
        "processing_count": sum(1 for p in dirs["processing"].rglob("*") if p.is_file()),
        "processed_count": sum(1 for p in dirs["processed"].rglob("*") if p.is_file()),
        "failed_count": sum(1 for p in dirs["failed"].rglob("*") if p.is_file() and not p.name.endswith(".error.txt")),
    }
    rows = await store.list_ingested_files(limit=limit)
    return WatchfolderStatus(
        enabled=pipeline.s.watchfolder_enabled,
        running=bool(wf and wf.running),
        inbox_dir=str(dirs["root"]),
        recent_files=[IngestedFileRecord.model_validate(r) for r in rows],
        **counts,
    )


@router.post("/integrations/watchfolder/scan")
async def trigger_watchfolder_scan(
    request: Request,
    user: TailscaleUser = Depends(require_engineer),
) -> dict:
    del user
    wf = getattr(request.app.state, "watchfolder", None)
    if wf is None:
        raise HTTPException(503, "Watch-folder service is niet geïnitialiseerd.")
    res = await wf.scan_once(stability_s=0.0)
    return {"processed": len(res), "results": res}


# --------------------------------------------------------------------------- #
# Webhooks CRUD, test & delivery log
# --------------------------------------------------------------------------- #


@router.get("/integrations/webhooks", response_model=WebhookConfigFile)
async def get_webhooks_config(request: Request) -> WebhookConfigFile:
    return load_webhooks(_pipeline(request).s)


@router.put("/integrations/webhooks", response_model=WebhookConfigFile)
async def put_webhooks_config(
    request: Request,
    body: WebhookConfigFile,
    user: TailscaleUser = Depends(require_engineer),
) -> WebhookConfigFile:
    del user
    save_webhooks(_pipeline(request).s, body)
    return body


@router.get("/integrations/webhooks/deliveries", response_model=list[WebhookDeliveryRecord])
async def list_webhook_deliveries(request: Request, limit: int = Query(50, ge=1, le=200)) -> list[WebhookDeliveryRecord]:
    rows = await _store(request).list_webhook_deliveries(limit=limit)
    return [WebhookDeliveryRecord.model_validate(r) for r in rows]


@router.post("/integrations/webhooks/test", response_model=WebhookDeliveryRecord)
async def test_webhook(
    request: Request,
    body: WebhookTestRequest,
    user: TailscaleUser = Depends(require_engineer),
) -> WebhookDeliveryRecord:
    pipeline = _pipeline(request)
    store = _store(request)
    cfg = load_webhooks(pipeline.s)

    wh: WebhookConfig | None = None
    if body.webhook_id:
        wh = next((w for w in cfg.webhooks if w.id == body.webhook_id), None)
        if wh is None:
            raise HTTPException(404, f"Webhook '{body.webhook_id}' niet gevonden.")
    elif body.url:
        wh = WebhookConfig(id="adhoc-test", name="Ad-hoc Test", url=body.url, secret=body.secret, events=["webhook.test"])
    elif cfg.webhooks:
        wh = cfg.webhooks[0]
    else:
        raise HTTPException(400, "Geef webhook_id of url op (geen webhooks geconfigureerd).")

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    did = "whd_" + uuid.uuid4().hex[:12]
    payload = {
        "event_id": did,
        "event_type": "webhook.test",
        "timestamp": now_iso,
        "data": {"message": "PDF-to-STEP v3.0 webhook test", "triggered_by": user.login},
    }
    rec = await store.enqueue_webhook_delivery(
        webhook_id=wh.id,
        event_type="webhook.test",
        payload=payload,
        created_at=now_iso,
        delivery_id=did,
    )
    updated = await deliver_one(store, wh, rec)
    return WebhookDeliveryRecord.model_validate(updated)


@router.post("/integrations/webhooks/deliveries/{delivery_id}/retry", response_model=WebhookDeliveryRecord)
async def retry_webhook_delivery(
    request: Request,
    delivery_id: str,
    user: TailscaleUser = Depends(require_engineer),
) -> WebhookDeliveryRecord:
    del user
    pipeline = _pipeline(request)
    store = _store(request)
    rec = await store.get_webhook_delivery(delivery_id)
    if not rec:
        raise HTTPException(404, "Webhook-levering niet gevonden.")
    cfg = load_webhooks(pipeline.s)
    wh = next((w for w in cfg.webhooks if w.id == rec["webhook_id"]), None)
    if wh is None:
        raise HTTPException(404, f"Webhook '{rec['webhook_id']}' niet gevonden in webhooks.json.")
    # Reset attempt counter if retrying a failed delivery manually
    await store.update_webhook_delivery(delivery_id, status="PENDING", attempts=0, next_retry_at=None)
    rec = await store.get_webhook_delivery(delivery_id)  # type: ignore[assignment]
    updated = await deliver_one(store, wh, rec)
    return WebhookDeliveryRecord.model_validate(updated)


# --------------------------------------------------------------------------- #
# ERP exports (JSON / CSV / XML + Batch CSV)
# --------------------------------------------------------------------------- #


@router.get("/jobs/{job_id}/export/erp.{ext}")
async def export_job_erp(
    request: Request,
    job_id: str,
    ext: str,
    version: int | None = None,
    delimiter: str | None = Query(default=None, description="CSV delimiter: ';' or ','"),
):
    fmt = ext.lower()
    if fmt not in ("json", "csv", "xml"):
        raise HTTPException(404, "Formaat moet json, csv of xml zijn.")

    job = await _require_job(request, job_id)
    pipeline = _pipeline(request)
    store = _store(request)

    try:
        payload = await build_erp_payload(pipeline, store, job, version=version)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc

    stem = _safe_stem(payload.part_number or payload.part_name or job_id)
    if fmt == "json":
        return JSONResponse(
            content=payload.model_dump(mode="json"),
            headers={"Content-Disposition": f'inline; filename="{stem}_v{payload.version}_erp.json"'},
        )
    if fmt == "csv":
        delim = delimiter if delimiter in (";", ",") else pipeline.s.erp_csv_delimiter
        csv_text = serialize_erp_csv([payload], delimiter=delim)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}_v{payload.version}_erp.csv"'},
        )
    xml_text = serialize_erp_xml(payload)
    return Response(
        content=xml_text,
        media_type="application/xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}_v{payload.version}_erp.xml"'},
    )


@router.get("/batches/{batch_id}/export/erp.csv")
async def export_batch_erp_csv(
    request: Request,
    batch_id: str,
    delimiter: str | None = Query(default=None, description="CSV delimiter: ';' or ','"),
) -> Response:
    pipeline = _pipeline(request)
    store = _store(request)
    batch = await store.get_batch(batch_id)
    if not batch:
        raise HTTPException(404, "Batch niet gevonden.")
    jobs = await store.batch_jobs(batch_id)
    payloads = []
    for j in jobs:
        if not j.get("current_version"):
            continue
        try:
            payloads.append(await build_erp_payload(pipeline, store, j))
        except ValueError:
            continue
    delim = delimiter if delimiter in (";", ",") else pipeline.s.erp_csv_delimiter
    csv_text = serialize_erp_csv(payloads, delimiter=delim)
    stem = _safe_stem(batch["filename"].rsplit(".", 1)[0])
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}_{batch_id}_erp.csv"'},
    )
