"""v6.1: make the 7-step SOP payload executable in Fusion 360.

Every Fusion operation needs (a) geometry to work on and (b) a tool. The add-in cannot guess either, so the backend
sends both:

* ``selectors``: geometry descriptors in datum millimetres (Z0 = finished top face, X/Y from the lower-left
  corner) that ``cam_executor`` resolves to B-Rep faces / edges of the imported STEP:

  - ``{"kind": "silhouette"}``                              outer contour of the part (perimeter steps)
  - ``{"kind": "pocket_floor", "z": -5, "pt": [x, y]}``      planar up-facing face at Z containing pt -> pocket selection
  - ``{"kind": "floor_outer_loop", ...}``                    the outer edge loop of that floor -> chain (pocket walls)
  - ``{"kind": "floor_inner_loops", ...}``                   its inner loops -> chains (island walls)
  - ``{"kind": "floor_wall_edges", ...}``                    loop edges not on the stock boundary (open step walls)
  - ``{"kind": "through_loop", "pt": [x, y]}``               inner loop of the bottom face around pt (through cuts)
  - ``{"kind": "holes", "items": [{"x", "y", "d"}]}``        vertical cylindrical faces Ø d at (x, y)
  - ``{"kind": "top_face_loops"}``                           every edge loop of the Z0 faces (chamfer all)

* ``fusion_tool``: a Fusion tool-library JSON entry (from tools.json, or synthesised for a placeholder).
"""

from __future__ import annotations

import math
from typing import Any

from app.schemas.part_spec import Contour, Hole, PartSpec, PocketCircle, PocketPolygon, PocketRect, Slot, StepCut

XY = tuple[float, float]

_FUSION_TYPE = {"endmill": "flat end mill", "facemill": "face mill", "drill": "drill", "spot_drill": "spot drill",
                "reamer": "reamer", "tap": "tap right hand", "chamfer": "chamfer mill"}


def _inside(p: XY, poly: list[XY]) -> bool:
    x, y = p
    c = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            c = not c
    return c


def _edge_dist(p: XY, poly: list[XY]) -> float:
    best = 1e9
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy or 1e-12
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
        best = min(best, math.dist(p, (a[0] + dx * t, a[1] + dy * t)))
    return best


def interior_point(poly: list[XY]) -> XY:
    """A point well inside a closed polyline (the deepest grid sample - centroids fail for C / U shapes)."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    best, bd = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), -1.0
    n = 40
    for i in range(1, n):
        for j in range(1, n):
            p = (min(xs) + (max(xs) - min(xs)) * i / n, min(ys) + (max(ys) - min(ys)) * j / n)
            if _inside(p, poly):
                d = _edge_dist(p, poly)
                if d > bd:
                    best, bd = p, d
    return round(best[0], 4), round(best[1], 4)


def _outside_point(spec: PartSpec, island: list[XY]) -> XY:
    """A point on the lowered ring around an island: inside the stock, outside the island and every other feature."""
    L, W = spec.stock.length_x, spec.stock.width_y
    others = [f for f in spec.features if f.face == "top"]
    for frac in [i / 20 for i in range(21)]:
        x, y = min(max(L * frac, 1.0), L - 1.0), min(max(W * frac, 1.0), W - 1.0)
        for p in ((x, 1.0), (x, W - 1.0), (1.0, y), (L - 1.0, y)):
            if _inside(p, island) or _edge_dist(p, island) < 0.8:
                continue
            if any(_hits(f, p) for f in others if not (isinstance(f, Contour) and f.mode == "island")):
                continue
            return round(p[0], 4), round(p[1], 4)
    return 1.0, 1.0


def _hits(f: Any, p: XY) -> bool:
    if isinstance(f, Hole):
        return any(math.dist(p, q) < f.drill_diameter() / 2 + 0.5 for q in f.positions())
    if isinstance(f, (PocketCircle,)):
        return any(math.dist(p, q) < f.diameter / 2 + 0.5 for q in f.positions())
    if isinstance(f, PocketRect):
        return any(abs(p[0] - q[0]) < f.length_x / 2 + 0.5 and abs(p[1] - q[1]) < f.width_y / 2 + 0.5 for q in f.positions())
    if isinstance(f, Slot):
        return _seg_dist(p, (f.start_x, f.start_y), (f.end_x, f.end_y)) < f.width / 2 + 0.5
    if isinstance(f, Contour):
        return _inside(p, f.polyline(1.0))
    return False


def _seg_dist(p: XY, a: XY, b: XY) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy or 1e-12
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.dist(p, (a[0] + dx * t, a[1] + dy * t))


def _pocket_point(f: Any) -> XY:
    if isinstance(f, (PocketRect, PocketCircle, Hole)):
        return tuple(f.positions()[0])  # type: ignore[return-value]
    if isinstance(f, Slot):
        return (f.start_x + f.end_x) / 2, (f.start_y + f.end_y) / 2
    if isinstance(f, Contour):
        return interior_point(f.polyline(0.5))
    if isinstance(f, PocketPolygon):
        return interior_point([tuple(p) for p in f.points_2d])
    if isinstance(f, StepCut):
        return (f.x_min + f.x_max) / 2, (f.y_min + f.y_max) / 2
    return 0.0, 0.0


def _pocket_selectors(f: Any, spec: PartSpec, finish: bool) -> list[dict]:
    """Rough and finish: the floor face (pocket clearing; the finish adds a wall pass), open steps included.
    Through cuts: the inner loop of the bottom face."""
    through = bool(getattr(f, "through_all", False))
    pts = [tuple(q) for q in f.positions()] if isinstance(f, (PocketRect, PocketCircle, Hole)) else [_pocket_point(f)]
    out = []
    for p in pts:
        if isinstance(f, StepCut):  # keep the point inside the stock
            p = (min(max(p[0], 0.5), spec.stock.length_x - 0.5), min(max(p[1], 0.5), spec.stock.width_y - 0.5))
        if through:
            out.append({"kind": "through_loop", "pt": [round(p[0], 4), round(p[1], 4)]})
        else:
            depth = float(f.depth)
            # finish too: an open wall chain (floor_wall_edges) was machined on the wrong side of the wall by
            # Fusion (NULPUNT: the raised band lost a tool width); a pocket clearing stays on the floor
            kind = "pocket_floor"
            out.append({"kind": kind, "z": -depth, "pt": [round(p[0], 4), round(p[1], 4)]})
    return out


def _holes_selector(holes: list[Hole]) -> dict:
    items = []
    for h in holes:
        for x, y in h.positions():
            items.append({"x": round(x, 4), "y": round(y, 4), "d": round(h.drill_diameter(), 4), "id": h.id})
    return {"kind": "holes", "items": items}


def _tool_json(op: dict, lib: dict[str, dict]) -> dict:
    t = op.get("tool") or {}
    tid = str(t.get("tool_id") or "")
    if tid in lib:
        entry = dict(lib[tid])
    else:  # placeholder: a plausible tool so Fusion can still generate (flagged in the warnings)
        kind = {"face_one_way": "facemill", "hole_spot": "spot_drill", "hole_drill": "drill", "hole_peck_drill": "drill",
                "hole_ream": "reamer", "hole_tap": "tap", "chamfer_all": "chamfer"}.get(op.get("sub_phase", ""), "endmill")
        d = float(t.get("diameter_mm") or 10.0)
        entry = {"type": _FUSION_TYPE[kind], "description": f"PLACEHOLDER {kind} D{d:g}", "unit": "millimeters",
                 "product-id": tid or "PLACEHOLDER",
                 "geometry": {"DC": d, "LCF": max(10.0, 3 * d), "OAL": max(50.0, 6 * d), "SFDM": d, "NOF": 3, "RE": 0.0,
                              "CSP": False, **({"SIG": 118.0} if kind == "drill" else {"SIG": 90.0} if kind in ("spot_drill", "chamfer") else {})},
                 "post-process": {"number": int(t.get("tool_number") or 99), "diameter-offset": int(t.get("tool_number") or 99),
                                  "length-offset": int(t.get("tool_number") or 99), "live": True, "turret": 0, "comment": "placeholder"}}
    pitch = (op.get("parameters") or {}).get("pitch_mm")
    if pitch and "tap" in str(entry.get("type", "")):
        entry["geometry"] = {**entry.get("geometry", {}), "TP": float(pitch)}
    return entry


def enrich_fusion_payload(payload: dict[str, Any], part_spec: dict[str, Any], tool_library: dict[str, Any],
                          experiment: str | None = None, dialect: str | None = None) -> dict:
    """Attach ``selectors`` + ``fusion_tool`` to every op and switch the strategies that need it:
    contour rough -> 2D adaptive on the lowered floor, contour / pocket finish -> 2D contour on the walls."""
    try:
        spec = PartSpec.model_validate(part_spec)
    except Exception:  # noqa: BLE001 - legacy / synthesised specs: tools only, Fusion falls back to the model
        spec = None
    lib = {str(e.get("product-id")): e for e in tool_library.get("data", [])}
    feats = {f.id: f for f in spec.features} if spec else {}
    ops_out = []
    for op in payload.get("fusion_sop_operations", []):
        op = dict(op)
        op["fusion_tool"] = _tool_json(op, lib)
        if dialect and dialect.startswith("heidenhain"):
            op["parameters"] = _heidenhain_compensation(op.get("parameters") or {})
        phase = op.get("sub_phase", "")
        ids = [i for i in op.get("feature_ids", []) if i in feats]
        sel: list[dict] = []
        if phase in ("perimeter_rough", "perimeter_finish"):
            # a chain on the bottom face's outer loop: the silhouette selection fails Fusion's lead check at 0 stock
            sel = [{"kind": "outline_loop"}]
            op["parameters"] = {k: v for k, v in (op.get("parameters") or {}).items() if k != "leadInRadius_mm"}
        elif phase in ("contour_rough", "contour_finish") and ids:
            f = feats[ids[0]]
            finish = phase == "contour_finish"
            if isinstance(f, Contour) and f.mode == "island":
                p = _outside_point(spec, f.polyline(0.5))
                sel = [{"kind": "pocket_floor", "z": -float(f.depth), "pt": [p[0], p[1]]}]
            else:
                sel = _pocket_selectors(f, spec, finish)
            if finish and sel and sel[0]["kind"] == "pocket_floor":
                op["strategy"] = "pocket2d"
                op["parameters"] = _finish_pocket_params(op.get("parameters") or {})
            if not finish:
                op["strategy"] = "adaptive2d"
                op["parameters"] = {**(op.get("parameters") or {}), "rampType": "helix",
                                    "optimalLoad_mm": round(float(op["tool"]["diameter_mm"]) * 0.22, 3)}
        elif phase in ("pocket_rough", "pocket_finish") and ids:
            f = feats[ids[0]]
            sel = _pocket_selectors(f, spec, phase == "pocket_finish")
            if phase == "pocket_rough" and isinstance(f, (Hole, Slot, Contour, PocketCircle)):
                op["strategy"] = "pocket2d"  # bores / slots / grooves: adaptive needs more room than the channel has
            if phase == "pocket_finish" and sel and sel[0]["kind"] == "pocket_floor":
                # a closed contour2d on the floor's outer loop is machined on the OUTSIDE of that loop by Fusion
                # (found by the NC check: a tool-wide band around every pocket); a pocket clearing at final depth
                # with a wall finishing pass cannot leave the pocket
                op["strategy"] = "pocket2d"
                op["parameters"] = _finish_pocket_params(op.get("parameters") or {})
            elif phase == "pocket_finish":
                # through loops (inner loop of the bottom face): contour2d inside the loop, computer compensation,
                # short arc leads (no room for a compensation lead-in; the rough pass left 0.2 mm)
                op["strategy"] = "contour2d"
                op["parameters"] = {**(op.get("parameters") or {}), "stockToLeave_mm": 0.0, "verticalStockToLeave_mm": 0.0,
                                    "compensationType": "computer", "leadInRadius_mm": 0.5}
        elif phase.startswith("hole_") and spec:
            holes = [feats[i] for i in op.get("feature_ids", []) if isinstance(feats.get(i), Hole)]
            sel = [_holes_selector(holes)] if holes else []
            if holes:  # v6.2: a blind hole ends at its modelled drill point - no breakthrough below it
                through = {bool(h.through_all) for h in holes}
                op["hole_depth_mode"] = "mixed" if len(through) > 1 else ("through" if True in through else "blind")
            if phase == "hole_countersink" and holes:
                op["heights"] = _countersink_heights(op.get("heights") or {}, holes)
        elif phase == "chamfer_all":  # the modelled chamfers (all_top_edges) - else the sharp top rims + width
            sel = [{"kind": "chamfer_faces", "fallback": "convex_rims"}]
        op["selectors"] = sel
        ops_out.append(op)
    if experiment == "chamfer2":  # debug: sharp rims, which chamfer parameters produce a toolpath?
        base = next((o for o in ops_out if o.get("sub_phase") == "chamfer_all"), None)
        if base:
            top = [{"kind": "top_face_loops"}]
            variants = {
                "N_top_default": (top, {}),
                "O_top_clear0": (top, {"chamferClearance": "0 mm"}),
                "P_top_tip05": (top, {"chamferTipOffset": "0.5 mm"}),
                "Q_top_tip05_clear0": (top, {"chamferTipOffset": "0.5 mm", "chamferClearance": "0 mm"}),
                "R_rims_clear0": ([{"kind": "convex_rims"}], {"chamferClearance": "0 mm"}),
            }
            for name, (sel, ov) in variants.items():
                ops_out.append({**base, "name": f"X_{name}", "selectors": sel, "param_overrides": ov})
    if experiment == "chamfer":  # debug: which edge of a MODELLED chamfer does Fusion's 2D chamfer want?
        base = next((o for o in ops_out if o.get("sub_phase") == "chamfer_all"), None)
        if base:
            variants = {
                "J_lower_w0": ([{"kind": "chamfer_faces"}], {"chamferWidth": "0 mm", "chamferClearance": "0 mm"}),
                "K_upper_w0": ([{"kind": "top_face_loops"}], {"chamferWidth": "0 mm", "chamferClearance": "0 mm"}),
                "L_upper_w03": ([{"kind": "top_face_loops"}], {}),
                "M_lower_w03": ([{"kind": "chamfer_faces"}], {"chamferWidth": "0.3 mm"}),
            }
            for name, (sel, ov) in variants.items():
                ops_out.append({**base, "name": f"X_{name}", "selectors": sel, "param_overrides": ov})
    if experiment == "perimeter":  # debug: the same finishing contour with different lead / compensation settings
        base = next((o for o in ops_out if o.get("sub_phase") == "perimeter_finish"), None)
        if base:
            outline = [{"kind": "outline_loop"}]
            variants = {
                "F_sil_wear_stock001": ([{"kind": "silhouette"}], {"compensationType": "'wear'", "useStockToLeave": "true",
                                                                    "stockToLeave": "0.001 mm", "verticalStockToLeave": "0 mm"}),
                "G_chain_wear": (outline, {"compensationType": "'wear'"}),
                "H_chain_comp": (outline, {"compensationType": "'computer'"}),
                "I_chain_wear_lead7": (outline, {"compensationType": "'wear'", "leadInRadius": "7 mm", "leadOutRadius": "7 mm"}),
            }
            for name, (sel, ov) in variants.items():
                v = {**base, "name": f"X_{name}", "param_overrides": ov, "selectors": sel,
                     "parameters": {k: val for k, val in (base.get("parameters") or {}).items() if k != "leadInRadius_mm"}}
                ops_out.append(v)
    out = {**payload, "fusion_sop_operations": ops_out, "wcs": {"origin": "model_origin", "z0": "finished_top_face"}}
    if spec:
        out["part"] = {"length_x": spec.stock.length_x, "width_y": spec.stock.width_y, "thickness_z": spec.stock.thickness_z}
    return out


def _heidenhain_compensation(params: dict[str, Any]) -> dict[str, Any]:
    """Fusion 'wear' posts the tool CENTRE path with RL/RR. A TNC adds R+DR from its tool table to that, so the
    contour ends up a full tool radius off. Heidenhain practice is contour programming: Fusion 'control'
    (part contour + RL/RR, the TNC applies R+DR)."""
    if params.get("compensationType") == "wear":
        return {**params, "compensationType": "control"}
    return params


def _finish_pocket_params(params: dict[str, Any]) -> dict[str, Any]:
    """2D pocket as the finishing pass of a pocket / around islands: to size, one depth, wall finishing pass."""
    keep = {k: v for k, v in params.items() if k not in ("compensationType", "leadInRadius_mm", "finishWallPass")}
    return {**keep, "stockToLeave_mm": 0.0, "verticalStockToLeave_mm": 0.0, "finishWalls": True,
            "finishingStepover_mm": 0.2, "rampType": "helix"}


def _countersink_heights(heights: dict[str, Any], holes: list[Hole]) -> dict[str, Any]:
    """Fusion measures 'from hole top' from the top of the selected bore CYLINDER. With the countersink cone
    modelled above it, that top lies the cone height below the surface, so the SOP depth (from the surface)
    would sink the seat too deep (found by the NC check: Ø6.4 seat came out Ø6.8)."""
    cones = []
    for h in holes:
        if h.countersink:
            r = h.drill_diameter() / 2
            cones.append((h.countersink.diameter / 2 - r) / math.tan(math.radians(h.countersink.angle_deg) / 2))
    if not cones or "bottom_mm" not in heights:
        return heights
    return {**heights, "bottom_mm": round(float(heights["bottom_mm"]) + min(cones), 4)}
