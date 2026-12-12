"""Phase 1 foundation tests: SQLite v3.0 migrations, Tailscale auth, and v3.0 Pydantic schemas."""

from __future__ import annotations

import json
from pathlib import Path

import aiosqlite
import pytest

from app.auth_tailscale import resolve_user
from app.config import PROJECT_ROOT, Settings
from app.db import JobStore
from app.schemas.erp_export import ERPBlankSize, ERPWorkOrderPayload, WebhookConfig
from app.schemas.machine_profile import MachineProfileLibrary
from app.schemas.nc_program import NCGenerateRequest
from app.schemas.qc_report import QCInspectionPlan, QCSessionCreate


@pytest.mark.asyncio
async def test_db_v3_migrations_idempotent_and_crud(tmp_path: Path):
    db_path = tmp_path / "jobs.sqlite3"
    store = JobStore(db_path)
    await store.init()
    await store.init()  # idempotent second run

    async with aiosqlite.connect(db_path) as db:
        cur = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in await cur.fetchall()}
    expected = {"jobs", "events", "spec_corrections", "batches", "nc_artifacts", "qc_sessions",
                "qc_measurements", "ingested_files", "webhook_deliveries"}
    assert expected.issubset(tables)

    job = await store.create_job("part.pdf")
    await store.update_job(job["id"], customer="ACME", order_ref="PO-42")
    fetched = await store.get_job(job["id"])
    assert fetched is not None
    assert fetched["customer"] == "ACME"
    assert fetched["order_ref"] == "PO-42"

    # nc_artifacts
    nc = await store.add_nc_artifact(
        job_id=job["id"], setup_index=1, machine_profile_id="hh_tnc640_5ax",
        dialect="heidenhain_klartext", filename="op1.h", warnings=["test warn"],
        created_by="local-user", created_at="2026-11-27T12:00:00Z",
    )
    assert nc["warnings"] == ["test warn"]
    assert len(await store.list_nc_artifacts(job["id"])) == 1

    # qc_sessions + qc_measurements
    sess = await store.create_qc_session(
        job_id=job["id"], batch_id="B01", serial_number="SN001",
        inspector="jan@bedrijf.nl", notes=None, created_at="2026-11-27T12:01:00Z",
    )
    assert sess["overall_status"] == "IN_PROGRESS"
    m = await store.upsert_qc_measurement(
        session_id=sess["id"], balloon_id="QC-01", feature_id="H1",
        nominal_mm=20.0, min_mm=20.0, max_mm=20.021, measured_mm=20.014,
        bool_result=None, instrument="3-punts binnenmicrometer", status="PASS",
        recorded_at="2026-11-27T12:02:00Z",
    )
    assert m["status"] == "PASS"
    # upsert same balloon updates in place
    m2 = await store.upsert_qc_measurement(
        session_id=sess["id"], balloon_id="QC-01", feature_id="H1",
        nominal_mm=20.0, min_mm=20.0, max_mm=20.021, measured_mm=20.030,
        bool_result=None, instrument="3-punts binnenmicrometer", status="FAIL",
        recorded_at="2026-11-27T12:03:00Z",
    )
    assert m2["id"] == m["id"]
    assert len(await store.list_qc_measurements(sess["id"])) == 1

    # ingested_files
    ing = await store.record_ingested_file(
        sha256="abc123", original_filename="test.pdf", source_path="incoming/test.pdf",
        job_id=job["id"], status="PROCESSED", error_message=None, ingested_at="2026-11-27T12:04:00Z",
    )
    assert ing["status"] == "PROCESSED"
    assert (await store.get_ingested_file("abc123"))["job_id"] == job["id"]

    # webhook_deliveries
    d = await store.enqueue_webhook_delivery(
        webhook_id="wh1", event_type="job.ready", payload={"job_id": job["id"]},
        created_at="2026-11-27T12:05:00Z",
    )
    assert d["status"] == "PENDING"
    due = await store.due_webhook_deliveries("2026-11-27T12:06:00Z")
    assert len(due) == 1 and due[0]["id"] == d["id"]


def test_tailscale_auth_local_and_roles(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    # Local dev fallback
    u_local = resolve_user({}, settings)
    assert u_local.login == "local-user"
    assert u_local.role == "engineer"
    assert u_local.via_tailscale is False

    # Tailscale header without roles.json defaults to engineer
    u_ts = resolve_user({"Tailscale-User-Login": "operator@shop.nl", "Tailscale-User-Name": "Operator"}, settings)
    assert u_ts.login == "operator@shop.nl"
    assert u_ts.name == "Operator"
    assert u_ts.role == "engineer"
    assert u_ts.via_tailscale is True

    # With roles.json
    (tmp_path / "roles.json").write_text(json.dumps({
        "default_role": "operator",
        "users": {"operator@shop.nl": "admin", "eng@shop.nl": "engineer"},
    }), encoding="utf-8")
    assert resolve_user({"Tailscale-User-Login": "operator@shop.nl"}, settings).role == "admin"
    assert resolve_user({"Tailscale-User-Login": "eng@shop.nl"}, settings).role == "engineer"
    assert resolve_user({"Tailscale-User-Login": "op@shop.nl"}, settings).role == "operator"


def test_machine_profiles_and_v3_schemas():
    mp = PROJECT_ROOT / "data" / "machine_profiles.json"
    if not mp.is_file():
        mp = PROJECT_ROOT / "backend" / "app" / "defaults" / "machine_profiles.json"
    raw = mp.read_text(encoding="utf-8")
    lib = MachineProfileLibrary.model_validate_json(raw)
    ids = {p.id for p in lib.profiles}
    assert {"hh_tnc640_5ax", "hh_tnc620_3ax", "iso_haas_3ax"}.issubset(ids)
    tnc640 = next(p for p in lib.profiles if p.id == "hh_tnc640_5ax")
    assert tnc640.supports_tilted_planes is True
    assert tnc640.file_extension == ".h"

    req = NCGenerateRequest(machine_profile_id="hh_tnc640_5ax")
    assert req.setup_index == 1 and req.allow_placeholder_tools is False

    plan = QCInspectionPlan(job_id="j1", version=1, part_name="Plate")
    assert plan.general_tolerance == "ISO 2768-mK"
    assert QCSessionCreate(serial_number="SN001").serial_number == "SN001"
    wh = WebhookConfig(id="w1", url="http://127.0.0.1:9999/hook")
    assert wh.enabled is True
    erp = ERPWorkOrderPayload(
        exported_at="2026-11-27T12:00:00Z", job_id="j1", version=1, part_name="Plate",
        status="ready", finished_bbox_mm=(100.0, 50.0, 20.0),
        raw_blank=ERPBlankSize(x_mm=105.0, y_mm=55.0, z_mm=25.0),
    )
    assert erp.qc_status == "NOT_STARTED"
