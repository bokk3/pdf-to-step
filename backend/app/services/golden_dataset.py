"""Golden dataset curator (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1): real operator corrections as regression cases.

``promote`` copies, for one ``spec_corrections`` row, the job's source drawing (original.pdf or the sketch photo), the
AI's first PartSpec (the mistake), the operator-verified PartSpec of that revision (ground truth), a short operator
lesson and tags into ``data/golden_dataset/<case_id>/`` and updates ``index.json`` (+ the FTS5 side index).
``roundtrip_bench --include-golden`` turns every case into a benchmark case.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from app.schemas.feedback import GoldenCase
from app.services.few_shot_retriever import fts_upsert, tags_from_text
from app.services.telemetry import spec_diff

SOURCE_NAMES = ("original.pdf", "sketch_upload.jpg", "sketch_upload.jpeg", "sketch_upload.png", "sketch_upload.webp")


def golden_dir(s) -> Path:
    return s.data_dir / "golden_dataset"


def load_index(s) -> list[GoldenCase]:
    p = golden_dir(s) / "index.json"
    if not p.exists():
        return []
    try:
        return [GoldenCase.model_validate(c) for c in json.loads(p.read_text(encoding="utf-8")).get("cases", [])]
    except (ValueError, KeyError):
        return []


def _save_index(s, cases: list[GoldenCase]) -> None:
    d = golden_dir(s)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "index.json.tmp"
    tmp.write_text(json.dumps({"schema_version": "1.0", "cases": [c.model_dump() for c in cases]}, indent=1,
                              ensure_ascii=False), encoding="utf-8")
    tmp.replace(d / "index.json")


def _fmt(v: Any) -> str:
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_fmt(x)}" for k, x in v.items() if x is not None) + "}"
    if isinstance(v, float):
        return f"{v:g}"
    return "null" if v is None else str(v)


def diff_lines(ai: dict, verified: dict, limit: int = 12) -> tuple[list[str], set[str]]:
    """Compact ``AI read X, operator verified Y`` lines + failure tags (e.g. ``hole.counterbore_missed``)."""
    from app.services.feedback_analytics import failure_tag

    d = spec_diff(ai, verified)
    types = {f["id"]: f.get("type", "feature") for f in ai.get("features", []) + verified.get("features", [])}
    lines, tags = [], set()
    for fd in d["field_diffs"]:
        path = fd["path"]
        parts = path.split(".")
        ftype = types.get(parts[1], parts[0]) if parts[0] == "features" and len(parts) > 1 else parts[0]
        tag, _, _ = failure_tag(ftype, parts, fd)
        tags.add(tag)
        if fd.get("change") == "added":
            lines.append(f"{ftype} {parts[1]}: AI missed this feature entirely (operator added it)")
        elif fd.get("change") == "removed":
            lines.append(f"{ftype} {parts[1]}: AI invented this feature (operator removed it)")
        else:
            field = ".".join(parts[2:]) if parts[0] in ("features", "edge_treatments", "tilted_planes") else path
            lines.append(f"{ftype} {field}: AI read {_fmt(fd['before'])} -> verified {_fmt(fd['after'])}")
    return lines[:limit], tags


def promote(s, pipeline, job: dict, correction: dict, lesson: str, extra_tags: list[str]) -> GoldenCase:
    job_id, version = job["id"], int(correction["version"])
    if not job.get("ai_initial_spec_json"):
        raise ValueError("deze job heeft geen AI-lezing om van te leren (DXF / STEP / sjabloon)")
    ai = json.loads(job["ai_initial_spec_json"])
    verified = pipeline.load_spec(job_id, version).model_dump(mode="json")
    lines, fail_tags = diff_lines(ai, verified)
    if not lines:
        raise ValueError("de geverifieerde PartSpec is gelijk aan de AI-lezing: niets te leren")
    case_id = f"g_{job_id}_v{version}"
    d = golden_dir(s) / case_id
    d.mkdir(parents=True, exist_ok=True)
    jd = pipeline.job_dir(job_id)
    src = next((jd / n for n in SOURCE_NAMES if (jd / n).exists()), None)
    if src is not None:
        shutil.copyfile(src, d / f"source{src.suffix.lower()}")
    (d / "ai_spec.json").write_text(json.dumps(ai, indent=1, ensure_ascii=False), encoding="utf-8")
    (d / "verified_spec.json").write_text(json.dumps(verified, indent=1, ensure_ascii=False), encoding="utf-8")
    text = pipeline.digest(job_id).get("text", "")
    tags = sorted(tags_from_text(text, verified.get("input_source") or ai.get("input_source")) | fail_tags
                  | {t.strip().lower() for t in extra_tags if t.strip()})
    case = GoldenCase(case_id=case_id, job_id=job_id, correction_id=int(correction["id"]), version=version,
                      filename=job["filename"], input_source=verified.get("input_source"),
                      source_file=(d / f"source{src.suffix.lower()}").name if src else None,
                      operator_lesson=lesson.strip(), tags=tags, diff_lines=lines, created_at=time.time())
    (d / "meta.json").write_text(case.model_dump_json(indent=1), encoding="utf-8")
    cases = [c for c in load_index(s) if c.case_id != case_id] + [case]
    _save_index(s, cases)
    fts_upsert(golden_dir(s), case)
    return case


def benchmark_cases(s) -> list[tuple[GoldenCase, Path, Path]]:
    """(case, source drawing, verified spec) of every case that has a source file (for roundtrip_bench)."""
    out = []
    for c in load_index(s):
        d = golden_dir(s) / c.case_id
        if c.source_file and (d / c.source_file).exists() and (d / "verified_spec.json").exists():
            out.append((c, d / c.source_file, d / "verified_spec.json"))
    return out
