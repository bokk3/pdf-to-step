"""v6.1: a Fusion crash must not leave CAM tasks RUNNING forever."""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

from app.db import JobStore
from app.services.cam.tier3_fusion_adapter import Tier3FusionAdapter


def test_idle_heartbeat_fails_tasks_that_died_with_fusion(settings):
    async def run():
        store = JobStore(settings.db_path)
        await store.init()
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=10)).isoformat()
        await store.create_cam_task(task_id="cam_old", job_id="j1", setup_index=1, backend="fusion_bridge",
                                    machine_profile_id="hh", strategy_preset="x", fusion_template_name=None,
                                    status="QUEUED", created_by="t", created_at=old)
        await store.claim_next_cam_task("fusion_bridge", started_at=old)
        ad = Tier3FusionAdapter(settings, store, SimpleNamespace())
        await ad.record_heartbeat(worker_id="w", status="IDLE")
        row = await store.get_cam_task("cam_old")
        assert row["status"] == "FAILED" and "Fusion" in row["error_message"]

    asyncio.run(run())
