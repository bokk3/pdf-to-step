"""SQLite job store (aiosqlite). One short-lived connection per operation."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import aiosqlite

TERMINAL_STATUSES = {"ready", "failed", "awaiting_dimensions", "awaiting_step"}  # paused states survive restarts

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    filename TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    current_version INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    result_json TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    stage TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL,
    progress REAL,
    data_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_job ON events(job_id, id);
CREATE TABLE IF NOT EXISTS spec_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    action TEXT NOT NULL,              -- edit | verified
    created_at REAL NOT NULL,
    input_source TEXT,
    was_modified INTEGER NOT NULL,
    changed_feature_types TEXT NOT NULL,  -- JSON list
    field_diffs TEXT NOT NULL             -- JSON list of {path, before, after}
);
CREATE INDEX IF NOT EXISTS idx_corrections_job ON spec_corrections(job_id, id);
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    filename TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,                 -- splitting | queued | running | done | failed
    message TEXT,
    groups_json TEXT
);
CREATE TABLE IF NOT EXISTS nc_artifacts (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    setup_index INTEGER NOT NULL,
    machine_profile_id TEXT NOT NULL,
    dialect TEXT NOT NULL,
    filename TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nc_artifacts_job ON nc_artifacts(job_id, created_at);
CREATE TABLE IF NOT EXISTS qc_sessions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    batch_id TEXT,
    serial_number TEXT NOT NULL,
    inspector TEXT NOT NULL,
    overall_status TEXT NOT NULL,         -- IN_PROGRESS | PASSED | FAILED
    notes TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_qc_sessions_job ON qc_sessions(job_id, created_at);
CREATE TABLE IF NOT EXISTS qc_measurements (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES qc_sessions(id) ON DELETE CASCADE,
    balloon_id TEXT NOT NULL,
    feature_id TEXT,
    nominal_mm REAL,
    min_mm REAL,
    max_mm REAL,
    measured_mm REAL,
    bool_result INTEGER,                  -- Voor GO/NO-GO en visuele checks
    instrument TEXT,
    status TEXT NOT NULL,                 -- PASS | FAIL | WAIVED
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qc_measurements_session ON qc_measurements(session_id, balloon_id);
CREATE TABLE IF NOT EXISTS ingested_files (
    sha256 TEXT PRIMARY KEY,
    original_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    job_id TEXT,
    status TEXT NOT NULL,                 -- PROCESSED | DUPLICATE | FAILED
    error_message TEXT,
    ingested_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ingested_files_ts ON ingested_files(ingested_at);
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id TEXT PRIMARY KEY,
    webhook_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,                 -- PENDING | DELIVERED | FAILED
    attempts INTEGER NOT NULL DEFAULT 0,
    last_http_status INTEGER,
    last_error TEXT,
    next_retry_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_webhook_deliveries_status ON webhook_deliveries(status, next_retry_at);
CREATE TABLE IF NOT EXISTS cam_tasks (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    setup_index INTEGER NOT NULL DEFAULT 1,
    backend TEXT NOT NULL,                 -- cycle_template | freecad_headless | fusion_bridge
    machine_profile_id TEXT NOT NULL,
    strategy_preset TEXT NOT NULL DEFAULT 'standard',
    fusion_template_name TEXT,
    status TEXT NOT NULL,                  -- QUEUED | RUNNING | COMPLETED | FAILED
    nc_filename TEXT,
    project_filename TEXT,                 -- .FCStd of .f3d
    estimated_cycle_sec REAL,
    tools_used_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_cam_tasks_job ON cam_tasks(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_cam_tasks_queue ON cam_tasks(backend, status, created_at);
CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id TEXT PRIMARY KEY,
    backend TEXT NOT NULL,
    status TEXT NOT NULL,                  -- IDLE | BUSY
    version TEXT,
    hostname TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    last_seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dual_input_bindings (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    callout_id TEXT NOT NULL,
    callout_json TEXT NOT NULL,
    status TEXT NOT NULL,                  -- AUTO_MATCHED | AMBIGUOUS | UNMATCHED | USER_CONFIRMED | REJECTED
    confidence REAL NOT NULL,
    bound_face_indices_json TEXT NOT NULL,
    candidate_face_indices_json TEXT NOT NULL,
    match_reason TEXT,
    iso286_json TEXT,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dual_bindings_job ON dual_input_bindings(job_id, callout_id);
CREATE TABLE IF NOT EXISTS dfm_3d_reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    material TEXT,
    recommended_axes_json TEXT NOT NULL,
    requires_5_axis INTEGER NOT NULL DEFAULT 0,
    rotational_hint INTEGER NOT NULL DEFAULT 0,
    findings_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS accessibility_reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    kinematic_profile_id TEXT NOT NULL,
    recommended_machine_class TEXT NOT NULL,
    setup_count_3ax INTEGER NOT NULL,
    setup_count_5ax INTEGER NOT NULL,
    requires_5ax_simultaneous INTEGER NOT NULL DEFAULT 0,
    rotational_hint INTEGER NOT NULL DEFAULT 0,
    orientations_json TEXT NOT NULL,
    simultaneous_faces_json TEXT NOT NULL,
    unreachable_faces_json TEXT NOT NULL,
    notes_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS multi_setup_handoffs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    cam_task_id TEXT REFERENCES cam_tasks(id) ON DELETE SET NULL,
    status TEXT NOT NULL,                  -- PLANNED | RUNNING | READY_FOR_CAM_REVIEW | APPROVED | FAILED
    can_auto_release_nc INTEGER NOT NULL DEFAULT 0,
    plan_json TEXT NOT NULL,
    collisions_json TEXT NOT NULL DEFAULT '[]',
    checklist_json TEXT NOT NULL DEFAULT '[]',
    setup_cycle_times_json TEXT NOT NULL DEFAULT '{}',
    f3d_filename TEXT,
    approved_by TEXT,
    approved_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_handoffs_job ON multi_setup_handoffs(job_id, created_at);
CREATE INDEX IF NOT EXISTS idx_handoffs_task ON multi_setup_handoffs(cam_task_id);
CREATE TABLE IF NOT EXISTS quotes_v2 (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,                  -- mrr_estimated | cam_verified
    material TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    breakdown_json TEXT NOT NULL,
    quantity_breaks_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_quotes_v2_job ON quotes_v2(job_id, created_at);
CREATE TABLE IF NOT EXISTS family_builds (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    family_id TEXT NOT NULL,
    params_json TEXT NOT NULL,
    invariants_json TEXT NOT NULL,
    step_filename TEXT NOT NULL,
    glb_filename TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_family_builds_job ON family_builds(job_id, created_at);
CREATE TABLE IF NOT EXISTS fem_reports (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    family_id TEXT,
    method TEXT NOT NULL,                  -- calculix_fem | analytical_precheck
    material TEXT NOT NULL,
    load_case_json TEXT NOT NULL,
    max_von_mises_mpa REAL NOT NULL,
    yield_strength_mpa REAL NOT NULL,
    min_safety_factor REAL NOT NULL,
    required_safety_factor REAL NOT NULL DEFAULT 2.0,
    max_displacement_mm REAL NOT NULL,
    verdict TEXT NOT NULL,                 -- PASS | WARN | FAIL
    stress_glb_filename TEXT,
    recommendations_json TEXT NOT NULL DEFAULT '[]',
    disclaimer TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fem_reports_job ON fem_reports(job_id, created_at);
CREATE TABLE IF NOT EXISTS cam_sop_runs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    cam_task_id TEXT REFERENCES cam_tasks(id) ON DELETE SET NULL,
    sop_id TEXT NOT NULL,
    backend TEXT NOT NULL,                 -- freecad_headless | fusion_bridge
    setup_index INTEGER NOT NULL DEFAULT 1,
    clamp_bite_mm REAL NOT NULL DEFAULT 4.0,
    overrides_json TEXT NOT NULL DEFAULT '{}',
    execution_plan_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cam_sop_runs_job ON cam_sop_runs(job_id, created_at);
CREATE TABLE IF NOT EXISTS print_runs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    printer_id TEXT NOT NULL,
    filament_id TEXT NOT NULL,
    tier TEXT NOT NULL,                    -- estimator | prusaslicer_cli
    status TEXT NOT NULL,                  -- COMPLETED | FAILED
    settings_json TEXT NOT NULL DEFAULT '{}',
    estimated_time_min REAL NOT NULL DEFAULT 0,
    estimated_grams REAL NOT NULL DEFAULT 0,
    estimated_cost_eur REAL NOT NULL DEFAULT 0,
    output_files_json TEXT NOT NULL DEFAULT '{}',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_print_runs_job ON print_runs(job_id, created_at);
CREATE TABLE IF NOT EXISTS print_queue (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    printer_id TEXT NOT NULL DEFAULT '',
    assigned_printer_id TEXT,
    filament_id TEXT NOT NULL DEFAULT '',
    copies INTEGER NOT NULL DEFAULT 1,
    copies_completed INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 5,
    status TEXT NOT NULL DEFAULT 'queued',
    settings_json TEXT NOT NULL DEFAULT '{}',
    notes TEXT NOT NULL DEFAULT '',
    last_error TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_print_queue_status ON print_queue(status, priority, created_at);
CREATE TABLE IF NOT EXISTS printer_bed_states (
    printer_id TEXT PRIMARY KEY,
    bed_clear INTEGER NOT NULL DEFAULT 1,
    last_job_id TEXT,
    last_queue_id TEXT,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shopfloor_cycle_logs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    cam_task_id TEXT REFERENCES cam_tasks(id) ON DELETE SET NULL,
    setup_index INTEGER NOT NULL DEFAULT 1,
    machine_class TEXT NOT NULL DEFAULT 'mill_3ax',
    material_group TEXT NOT NULL DEFAULT 'aluminum',
    estimated_cycle_sec REAL NOT NULL,
    actual_cycle_sec REAL NOT NULL,
    actual_setup_min REAL,
    operator TEXT NOT NULL DEFAULT 'operator',
    notes TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cycle_logs_recorded ON shopfloor_cycle_logs(recorded_at);
CREATE INDEX IF NOT EXISTS idx_cycle_logs_job ON shopfloor_cycle_logs(job_id, recorded_at);
CREATE TABLE IF NOT EXISTS calibration_audit_log (
    id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,             -- quoting_v2 | sop_recipe
    target_id TEXT NOT NULL,               -- e.g. 'quoting_rates_v2.json' or 'sop_alu_std'
    parameter_path TEXT NOT NULL,          -- e.g. 'cam_verified_shopfloor_buffer' or 'steps.outer_perimeter_finish.spring_pass'
    old_value_json TEXT NOT NULL,
    new_value_json TEXT NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 0,
    rationale TEXT NOT NULL DEFAULT '',
    applied_by TEXT NOT NULL,
    applied_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cal_audit_time ON calibration_audit_log(applied_at);
"""
JOB_COLUMNS = {  # v1.5 + v3.0 + v4.0 + 3D-print additions, added to existing databases on start
    "ai_initial_spec_json": "TEXT", "verified_at": "REAL", "batch_id": "TEXT", "batch_index": "INTEGER",
    "part_number": "TEXT", "revision": "TEXT", "prompt_version": "TEXT", "few_shot_ids": "TEXT",
    "customer": "TEXT", "order_ref": "TEXT", "input_mode": "TEXT", "manufacturing_mode": "TEXT",
}


class JobStore:
    def __init__(self, path: Path):
        self.path = path

    def _connect(self):
        return aiosqlite.connect(self.path, timeout=30)

    async def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connect() as db:
            await db.execute("PRAGMA journal_mode=WAL")
            await db.executescript(SCHEMA)
            cur = await db.execute("PRAGMA table_info(jobs)")
            have = {r[1] for r in await cur.fetchall()}
            for col, typ in JOB_COLUMNS.items():
                if col not in have:
                    await db.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")
            await db.commit()

    async def recover_interrupted(self) -> int:
        """Jobs that were running when the server stopped can never finish: mark them failed."""
        async with self._connect() as db:
            cur = await db.execute(
                "UPDATE jobs SET status='failed', stage='failed', error='server herstart tijdens verwerking', "
                "updated_at=? WHERE status NOT IN ('ready','failed','awaiting_dimensions','awaiting_step')",
                (time.time(),),
            )
            await db.commit()
            return cur.rowcount

    async def create_job(self, filename: str, *, manufacturing_mode: str = "cnc") -> dict[str, Any]:
        job_id = uuid.uuid4().hex[:12]
        now = time.time()
        mode = "fdm_print" if manufacturing_mode == "fdm_print" else "cnc"
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO jobs (id, created_at, updated_at, filename, status, stage, progress, manufacturing_mode) "
                "VALUES (?, ?, ?, ?, 'queued', 'queued', 0, ?)",
                (job_id, now, now, filename, mode),
            )
            await db.commit()
        return await self.get_job(job_id)  # type: ignore[return-value]

    async def update_job(self, job_id: str, **fields: Any) -> None:
        if not fields:
            return
        if "result" in fields:
            fields["result_json"] = json.dumps(fields.pop("result"))
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))  # noqa: S608
            await db.commit()

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM jobs WHERE id=?", (job_id,))
            row = await cur.fetchone()
        return _row_to_job(row) if row else None

    async def list_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,))
            rows = await cur.fetchall()
        return [_row_to_job(r) for r in rows]

    async def delete_job(self, job_id: str) -> None:
        async with self._connect() as db:
            await db.execute("DELETE FROM print_runs WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM cam_sop_runs WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM fem_reports WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM family_builds WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM quotes_v2 WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM multi_setup_handoffs WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM accessibility_reports WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM dual_input_bindings WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM dfm_3d_reports WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM cam_tasks WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM qc_measurements WHERE session_id IN (SELECT id FROM qc_sessions WHERE job_id=?)", (job_id,))
            await db.execute("DELETE FROM qc_sessions WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM nc_artifacts WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM events WHERE job_id=?", (job_id,))
            await db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
            await db.commit()

    async def add_event(self, job_id: str, stage: str, message: str, level: str = "info",
                        progress: float | None = None, data: dict | None = None) -> int:
        async with self._connect() as db:
            cur = await db.execute(
                "INSERT INTO events (job_id, ts, stage, level, message, progress, data_json) VALUES (?,?,?,?,?,?,?)",
                (job_id, time.time(), stage, level, message, progress, json.dumps(data) if data else None),
            )
            await db.commit()
            return int(cur.lastrowid or 0)

    async def get_events(self, job_id: str, after_id: int = 0, limit: int = 500) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM events WHERE job_id=? AND id>? ORDER BY id LIMIT ?", (job_id, after_id, limit)
            )
            rows = await cur.fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["data"] = json.loads(d.pop("data_json")) if d.get("data_json") else None
            out.append(d)
        return out


    # -- v1.5 telemetry (spec_corrections) ------------------------------------------------------------
    async def add_correction(self, job_id: str, version: int, action: str, diff: dict[str, Any],
                             input_source: str | None) -> int:
        async with self._connect() as db:
            cur = await db.execute(
                "INSERT INTO spec_corrections (job_id, version, action, created_at, input_source, was_modified, "
                "changed_feature_types, field_diffs) VALUES (?,?,?,?,?,?,?,?)",
                (job_id, version, action, time.time(), input_source, int(bool(diff["was_modified"])),
                 json.dumps(diff["changed_feature_types"]), json.dumps(diff["field_diffs"], default=str)))
            await db.commit()
            return int(cur.lastrowid or 0)

    async def get_correction(self, correction_id: int) -> dict[str, Any] | None:
        rows = [r for r in await self.list_corrections() if r["id"] == correction_id]
        return rows[0] if rows else None

    async def list_corrections(self, job_id: str | None = None) -> list[dict[str, Any]]:
        q, args = "SELECT * FROM spec_corrections", ()
        if job_id:
            q, args = q + " WHERE job_id=?", (job_id,)
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(q + " ORDER BY id", args)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["was_modified"] = bool(d["was_modified"])
            d["changed_feature_types"] = json.loads(d["changed_feature_types"])
            d["field_diffs"] = json.loads(d["field_diffs"])
            out.append(d)
        return out

    # -- v1.5 batches ---------------------------------------------------------------------------------------
    async def create_batch(self, filename: str, page_count: int) -> dict[str, Any]:
        batch_id = "b" + uuid.uuid4().hex[:11]
        now = time.time()
        async with self._connect() as db:
            await db.execute("INSERT INTO batches (id, created_at, updated_at, filename, page_count, status) "
                             "VALUES (?,?,?,?,?, 'splitting')", (batch_id, now, now, filename, page_count))
            await db.commit()
        return await self.get_batch(batch_id)  # type: ignore[return-value]

    async def update_batch(self, batch_id: str, **fields: Any) -> None:
        if "groups" in fields:
            fields["groups_json"] = json.dumps(fields.pop("groups"))
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE batches SET {cols} WHERE id=?", (*fields.values(), batch_id))  # noqa: S608
            await db.commit()

    async def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM batches WHERE id=?", (batch_id,))).fetchone()
        if not row:
            return None
        d = dict(row)
        d["groups"] = json.loads(d.pop("groups_json")) if d.get("groups_json") else []
        return d

    async def list_batches(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute("SELECT id FROM batches ORDER BY created_at DESC LIMIT ?", (limit,))).fetchall()
        return [b for r in rows if (b := await self.get_batch(r["id"]))]

    async def jobs_by_part(self, part_number: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute("SELECT * FROM jobs WHERE part_number=? ORDER BY created_at",
                                           (part_number,))).fetchall()
        return [_row_to_job(r) for r in rows]

    async def batch_jobs(self, batch_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute("SELECT * FROM jobs WHERE batch_id=? ORDER BY batch_index", (batch_id,))).fetchall()
        return [_row_to_job(r) for r in rows]

    # -- v3.0 NC artifacts ----------------------------------------------------------------------------------
    async def add_nc_artifact(
        self,
        *,
        job_id: str,
        setup_index: int,
        machine_profile_id: str,
        dialect: str,
        filename: str,
        warnings: list[str],
        created_by: str,
        created_at: str,
        artifact_id: str | None = None,
    ) -> dict[str, Any]:
        aid = artifact_id or ("nc_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO nc_artifacts (id, job_id, setup_index, machine_profile_id, dialect, filename, "
                "warnings_json, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (aid, job_id, setup_index, machine_profile_id, dialect, filename,
                 json.dumps(warnings, ensure_ascii=False), created_by, created_at),
            )
            await db.commit()
        return await self.get_nc_artifact(aid)  # type: ignore[return-value]

    async def get_nc_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM nc_artifacts WHERE id=?", (artifact_id,))).fetchone()
        if not row:
            return None
        d = dict(row)
        d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
        return d

    async def list_nc_artifacts(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM nc_artifacts WHERE job_id=? ORDER BY created_at DESC", (job_id,)
            )).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
            out.append(d)
        return out

    # -- v3.0 QC sessions & measurements --------------------------------------------------------------------
    async def create_qc_session(
        self,
        *,
        job_id: str,
        batch_id: str | None,
        serial_number: str,
        inspector: str,
        notes: str | None,
        created_at: str,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or ("qc_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO qc_sessions (id, job_id, batch_id, serial_number, inspector, overall_status, "
                "notes, created_at, completed_at) VALUES (?,?,?,?,?,'IN_PROGRESS',?,?,NULL)",
                (sid, job_id, batch_id, serial_number, inspector, notes, created_at),
            )
            await db.commit()
        return await self.get_qc_session(sid)  # type: ignore[return-value]

    async def get_qc_session(self, session_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM qc_sessions WHERE id=?", (session_id,))).fetchone()
        return dict(row) if row else None

    async def list_qc_sessions(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM qc_sessions WHERE job_id=? ORDER BY created_at DESC", (job_id,)
            )).fetchall()
        return [dict(r) for r in rows]

    async def update_qc_session(self, session_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE qc_sessions SET {cols} WHERE id=?", (*fields.values(), session_id))  # noqa: S608
            await db.commit()

    async def upsert_qc_measurement(
        self,
        *,
        session_id: str,
        balloon_id: str,
        feature_id: str | None,
        nominal_mm: float | None,
        min_mm: float | None,
        max_mm: float | None,
        measured_mm: float | None,
        bool_result: bool | None,
        instrument: str | None,
        status: str,
        recorded_at: str,
    ) -> dict[str, Any]:
        bool_int = None if bool_result is None else int(bool(bool_result))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            existing = await (await db.execute(
                "SELECT id FROM qc_measurements WHERE session_id=? AND balloon_id=?", (session_id, balloon_id)
            )).fetchone()
            if existing:
                mid = existing["id"]
                await db.execute(
                    "UPDATE qc_measurements SET feature_id=?, nominal_mm=?, min_mm=?, max_mm=?, measured_mm=?, "
                    "bool_result=?, instrument=?, status=?, recorded_at=? WHERE id=?",
                    (feature_id, nominal_mm, min_mm, max_mm, measured_mm, bool_int, instrument, status, recorded_at, mid),
                )
            else:
                mid = "qm_" + uuid.uuid4().hex[:12]
                await db.execute(
                    "INSERT INTO qc_measurements (id, session_id, balloon_id, feature_id, nominal_mm, min_mm, max_mm, "
                    "measured_mm, bool_result, instrument, status, recorded_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (mid, session_id, balloon_id, feature_id, nominal_mm, min_mm, max_mm, measured_mm, bool_int,
                     instrument, status, recorded_at),
                )
            await db.commit()
            row = await (await db.execute("SELECT * FROM qc_measurements WHERE id=?", (mid,))).fetchone()
        return _row_to_measurement(row)

    async def list_qc_measurements(self, session_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM qc_measurements WHERE session_id=? ORDER BY balloon_id", (session_id,)
            )).fetchall()
        return [_row_to_measurement(r) for r in rows]

    # -- v3.0 Watch-folder ingested files -------------------------------------------------------------------
    async def get_ingested_file(self, sha256: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM ingested_files WHERE sha256=?", (sha256,))).fetchone()
        return dict(row) if row else None

    async def record_ingested_file(
        self,
        *,
        sha256: str,
        original_filename: str,
        source_path: str,
        job_id: str | None,
        status: str,
        error_message: str | None,
        ingested_at: str,
    ) -> dict[str, Any]:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO ingested_files (sha256, original_filename, source_path, job_id, status, "
                "error_message, ingested_at) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(sha256) DO UPDATE SET original_filename=excluded.original_filename, "
                "source_path=excluded.source_path, job_id=COALESCE(excluded.job_id, ingested_files.job_id), "
                "status=excluded.status, error_message=excluded.error_message, ingested_at=excluded.ingested_at",
                (sha256, original_filename, source_path, job_id, status, error_message, ingested_at),
            )
            await db.commit()
        return await self.get_ingested_file(sha256)  # type: ignore[return-value]

    async def list_ingested_files(self, limit: int = 20) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM ingested_files ORDER BY ingested_at DESC LIMIT ?", (limit,)
            )).fetchall()
        return [dict(r) for r in rows]

    # -- v3.0 Webhook outbox deliveries ---------------------------------------------------------------------
    async def enqueue_webhook_delivery(
        self,
        *,
        webhook_id: str,
        event_type: str,
        payload: dict[str, Any],
        created_at: str,
        delivery_id: str | None = None,
    ) -> dict[str, Any]:
        did = delivery_id or ("whd_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO webhook_deliveries (id, webhook_id, event_type, payload_json, status, attempts, "
                "last_http_status, last_error, next_retry_at, created_at) "
                "VALUES (?,?,?,?,'PENDING',0,NULL,NULL,?,?)",
                (did, webhook_id, event_type, json.dumps(payload, ensure_ascii=False), created_at, created_at),
            )
            await db.commit()
        return await self.get_webhook_delivery(did)  # type: ignore[return-value]

    async def get_webhook_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM webhook_deliveries WHERE id=?", (delivery_id,))).fetchone()
        return _row_to_delivery(row) if row else None

    async def list_webhook_deliveries(self, limit: int = 50) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM webhook_deliveries ORDER BY created_at DESC LIMIT ?", (limit,)
            )).fetchall()
        return [_row_to_delivery(r) for r in rows]

    async def due_webhook_deliveries(self, now_iso: str, limit: int = 20) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM webhook_deliveries WHERE status='PENDING' "
                "AND (next_retry_at IS NULL OR next_retry_at <= ?) ORDER BY created_at ASC LIMIT ?",
                (now_iso, limit),
            )).fetchall()
        return [_row_to_delivery(r) for r in rows]

    async def update_webhook_delivery(self, delivery_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE webhook_deliveries SET {cols} WHERE id=?", (*fields.values(), delivery_id))  # noqa: S608
            await db.commit()

    # -- v3.5 Hybrid CAM tasks & worker heartbeats ----------------------------------------------------------
    async def create_cam_task(
        self,
        *,
        job_id: str,
        setup_index: int,
        backend: str,
        machine_profile_id: str,
        strategy_preset: str,
        fusion_template_name: str | None,
        status: str,
        created_by: str,
        created_at: str,
        task_id: str | None = None,
        started_at: str | None = None,
    ) -> dict[str, Any]:
        tid = task_id or ("cam_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO cam_tasks (id, job_id, setup_index, backend, machine_profile_id, strategy_preset, "
                "fusion_template_name, status, tools_used_json, warnings_json, created_by, created_at, started_at) "
                "VALUES (?,?,?,?,?,?,?,?, '[]', '[]', ?,?,?)",
                (tid, job_id, setup_index, backend, machine_profile_id, strategy_preset,
                 fusion_template_name, status, created_by, created_at, started_at),
            )
            await db.commit()
        return await self.get_cam_task(tid)  # type: ignore[return-value]

    async def get_cam_task(self, task_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM cam_tasks WHERE id=?", (task_id,))).fetchone()
        return _row_to_cam_task(row) if row else None

    async def list_cam_tasks(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM cam_tasks WHERE job_id=? ORDER BY created_at DESC", (job_id,)
            )).fetchall()
        return [_row_to_cam_task(r) for r in rows]

    async def update_cam_task(self, task_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_cam_task(task_id)
        if "tools_used" in fields:
            fields["tools_used_json"] = json.dumps(fields.pop("tools_used"), ensure_ascii=False)
        if "warnings" in fields:
            fields["warnings_json"] = json.dumps(fields.pop("warnings"), ensure_ascii=False)
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE cam_tasks SET {cols} WHERE id=?", (*fields.values(), task_id))  # noqa: S608
            await db.commit()
        return await self.get_cam_task(task_id)

    async def fail_stale_running_cam_tasks(self, backend: str, started_before: str, message: str,
                                           completed_at: str) -> int:
        """v6.1: RUNNING tasks whose worker died (crash / restart) would hang forever: mark them FAILED."""
        async with self._connect() as db:
            cur = await db.execute(
                "UPDATE cam_tasks SET status='FAILED', error_message=?, completed_at=? "
                "WHERE backend=? AND status='RUNNING' AND (started_at IS NULL OR started_at < ?)",
                (message, completed_at, backend, started_before),
            )
            await db.commit()
            return cur.rowcount or 0

    async def claim_next_cam_task(self, backend: str, started_at: str) -> dict[str, Any] | None:
        """Atomically transition the oldest QUEUED task for ``backend`` to RUNNING."""
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            await db.execute("BEGIN IMMEDIATE")
            row = await (await db.execute(
                "SELECT id FROM cam_tasks WHERE backend=? AND status='QUEUED' ORDER BY created_at ASC LIMIT 1",
                (backend,),
            )).fetchone()
            if not row:
                await db.commit()
                return None
            tid = row["id"]
            cur = await db.execute(
                "UPDATE cam_tasks SET status='RUNNING', started_at=? WHERE id=? AND status='QUEUED'",
                (started_at, tid),
            )
            await db.commit()
            if cur.rowcount != 1:
                return None
            claimed = await (await db.execute("SELECT * FROM cam_tasks WHERE id=?", (tid,))).fetchone()
        return _row_to_cam_task(claimed) if claimed else None

    async def upsert_worker_heartbeat(
        self,
        *,
        worker_id: str,
        backend: str,
        status: str,
        version: str | None,
        hostname: str | None,
        capabilities: dict[str, Any],
        last_seen_at: str,
    ) -> dict[str, Any]:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO worker_heartbeats (worker_id, backend, status, version, hostname, capabilities_json, last_seen_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(worker_id) DO UPDATE SET backend=excluded.backend, status=excluded.status, "
                "version=excluded.version, hostname=excluded.hostname, capabilities_json=excluded.capabilities_json, "
                "last_seen_at=excluded.last_seen_at",
                (worker_id, backend, status, version, hostname, json.dumps(capabilities, ensure_ascii=False), last_seen_at),
            )
            await db.commit()
        return await self.get_latest_heartbeat(backend)  # type: ignore[return-value]

    async def get_latest_heartbeat(self, backend: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM worker_heartbeats WHERE backend=? ORDER BY last_seen_at DESC LIMIT 1",
                (backend,),
            )).fetchone()
        if not row:
            return None
        d = dict(row)
        d["capabilities"] = json.loads(d.pop("capabilities_json") or "{}")
        return d

    # -- v4.0 Dual-Input bindings & 3D-DFM reports ----------------------------------------------------------
    async def replace_dual_bindings(
        self,
        job_id: str,
        bindings: list[dict[str, Any]],
        updated_by: str,
        updated_at: str,
    ) -> list[dict[str, Any]]:
        async with self._connect() as db:
            await db.execute("DELETE FROM dual_input_bindings WHERE job_id=?", (job_id,))
            for b in bindings:
                bid = "bind_" + uuid.uuid4().hex[:12]
                callout = b["callout"]
                await db.execute(
                    "INSERT INTO dual_input_bindings (id, job_id, callout_id, callout_json, status, confidence, "
                    "bound_face_indices_json, candidate_face_indices_json, match_reason, iso286_json, "
                    "updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        bid,
                        job_id,
                        callout["callout_id"],
                        json.dumps(callout, ensure_ascii=False),
                        b["status"],
                        float(b["confidence"]),
                        json.dumps(b.get("bound_face_indices") or []),
                        json.dumps(b.get("candidate_face_indices") or []),
                        b.get("match_reason"),
                        json.dumps(b["iso286"], ensure_ascii=False) if b.get("iso286") else None,
                        updated_by,
                        updated_at,
                    ),
                )
            await db.commit()
        return await self.list_dual_bindings(job_id)

    async def list_dual_bindings(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM dual_input_bindings WHERE job_id=? ORDER BY rowid ASC", (job_id,)
            )).fetchall()
        return [_row_to_dual_binding(r) for r in rows]

    async def get_dual_binding(self, job_id: str, callout_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM dual_input_bindings WHERE job_id=? AND callout_id=?", (job_id, callout_id)
            )).fetchone()
        return _row_to_dual_binding(row) if row else None

    async def update_dual_binding(
        self,
        job_id: str,
        callout_id: str,
        *,
        status: str,
        bound_face_indices: list[int],
        updated_by: str,
        updated_at: str,
        match_reason: str | None = None,
    ) -> dict[str, Any] | None:
        async with self._connect() as db:
            if match_reason is not None:
                await db.execute(
                    "UPDATE dual_input_bindings SET status=?, bound_face_indices_json=?, confidence=1.0, "
                    "match_reason=?, updated_by=?, updated_at=? WHERE job_id=? AND callout_id=?",
                    (status, json.dumps(bound_face_indices), match_reason, updated_by, updated_at, job_id, callout_id),
                )
            else:
                await db.execute(
                    "UPDATE dual_input_bindings SET status=?, bound_face_indices_json=?, confidence=1.0, "
                    "updated_by=?, updated_at=? WHERE job_id=? AND callout_id=?",
                    (status, json.dumps(bound_face_indices), updated_by, updated_at, job_id, callout_id),
                )
            await db.commit()
        return await self.get_dual_binding(job_id, callout_id)

    async def save_dfm_3d_report(
        self,
        *,
        job_id: str,
        material: str,
        recommended_axes: list[str],
        requires_5_axis: bool,
        rotational_hint: bool,
        findings: list[dict[str, Any]],
        summary: dict[str, Any],
        created_at: str,
    ) -> dict[str, Any]:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO dfm_3d_reports (job_id, material, recommended_axes_json, requires_5_axis, "
                "rotational_hint, findings_json, summary_json, created_at) VALUES (?,?,?,?,?,?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET material=excluded.material, "
                "recommended_axes_json=excluded.recommended_axes_json, requires_5_axis=excluded.requires_5_axis, "
                "rotational_hint=excluded.rotational_hint, findings_json=excluded.findings_json, "
                "summary_json=excluded.summary_json, created_at=excluded.created_at",
                (
                    job_id,
                    material,
                    json.dumps(recommended_axes),
                    int(bool(requires_5_axis)),
                    int(bool(rotational_hint)),
                    json.dumps(findings, ensure_ascii=False),
                    json.dumps(summary, ensure_ascii=False),
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_dfm_3d_report(job_id)  # type: ignore[return-value]

    async def get_dfm_3d_report(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM dfm_3d_reports WHERE job_id=?", (job_id,))).fetchone()
        return _row_to_dfm_3d(row) if row else None

    # -- v4.8 5-Axis Accessibility, Multi-Setup Handoffs & Quotes v2 ----------------------------------------
    async def save_accessibility_report(
        self,
        *,
        job_id: str,
        kinematic_profile_id: str,
        recommended_machine_class: str,
        setup_count_3ax: int,
        setup_count_5ax: int,
        requires_5ax_simultaneous: bool,
        rotational_hint: bool,
        orientations: list[dict[str, Any]],
        simultaneous_faces: list[int],
        unreachable_faces: list[int],
        notes: list[str],
        created_at: str,
    ) -> dict[str, Any]:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO accessibility_reports (job_id, kinematic_profile_id, recommended_machine_class, "
                "setup_count_3ax, setup_count_5ax, requires_5ax_simultaneous, rotational_hint, orientations_json, "
                "simultaneous_faces_json, unreachable_faces_json, notes_json, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET kinematic_profile_id=excluded.kinematic_profile_id, "
                "recommended_machine_class=excluded.recommended_machine_class, "
                "setup_count_3ax=excluded.setup_count_3ax, setup_count_5ax=excluded.setup_count_5ax, "
                "requires_5ax_simultaneous=excluded.requires_5ax_simultaneous, "
                "rotational_hint=excluded.rotational_hint, orientations_json=excluded.orientations_json, "
                "simultaneous_faces_json=excluded.simultaneous_faces_json, "
                "unreachable_faces_json=excluded.unreachable_faces_json, notes_json=excluded.notes_json, "
                "created_at=excluded.created_at",
                (
                    job_id,
                    kinematic_profile_id,
                    recommended_machine_class,
                    setup_count_3ax,
                    setup_count_5ax,
                    int(bool(requires_5ax_simultaneous)),
                    int(bool(rotational_hint)),
                    json.dumps(orientations, ensure_ascii=False),
                    json.dumps(simultaneous_faces),
                    json.dumps(unreachable_faces),
                    json.dumps(notes, ensure_ascii=False),
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_accessibility_report(job_id)  # type: ignore[return-value]

    async def get_accessibility_report(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM accessibility_reports WHERE job_id=?", (job_id,))).fetchone()
        return _row_to_accessibility(row) if row else None

    async def create_multi_setup_handoff(
        self,
        *,
        job_id: str,
        status: str,
        can_auto_release_nc: bool,
        plan: dict[str, Any],
        collisions: list[dict[str, Any]],
        checklist: list[dict[str, Any]],
        created_at: str,
        cam_task_id: str | None = None,
        f3d_filename: str | None = None,
        handoff_id: str | None = None,
    ) -> dict[str, Any]:
        hid = handoff_id or ("hof_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO multi_setup_handoffs (id, job_id, cam_task_id, status, can_auto_release_nc, "
                "plan_json, collisions_json, checklist_json, setup_cycle_times_json, f3d_filename, created_at) "
                "VALUES (?,?,?,?,?,?,?,?, '{}', ?,?)",
                (
                    hid,
                    job_id,
                    cam_task_id,
                    status,
                    int(bool(can_auto_release_nc)),
                    json.dumps(plan, ensure_ascii=False),
                    json.dumps(collisions, ensure_ascii=False),
                    json.dumps(checklist, ensure_ascii=False),
                    f3d_filename,
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_multi_setup_handoff(hid)  # type: ignore[return-value]

    async def get_multi_setup_handoff(self, handoff_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM multi_setup_handoffs WHERE id=?", (handoff_id,))).fetchone()
        return _row_to_handoff(row) if row else None

    async def get_handoff_by_cam_task(self, cam_task_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM multi_setup_handoffs WHERE cam_task_id=? ORDER BY created_at DESC LIMIT 1",
                (cam_task_id,),
            )).fetchone()
        return _row_to_handoff(row) if row else None

    async def list_multi_setup_handoffs(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM multi_setup_handoffs WHERE job_id=? ORDER BY created_at DESC", (job_id,)
            )).fetchall()
        return [_row_to_handoff(r) for r in rows]

    async def update_multi_setup_handoff(self, handoff_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_multi_setup_handoff(handoff_id)
        if "plan" in fields:
            fields["plan_json"] = json.dumps(fields.pop("plan"), ensure_ascii=False)
        if "collisions" in fields:
            fields["collisions_json"] = json.dumps(fields.pop("collisions"), ensure_ascii=False)
        if "checklist" in fields:
            fields["checklist_json"] = json.dumps(fields.pop("checklist"), ensure_ascii=False)
        if "setup_cycle_times" in fields:
            fields["setup_cycle_times_json"] = json.dumps(fields.pop("setup_cycle_times"), ensure_ascii=False)
        if "can_auto_release_nc" in fields:
            fields["can_auto_release_nc"] = int(bool(fields["can_auto_release_nc"]))
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE multi_setup_handoffs SET {cols} WHERE id=?", (*fields.values(), handoff_id))  # noqa: S608
            await db.commit()
        return await self.get_multi_setup_handoff(handoff_id)

    async def save_quote_v2(
        self,
        *,
        job_id: str,
        source: str,
        material: str,
        currency: str,
        breakdown: dict[str, Any],
        quantity_breaks: list[dict[str, Any]],
        created_by: str,
        created_at: str,
        quote_id: str | None = None,
    ) -> dict[str, Any]:
        qid = quote_id or ("qv2_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO quotes_v2 (id, job_id, source, material, currency, breakdown_json, "
                "quantity_breaks_json, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    qid,
                    job_id,
                    source,
                    material,
                    currency,
                    json.dumps(breakdown, ensure_ascii=False),
                    json.dumps(quantity_breaks, ensure_ascii=False),
                    created_by,
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_latest_quote_v2(job_id)  # type: ignore[return-value]

    async def get_latest_quote_v2(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM quotes_v2 WHERE job_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (job_id,)
            )).fetchone()
        return _row_to_quote_v2(row) if row else None

    # ---- v5.0 Parametric Product Families & Local FEM Pre-Check -------------

    async def save_family_build(
        self,
        *,
        build_id: str,
        job_id: str,
        family_id: str,
        params: dict[str, Any],
        invariants: dict[str, Any],
        step_filename: str,
        glb_filename: str | None,
        created_by: str,
        created_at: str,
    ) -> dict[str, Any]:
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO family_builds (id, job_id, family_id, params_json, invariants_json, "
                "step_filename, glb_filename, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    build_id,
                    job_id,
                    family_id,
                    json.dumps(params, ensure_ascii=False),
                    json.dumps(invariants, ensure_ascii=False),
                    step_filename,
                    glb_filename,
                    created_by,
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_latest_family_build(job_id)  # type: ignore[return-value]

    async def get_latest_family_build(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM family_builds WHERE job_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (job_id,)
            )).fetchone()
        return _row_to_family_build(row) if row else None

    async def save_fem_report(
        self,
        *,
        job_id: str,
        family_id: str | None,
        method: str,
        material: str,
        load_case: dict[str, Any],
        max_von_mises_mpa: float,
        yield_strength_mpa: float,
        min_safety_factor: float,
        required_safety_factor: float,
        max_displacement_mm: float,
        verdict: str,
        stress_glb_filename: str | None,
        recommendations: list[str],
        disclaimer: str,
        created_at: str,
        report_id: str | None = None,
    ) -> dict[str, Any]:
        rid = report_id or ("fem_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO fem_reports (id, job_id, family_id, method, material, load_case_json, "
                "max_von_mises_mpa, yield_strength_mpa, min_safety_factor, required_safety_factor, "
                "max_displacement_mm, verdict, stress_glb_filename, recommendations_json, disclaimer, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rid,
                    job_id,
                    family_id,
                    method,
                    material,
                    json.dumps(load_case, ensure_ascii=False),
                    max_von_mises_mpa,
                    yield_strength_mpa,
                    min_safety_factor,
                    required_safety_factor,
                    max_displacement_mm,
                    verdict,
                    stress_glb_filename,
                    json.dumps(recommendations, ensure_ascii=False),
                    disclaimer,
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_latest_fem_report(job_id)  # type: ignore[return-value]

    async def get_latest_fem_report(self, job_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute(
                "SELECT * FROM fem_reports WHERE job_id=? ORDER BY created_at DESC, rowid DESC LIMIT 1", (job_id,)
            )).fetchone()
        return _row_to_fem_report(row) if row else None

    # ---- v5.5 Standardized 7-Step CAM SOP Runs ------------------------------

    async def create_cam_sop_run(
        self,
        *,
        job_id: str,
        cam_task_id: str | None,
        sop_id: str,
        backend: str,
        setup_index: int,
        clamp_bite_mm: float,
        overrides: dict[str, Any],
        execution_plan: dict[str, Any],
        warnings: list[str],
        created_by: str,
        created_at: str,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        rid = run_id or ("sop_" + uuid.uuid4().hex[:12])
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO cam_sop_runs (id, job_id, cam_task_id, sop_id, backend, setup_index, "
                "clamp_bite_mm, overrides_json, execution_plan_json, warnings_json, created_by, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    rid,
                    job_id,
                    cam_task_id,
                    sop_id,
                    backend,
                    setup_index,
                    clamp_bite_mm,
                    json.dumps(overrides, ensure_ascii=False),
                    json.dumps(execution_plan, ensure_ascii=False),
                    json.dumps(warnings, ensure_ascii=False),
                    created_by,
                    created_at,
                ),
            )
            await db.commit()
        return await self.get_cam_sop_run(rid)  # type: ignore[return-value]

    async def get_cam_sop_run(self, run_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM cam_sop_runs WHERE id=?", (run_id,))).fetchone()
        return _row_to_cam_sop_run(row) if row else None

    async def list_cam_sop_runs(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM cam_sop_runs WHERE job_id=? ORDER BY created_at DESC, rowid DESC", (job_id,)
            )).fetchall()
        return [_row_to_cam_sop_run(r) for r in rows]

    async def create_print_run(
        self,
        *,
        job_id: str,
        printer_id: str,
        filament_id: str,
        tier: str,
        status: str,
        settings: dict[str, Any],
        estimated_time_min: float,
        estimated_grams: float,
        estimated_cost_eur: float,
        output_files: dict[str, str],
        warnings: list[str],
        created_by: str,
    ) -> dict[str, Any]:
        run_id = f"pr_{uuid.uuid4().hex[:12]}"
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO print_runs (id, job_id, printer_id, filament_id, tier, status, settings_json, "
                "estimated_time_min, estimated_grams, estimated_cost_eur, output_files_json, warnings_json, "
                "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    job_id,
                    printer_id,
                    filament_id,
                    tier,
                    status,
                    json.dumps(settings, ensure_ascii=False),
                    float(estimated_time_min),
                    float(estimated_grams),
                    float(estimated_cost_eur),
                    json.dumps(output_files, ensure_ascii=False),
                    json.dumps(warnings, ensure_ascii=False),
                    created_by,
                    now,
                ),
            )
            await db.commit()
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM print_runs WHERE id=?", (run_id,))
            row = await cur.fetchone()
        return _row_to_print_run(row)

    async def list_print_runs(self, job_id: str) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM print_runs WHERE job_id=? ORDER BY created_at DESC, rowid DESC",
                (job_id,),
            )
            rows = await cur.fetchall()
        return [_row_to_print_run(r) for r in rows]

    # ---- 3D Printer Manager: Print Queue & Bed Clear Safety States ----------

    async def create_print_queue_item(
        self,
        *,
        job_id: str,
        printer_id: str,
        filament_id: str,
        copies: int,
        priority: int,
        settings: dict[str, Any],
        notes: str,
        created_by: str,
    ) -> dict[str, Any]:
        qid = f"pq_{uuid.uuid4().hex[:12]}"
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO print_queue (id, job_id, printer_id, assigned_printer_id, filament_id, copies, "
                "copies_completed, priority, status, settings_json, notes, last_error, created_by, created_at, updated_at) "
                "VALUES (?,?,?,NULL,?,?,0,?,'queued',?,?,NULL,?,?,?)",
                (
                    qid,
                    job_id,
                    printer_id,
                    filament_id,
                    int(copies),
                    int(priority),
                    json.dumps(settings, ensure_ascii=False),
                    notes,
                    created_by,
                    now,
                    now,
                ),
            )
            await db.commit()
        return await self.get_print_queue_item(qid)  # type: ignore[return-value]

    async def get_print_queue_item(self, queue_id: str) -> dict[str, Any] | None:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM print_queue WHERE id=?", (queue_id,))).fetchone()
        return _row_to_print_queue(row) if row else None

    async def list_print_queue(self, include_done: bool = True) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            if include_done:
                sql = (
                    "SELECT * FROM print_queue ORDER BY "
                    "CASE status WHEN 'printing' THEN 0 WHEN 'waiting_bed_clear' THEN 1 "
                    "WHEN 'queued' THEN 2 WHEN 'failed' THEN 3 WHEN 'completed' THEN 4 ELSE 5 END, "
                    "priority DESC, created_at ASC"
                )
                rows = await (await db.execute(sql)).fetchall()
            else:
                sql = (
                    "SELECT * FROM print_queue WHERE status NOT IN ('completed','cancelled') "
                    "ORDER BY priority DESC, created_at ASC"
                )
                rows = await (await db.execute(sql)).fetchall()
        return [_row_to_print_queue(r) for r in rows]

    async def update_print_queue_item(self, queue_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return await self.get_print_queue_item(queue_id)
        if "settings" in fields:
            fields["settings_json"] = json.dumps(fields.pop("settings"), ensure_ascii=False)
        fields["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        cols = ", ".join(f"{k}=?" for k in fields)
        async with self._connect() as db:
            await db.execute(f"UPDATE print_queue SET {cols} WHERE id=?", (*fields.values(), queue_id))  # noqa: S608
            await db.commit()
        return await self.get_print_queue_item(queue_id)

    async def delete_print_queue_item(self, queue_id: str) -> bool:
        async with self._connect() as db:
            cur = await db.execute("DELETE FROM print_queue WHERE id=?", (queue_id,))
            await db.commit()
            return (cur.rowcount or 0) > 0

    async def get_printer_bed_state(self, printer_id: str) -> dict[str, Any]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            row = await (
                await db.execute("SELECT * FROM printer_bed_states WHERE printer_id=?", (printer_id,))
            ).fetchone()
        if not row:
            return {"printer_id": printer_id, "bed_clear": True, "last_job_id": None, "last_queue_id": None}
        d = dict(row)
        d["bed_clear"] = bool(d["bed_clear"])
        return d

    async def list_printer_bed_states(self) -> dict[str, dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute("SELECT * FROM printer_bed_states")).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            d["bed_clear"] = bool(d["bed_clear"])
            out[d["printer_id"]] = d
        return out

    async def set_printer_bed_state(
        self,
        printer_id: str,
        *,
        bed_clear: bool,
        updated_by: str = "operator",
        last_job_id: str | None = None,
        last_queue_id: str | None = None,
    ) -> dict[str, Any]:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO printer_bed_states (printer_id, bed_clear, last_job_id, last_queue_id, updated_by, updated_at) "
                "VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(printer_id) DO UPDATE SET bed_clear=excluded.bed_clear, "
                "last_job_id=COALESCE(excluded.last_job_id, printer_bed_states.last_job_id), "
                "last_queue_id=COALESCE(excluded.last_queue_id, printer_bed_states.last_queue_id), "
                "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                (printer_id, int(bool(bed_clear)), last_job_id, last_queue_id, updated_by, now),
            )
            await db.commit()
        return await self.get_printer_bed_state(printer_id)

    # ---- v6.5 Closed-Loop Shopfloor Calibration -----------------------------

    async def add_cycle_log(
        self,
        *,
        job_id: str,
        estimated_cycle_sec: float,
        actual_cycle_sec: float,
        setup_index: int = 1,
        cam_task_id: str | None = None,
        machine_class: str = "mill_3ax",
        material_group: str = "aluminum",
        actual_setup_min: float | None = None,
        operator: str = "operator",
        notes: str = "",
        recorded_at: str | None = None,
    ) -> dict[str, Any]:
        cid = "cyc_" + uuid.uuid4().hex[:12]
        ts = recorded_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO shopfloor_cycle_logs (id, job_id, cam_task_id, setup_index, machine_class, "
                "material_group, estimated_cycle_sec, actual_cycle_sec, actual_setup_min, operator, notes, recorded_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    cid,
                    job_id,
                    cam_task_id,
                    int(setup_index),
                    machine_class,
                    material_group,
                    float(estimated_cycle_sec),
                    float(actual_cycle_sec),
                    float(actual_setup_min) if actual_setup_min is not None else None,
                    operator,
                    notes,
                    ts,
                ),
            )
            await db.commit()
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM shopfloor_cycle_logs WHERE id=?", (cid,))).fetchone()
        return dict(row) if row else {"id": cid}

    async def list_cycle_logs(self, *, days: int = 90, limit: int = 500) -> list[dict[str, Any]]:
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - max(1, days) * 86400))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT c.*, j.filename AS job_filename FROM shopfloor_cycle_logs c "
                "LEFT JOIN jobs j ON j.id = c.job_id "
                "WHERE c.recorded_at >= ? ORDER BY c.recorded_at DESC LIMIT ?",
                (cutoff, limit),
            )).fetchall()
        return [dict(r) for r in rows]

    async def list_qc_measurements_for_calibration(self, *, days: int = 90, limit: int = 5000) -> list[dict[str, Any]]:
        cutoff = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - max(1, days) * 86400))
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT m.id, m.session_id, m.balloon_id, m.feature_id, m.nominal_mm, m.min_mm, m.max_mm, "
                "m.measured_mm, m.instrument, m.status, m.recorded_at, s.job_id, j.current_version, j.filename "
                "FROM qc_measurements m "
                "JOIN qc_sessions s ON s.id = m.session_id "
                "JOIN jobs j ON j.id = s.job_id "
                "WHERE m.measured_mm IS NOT NULL AND m.nominal_mm IS NOT NULL AND m.recorded_at >= ? "
                "ORDER BY m.recorded_at DESC LIMIT ?",
                (cutoff, limit),
            )).fetchall()
        return [dict(r) for r in rows]

    async def add_calibration_audit(
        self,
        *,
        proposal_id: str,
        target_kind: str,
        target_id: str,
        parameter_path: str,
        old_value: Any,
        new_value: Any,
        sample_count: int,
        rationale: str,
        applied_by: str,
        applied_at: str | None = None,
    ) -> dict[str, Any]:
        aid = "cal_" + uuid.uuid4().hex[:12]
        ts = applied_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        async with self._connect() as db:
            await db.execute(
                "INSERT INTO calibration_audit_log (id, proposal_id, target_kind, target_id, parameter_path, "
                "old_value_json, new_value_json, sample_count, rationale, applied_by, applied_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    aid,
                    proposal_id,
                    target_kind,
                    target_id,
                    parameter_path,
                    json.dumps(old_value, ensure_ascii=False),
                    json.dumps(new_value, ensure_ascii=False),
                    int(sample_count),
                    rationale,
                    applied_by,
                    ts,
                ),
            )
            await db.commit()
            db.row_factory = aiosqlite.Row
            row = await (await db.execute("SELECT * FROM calibration_audit_log WHERE id=?", (aid,))).fetchone()
        return _row_to_cal_audit(row) if row else {"id": aid}

    async def list_calibration_audits(self, *, limit: int = 50) -> list[dict[str, Any]]:
        async with self._connect() as db:
            db.row_factory = aiosqlite.Row
            rows = await (await db.execute(
                "SELECT * FROM calibration_audit_log ORDER BY applied_at DESC LIMIT ?", (limit,)
            )).fetchall()
        return [_row_to_cal_audit(r) for r in rows]


def _row_to_accessibility(row) -> dict[str, Any]:
    d = dict(row)
    d["requires_5ax_simultaneous"] = bool(d["requires_5ax_simultaneous"])
    d["rotational_hint"] = bool(d["rotational_hint"])
    d["orientations"] = json.loads(d.pop("orientations_json") or "[]")
    d["simultaneous_5ax_face_indices"] = json.loads(d.pop("simultaneous_faces_json") or "[]")
    d["unreachable_face_indices"] = json.loads(d.pop("unreachable_faces_json") or "[]")
    d["notes"] = json.loads(d.pop("notes_json") or "[]")
    return d


def _row_to_handoff(row) -> dict[str, Any]:
    d = dict(row)
    d["can_auto_release_nc"] = bool(d["can_auto_release_nc"])
    d["plan"] = json.loads(d.pop("plan_json") or "{}")
    d["collisions"] = json.loads(d.pop("collisions_json") or "[]")
    d["checklist"] = json.loads(d.pop("checklist_json") or "[]")
    d["setup_cycle_times"] = json.loads(d.pop("setup_cycle_times_json") or "{}")
    return d


def _row_to_quote_v2(row) -> dict[str, Any]:
    d = dict(row)
    d["breakdown"] = json.loads(d.pop("breakdown_json") or "{}")
    d["quantity_breaks"] = json.loads(d.pop("quantity_breaks_json") or "[]")
    return d


def _row_to_family_build(row) -> dict[str, Any]:
    d = dict(row)
    d["params"] = json.loads(d.pop("params_json") or "{}")
    d["invariants"] = json.loads(d.pop("invariants_json") or "{}")
    return d


def _row_to_fem_report(row) -> dict[str, Any]:
    d = dict(row)
    d["load_case"] = json.loads(d.pop("load_case_json") or "{}")
    d["recommendations"] = json.loads(d.pop("recommendations_json") or "[]")
    return d


def _row_to_cam_sop_run(row) -> dict[str, Any]:
    d = dict(row)
    d["overrides"] = json.loads(d.pop("overrides_json") or "{}")
    d["execution_plan"] = json.loads(d.pop("execution_plan_json") or "{}")
    d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
    return d


def _row_to_cam_task(row) -> dict[str, Any]:
    d = dict(row)
    d["tools_used"] = json.loads(d.pop("tools_used_json") or "[]")
    d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
    return d


def _row_to_dual_binding(row) -> dict[str, Any]:
    d = dict(row)
    d["callout"] = json.loads(d.pop("callout_json"))
    d["bound_face_indices"] = json.loads(d.pop("bound_face_indices_json") or "[]")
    d["candidate_face_indices"] = json.loads(d.pop("candidate_face_indices_json") or "[]")
    d["iso286"] = json.loads(d.pop("iso286_json")) if d.get("iso286_json") else None
    return d


def _row_to_dfm_3d(row) -> dict[str, Any]:
    d = dict(row)
    d["recommended_axes"] = json.loads(d.pop("recommended_axes_json") or "[]")
    d["requires_5_axis"] = bool(d["requires_5_axis"])
    d["rotational_hint"] = bool(d["rotational_hint"])
    d["findings"] = json.loads(d.pop("findings_json") or "[]")
    d["summary"] = json.loads(d.pop("summary_json") or "{}")
    return d


def _row_to_measurement(row) -> dict[str, Any]:
    d = dict(row)
    d["bool_result"] = None if d["bool_result"] is None else bool(d["bool_result"])
    return d


def _row_to_delivery(row) -> dict[str, Any]:
    d = dict(row)
    d["payload"] = json.loads(d.pop("payload_json") or "{}")
    return d


def _row_to_print_run(row) -> dict[str, Any]:
    d = dict(row)
    d["settings"] = json.loads(d.pop("settings_json") or "{}")
    d["output_files"] = json.loads(d.pop("output_files_json") or "{}")
    d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
    return d


def _row_to_print_queue(row) -> dict[str, Any]:
    d = dict(row)
    d["settings"] = json.loads(d.pop("settings_json") or "{}")
    return d


def _row_to_cal_audit(row) -> dict[str, Any]:
    d = dict(row)
    d["old_value"] = json.loads(d.pop("old_value_json") or "null")
    d["new_value"] = json.loads(d.pop("new_value_json") or "null")
    return d


def _row_to_job(row) -> dict[str, Any]:
    d = dict(row)
    d["result"] = json.loads(d.pop("result_json")) if d.get("result_json") else None
    d["manufacturing_mode"] = d.get("manufacturing_mode") or "cnc"
    return d
