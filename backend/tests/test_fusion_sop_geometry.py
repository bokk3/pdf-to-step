"""v6.1: the 7-step SOP payload carries geometry selectors + tools so Fusion can generate every operation."""

from __future__ import annotations

import math

from app.schemas.cam_sop import SOPRecipe
from app.schemas.part_spec import PartSpec
from app.services.cam_sop.fusion_geometry import _inside, enrich_fusion_payload, interior_point
from app.services.cam_sop.fusion_sop_translator import translate_sop_to_fusion
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan

TOOLS = [
    {"id": "T02", "tool_number": 2, "type": "endmill", "diameter_mm": 12.0, "flute_length_mm": 30},
    {"id": "T01", "tool_number": 1, "type": "endmill", "diameter_mm": 8.0, "flute_length_mm": 38},
    {"id": "T05", "tool_number": 5, "type": "endmill", "diameter_mm": 4.0, "flute_length_mm": 11},
    {"id": "T10", "tool_number": 10, "type": "facemill", "diameter_mm": 50.0},
    {"id": "T11", "tool_number": 11, "type": "spot_drill", "diameter_mm": 6.0},
    {"id": "T24", "tool_number": 24, "type": "drill", "diameter_mm": 6.8},
    {"id": "T12", "tool_number": 12, "type": "tap", "diameter_mm": 8.0, "thread_spec": "M8 6H"},
    {"id": "T17", "tool_number": 17, "type": "tap", "diameter_mm": 10.0, "thread_spec": "M10 6H"},
    {"id": "T40", "tool_number": 40, "type": "chamfer", "diameter_mm": 12.0},
]
LIB = {"data": [{"product-id": t["id"], "type": "flat end mill", "geometry": {"DC": t["diameter_mm"]}} for t in TOOLS]}

C_SLOT = {  # C-shaped slot around (60, 40): its centroid lies OUTSIDE the slot
    "id": "C1", "type": "contour", "mode": "pocket", "depth": 5, "start_x": 60, "start_y": 65,
    "segments": [
        {"type": "arc", "x": 60, "y": 15, "cx": 60, "cy": 40, "dir": "ccw"},
        {"type": "arc", "x": 60, "y": 27.5, "cx": 60, "cy": 21.25, "dir": "ccw"},
        {"type": "arc", "x": 60, "y": 52.5, "cx": 60, "cy": 40, "dir": "cw"},
        {"type": "arc", "x": 60, "y": 65, "cx": 60, "cy": 58.75, "dir": "ccw"}]}
ISLAND = {"id": "I1", "type": "contour", "mode": "island", "depth": 5, "start_x": 20, "start_y": 20,
          "segments": [{"type": "line", "x": 100, "y": 20}, {"type": "line", "x": 100, "y": 60},
                       {"type": "line", "x": 20, "y": 60}, {"type": "line", "x": 20, "y": 20}]}


def _spec(features):
    return PartSpec.model_validate({"stock": {"length_x": 120, "width_y": 80, "thickness_z": 15},
                                    "features": features}).model_dump(mode="json")


def _payload(spec):
    plan = compile_sop_execution_plan("j", spec, SOPRecipe(sop_id="t", name="t"), TOOLS, setup_index=1)
    return plan, enrich_fusion_payload(translate_sop_to_fusion(plan), spec, LIB)


def test_interior_point_of_c_shape_is_inside():
    spec = PartSpec.model_validate(_spec([C_SLOT]))
    poly = spec.features[0].polyline(0.5)
    p = interior_point(poly)
    assert _inside(p, poly)
    assert math.dist(p, (60, 40)) > 12.5  # not the (outside) centroid


def test_selectors_and_tools_for_every_operation():
    spec = _spec([C_SLOT, ISLAND,
                  {"id": "H1", "type": "hole", "center_x": 10, "center_y": 10, "diameter": 8, "thread": "M8",
                   "through_all": True, "countersink": {"diameter": 8.5}},
                  {"id": "B1", "type": "hole", "center_x": 110, "center_y": 70, "diameter": 32, "tolerance": "H7",
                   "depth": 5, "tip_angle_deg": None}])
    plan, pay = _payload(spec)
    ops = {o["name"]: o for o in pay["fusion_sop_operations"]}
    assert all("fusion_tool" in o for o in ops.values())
    assert ops["02_Omtrek_Ruw_0p2"]["selectors"] == [{"kind": "outline_loop"}]
    # island: adaptive on the lowered floor, finish on the island walls, from a point outside the island
    isl_r, isl_f = ops["04A_Contour_Ruw_I1"], ops["04B_Contour_Na_I1"]
    assert isl_r["strategy"] == "adaptive2d" and isl_r["selectors"][0]["kind"] == "pocket_floor"
    assert isl_f["selectors"][0]["kind"] == "floor_inner_loops"
    x, y = isl_r["selectors"][0]["pt"]
    assert not (20 <= x <= 100 and 20 <= y <= 60) and 0 < x < 120 and 0 < y < 80
    # the contour pocket is a pocket (step 5) with a point inside the C
    assert ops["05A_Kamer_Ruw_C1"]["selectors"][0]["kind"] == "pocket_floor"
    assert ops["05B_Kamer_Na_C1"]["strategy"] == "contour2d"
    # Ø32H7 without a reamer / drill: milled as a bore (pocket2d rough + contour finish), not a placeholder drill
    assert ops["05A_Kamer_Ruw_B1"]["strategy"] == "pocket2d"
    assert not any("D32" in n for n in ops)
    # M8: tap drill 6.8, countersink with the chamfer mill, tap T12 (never the M10 tap)
    assert ops["06D_Tappen_M8x1p25"]["tool"]["tool_id"] == "T12"
    assert any(n.startswith("06E_Verzinken_D8p5") for n in ops)
    holes = ops["06B_Boren_D6p75"]["selectors"][0]
    assert holes["kind"] == "holes" and holes["items"][0]["d"] == 6.8
    assert ops["06A_Centreren_Alle_Gaten"]["tool"]["tool_id"] == "T11"  # the spot drill, not the chamfer mill


def test_small_hole_without_drill_stays_a_drilling_op():
    spec = _spec([{"id": "H6", "type": "hole", "center_x": 10, "center_y": 10, "diameter": 6, "through_all": True}])
    plan, pay = _payload(spec)
    names = [o["name"] for o in pay["fusion_sop_operations"]]
    assert "06B_Boren_D6p0" in names and not any("Kamer" in n for n in names)
    assert any("Boren Ø6" in w for w in plan.warnings)  # placeholder drill is flagged
