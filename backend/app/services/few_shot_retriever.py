"""Bounded few-shot hints from the golden dataset (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.2). Zero vector DB.

1. A tag signature of the new drawing is computed from its PDF text layer (threads, fits, counterbore / countersink
   symbols, chamfers, radii, ISO 2768, THRU / depth callouts, slots, angles) + the input source.
2. Golden cases are ranked by Jaccard overlap of their tags, with a small bonus for an SQLite FTS5 (bm25) hit of the
   drawing's tags against the case tags + operator lesson (``data/golden_dataset/index.sqlite``). Only cases with an
   operator lesson and a compact diff qualify; the case of the drawing itself is excluded (leave-one-out).
3. At most ``k`` cases (FEW_SHOT_MAX_EXAMPLES) are rendered as text-only ``wrong -> right`` pairs, and the block is cut
   to FEW_SHOT_MAX_TOKENS (estimated conservatively at 3.5 characters per token). Never extra images.
"""

from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path

from app.schemas.feedback import GoldenCase

CHARS_PER_TOKEN = 3.5
HEADER = "## Known Workshop Pitfalls (Verified Corrections)\n" \
         "Real mistakes made on similar drawings in this workshop, each with the reading the operator verified. Apply " \
         "the lesson when the same situation occurs; never copy values from these examples.\n"

TAG_RULES: list[tuple[str, str]] = [
    (r"\bM\d{1,2}(?:[x×]\d+(?:[.,]\d+)?)?\b", "thread"),
    (r"\b[HJK]\d{1,2}\b|\b[fghjk]\d{1,2}\b", "fit"),  # case-sensitive: M8 is a thread, not a fit
    (r"⌴|\bC['’]?BORE\b|\bDIN\s*974\b|\bDIN\s*74\b|\bverzink", "counterbore"),
    (r"⌵|\bCSK\b|\b90\s*°\s*(?:CSK|verz)", "countersink"),
    (r"\d\s*[x×]\s*45\s*°", "chamfer"),
    (r"(?<![A-Za-z])R\s?\d+(?:[.,]\d+)?", "radius"),
    (r"ISO\s*2768", "iso2768"),
    (r"\bTHRU\b|\bDOOR\b|\bDURCH\b", "through"),
    (r"↧|\bDEEP\b|\bDIEP\b|\bTIEF\b", "blind_depth"),
    (r"\bSLOT\b|\bSLEUF\b|\bNUT\b", "slot"),
    (r"\b\d+\s*[x×]\s*Ø|\b\d+\s*[x×]\s*M\d", "pattern"),
    (r"\bRa\s?\d", "surface_finish"),
    (r"⌖|⊥|∥|⏥|◎", "gdt"),
    (r"\b(?:1[0-7]|[2-8]\d)\s*°", "angle"),
    (r"\bSECTION\b|\bDOORSNEDE\b|\bSCHNITT\b|\b[A-Z]\s*-\s*[A-Z]\b", "section_view"),
]


def tags_from_text(text: str, input_source: str | None = None) -> set[str]:
    tags = {tag for rx, tag in TAG_RULES if re.search(rx, text or "", re.IGNORECASE if tag not in ("fit",) else 0)}
    if input_source:
        tags.add(f"source:{input_source}")
    return tags


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


# --------------------------------------------------------------------------- FTS5 side index


def fts_path(golden_dir: Path) -> Path:
    return golden_dir / "index.sqlite"


def fts_upsert(golden_dir: Path, case: GoldenCase) -> bool:
    try:
        with sqlite3.connect(fts_path(golden_dir)) as db:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS golden USING fts5(case_id UNINDEXED, tags, lesson)")
            db.execute("DELETE FROM golden WHERE case_id=?", (case.case_id,))
            db.execute("INSERT INTO golden (case_id, tags, lesson) VALUES (?,?,?)",
                       (case.case_id, " ".join(t.replace(":", "_") for t in case.tags), case.operator_lesson))
        return True
    except sqlite3.OperationalError:  # FTS5 not compiled in: Jaccard alone still works
        return False


def fts_scores(golden_dir: Path, tags: set[str]) -> dict[str, float]:
    p = fts_path(golden_dir)
    if not p.exists() or not tags:
        return {}
    q = " OR ".join(f'"{t.replace(":", "_")}"' for t in sorted(tags))
    try:
        with sqlite3.connect(p) as db:
            rows = db.execute("SELECT case_id, bm25(golden) FROM golden WHERE golden MATCH ? ORDER BY bm25(golden)",
                              (q,)).fetchall()
    except sqlite3.OperationalError:
        return {}
    if not rows:
        return {}
    best = min(r[1] for r in rows)  # bm25: lower is better (negative)
    return {cid: (score / best if best else 0.0) for cid, score in rows}


# --------------------------------------------------------------------------- retrieval


def retrieve(cases: list[GoldenCase], tags: set[str], k: int, golden_dir: Path | None = None,
             exclude: set[str] | None = None) -> list[tuple[GoldenCase, float]]:
    exclude = exclude or set()
    fts = fts_scores(golden_dir, tags) if golden_dir else {}
    scored = []
    for c in cases:
        if c.case_id in exclude or c.job_id in exclude or not c.operator_lesson.strip() or not c.diff_lines:
            continue
        s = jaccard(tags, set(c.tags)) + 0.05 * fts.get(c.case_id, 0.0)
        if s > 0:
            scored.append((c, round(s, 4)))
    scored.sort(key=lambda cs: (-cs[1], cs[0].case_id))
    return scored[:max(0, k)]


def render_case(i: int, c: GoldenCase, max_lines: int = 6) -> str:
    lines = [f"{i}. Lesson: {c.operator_lesson.strip()}"]
    for d in c.diff_lines[:max_lines]:
        lines.append(f"   - {d}")
    return "\n".join(lines) + "\n"


def build_block(picked: list[tuple[GoldenCase, float]], max_tokens: int) -> tuple[str, list[str], int]:
    """Hint block within ``max_tokens`` (whole cases only; a case that does not fit is shortened, then dropped)."""
    if not picked or max_tokens <= estimate_tokens(HEADER):
        return "", [], 0
    text, ids = HEADER, []
    for c, _ in picked:
        for n_lines in (6, 3, 1):
            chunk = render_case(len(ids) + 1, c, n_lines)
            if estimate_tokens(text + chunk) <= max_tokens:
                text += chunk
                ids.append(c.case_id)
                break
    if not ids:
        return "", [], 0
    return text, ids, estimate_tokens(text)


def hints_for(golden_dir: Path, cases: list[GoldenCase], text: str, input_source: str | None, k: int, max_tokens: int,
              exclude: set[str] | None = None) -> tuple[str, list[str], set[str]]:
    tags = tags_from_text(text, input_source)
    block, ids, _ = build_block(retrieve(cases, tags, k, golden_dir, exclude), max_tokens)
    return block, ids, tags
