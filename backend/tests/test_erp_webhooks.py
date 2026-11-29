"""v3.0 Agent 19: HMAC-signed webhook outbox with retries + ERP JSON/CSV/XML export."""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import xml.etree.ElementTree as ET

import httpx
import pytest

from app.db import JobStore
from app.schemas.erp_export import WebhookConfig, WebhookConfigFile
from app.services.webhooks import (
    MAX_ATTEMPTS,
    WebhookDispatcher,
    emit_webhook_event,
    save_webhooks,
    serialize_event_body,
    sign_payload,
    verify_signature,
)
from tests.conftest import load_fixture
from tests.test_nc_iso import _make_job


def test_hmac_signature():
    body = serialize_event_body({"a": 1})
    sig = sign_payload("geheim", body)
    assert sig.startswith("sha256=") and len(sig) == 7 + 64
    assert verify_signature("geheim", body, sig)
    assert not verify_signature("fout", body, sig)


@pytest.fixture
async def store(settings):
    s = JobStore(settings.db_path)
    await s.init()
    return s


async def test_outbox_delivery_signed(settings, store):
    save_webhooks(settings, WebhookConfigFile(webhooks=[
        WebhookConfig(id="erp", url="http://erp.local/hook", secret="s3cr3t", events=["job.ready"]),
        WebhookConfig(id="other", url="http://x.local/hook", events=["qc.failed"]),
    ]))
    rows = await emit_webhook_event(settings, store, "job.ready", {"job_id": "j1"})
    assert len(rows) == 1 and rows[0]["webhook_id"] == "erp"

    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        n = await WebhookDispatcher(settings, store).process_due(client=client)
    assert n == 1
    req = seen[0]
    assert verify_signature("s3cr3t", req.content, req.headers["X-Signature-256"])
    assert req.headers["X-Event-Id"] == rows[0]["id"]
    assert json.loads(req.content)["event_type"] == "job.ready"
    assert (await store.get_webhook_delivery(rows[0]["id"]))["status"] == "DELIVERED"


async def test_outbox_retries_with_backoff(settings, store):
    save_webhooks(settings, WebhookConfigFile(webhooks=[
        WebhookConfig(id="erp", url="http://erp.local/hook", secret="k", events=["*"])]))
    (row,) = await emit_webhook_event(settings, store, "qc.failed", {"job_id": "j1"})
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 2:
            raise httpx.ConnectTimeout("timeout")
        return httpx.Response(500, text="boom")

    disp = WebhookDispatcher(settings, store)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await disp.process_due(client=client)
        d = await store.get_webhook_delivery(row["id"])
        assert d["status"] == "PENDING" and d["attempts"] == 1 and d["last_http_status"] == 500
        retry_at = dt.datetime.fromisoformat(d["next_retry_at"])
        delay = (retry_at - dt.datetime.now(dt.timezone.utc)).total_seconds()
        assert 5 < delay <= 10.5  # first backoff = 10 s
        # not due yet
        assert await disp.process_due(client=client) == 0
        # simulate the clock moving forward through every retry
        future = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
        for _ in range(MAX_ATTEMPTS):
            await disp.process_due(client=client, now=future)
            future += dt.timedelta(hours=1)
    d = await store.get_webhook_delivery(row["id"])
    assert d["status"] == "FAILED" and d["attempts"] == MAX_ATTEMPTS
    assert "timeout" in (await store.list_webhook_deliveries())[0]["last_error"] or d["last_http_status"] == 500


def test_webhook_api_and_erp_exports(client_factory, settings, monkeypatch):
    sent = []

    async def fake_post(self, url, content=None, headers=None, **kw):
        sent.append((url, content, headers))
        return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with client_factory() as c:
        cfg = {"webhooks": [{"id": "erp", "name": "ERP", "url": "http://erp.local/hook", "secret": "abc",
                             "events": ["job.approved", "nc.generated", "qc.passed"]}]}
        assert c.put("/api/integrations/webhooks", json=cfg).status_code == 200
        assert c.get("/api/integrations/webhooks").json()["webhooks"][0]["id"] == "erp"
        t = c.post("/api/integrations/webhooks/test", json={"webhook_id": "erp"}).json()
        assert t["status"] == "DELIVERED" and t["event_type"] == "webhook.test"
        assert verify_signature("abc", sent[-1][1], sent[-1][2]["X-Signature-256"])

        job_id = _make_job(c, settings, load_fixture("v3_demo_3plus2"))
        c.post(f"/api/jobs/{job_id}/verify")
        deliveries = c.get("/api/integrations/webhooks/deliveries").json()
        assert any(d["event_type"] == "job.approved" for d in deliveries)
        retry = c.post(f"/api/integrations/webhooks/deliveries/{deliveries[0]['id']}/retry").json()
        assert retry["status"] == "DELIVERED"

        # ERP JSON
        j = c.get(f"/api/jobs/{job_id}/export/erp.json").json()
        assert j["part_number"] == "PTS-V3-DEMO" and j["finished_bbox_mm"] == [120.0, 80.0, 20.0]
        assert j["qc_status"] == "NOT_STARTED" and j["material_group"] == "aluminum"
        # CSV ; and ,
        for delim in (";", ","):
            r = c.get(f"/api/jobs/{job_id}/export/erp.csv", params={"delimiter": delim})
            assert r.headers["content-type"].startswith("text/csv")
            rows = list(csv.reader(io.StringIO(r.text), delimiter=delim))
            assert rows[0][0] == "job_id" and rows[1][0] == job_id and len(rows[0]) == len(rows[1])
        # XML well-formed
        x = c.get(f"/api/jobs/{job_id}/export/erp.xml")
        root = ET.fromstring(x.content)
        assert root.tag == "WorkOrder" and root.find("Header/JobId").text == job_id
        assert c.get(f"/api/jobs/{job_id}/export/erp.pdf").status_code == 404

        me = c.get("/api/auth/me", headers={"Tailscale-User-Login": "a@b.nl"}).json()
        assert me["login"] == "a@b.nl"
        kj = c.get("/api/kiosk/jobs", params={"q": "demo"}).json()
        assert kj and kj[0]["job_id"] == job_id and kj[0]["qc_status"] == "NOT_STARTED"
