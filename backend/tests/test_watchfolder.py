"""v3.0 Agent 19: watch-folder ingestion with SHA-256 dedup and Windows-safe moves."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pymupdf
import pytest

from app.db import JobStore
from app.services.watchfolder import WatchfolderService, inbox_dirs, parse_inbox_metadata


class _FakePipeline:
    def __init__(self, settings):
        self.s = settings
        self.started: list[tuple[str, str]] = []

    def job_dir(self, job_id: str) -> Path:
        return self.s.jobs_dir / job_id

    def start_new_job(self, job_id: str, filename: str):
        self.started.append((job_id, filename))


def _pdf(path: Path, pages: int = 1, text: str = "PART") -> Path:
    doc = pymupdf.open()
    for i in range(pages):
        doc.new_page().insert_text((72, 72), f"{text} page {i}")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()
    return path


@pytest.fixture
async def wf(settings):
    store = JobStore(settings.db_path)
    await store.init()
    pipe = _FakePipeline(settings)
    return WatchfolderService(settings, store, pipe), store, pipe


def test_parse_inbox_metadata():
    assert parse_inbox_metadata(Path("ACME/PO12345_bracket.pdf")) == ("ACME", "PO12345")
    assert parse_inbox_metadata(Path("plain.pdf")) == (None, None)


async def test_ingest_and_dedup(wf, settings):
    svc, store, pipe = wf
    dirs = inbox_dirs(settings)
    src = _pdf(dirs["incoming"] / "ACME" / "PO777_plate.pdf")
    original_bytes = src.read_bytes()

    # stability wait: first scan only records size, file stays in incoming/
    assert await svc.scan_once(stability_s=0.3) == []
    assert src.exists()
    await asyncio.sleep(0.35)
    res = await svc.scan_once(stability_s=0.3)
    assert len(res) == 1 and res[0]["status"] == "PROCESSED"
    assert not src.exists()
    assert (dirs["processed"] / "PO777_plate.pdf").exists()
    job = await store.get_job(res[0]["job_id"])
    assert job["customer"] == "ACME" and job["order_ref"] == "PO777"
    assert pipe.started and pipe.started[0][0] == job["id"]
    assert (settings.jobs_dir / job["id"] / "original.pdf").exists()

    # same file (identical bytes) again -> DUPLICATE, no new job
    (dirs["incoming"] / "ACME" / "PO777_plate.pdf").write_bytes(original_bytes)
    res2 = await svc.scan_once(stability_s=0.0)
    assert res2[0]["status"] == "DUPLICATE" and res2[0]["job_id"] == job["id"]
    assert (dirs["processed"] / "duplicate_PO777_plate.pdf").exists()
    assert len(await store.list_jobs()) == 1


async def test_ingest_within_3_seconds(wf, settings):
    """Release gate: a dropped PDF becomes a job within 3 s with the 1.5 s stability wait."""
    svc, store, _ = wf
    dirs = inbox_dirs(settings)
    _pdf(dirs["incoming"] / "fast.pdf", text="FAST")
    t0 = time.monotonic()
    done = []
    while time.monotonic() - t0 < 3.0 and not done:
        done = await svc.scan_once(stability_s=1.5)
        if not done:
            await asyncio.sleep(0.25)
    assert done and done[0]["status"] == "PROCESSED"
    assert time.monotonic() - t0 < 3.0


async def test_invalid_pdf_goes_to_failed(wf, settings):
    svc, store, _ = wf
    dirs = inbox_dirs(settings)
    (dirs["incoming"] / "broken.pdf").write_bytes(b"not a pdf at all")
    res = await svc.scan_once(stability_s=0.0)
    assert res[0]["status"] == "FAILED"
    assert (dirs["failed"] / "broken.pdf").exists()
    assert (dirs["failed"] / "broken.pdf.error.txt").exists()
    rows = await store.list_ingested_files()
    assert rows[0]["status"] == "FAILED"
    assert svc.status_counts()["failed_count"] == 1


async def test_multipage_pdf_creates_batch(wf, settings, monkeypatch):
    svc, store, _ = wf
    from app.services import batch_runner

    called = []

    async def fake_run_batch(pipeline, batch_id):
        called.append(batch_id)

    monkeypatch.setattr(batch_runner, "run_batch", fake_run_batch)
    dirs = inbox_dirs(settings)
    _pdf(dirs["incoming"] / "multi.pdf", pages=3)
    res = await svc.scan_once(stability_s=0.0)
    await asyncio.sleep(0.05)
    assert res[0]["status"] == "PROCESSED"
    batch = await store.get_batch(res[0]["job_id"])
    assert batch and batch["page_count"] == 3
    assert called == [batch["id"]]


def test_watchfolder_status_api(client_factory):
    with client_factory() as c:
        st = c.get("/api/integrations/watchfolder/status").json()
        assert st["enabled"] is True and st["running"] is True
        assert st["inbox_dir"].endswith("inbox")
