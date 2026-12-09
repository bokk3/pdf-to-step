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
    # v6.1: finishes are a pocket clearing of the floor with a wall pass - a closed contour2d on a floor loop was
    # machined on the wrong side of the loop by Fusion (into the island / around the outside of the pocket)
    assert isl_f["strategy"] == "pocket2d" and isl_f["selectors"][0]["kind"] == "pocket_floor"
    assert isl_f["parameters"]["finishWalls"] and isl_f["parameters"]["stockToLeave_mm"] == 0.0
    x, y = isl_r["selectors"][0]["pt"]
    assert not (20 <= x <= 100 and 20 <= y <= 60) and 0 < x < 120 and 0 < y < 80
    # the contour pocket is a pocket (step 5) with a point inside the C
    assert ops["05A_Kamer_Ruw_C1"]["selectors"][0]["kind"] == "pocket_floor"
    c_f = ops["05B_Kamer_Na_C1"]
    assert c_f["strategy"] == "pocket2d" and c_f["selectors"][0]["kind"] == "pocket_floor"
    assert c_f["parameters"]["finishWalls"]
    # no finish anywhere selects a floor loop as a closed contour any more
    assert not any(s.get("kind") in ("floor_outer_loop", "floor_inner_loops")
                   for o in ops.values() for s in o.get("selectors", []))
    # Ø32H7 without a reamer / drill: milled as a bore (pocket2d rough + contour finish), not a placeholder drill
    assert ops["05A_Kamer_Ruw_B1"]["strategy"] == "pocket2d"
    assert not any("D32" in n for n in ops)
    # M8: tap drill 6.8, countersink with the chamfer mill, tap T12 (never the M10 tap)
    assert ops["06D_Tappen_M8x1p25"]["tool"]["tool_id"] == "T12"
    csk = next(o for n, o in ops.items() if n.startswith("06E_Verzinken_D8p5"))
    # depth from the top of the Ø6.8 bore cylinder (below the modelled cone): 3.4, not the 4.25 from the surface
    assert abs(csk["heights"]["bottom_mm"] + 3.4) < 1e-6
    holes = ops["06B_Boren_D6p75"]["selectors"][0]
    assert holes["kind"] == "holes" and holes["items"][0]["d"] == 6.8
    assert ops["06A_Centreren_Alle_Gaten"]["tool"]["tool_id"] == "T11"  # the spot drill, not the chamfer mill


def test_small_hole_without_drill_stays_a_drilling_op():
    spec = _spec([{"id": "H6", "type": "hole", "center_x": 10, "center_y": 10, "diameter": 6, "through_all": True}])
    plan, pay = _payload(spec)
    names = [o["name"] for o in pay["fusion_sop_operations"]]
    assert "06B_Boren_D6p0" in names and not any("Kamer" in n for n in names)
    assert any("Boren Ø6" in w for w in plan.warnings)  # placeholder drill is flagged


def test_heidenhain_gets_contour_programming_not_wear():
    """'wear' posts the centre path with RL; a TNC adds the table radius again -> contour a radius off."""
    spec = _spec([ISLAND])
    plan = compile_sop_execution_plan("j", spec, SOPRecipe(sop_id="t", name="t"), TOOLS, setup_index=1)
    base = translate_sop_to_fusion(plan)
    hh = enrich_fusion_payload(base, spec, LIB, dialect="heidenhain_klartext")
    iso = enrich_fusion_payload(base, spec, LIB, dialect="fanuc")
    comp = lambda p: {o["name"]: (o.get("parameters") or {}).get("compensationType")  # noqa: E731
                      for o in p["fusion_sop_operations"]}
    assert "wear" in comp(iso).values()
    assert "wear" not in comp(hh).values() and "control" in comp(hh).values()
    # the per-pocket finishes stay computer-compensated (no room for a compensation lead-in)
    assert all(v != "control" for k, v in comp(hh).items() if k.startswith("05B"))


def test_step_cut_finish_stays_on_the_floor():
    """An open wall chain was machined on the wrong side (NULPUNT lost a tool width of its raised band)."""
    spec = _spec([{"id": "S1", "type": "step_cut", "x_min": 80, "x_max": 125, "y_min": -5, "y_max": 85, "depth": 5}])
    _, pay = _payload(spec)
    fin = [o for o in pay["fusion_sop_operations"] if o.get("sub_phase") in ("contour_finish", "pocket_finish")]
    assert fin, [o["name"] for o in pay["fusion_sop_operations"]]
    for o in fin:
        assert o["strategy"] == "pocket2d" and o["selectors"][0]["kind"] == "pocket_floor"
        x, y = o["selectors"][0]["pt"]
        assert 80 < x < 120 and 0 < y < 80


def test_blind_and_through_holes_carry_their_depth_mode():
    """v6.2: the add-in drills blind holes to the modelled point (no 1 mm breakthrough) - it needs to know."""
    from app.schemas.part_spec import PartSpec
    from app.services.cam_sop.fusion_geometry import enrich_fusion_payload

    spec = PartSpec.model_validate({
        "part_name": "holes", "material": "EN AW-6082", "stock": {"length_x": 60, "width_y": 40, "thickness_z": 20},
        "features": [
            {"type": "hole", "id": "blind", "center_x": 15, "center_y": 20, "diameter": 6, "depth": 10},
            {"type": "hole", "id": "thru", "center_x": 45, "center_y": 20, "diameter": 6, "through_all": True},
        ]})
    ops = [{"name": "06B_Boren_blind", "sub_phase": "hole_drill", "feature_ids": ["blind"], "tool": {"diameter_mm": 6}},
           {"name": "06B_Boren_thru", "sub_phase": "hole_drill", "feature_ids": ["thru"], "tool": {"diameter_mm": 6}},
           {"name": "06B_Boren_both", "sub_phase": "hole_drill", "feature_ids": ["blind", "thru"], "tool": {"diameter_mm": 6}}]
    out = enrich_fusion_payload({"fusion_sop_operations": ops}, spec.model_dump(mode="json"), {"data": []})
    modes = {o["name"]: o.get("hole_depth_mode") for o in out["fusion_sop_operations"]}
    assert modes == {"06B_Boren_blind": "blind", "06B_Boren_thru": "through", "06B_Boren_both": "mixed"}
