"""v6.1: VectorReading (+ per-loop semantics) -> PartSpec dict.

The geometry always comes from the drawing's vectors (``vector_reader``); the semantics - from the language model or
from the deterministic defaults below - only decide what each loop *is*:

    {"part_name": ..., "material": ..., "thickness": 15,
     "zones": {"Z1": {"drop": 5}},
     "loops": {"L3": {"role": "pocket", "depth": 5},
               "L7": {"role": "hole", "through": true, "thread": "M8x1.25", "countersink": {"diameter": 8.5}},
               "L9": {"role": "island", "depth": 5}, "L12": {"role": "ignore"}},
     "edge_treatments": [{"type": "chamfer", "size": 0.3, "target": "top_outer_edges"}],
     "notes": [...]}

Roles: hole | pocket | slot | island | ignore. A circle stack (counterbore / countersink / thread mark drawn as
concentric circles) is ONE hole: the semantics of its largest circle apply, the builder derives the drill.
"""

from __future__ import annotations

import math
import re
from typing import Any

from app.schemas.part_spec import METRIC_TAP_DRILL, parse_metric_thread
from app.services.vector_reader import LoopInfo, VectorReading

THREAD_RE = re.compile(r"\bM\s*(\d+(?:[.,]\d+)?)(?:\s*[xX×]\s*(\d+(?:[.,]\d+)?))?")
FIT_RE = re.compile(r"(?<![A-Za-z])([A-HJ-NP-Z][A-Za-z]?)(\d{1,2})\b")
DEPTH_RE = re.compile(r"(?:\bz\s*-\s*|diep(?:te)?\s*:?\s*|depth\s*:?\s*)(\d+(?:[.,]\d+)?)", re.I)
CHAMFER_NOTE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*45")
CSK_RE = re.compile(r"[Ø⌀]?\s*(\d+(?:[.,]\d+)?)\s*[xX×]\s*(90|82|100|120|60)\s*°")


def _f(s: str) -> float:
    return float(s.replace(",", "."))


def default_semantics(rd: VectorReading) -> dict:
    """Best deterministic reading of the roles (no language model): enough to build a sensible model, and the
    baseline the semantic step corrects."""
    sem: dict[str, Any] = {"loops": {}, "zones": {}}
    # a general edge-break note ("afschuinen 0.2x45", "CHF=0.3x45") breaks every rim of the part
    for t in rd.texts:
        m = CHAMFER_NOTE_RE.search(t["text"])
        if m and re.search(r"afschuin|chamfer|chf|kanten|bramen", t["text"], re.I):
            sem["edge_treatments"] = [{"type": "chamfer", "size": _f(m.group(1)), "target": "all_top_edges"}]
            break
    for z in rd.zones:
        d = z.get("front_drop_face") or z.get("side_drop_face") or 0.0
        if d > 0:
            sem["zones"][z["id"]] = {"drop": d}
    stacks: dict[str, list[LoopInfo]] = {}
    for li in rd.loops:
        if li.group:
            stacks.setdefault(li.group, []).append(li)
    for li in rd.loops:
        texts = " | ".join(li.texts)
        entry: dict[str, Any] = {}
        depth_txt = DEPTH_RE.search(texts)
        hint = li.depth_hints[0]["depth"] if li.depth_hints else None
        depth = _f(depth_txt.group(1)) if depth_txt else hint
        sh = li.shape["shape"]
        if li.group and li is not max(stacks[li.group], key=lambda x: x.shape["diameter"]):
            continue  # the stack's largest circle carries the hole
        if sh == "circle":
            entry["role"] = "hole"
            m = THREAD_RE.search(texts)
            if m:
                entry["thread"] = m.group(0).replace(" ", "")
            if li.shape.get("thread_major") and not m:
                entry["thread"] = f"M{li.shape['thread_major']:g}"
            fit = FIT_RE.search(texts.replace("Ø", " "))
            if fit and fit.group(1)[0] in "HJKGFEDN":
                entry["tolerance"] = fit.group(1) + fit.group(2)
            entry.update({"depth": depth} if depth else {"through": True})
        elif sh in ("slot", "rect"):
            entry["role"] = "slot" if sh == "slot" else "pocket"
            entry.update({"depth": depth} if depth else {"through": True})
        else:
            lvl = li.face_level or {}
            isl = [v for v in lvl.values() if v["drop_inside"] == 0 and v["drop_outside"] > 0]
            if isl:
                entry = {"role": "island", "depth": max(v["drop_outside"] for v in isl)}
            else:
                entry = {"role": "pocket", **({"depth": depth} if depth else {"through": True})}
        sem["loops"][li.id] = entry
    return sem


def _fid(prefix: str, lid: str) -> str:
    return f"{prefix}_{lid}"


def build_part_spec(rd: VectorReading, sem: dict | None = None, *, name: str | None = None) -> dict:
    """PartSpec v2.0 dict. ``sem`` overrides the deterministic defaults loop by loop."""
    base = default_semantics(rd)
    sem = sem or {}
    loops_sem = {**base["loops"], **(sem.get("loops") or {})}
    zones_sem = {**(sem.get("zones") or {}), **base["zones"]}  # measured side-view levels beat the model's reading
    L, W = rd.stock or (100.0, 100.0)
    T = float(sem.get("thickness") or rd.thickness or 10.0)
    outline = rd.outline or {}
    prof: dict[str, Any] = {"type": "rectangle"}
    if outline.get("shape") == "rect" and outline.get("corner_radius", 0) >= 0.5:
        prof = {"type": "rounded_rectangle", "corner_radius": outline["corner_radius"]}
    features: list[dict] = []
    amb: list[str] = list(sem.get("notes") or [])
    stacks: dict[str, list[LoopInfo]] = {}
    for li in rd.loops:
        if li.group:
            stacks.setdefault(li.group, []).append(li)

    # zones (outline split into height zones) -> open step cuts on the plan face
    for z in rd.zones:
        d = (zones_sem.get(z["id"]) or {}).get("drop")
        if d and d > 0:
            x0, y0, x1, y1 = z["bbox"]
            features.append({"id": f"step_{z['id']}", "type": "step_cut", "face": "top", "x_min": x0, "x_max": x1,
                             "y_min": y0, "y_max": y1, "depth": d, "source_note": f"zone {z['id']} (vector)"})

    for li in rd.loops:
        s = loops_sem.get(li.id)
        if not s or s.get("role") in (None, "ignore"):
            continue
        role = s["role"]
        cut = {"through_all": True} if s.get("through") or not s.get("depth") else {"depth": float(s["depth"])}
        note = {"source_note": f"{li.id} (vector, {li.snap or li.shape['shape']})"}
        sh = li.shape
        if sh["shape"] == "circle" and not s.get("tolerance"):  # a fit written on the circle always counts
            dia_txt = [t for t in li.texts if f"{sh['diameter']:g}" in t]
            fit = FIT_RE.search(" ".join(dia_txt).replace("Ø", " "))
            if fit and fit.group(1)[0] in "HJKGFEDN":
                s = {**s, "tolerance": fit.group(1) + fit.group(2)}
        if sh["shape"] == "circle" and role == "pocket" and s.get("tolerance"):
            role = "hole"  # a toleranced round seat (Ø36H7) is a bore: keep the fit -> ream / bore in CAM
            amb.append(f"{li.id}: Ø{sh['diameter']:g} {s['tolerance']} als passing (boring) gemodelleerd, niet als kamer.")
        if sh["shape"] == "circle" and role == "hole":
            stack = sorted(stacks.get(li.group, [li]), key=lambda x: x.shape["diameter"])
            d_small = stack[0].shape["diameter"]
            hole: dict[str, Any] = {"id": _fid("H", li.id), "type": "hole", "face": "top",
                                    "center_x": sh["center"][0], "center_y": sh["center"][1], **cut, **note}
            thread = s.get("thread")
            t = parse_metric_thread(thread) if thread else None
            if t:
                hole["diameter"], hole["thread"] = t[0], thread
                if s.get("thread_depth"):
                    hole["thread_depth"] = float(s["thread_depth"])
            else:
                hole["diameter"] = float(s.get("diameter") or d_small)
            if s.get("tolerance"):
                hole["tolerance"] = s["tolerance"]
            big = stack[-1].shape["diameter"] if len(stack) > 1 else None
            csk = s.get("countersink")
            cb = s.get("counterbore")
            if csk or (big and not cb and big > hole["diameter"] + 0.3 and (t or "90" in " ".join(li.texts))):
                dia = float((csk or {}).get("diameter") or big or hole["diameter"] + 1)
                if dia > hole["diameter"]:
                    hole["countersink"] = {"diameter": dia, "angle_deg": float((csk or {}).get("angle_deg") or 90)}
            elif cb and float(cb.get("diameter") or big or 0) > hole["diameter"]:
                hole["counterbore"] = {"diameter": float(cb.get("diameter") or big), "depth": float(cb["depth"])}
            if "depth" in hole and hole.get("thread") is None:
                # drilled blind holes get the drill point; bores larger than any drill are milled flat
                hole["tip_angle_deg"] = 118.0 if hole["diameter"] <= 12.0 else None
            features.append(hole)
        elif sh["shape"] == "circle":  # circular pocket
            features.append({"id": _fid("P", li.id), "type": "pocket_circle", "face": "top", "center_x": sh["center"][0],
                             "center_y": sh["center"][1], "diameter": sh["diameter"], **cut, **note})
        elif sh["shape"] == "slot":
            features.append({"id": _fid("S", li.id), "type": "slot", "face": "top", "start_x": sh["start"][0],
                             "start_y": sh["start"][1], "end_x": sh["end"][0], "end_y": sh["end"][1],
                             "width": sh["width"], **cut, **note})
        elif sh["shape"] == "rect":
            r = sh["corner_radius"]
            if 2 * r > min(sh["length_x"], sh["width_y"]) + 1e-9:
                r = min(sh["length_x"], sh["width_y"]) / 2
            features.append({"id": _fid("P", li.id), "type": "pocket_rect", "face": "top", "center_x": sh["center"][0],
                             "center_y": sh["center"][1], "length_x": sh["length_x"], "width_y": sh["width_y"],
                             "corner_radius": r, "rotation_deg": sh["rotation_deg"], **cut, **note})
        else:  # free contour
            segs = sh["segments"]
            mode = "island" if role == "island" else "pocket"
            if mode == "island":
                cut = {"depth": float(s.get("depth") or 5.0)}
            features.append({"id": _fid("C", li.id), "type": "contour", "face": "top", "mode": mode,
                             "start_x": segs[0]["x"], "start_y": segs[0]["y"],
                             "segments": [{k: v for k, v in g.items()} for g in segs[1:]], **cut, **note})

    ets = []
    for i, e in enumerate(sem.get("edge_treatments") or base.get("edge_treatments") or []):
        if e.get("type") in ("chamfer", "fillet") and float(e.get("size") or 0) > 0:
            ets.append({"id": f"E{i + 1}", "type": e["type"], "size": float(e["size"]),
                        "target": e.get("target") or "top_outer_edges"})
    if any(e["target"] == "all_top_edges" and e["type"] == "chamfer" for e in ets):  # it already covers the outline
        ets = [e for e in ets if not (e["type"] == "chamfer" and e["target"] in ("top_outer_edges", "all_outer_edges"))]
        if any(e["target"] == "all_top_edges" and e["type"] == "fillet" for e in ets):
            # "afronden R0.3 OF afschuinen 0.2x45": one edge break per edge - the chamfer (one tool, one pass)
            ets = [e for e in ets if not (e["type"] == "fillet" and e["target"] == "all_top_edges")]
            amb.append("Randbreuk: afronden of afschuinen - afschuinen gekozen (kantenfrees), niet beide.")
    spec = {
        "schema_version": "2.0",
        "input_source": "pdf_drawing",
        "part_name": sem.get("part_name") or name,
        "material": sem.get("material"),
        "general_tolerance": sem.get("general_tolerance"),
        "stock": {"length_x": L, "width_y": W, "thickness_z": T},
        "outer_profile": prof,
        "features": features,
        "edge_treatments": ets,
        "ambiguities": amb,
    }
    if sem.get("drawing_notes"):
        spec["drawing_metadata"] = {"notes": [str(n) for n in sem["drawing_notes"]][:20]}
    return spec


def thread_drill(thread: str) -> float | None:
    t = parse_metric_thread(thread)
    return METRIC_TAP_DRILL.get(t[0]) if t else None
