"""Feedback loop API (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1, §5): accuracy dashboard, corrections, golden
promotion, prompt registry and golden-dataset benchmark runs."""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.jobs import _pipeline, _store
from app.config import BACKEND_DIR
from app.schemas.feedback import PromoteRequest

router = APIRouter(prefix="/api", tags=["feedback"])
_RUNS: dict[str, dict] = {}


@router.get("/feedback/dashboard")
async def get_dashboard(request: Request, days: int = Query(90, ge=1, le=3650),
                        prompt_version: str | None = None) -> dict:
    from app.services.feedback_analytics import dashboard
    from app.services.golden_dataset import load_index
    from app.services.prompt_registry import load_prompts

    pipeline = _pipeline(request)
    d = await dashboard(_store(request), pipeline, days, prompt_version, load_index(pipeline.s),
                        load_prompts(pipeline.s).active.version)
    return d.model_dump(mode="json")


@router.get("/feedback/corrections")
async def list_corrections(request: Request, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                           modified_only: bool = True) -> dict:
    from app.services.golden_dataset import load_index

    store = _store(request)
    rows = [r for r in reversed(await store.list_corrections()) if r["was_modified"] or not modified_only]
    promoted = {c.correction_id: c.case_id for c in load_index(_pipeline(request).s)}
    page = []
    for r in rows[offset:offset + limit]:
        job = await store.get_job(r["job_id"]) or {}
        page.append({**r, "filename": job.get("filename"), "prompt_version": job.get("prompt_version"),
                     "has_ai_reading": bool(job.get("ai_initial_spec_json")), "golden_case_id": promoted.get(r["id"])})
    return {"total": len(rows), "offset": offset, "limit": limit, "items": page}


@router.post("/feedback/{correction_id}/promote", status_code=201)
async def promote(request: Request, correction_id: int, body: PromoteRequest | None = None) -> dict:
    from app.services.golden_dataset import promote as do_promote

    body = body or PromoteRequest()
    store, pipeline = _store(request), _pipeline(request)
    row = await store.get_correction(correction_id)
    if not row:
        raise HTTPException(404, "correctie niet gevonden")
    job = await store.get_job(row["job_id"])
    if not job:
        raise HTTPException(404, "job van deze correctie bestaat niet meer")
    try:
        case = await asyncio.to_thread(do_promote, pipeline.s, pipeline, job, row, body.operator_lesson, body.tags)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return case.model_dump(mode="json")


@router.get("/feedback/golden")
async def golden_cases(request: Request) -> list[dict]:
    from app.services.golden_dataset import load_index

    return [c.model_dump(mode="json") for c in load_index(_pipeline(request).s)]


@router.get("/prompts")
async def prompts(request: Request) -> dict:
    from app.services.prompt_registry import load_prompts

    return load_prompts(_pipeline(request).s).model_dump(mode="json")


@router.post("/prompts/{version}/activate")
async def activate_prompt(request: Request, version: str) -> dict:
    from app.services.prompt_registry import activate

    try:
        return activate(_pipeline(request).s, version).model_dump(mode="json")
    except KeyError as exc:
        raise HTTPException(404, f"onbekende promptversie '{version}'") from exc


class GoldenBenchRequest(BaseModel):
    llm: str = Field("deepseek", pattern="^(deepseek|oracle)$")
    few_shot: list[str] = Field(default_factory=lambda: ["on", "off"])
    synthetic: int = Field(0, ge=0, le=20)
    no_critic: bool = True


@router.post("/benchmarks/run-golden", status_code=202)
async def run_golden(request: Request, body: GoldenBenchRequest | None = None) -> dict:
    """Start ``roundtrip_bench --include-golden --few-shot on,off`` in the background (A/B few-shot hints)."""
    body = body or GoldenBenchRequest()
    if any(r["status"] == "running" for r in _RUNS.values()):
        raise HTTPException(409, "er loopt al een benchmark")
    s = _pipeline(request).s
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
    out = s.data_dir / "benchmarks" / f"golden-{run_id}"
    args = [sys.executable, "-m", "app.services.roundtrip_bench", "--include-golden", "--n", str(body.synthetic),
            "--no-fixtures", "--llm", body.llm, "--few-shot", ",".join(body.few_shot), "--out", str(out),
            "--record-score"] + (["--no-critic"] if body.no_critic else [])
    proc = await asyncio.create_subprocess_exec(*args, cwd=str(BACKEND_DIR), stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.DEVNULL)
    _RUNS[run_id] = {"run_id": run_id, "status": "running", "out": str(out), "started_at": time.time(),
                     "args": args[3:]}

    async def wait() -> None:
        rc = await proc.wait()
        _RUNS[run_id].update(status="done" if rc == 0 else "failed", returncode=rc, finished_at=time.time())

    asyncio.create_task(wait())
    return _RUNS[run_id]


@router.get("/benchmarks/{run_id}")
async def bench_status(request: Request, run_id: str) -> dict:
    run = _RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "onbekende benchmark-run")
    from pathlib import Path

    rep = Path(run["out"]) / "report.json"
    out = dict(run)
    if rep.exists():
        out["report"] = json.loads(rep.read_text(encoding="utf-8")).get("variants")
    return out
