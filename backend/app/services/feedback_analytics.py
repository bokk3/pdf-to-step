"""Correction analytics (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1, §3.2): the v1.5 ``spec_corrections`` table turned
into per-feature accuracy, untouched-pass rate and recurring failure modes. Deterministic, no LLM.

For every job whose latest "verified" correction falls in the window (optionally one prompt version), the AI's first
PartSpec (job.ai_initial_spec_json) is compared with the operator-verified PartSpec of that revision:

* features are paired by id (the editor keeps ids), per type: precision = matched / AI, recall = matched / verified,
  exact match = paired with no field change, MAE = mean absolute error of the numeric fields of paired features (mm);
* cross-cutting categories: stock, thread, tolerance, counterbore and tilted_planes;
* every field change becomes a failure tag ``<type>_<field>[_<sub>]_<missed|spurious|changed>`` (or
  ``<type>_feature_missed`` / ``_feature_hallucinated``), counted per occurrence and per job.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from typing import Any

from app.schemas.feedback import AccuracyDashboard, FailureMode, FeatureTypeMetric

IGNORE = {"id", "confidence", "source_note", "pattern", "extra_positions"}
KIND_EN = {"missed": "missed", "spurious": "added wrongly", "changed": "wrong", "feature_missed": "feature missed",
           "feature_hallucinated": "feature invented"}


def failure_tag(ftype: str, parts: list[str], fd: dict) -> tuple[str, str | None, str]:
    change = fd.get("change")
    if change == "added":
        return f"{ftype}_feature_missed", None, "feature_missed"
    if change == "removed":
        return f"{ftype}_feature_hallucinated", None, "feature_hallucinated"
    if parts[0] in ("features", "edge_treatments", "tilted_planes"):
        rest = parts[2:]
    else:
        rest = parts[1:] or parts[:1]
    field = "_".join(rest) if rest else parts[0]
    kind = "missed" if fd.get("before") is None else "spurious" if fd.get("after") is None else "changed"
    return f"{ftype}_{field}_{kind}", field, kind


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _abs_errors(a: Any, b: Any, out: list[float]) -> bool:
    """Collect |a - b| of numeric leaves; return True when everything (incl. non-numeric) is equal."""
    if isinstance(a, dict) and isinstance(b, dict):
        same = True
        for k in set(a) | set(b):
            if k in IGNORE:
                continue
            same &= _abs_errors(a.get(k), b.get(k), out)
        return same
    if _num(a) and _num(b):
        out.append(abs(float(a) - float(b)))
        return abs(float(a) - float(b)) <= 1e-6
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        same = True
        for x, y in zip(a, b):
            same &= _abs_errors(x, y, out)
        return same
    return a == b


class _Acc:
    def __init__(self):
        self.verified = self.ai = self.matched = self.exact = 0
        self.errors: list[float] = []

    def metric(self, name: str) -> FeatureTypeMetric:
        r = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
        return FeatureTypeMetric(feature_type=name, verified_count=self.verified, ai_count=self.ai, matched=self.matched,
                                 exact_match_rate=r(self.exact, self.verified), precision=r(self.matched, self.ai),
                                 recall=r(self.matched, self.verified),
                                 mae_mm=round(sum(self.errors) / len(self.errors), 4) if self.errors else None)


def compare_specs(ai: dict, ver: dict, acc: dict[str, _Acc]) -> None:
    st = acc.setdefault("stock", _Acc())
    st.verified += 1
    st.ai += 1
    st.matched += 1
    keys = ("length_x", "width_y", "thickness_z")
    errs: list[float] = []
    st.exact += _abs_errors({k: ai["stock"].get(k) for k in keys}, {k: ver["stock"].get(k) for k in keys}, errs)
    st.errors += errs

    fa = {f["id"]: f for f in ai.get("features", [])}
    fv = {f["id"]: f for f in ver.get("features", [])}
    for f in fa.values():
        acc.setdefault(f["type"], _Acc()).ai += 1
    for fid, f in fv.items():
        a = acc.setdefault(f["type"], _Acc())
        a.verified += 1
        g = fa.get(fid)
        if g is not None and g["type"] == f["type"]:
            a.matched += 1
            errs = []
            a.exact += _abs_errors(g, f, errs)
            a.errors += errs

    def cross(name: str, pick) -> None:
        c = acc.setdefault(name, _Acc())
        for f in fa.values():
            if pick(f) is not None:
                c.ai += 1
        for fid, f in fv.items():
            v = pick(f)
            if v is None:
                continue
            c.verified += 1
            g = fa.get(fid)
            if g is not None and pick(g) is not None:
                c.matched += 1
                errs = []
                c.exact += _abs_errors(pick(g), v, errs) if isinstance(v, dict) else pick(g) == v
                c.errors += errs

    cross("thread", lambda f: f.get("thread") if f["type"] == "hole" else None)
    cross("tolerance", lambda f: f.get("tolerance"))
    cross("counterbore", lambda f: f.get("counterbore") if f["type"] == "hole" else None)

    pa = {p["id"]: p for p in ai.get("tilted_planes") or []}
    pv = {p["id"]: p for p in ver.get("tilted_planes") or []}
    if pa or pv:
        c = acc.setdefault("tilted_planes", _Acc())
        c.ai += len(pa)
        for pid, p in pv.items():
            c.verified += 1
            if pid in pa:
                c.matched += 1
                errs = []
                c.exact += _abs_errors(pa[pid], p, errs)
                c.errors += errs


async def dashboard(store, pipeline, days: int = 90, prompt_version: str | None = None,
                    golden_cases: list | None = None, active_prompt: str = "v2.0") -> AccuracyDashboard:
    since = time.time() - days * 86400
    rows = [r for r in await store.list_corrections() if r["created_at"] >= since]
    latest: dict[str, dict] = {}
    for r in rows:
        if r["action"] == "verified":
            latest[r["job_id"]] = r
    acc: dict[str, _Acc] = {}
    modes: dict[str, dict[str, Any]] = {}
    by_prompt: dict[str, dict[str, int]] = defaultdict(lambda: {"verified": 0, "untouched": 0})
    verified = untouched = 0
    for job_id, r in latest.items():
        job = await store.get_job(job_id)
        if not job or not job.get("ai_initial_spec_json"):
            continue
        pv = job.get("prompt_version") or "unknown"
        if prompt_version and pv != prompt_version:
            continue
        try:
            ai = json.loads(job["ai_initial_spec_json"])
            ver = pipeline.load_spec(job_id, r["version"]).model_dump(mode="json")
        except Exception:  # noqa: BLE001 - a deleted job never breaks the dashboard
            continue
        verified += 1
        untouched += not r["was_modified"]
        by_prompt[pv]["verified"] += 1
        by_prompt[pv]["untouched"] += not r["was_modified"]
        compare_specs(ai, ver, acc)
        types = {f["id"]: f["type"] for f in ai.get("features", []) + ver.get("features", [])}
        for fd in r["field_diffs"]:
            parts = fd["path"].split(".")
            ftype = types.get(parts[1], "feature") if parts[0] == "features" and len(parts) > 1 else parts[0]
            tag, field, kind = failure_tag(ftype, parts, fd)
            m = modes.setdefault(tag, {"feature_type": ftype, "field": field, "kind": kind, "n": 0, "jobs": set()})
            m["n"] += 1
            m["jobs"].add(job_id)
    golden_tags: dict[str, int] = defaultdict(int)
    for c in golden_cases or []:
        for t in c.tags:
            golden_tags[t] += 1
    failure = []
    for tag, m in sorted(modes.items(), key=lambda kv: (-kv[1]["n"], kv[0]))[:15]:
        base = acc.get(m["feature_type"])
        rate = round(m["n"] / base.verified, 4) if base and base.verified else None
        what = (m["field"] or "").replace("_", " ")
        msg = (f"{what} {KIND_EN[m['kind']]}" if what else KIND_EN[m["kind"]]).strip()
        msg = f"{msg[0].upper()}{msg[1:]} on {rate * 100:.0f}% of {m['feature_type']} features" if rate is not None \
            else f"{msg[0].upper()}{msg[1:]} ({m['n']}x, {m['feature_type']})"
        failure.append(FailureMode(tag=tag, feature_type=m["feature_type"], field=m["field"], kind=m["kind"],
                                   occurrences=m["n"], jobs=len(m["jobs"]), rate=rate, message=msg,
                                   promoted_to_golden=golden_tags.get(tag, 0)))
    order = ["stock", "hole", "thread", "tolerance", "counterbore", "pocket_rect", "pocket_circle", "pocket_polygon",
             "slot", "step_cut", "boss_rect", "boss_circle", "angled_face_cut", "tilted_planes", "complex_3d"]
    metrics = [acc[k].metric(k) for k in sorted(acc, key=lambda k: (order.index(k) if k in order else 99, k))]
    return AccuracyDashboard(
        window_days=days, prompt_version=prompt_version, active_prompt_version=active_prompt,
        total_verified_jobs=verified, untouched_verified_jobs=untouched,
        untouched_pass_rate=round(untouched / verified, 4) if verified else None,
        golden_cases_count=len(golden_cases or []), by_feature_type=metrics, top_failure_modes=failure,
        by_prompt_version={k: {**v, "untouched_pass_rate": round(v["untouched"] / v["verified"], 4) if v["verified"] else None}
                           for k, v in sorted(by_prompt.items())})
