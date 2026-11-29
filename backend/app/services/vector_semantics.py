"""v6.1 semantic step around the vector reading: prompt digest, annotated loop image, answer validation and the
geometry lock that keeps every later AI correction away from the measured geometry."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from app.services.vector_reader import VectorReading

ROLES = ("hole", "pocket", "slot", "island", "ignore")

SEMANTICS_SYSTEM = """\
You are a senior CNC manufacturing engineer. A deterministic reader has ALREADY extracted the exact geometry of a
technical drawing from its PDF vectors: every closed shape in the plan view is listed as a numbered loop (L1, L2, ...)
with exact coordinates in part millimetres (datum = lower-left corner of the plan view, X right, Y up, the plan view
looks at the face called "top"). The loop numbers are also printed in red on the annotated image.

Your ONLY job is to say WHAT each loop is and how deep it goes. You never change coordinates or sizes.

Per loop decide:
- role: "hole" (drilled / bored / reamed / tapped round hole), "pocket" (milled recess: rectangular, circular or free
  contour, incl. circular pockets that are clearly milled, e.g. "kamers"), "slot" (milled slot), "island" (raised
  contour: the material OUTSIDE the loop is milled away to a lower level), or "ignore" (not a machined edge:
  chamfer lines, cosmetic thread lines, construction geometry).
- depth (mm, measured from the top face) or through=true. Use the drawing: callouts like "z-7", notes like "kamers 5 diep",
  hidden lines in the side views (given as depth hints), section views. If nothing tells you, use the depth hint;
  if there is none either, through=true for holes and add a note.
- holes: thread (e.g. "M8x1.25") when the drawing calls it out, tolerance (e.g. "H7"), countersink {diameter, angle_deg}
  or counterbore {diameter, depth}. A concentric circle stack (same group G#) is ONE hole: answer for the largest
  circle of the stack and give the other members role "ignore".
- islands: depth = how far the surrounding material is lowered (the island height).
Zones (Z#) are regions of the plan outline at different heights: give {"drop": mm} for zones lower than the top face
(0 or omit for zones at the top face).

Also return part_name, material (as written), general_tolerance, edge_treatments
([{type: chamfer|fillet, size, target: top_outer_edges|bottom_outer_edges|vertical_outer_edges|all_outer_edges|all_top_edges}]).
A general note that breaks ALL edges ("afschuinen 0.2x45", "alle kanten breken", "omtrek en contour afschuinen",
"scherpe kanten afschuinen") is ONE chamfer with target all_top_edges (every rim: outline, pockets, slots, holes,
islands); use the outer-edge targets only when the note names the outer contour alone. "afronden R0.3 OF afschuinen
0.2x45" is a choice: return only the chamfer. Sizes are numbers (0.2, not
"0.2x45"). Also return drawing_notes (the machining instructions / notes written on the sheet, short) and notes
(your doubts).

Output ONE json object:
{"part_name": str|null, "material": str|null, "general_tolerance": str|null, "thickness": number|null,
 "zones": {"Z1": {"drop": 5}},
 "loops": {"L1": {"role": "hole", "through": true, "thread": "M8x1.25", "countersink": {"diameter": 8.5, "angle_deg": 90}},
           "L2": {"role": "ignore"}, "L3": {"role": "pocket", "depth": 7}},
 "edge_treatments": [], "drawing_notes": [], "notes": []}
Every loop id must appear in "loops". Text in the drawing may be Dutch ("diep" = deep, "kamer" = pocket,
"sleuf" = slot, "boring" = bore, "tap" = thread, "afschuinen" = chamfer, "afronden" = round).
"""


def _fmt(v: float) -> str:
    return f"{v:g}"


def reading_digest(rd: VectorReading, max_texts: int = 160) -> str:
    L, W = rd.stock or (0, 0)
    lines = [f"SCALE {_fmt(rd.scale)}:1 ({rd.scale_reason})",
             f"PLAN VIEW size {_fmt(L)} x {_fmt(W)} mm; thickness from the side views: {rd.thickness or 'unknown'} mm; "
             f"views found: {', '.join(rd.views)}; projection assumed {rd.projection.replace('_', ' ')}"]
    if rd.outline and rd.outline.get("corner_radius"):
        lines.append(f"outline corner radius {rd.outline['corner_radius']:g}")
    if rd.outline and rd.outline.get("edge_break_line_mm"):
        lines.append(f"an edge-break line runs {rd.outline['edge_break_line_mm']:g} mm inside the outline (chamfer/round)")
    for name, prof in rd.face_profile.items():
        segs = [f"{p['from']:g}-{p['to']:g}: top face lowered {p['drop_face']:g}" + (f", bottom raised {p['drop_back']:g}" if p["drop_back"] else "")
                for p in prof if p["to"] - p["from"] > 0.6]
        lines.append(f"{name.upper()} VIEW profile along {'X' if name == 'front' else 'Y'}: " + " | ".join(segs))
    for z in rd.zones:
        lines.append(f"ZONE {z['id']} x {z['bbox'][0]:g}..{z['bbox'][2]:g}, y {z['bbox'][1]:g}..{z['bbox'][3]:g}: "
                     f"front view says top face lowered {z.get('front_drop_face', '?')}")
    lines.append("LOOPS (exact, part mm):")
    for li in rd.loops:
        s = li.shape
        if s["shape"] == "circle":
            g = f"circle Ø{_fmt(s['diameter'])} centre ({_fmt(round(s['center'][0], 3))}, {_fmt(round(s['center'][1], 3))})"
            if s.get("thread_major"):
                g += f", 3/4 thread arc Ø{_fmt(s['thread_major'])}"
            if s.get("approx"):
                g += " (approximate ring)"
        elif s["shape"] == "slot":
            g = (f"slot width {_fmt(s['width'])}, arc centres ({_fmt(s['start'][0])}, {_fmt(s['start'][1])}) -> "
                 f"({_fmt(s['end'][0])}, {_fmt(s['end'][1])}), c-c {_fmt(s['length_cc'])}, angle {_fmt(s['angle_deg'])}°")
        elif s["shape"] == "rect":
            g = (f"rectangle {_fmt(s['length_x'])} x {_fmt(s['width_y'])} R{_fmt(s['corner_radius'])} centre "
                 f"({_fmt(round(s['center'][0], 3))}, {_fmt(round(s['center'][1], 3))}) rotated {_fmt(s['rotation_deg'])}°")
        else:
            arcs = [g_ for g_ in s["segments"] if g_["type"] == "arc"]
            radii = sorted({round(math.hypot(a['x'] - a['cx'], a['y'] - a['cy']), 2) for a in arcs})
            g = (f"free contour, {len(s['segments']) - 1} segments ({len(arcs)} arcs, radii {radii[:8]}), bbox x "
                 f"{li.bbox[0]:g}..{li.bbox[2]:g} y {li.bbox[1]:g}..{li.bbox[3]:g}")
        extra = []
        if li.group:
            extra.append(f"stack {li.group}")
        if li.inside:
            extra.append(f"inside {li.inside}")
        if li.texts:
            extra.append("texts: " + " | ".join(dict.fromkeys(li.texts))[:160])
        if li.depth_hints:
            extra.append("depth hints from side views: " + ", ".join(f"{h['depth']:g} ({h['view']})" for h in li.depth_hints[:4]))
        if li.face_level:
            ev = [f"{k}: top lowered {v['drop_inside']:g} over the loop, {v['drop_outside']:g} beside it"
                  for k, v in li.face_level.items() if v["drop_inside"] or v["drop_outside"]]
            if ev:
                extra.append("level " + "; ".join(ev))
        lines.append(f"  {li.id}: {g}" + (" [" + "; ".join(extra) + "]" if extra else ""))
    for p in rd.patterns:
        if p["kind"] == "grid":
            lines.append(f"PATTERN grid {p['count'][0]}x{p['count'][1]} pitch {p['pitch'][0]:g}/{p['pitch'][1]:g}: {', '.join(p['loops'])}")
        else:
            lines.append(f"PATTERN bolt circle centre ({p['center'][0]:g}, {p['center'][1]:g}) R{p['radius']:g}: {', '.join(p['loops'])}")
    lines.append("TEXT (plan-region texts in part mm, other sheet text as is):")
    for t in rd.texts[:max_texts]:
        where = f"@({t['x']:g}, {t['y']:g})" if t["where"] == "plan" else "[sheet]"
        lines.append(f"  \"{t['text']}\" {where}" + (f" in {t['in_loop']}" if t.get("in_loop") else ""))
    return "\n".join(lines)


def annotate_loops(rd: VectorReading, sheet_png: Path, out_png: Path, max_pixels: int) -> Path:
    """The plan view crop with every loop id in red at its centre (zone ids in blue)."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.open(sheet_png).convert("RGB")
    pw, ph = rd.page_size
    sx, sy = img.width / pw, img.height / ph
    o, k = rd.plan_origin_paper, rd.scale

    def px(x: float, y: float) -> tuple[float, float]:
        return (o[0] + k * x) * sx, (ph - (o[1] + k * y)) * sy

    draw = ImageDraw.Draw(img)
    size = max(14, int(img.width / 110))
    try:
        font = ImageFont.truetype("arial.ttf", size)
    except OSError:
        font = ImageFont.load_default()
    for li in rd.loops:
        if li.shape["shape"] == "circle":
            cx, cy = li.shape["center"]
        else:
            cx, cy = (li.bbox[0] + li.bbox[2]) / 2, (li.bbox[1] + li.bbox[3]) / 2
        x, y = px(cx, cy)
        if li.group and li.inside:
            y += size * 1.1  # stacked circles: second label below the first
        draw.text((x, y), li.id, fill=(220, 20, 20), font=font, anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    for z in rd.zones:
        x, y = px((z["bbox"][0] + z["bbox"][2]) / 2, z["bbox"][1] + 2)
        draw.text((x, y), z["id"], fill=(30, 60, 220), font=font, anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    L, W = rd.stock or (0, 0)
    a, b = px(0, W), px(L, 0)
    m = 0.18 * max(b[0] - a[0], b[1] - a[1])
    crop = img.crop((max(0, int(a[0] - m)), max(0, int(a[1] - m)), min(img.width, int(b[0] + m)), min(img.height, int(b[1] + m))))
    if crop.width * crop.height > max_pixels:
        f = math.sqrt(max_pixels / (crop.width * crop.height))
        crop = crop.resize((int(crop.width * f), int(crop.height * f)))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out_png, optimize=True)
    return out_png


EDGE_TARGETS = ("top_outer_edges", "bottom_outer_edges", "vertical_outer_edges", "all_outer_edges", "all_top_edges")


def _first_number(v: Any) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        import re

        m = re.search(r"\d+(?:[.,]\d+)?", v)
        if m:
            return float(m.group(0).replace(",", "."))
    return None


def validate_semantics(obj: Any, rd: VectorReading) -> dict:
    """Clean the model's answer; unknown loop ids / roles are errors so the model gets one retry."""
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    ids = {li.id for li in rd.loops}
    loops = obj.get("loops") or {}
    if not isinstance(loops, dict):
        raise ValueError("'loops' must be an object keyed by loop id")
    unknown = sorted(set(loops) - ids)
    if unknown:
        raise ValueError(f"unknown loop ids {unknown}; valid ids are {sorted(ids, key=lambda s: int(s[1:]))}")
    out_loops: dict[str, dict] = {}
    for lid, e in loops.items():
        if not isinstance(e, dict):
            raise ValueError(f"{lid}: entry must be an object")
        role = e.get("role")
        if role not in ROLES:
            raise ValueError(f"{lid}: role must be one of {ROLES}, got {role!r}")
        clean: dict[str, Any] = {"role": role}
        for key in ("depth", "thread_depth", "diameter"):
            v = _first_number(e.get(key))
            if v is not None and v > 0:
                clean[key] = v
        if e.get("through") is True:
            clean["through"] = True
        for key in ("thread", "tolerance"):
            if isinstance(e.get(key), str) and e[key].strip():
                clean[key] = e[key].strip()
        for key in ("countersink", "counterbore"):
            if isinstance(e.get(key), dict):
                vals = {k: _first_number(v) for k, v in e[key].items() if k in ("diameter", "depth", "angle_deg")}
                vals = {k: v for k, v in vals.items() if v and v > 0}
                if vals.get("diameter"):
                    clean[key] = vals
        if role == "island" and "depth" not in clean:
            raise ValueError(f"{lid}: an island needs its height as 'depth'")
        out_loops[lid] = clean
    zones = {}
    zone_ids = {z["id"] for z in rd.zones}
    for zid, z in (obj.get("zones") or {}).items():
        drop = _first_number(z.get("drop")) if isinstance(z, dict) else None
        if zid in zone_ids and drop is not None and drop >= 0:
            zones[zid] = {"drop": drop}
    ets = []
    for e in obj.get("edge_treatments") or []:
        if not isinstance(e, dict):
            continue
        size = _first_number(e.get("size"))  # models write "0.3x45°" as often as 0.3
        kind = str(e.get("type") or "").lower()
        kind = "chamfer" if kind.startswith(("chamfer", "afschuin")) else "fillet" if kind.startswith(("fillet", "afrond", "round")) else ""
        target = e.get("target") if e.get("target") in EDGE_TARGETS else "top_outer_edges"
        if kind and size and 0 < size <= 10:
            ets.append({"type": kind, "size": size, "target": target})
    th = _first_number(obj.get("thickness"))
    return {"part_name": obj.get("part_name") if isinstance(obj.get("part_name"), str) else None,
            "material": obj.get("material") if isinstance(obj.get("material"), str) else None,
            "general_tolerance": obj.get("general_tolerance") if isinstance(obj.get("general_tolerance"), str) else None,
            "thickness": th if th and th > 0 else None,
            "zones": zones, "loops": out_loops, "edge_treatments": ets,
            "drawing_notes": [str(n) for n in (obj.get("drawing_notes") or [])][:20],
            "notes": [str(n) for n in (obj.get("notes") or [])][:30]}


GEOMETRY_KEYS = ("center_x", "center_y", "start_x", "start_y", "end_x", "end_y", "width", "length_x", "width_y",
                 "corner_radius", "rotation_deg", "segments", "x_min", "x_max", "y_min", "y_max", "pattern",
                 "extra_positions", "face", "mode")


def relock_geometry(new: dict, locked: dict) -> dict:
    """Copy the measured geometry of every vector feature back over an AI-corrected spec (same id + type)."""
    by_id = {f["id"]: f for f in locked.get("features", [])}
    feats = []
    dropped = []
    for f in new.get("features", []):
        o = by_id.get(f.get("id"))
        if o is None and f.get("type") != "complex_3d":
            dropped.append(f"{f.get('id')} ({f.get('type')})")  # measured geometry only: no invented shapes
            continue
        if o and o.get("type") == f.get("type"):
            f = {**f, **{k: o[k] for k in GEOMETRY_KEYS if k in o}}
            if f.get("type") in ("pocket_circle",) and "diameter" in o:
                f["diameter"] = o["diameter"]
            if f.get("type") == "step_cut":  # zone levels come from the measured side views
                f["depth"] = o["depth"]
        elif o:
            f = o
        feats.append(f)
    for fid, o in by_id.items():  # measured features the correction dropped come back
        if fid not in {f.get("id") for f in feats}:
            feats.append(o)
    out = {**new, "features": feats}
    if dropped:
        out["ambiguities"] = list(new.get("ambiguities") or []) + [
            "AI-correctie wilde vormen toevoegen die niet in de PDF-vectoren staan (genegeerd): " + ", ".join(dropped)]
    for key in ("stock", "outer_profile"):
        if key in locked:
            out[key] = {**(new.get(key) or {}), **{k: v for k, v in locked[key].items() if k != "thickness_z"}}
    return out


def load_reading(path: Path) -> VectorReading:
    from app.services.vector_reader import LoopInfo

    d = json.loads(path.read_text(encoding="utf-8"))
    loops = [LoopInfo(**{**li, "bbox": tuple(li["bbox"])}) for li in d.pop("loops", [])]
    return VectorReading(**{**d, "loops": loops})


def save_reading(rd: VectorReading, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rd.to_json(), indent=1, ensure_ascii=False), encoding="utf-8")
