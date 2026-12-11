"""v6.1 Fusion 3+2 CAM for free-form parts (engine block, cylinder head): the multi-setup plan -> real toolpaths.

Per linked setup (Op 1 vise on extra clamping stock, Op 2 flipped on soft jaws, stock from Op 1) the add-in builds
one Fusion setup and, per indexed orientation of that setup, operations with an overridden tool orientation
(Heidenhain: PLANE SPATIAL). Phases keep tool changes down:

  0. Op 2 only: face the clamping stock off (face mill)
  1. 3D adaptive clearing, big aluminium end mill, every orientation          (R1_*)
  2. 3D adaptive rest machining, small end mill, every orientation            (R2_*)
  3. steep & shallow finishing, small end mill, orientations with real area   (F_*)
  4. spot + drill per hole axis + diameter: the add-in finds the holes in the B-Rep, per axis, and drills in this
     clamping those whose opening it reaches                                   (S_*, D_*)

Fusion does the geometry (it has the B-Rep); this module only decides the setups, directions, tools and order.
"""

from __future__ import annotations

import math
import re
from typing import Any

from app.schemas.multi_setup_5ax import IndexedOrientation, MultiSetupPlan

CLAMP_STOCK_MM = 10.0        # extra stock under the part that Op 1 clamps on (cut off in Op 2)
ROUGH_MIN_AREA_MM2 = 20.0    # orientations smaller than this get no own roughing (tiny chamfer faces)
TILT_ROUGH_MIN_AREA_MM2 = 250.0  # a tilted direction (not the setup / side axes) needs a real face for own roughing
REST_MIN_AREA_MM2 = 500.0    # rest machining with the small cutter only where there is real area
FINISH_MIN_AREA_MM2 = 150.0  # ... and no own finishing pass
FINISH_STEPDOWN_MM = 0.5     # steep & shallow default is 0.05 x D (0.2 mm): hours of cycle time for no gain on walls
DRILL_MATCH_MM = 0.05        # a drill fits a hole within this diameter difference


def _norm(v) -> tuple[float, float, float]:
    n = math.sqrt(sum(c * c for c in v)) or 1.0
    return (round(v[0] / n, 6), round(v[1] / n, 6), round(v[2] / n, 6))


def _tool(lib: list[dict], kind: str, *, max_d: float | None = None, min_d: float | None = None,
          prefer: str = "alu", largest: bool = True) -> dict | None:
    """A library entry of this Fusion tool type; shop aluminium tools first, then by size."""
    cands = []
    for t in lib:
        if str(t.get("type", "")).lower() != kind:
            continue
        d = float((t.get("geometry") or {}).get("DC") or 0)
        if (max_d is not None and d > max_d + 1e-6) or (min_d is not None and d < min_d - 1e-6):
            continue
        cands.append((prefer.lower() in str(t.get("description", "")).lower(), d, t))
    if not cands:
        return None
    cands.sort(key=lambda c: (c[0], c[1] if largest else -c[1]), reverse=True)
    return cands[0][2]


def _tag(o: IndexedOrientation) -> str:
    """Short op-name tag for an orientation: TOP / FRONT / TILT_A45_C0 ..."""
    base = o.label.split(" ")[0]
    if base.startswith("TILT"):
        return f"TILT_A{o.a_deg:g}_C{o.c_deg:g}".replace(".", "p").replace("-", "m")
    return re.sub(r"[^A-Z0-9_]", "", base.upper()) or o.orientation_id


def _angle(a, b) -> float:
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(_norm(a), _norm(b)))))
    return math.degrees(math.acos(dot))


def build_3plus2_payload(plan: MultiSetupPlan, tool_library: dict[str, Any],
                         clamp_mm: float = CLAMP_STOCK_MM) -> dict[str, Any]:
    lib = list(tool_library.get("data") or [])
    big = _tool(lib, "flat end mill", max_d=16.0)
    small = _tool(lib, "flat end mill", max_d=4.0, min_d=3.0)
    ball = _tool(lib, "ball end mill", max_d=8.0, min_d=3.0)
    finish_tool = ball or small
    face = _tool(lib, "face mill")
    spot = _tool(lib, "spot drill", max_d=8.0)
    drills = [t for t in lib if str(t.get("type", "")).lower() == "drill"]
    warnings: list[str] = []
    if not big or not small:
        warnings.append("Geen geschikte vingerfrezen (Ø4 en tot Ø16) in de bibliotheek: 3+2-CAM onvolledig.")

    setups_out = []
    for st in plan.setups:
        flipped = st.stock_from_preceding_setup or any(o.approach_vector[2] < -0.99 for o in st.indexed_orientations)
        axis_z = (0.0, 0.0, -1.0) if flipped else (0.0, 0.0, 1.0)
        # the setup's own direction first, then by covered area; only what the machine can tilt to from this clamping
        oris = [o for o in st.indexed_orientations if _angle(o.approach_vector, axis_z) <= 110.0 + 1e-6]
        dropped = [o.label for o in st.indexed_orientations if o not in oris]
        if dropped:
            warnings.append(f"Op {st.setup_index}: richting(en) {', '.join(dropped)} niet bereikbaar vanuit deze "
                            "opspanning (kantelgrens 110°).")
        oris.sort(key=lambda o: (_angle(o.approach_vector, axis_z) > 1e-3, -o.covered_area_mm2))

        ops: list[dict[str, Any]] = []

        def op(name: str, strategy: str, tool: dict | None, o: IndexedOrientation | None, **params) -> None:
            if tool is None:
                return
            axis = _norm(o.approach_vector) if o is not None else None
            same = axis is None or _angle(axis, axis_z) < 1e-3
            ops.append({"name": name, "strategy": strategy, "fusion_tool": tool,
                        "tool_axis": None if same else list(axis),
                        "orientation": None if o is None else {"label": o.label, "spa": o.spa_deg, "spb": o.spb_deg,
                                                                "spc": o.spc_deg},
                        "parameters": params})

        if flipped:
            op("00_Vlakken_klemmateriaal", "face", face, None)
        def rough_area(o: IndexedOrientation) -> float:
            principal = min(_angle(o.approach_vector, ax) for ax in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0),
                                                                      (0, 0, 1), (0, 0, -1))) < 1e-3
            return ROUGH_MIN_AREA_MM2 if principal else TILT_ROUGH_MIN_AREA_MM2

        for o in oris:
            if o.covered_area_mm2 >= rough_area(o):
                op(f"R1_{_tag(o)}", "adaptive", big, o, stockToLeave_mm=0.3, verticalStockToLeave_mm=0.2)
        for o in oris:
            if o.covered_area_mm2 >= max(rough_area(o), REST_MIN_AREA_MM2):
                op(f"R2_{_tag(o)}", "adaptive", small, o, stockToLeave_mm=0.15, verticalStockToLeave_mm=0.1,
                   restMachining=True)
        for o in oris:
            if o.covered_area_mm2 >= FINISH_MIN_AREA_MM2:
                op(f"F_{_tag(o)}", "steep_and_shallow", finish_tool, o, stockToLeave_mm=0.0,
                   maximumStepdown_mm=FINISH_STEPDOWN_MM)
        # holes follow their OWN axes (a 5° valve port is not the 'TOP' face direction): the add-in groups the
        # model's holes per axis + diameter and drills here the ones whose opening this clamping reaches
        if spot is not None or drills:
            ops.append({"name": "S_D_gaten", "strategy": "holes_auto", "fusion_tool": spot, "tool_axis": None,
                        "orientation": None, "parameters": {"spot_depth_mm": 1.0, "first_setup": not flipped}})

        setups_out.append({
            "setup_index": st.setup_index,
            "name": st.name,
            "axis_z": list(axis_z),
            "stock": ({"mode": "previoussetup"} if st.stock_from_preceding_setup else
                      {"mode": "relative", "sides_mm": 1.0, "top_mm": 1.0, "bottom_mm": clamp_mm}),
            "fixture": st.fixture_artifact,
            "operations": ops,
        })
    return {"mode": "3plus2", "setups_3plus2": setups_out, "drill_tools": drills, "drill_match_mm": DRILL_MATCH_MM,
            "warnings": warnings}
