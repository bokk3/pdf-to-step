"""Windows/SMB-safe watch-folder daemon for automatic drawing ingestion (SPEC_V3_0 §4).

Monitors ``data/inbox/incoming/`` (including optional ``<customer>/<order_ref>_<part>.pdf``
subdirectories), waits ``watchfolder_stability_s`` (default 1.5 s) for file-size stability,
deduplicates via SHA-256 in ``ingested_files``, and routes single-page PDFs, multi-page
batch PDFs, DXF, and STEP files into the existing pipeline.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import logging
import re
import shutil
import time
from pathlib import Path
from typing import Any

import pymupdf

from app.config import Settings
from app.db import JobStore

log = logging.getLogger(__name__)

SUPPORTED_EXTS = frozenset({".pdf", ".dxf", ".step", ".stp"})
_ORDER_PREFIX_RE = re.compile(r"^([A-Za-z]{1,6}\d[\w-]{1,20})_(.+)$")


def inbox_dirs(settings: Settings) -> dict[str, Path]:
    root = settings.data_dir / "inbox"
    dirs = {
        "root": root,
        "incoming": root / "incoming",
        "processing": root / "processing",
        "processed": root / "processed",
        "failed": root / "failed",
    }
    for p in dirs.values():
        p.mkdir(parents=True, exist_ok=True)
    return dirs


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_inbox_metadata(rel_path: Path) -> tuple[str | None, str | None]:
    """Extract optional ``(customer, order_ref)`` from ``incoming/<customer>/<order_ref>_<part>.pdf``."""
    parts = rel_path.parts
    customer = parts[0] if len(parts) >= 2 else None
    stem = rel_path.stem
    order_ref = None
    m = _ORDER_PREFIX_RE.match(stem)
    if m:
        order_ref = m.group(1)
    elif customer and "_" in stem:
        prefix = stem.split("_", 1)[0].strip()
        if prefix:
            order_ref = prefix
    return customer, order_ref


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    ts = time.strftime("%Y%m%d-%H%M%S")
    idx = 1
    while True:
        cand = dest_dir / f"{stem}_{ts}_{idx}{suffix}"
        if not cand.exists():
            return cand
        idx += 1


def _safe_move_sync(src: Path, dst_dir: Path, filename: str | None = None, retries: int = 5) -> Path:
    """Retry-wrapped file move that survives transient Windows/SMB file locks."""
    target_name = filename or src.name
    last_exc: Exception | None = None
    for attempt in range(retries):
        dst = _unique_dest(dst_dir, target_name)
        try:
            shutil.move(str(src), str(dst))
            return dst
        except (PermissionError, OSError) as exc:
            last_exc = exc
            time.sleep(0.15 * (attempt + 1))
    raise OSError(f"Kon bestand {src} niet verplaatsen naar {dst_dir}: {last_exc}") from last_exc


def _pdf_page_count(path: Path) -> int:
    with pymupdf.open(path) as doc:
        return len(doc)


class WatchfolderService:
    """Monitors ``data/inbox/incoming/`` and ingests stable files into the pipeline."""

    def __init__(self, settings: Settings, store: JobStore, pipeline: Any):
        self.settings = settings
        self.store = store
        self.pipeline = pipeline
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        # path -> (size, first_seen_monotonic)
        self._seen: dict[Path, tuple[int, float]] = {}

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def ensure_dirs(self) -> dict[str, Path]:
        return inbox_dirs(self.settings)

    def _collect_candidates(self, incoming_dir: Path) -> list[Path]:
        files: list[Path] = []
        for p in sorted(incoming_dir.rglob("*")):
            if not p.is_file():
                continue
            if p.name.startswith(".") or p.suffix.lower() not in SUPPORTED_EXTS:
                continue
            files.append(p)
        return files

    async def wait_until_stable(self, path: Path, stability_s: float) -> bool:
        """Check/wait until file size is non-zero and unchanged for ``stability_s`` seconds."""
        if not path.is_file():
            self._seen.pop(path, None)
            return False
        try:
            size = path.stat().st_size
        except OSError:
            return False
        if size <= 0:
            return False

        now = time.monotonic()
        if stability_s <= 0:
            return True

        prev = self._seen.get(path)
        if prev is None or prev[0] != size:
            self._seen[path] = (size, now)
            return False
        if (now - prev[1]) >= stability_s:
            self._seen.pop(path, None)
            return True
        return False

    async def process_file(self, src_path: Path, *, incoming_dir: Path | None = None) -> dict[str, Any]:
        """Move one stable file through processing -> dedup -> pipeline -> processed/failed."""
        dirs = self.ensure_dirs()
        incoming_root = incoming_dir or dirs["incoming"]
        try:
            rel = src_path.relative_to(incoming_root)
        except ValueError:
            rel = Path(src_path.name)

        customer, order_ref = parse_inbox_metadata(rel)
        original_name = src_path.name
        now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

        # 1. Move to processing/
        proc_path = await asyncio.to_thread(_safe_move_sync, src_path, dirs["processing"], original_name)

        try:
            # 2. SHA-256 deduplication
            digest = await asyncio.to_thread(sha256_file, proc_path)
            existing = await self.store.get_ingested_file(digest)
            if existing and existing["status"] == "PROCESSED":
                dup_dest = await asyncio.to_thread(
                    _safe_move_sync, proc_path, dirs["processed"], f"duplicate_{original_name}"
                )
                log.info("Watchfolder duplicate skipped: %s (sha256=%s, job=%s)", original_name, digest[:12], existing["job_id"])
                return {
                    "status": "DUPLICATE",
                    "sha256": digest,
                    "job_id": existing["job_id"],
                    "moved_to": str(dup_dest),
                }

            # 3. Route by file extension
            ext = proc_path.suffix.lower()
            job_id: str | None = None

            if ext == ".pdf":
                head = proc_path.read_bytes()[:5]
                if head != b"%PDF-":
                    raise ValueError("Bestand heeft .pdf-extensie maar geen geldige %PDF- header.")
                pages = await asyncio.to_thread(_pdf_page_count, proc_path)
                if pages > 1:
                    from app.services import batch_runner

                    batch = await self.store.create_batch(original_name, pages)
                    bdir = batch_runner.batch_dir(self.pipeline, batch["id"])
                    bdir.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread(shutil.copyfile, proc_path, bdir / "original.pdf")
                    asyncio.create_task(batch_runner.run_batch(self.pipeline, batch["id"]))
                    job_id = batch["id"]
                else:
                    job = await self.store.create_job(original_name)
                    job_id = job["id"]
                    if customer or order_ref:
                        await self.store.update_job(job_id, customer=customer, order_ref=order_ref)
                    jd = self.pipeline.job_dir(job_id)
                    jd.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread(shutil.copyfile, proc_path, jd / "original.pdf")
                    await self.store.add_event(
                        job_id,
                        "queued",
                        f"Watch-folder: {original_name} ontvangen"
                        + (f" (klant: {customer})" if customer else "")
                        + (f" (order: {order_ref})" if order_ref else ""),
                        progress=0.01,
                    )
                    self.pipeline.start_new_job(job_id, original_name)

            elif ext == ".dxf":
                from app.services.dxf_parser import parse_dxf

                data = proc_path.read_bytes()
                res = await asyncio.to_thread(parse_dxf, data, Path(original_name).stem)
                job = await self.store.create_job(original_name)
                job_id = job["id"]
                if customer or order_ref:
                    await self.store.update_job(job_id, customer=customer, order_ref=order_ref)
                jd = self.pipeline.job_dir(job_id)
                jd.mkdir(parents=True, exist_ok=True)
                (jd / "original.dxf").write_bytes(data)
                await self.store.add_event(job_id, "queued", f"Watch-folder DXF: {original_name}", progress=0.02)
                self.pipeline.start_from_spec(job_id, res.spec, "dxf", reason="; ".join(res.warnings)[:2000])

            elif ext in (".step", ".stp"):
                data = proc_path.read_bytes()
                if b"ISO-10303-21" not in data[:200]:
                    raise ValueError("Geen geldig STEP-bestand (ISO-10303-21 header ontbreekt).")
                job = await self.store.create_job(original_name)
                job_id = job["id"]
                if customer or order_ref:
                    await self.store.update_job(job_id, customer=customer, order_ref=order_ref)
                jd = self.pipeline.job_dir(job_id)
                jd.mkdir(parents=True, exist_ok=True)
                (jd / "original.step").write_bytes(data)
                await self.store.add_event(job_id, "queued", f"Watch-folder STEP: {original_name}", progress=0.01)
                self.pipeline.start_step_job(job_id, original_name)

            # 4. Move to processed/ and record in SQLite
            done_dest = await asyncio.to_thread(_safe_move_sync, proc_path, dirs["processed"], original_name)
            await self.store.record_ingested_file(
                sha256=digest,
                original_filename=original_name,
                source_path=str(rel).replace("\\", "/"),
                job_id=job_id,
                status="PROCESSED",
                error_message=None,
                ingested_at=now_iso,
            )

            # Enqueue job.created webhook
            try:
                from app.services.webhooks import emit_webhook_event

                await emit_webhook_event(
                    self.settings,
                    self.store,
                    "job.created",
                    {
                        "job_id": job_id,
                        "filename": original_name,
                        "source": "watchfolder",
                        "customer": customer,
                        "order_ref": order_ref,
                    },
                )
            except Exception:  # noqa: BLE001
                pass

            return {
                "status": "PROCESSED",
                "sha256": digest,
                "job_id": job_id,
                "customer": customer,
                "order_ref": order_ref,
                "moved_to": str(done_dest),
            }

        except Exception as exc:  # noqa: BLE001
            err_text = f"{type(exc).__name__}: {exc}"
            log.warning("Watchfolder ingest failed for %s: %s", original_name, err_text)
            fail_dest = await asyncio.to_thread(_safe_move_sync, proc_path, dirs["failed"], original_name)
            fail_dest.with_suffix(fail_dest.suffix + ".error.txt").write_text(err_text + "\n", encoding="utf-8")
            try:
                digest = await asyncio.to_thread(sha256_file, fail_dest)
            except Exception:  # noqa: BLE001
                digest = hashlib.sha256(f"{original_name}:{now_iso}".encode("utf-8")).hexdigest()
            await self.store.record_ingested_file(
                sha256=digest,
                original_filename=original_name,
                source_path=str(rel).replace("\\", "/"),
                job_id=None,
                status="FAILED",
                error_message=err_text[:500],
                ingested_at=now_iso,
            )
            return {
                "status": "FAILED",
                "sha256": digest,
                "error": err_text,
                "moved_to": str(fail_dest),
            }

    async def scan_once(self, *, stability_s: float | None = None) -> list[dict[str, Any]]:
        """Scan ``incoming/`` once and process any files that have stabilised."""
        dirs = self.ensure_dirs()
        wait_s = self.settings.watchfolder_stability_s if stability_s is None else stability_s
        results: list[dict[str, Any]] = []
        for candidate in self._collect_candidates(dirs["incoming"]):
            if await self.wait_until_stable(candidate, wait_s):
                res = await self.process_file(candidate, incoming_dir=dirs["incoming"])
                results.append(res)
        return results

    def status_counts(self) -> dict[str, int]:
        dirs = self.ensure_dirs()
        return {
            "incoming_count": sum(1 for p in dirs["incoming"].rglob("*") if p.is_file()),
            "processing_count": sum(1 for p in dirs["processing"].rglob("*") if p.is_file()),
            "processed_count": sum(1 for p in dirs["processed"].rglob("*") if p.is_file()),
            "failed_count": sum(
                1 for p in dirs["failed"].rglob("*") if p.is_file() and not p.name.endswith(".error.txt")
            ),
        }

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self.ensure_dirs()
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="watchfolder-daemon")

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
                await self.scan_once()
            except Exception as exc:  # noqa: BLE001
                log.warning("Watchfolder scan error: %s", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.watchfolder_poll_s)
            except asyncio.TimeoutError:
                pass
