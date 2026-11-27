"""SQLite outbox webhooks with HMAC-SHA256 signing & exponential backoff retries (SPEC_V3_0 §5.2)."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import hmac
import json
import logging
import uuid
from pathlib import Path
from typing import Any

import httpx

from app.config import Settings
from app.db import JobStore
from app.schemas.erp_export import WebhookConfig, WebhookConfigFile

log = logging.getLogger(__name__)

WEBHOOKS_FILE = "webhooks.json"
RETRY_BACKOFF_SECONDS = (10, 30, 120, 600, 1800)  # 10s, 30s, 2m, 10m, 30m
MAX_ATTEMPTS = len(RETRY_BACKOFF_SECONDS)


def webhooks_path(settings: Settings) -> Path:
    direct = settings.data_dir / WEBHOOKS_FILE
    if direct.exists():
        return direct
    cfg = settings.data_dir / "config" / WEBHOOKS_FILE
    if cfg.exists():
        return cfg
    return direct


def load_webhooks(settings: Settings) -> WebhookConfigFile:
    path = webhooks_path(settings)
    if not path.exists():
        return WebhookConfigFile(webhooks=[])
    try:
        return WebhookConfigFile.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not parse %s: %s", path, exc)
        return WebhookConfigFile(webhooks=[])


def save_webhooks(settings: Settings, cfg: WebhookConfigFile) -> Path:
    path = settings.data_dir / WEBHOOKS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(cfg.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def sign_payload(secret: str, body: bytes) -> str:
    """Compute ``X-Signature-256: sha256=<hex>`` HMAC-SHA256 signature."""
    digest = hmac.new((secret or "").encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body: bytes, header_value: str) -> bool:
    expected = sign_payload(secret, body)
    return hmac.compare_digest(expected, (header_value or "").strip())


def serialize_event_body(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


async def emit_webhook_event(
    settings: Settings,
    store: JobStore,
    event_type: str,
    data: dict[str, Any],
) -> list[dict[str, Any]]:
    """Persist one PENDING outbox row per enabled webhook subscribed to ``event_type``."""
    cfg = load_webhooks(settings)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    created: list[dict[str, Any]] = []
    for wh in cfg.webhooks:
        if not wh.enabled:
            continue
        if "*" not in wh.events and event_type not in wh.events:
            continue
        did = "whd_" + uuid.uuid4().hex[:12]
        envelope = {
            "event_id": did,
            "event_type": event_type,
            "timestamp": now_iso,
            "data": data,
        }
        rec = await store.enqueue_webhook_delivery(
            webhook_id=wh.id,
            event_type=event_type,
            payload=envelope,
            created_at=now_iso,
            delivery_id=did,
        )
        created.append(rec)
    return created


async def deliver_one(
    store: JobStore,
    webhook: WebhookConfig,
    delivery: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Attempt one HTTP POST delivery with HMAC-SHA256 signature and update SQLite state."""
    body = serialize_event_body(delivery["payload"])
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Event-Id": delivery["id"],
        "X-Event-Type": delivery["event_type"],
        "X-Signature-256": sign_payload(webhook.secret, body),
    }
    attempts = int(delivery["attempts"]) + 1
    http_status: int | None = None
    error_msg: str | None = None
    ok = False

    owns_client = client is None
    cli = client or httpx.AsyncClient(timeout=timeout_s)
    try:
        resp = await cli.post(webhook.url, content=body, headers=headers)
        http_status = resp.status_code
        if 200 <= resp.status_code < 300:
            ok = True
        else:
            error_msg = f"HTTP {resp.status_code}: {resp.text[:240]}"
    except Exception as exc:  # noqa: BLE001
        error_msg = f"{type(exc).__name__}: {exc}"[:300]
    finally:
        if owns_client:
            await cli.aclose()

    if ok:
        await store.update_webhook_delivery(
            delivery["id"],
            status="DELIVERED",
            attempts=attempts,
            last_http_status=http_status,
            last_error=None,
            next_retry_at=None,
        )
    else:
        if attempts >= MAX_ATTEMPTS:
            await store.update_webhook_delivery(
                delivery["id"],
                status="FAILED",
                attempts=attempts,
                last_http_status=http_status,
                last_error=error_msg,
                next_retry_at=None,
            )
        else:
            delay_s = RETRY_BACKOFF_SECONDS[min(attempts - 1, len(RETRY_BACKOFF_SECONDS) - 1)]
            next_retry = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delay_s)).isoformat()
            await store.update_webhook_delivery(
                delivery["id"],
                status="PENDING",
                attempts=attempts,
                last_http_status=http_status,
                last_error=error_msg,
                next_retry_at=next_retry,
            )

    return await store.get_webhook_delivery(delivery["id"])  # type: ignore[return-value]


class WebhookDispatcher:
    """Async background worker draining ``webhook_deliveries`` outbox."""

    def __init__(self, settings: Settings, store: JobStore):
        self.settings = settings
        self.store = store
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def process_due(self, *, client: httpx.AsyncClient | None = None, now: dt.datetime | None = None) -> int:
        now_iso = (now or dt.datetime.now(dt.timezone.utc)).isoformat()
        due = await self.store.due_webhook_deliveries(now_iso)
        if not due:
            return 0
        cfg = load_webhooks(self.settings)
        by_id = {w.id: w for w in cfg.webhooks}
        processed = 0
        for d in due:
            wh = by_id.get(d["webhook_id"])
            if wh is None:
                await self.store.update_webhook_delivery(
                    d["id"],
                    status="FAILED",
                    last_error=f"Webhook '{d['webhook_id']}' niet meer geconfigureerd.",
                    next_retry_at=None,
                )
                continue
            await deliver_one(self.store, wh, d, client=client)
            processed += 1
        return processed

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="webhook-dispatcher")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.process_due()
            except Exception as exc:  # noqa: BLE001
                log.warning("webhook dispatcher tick failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.webhook_poll_s)
            except asyncio.TimeoutError:
                pass
