"""Starter verification tests for v5.5 7-Step CAM SOP Compiler & FreeCAD/Fusion Translators."""

from pathlib import Path

from app.services.cam_sop.freecad_sop_translator import translate_sop_to_freecad
from app.services.cam_sop.fusion_sop_translator import translate_sop_to_fusion
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan, load_sop_recipe

SOPS_DIR = Path(__file__).resolve().parents[2] / "data/cam_sops"

SAMPLE_TOOLS = [
    {"tool_number": 1, "id": "FM50", "type": "facemill", "diameter_mm": 50.0, "default_rpm": 4500, "default_feed_mm_min": 1800, "default_plunge_mm_min": 400},
    {"tool_number": 2, "id": "EM12", "type": "endmill", "diameter_mm": 12.0, "default_rpm": 9000, "default_feed_mm_min": 1600, "default_plunge_mm_min": 400},
    {"tool_number": 3, "id": "EM10", "type": "endmill", "diameter_mm": 10.0, "default_rpm": 10000, "default_feed_mm_min": 1500, "default_plunge_mm_min": 350},
    {"tool_number": 4, "id": "EM8", "type": "endmill", "diameter_mm": 8.0, "default_rpm": 11500, "default_feed_mm_min": 1300, "default_plunge_mm_min": 300},
    {"tool_number": 10, "id": "SPOT10", "type": "spot_drill", "diameter_mm": 10.0, "default_rpm": 5000, "default_feed_mm_min": 400, "default_plunge_mm_min": 350},
    {"tool_number": 11, "id": "DR6p8", "type": "drill", "diameter_mm": 6.75, "default_rpm": 5600, "default_feed_mm_min": 650, "default_plunge_mm_min": 650},
    {"tool_number": 12, "id": "DR9p8", "type": "drill", "diameter_mm": 9.8, "default_rpm": 4200, "default_feed_mm_min": 550, "default_plunge_mm_min": 550},
    {"tool_number": 13, "id": "RM10", "type": "reamer", "diameter_mm": 10.0, "default_rpm": 1800, "default_feed_mm_min": 250, "default_plunge_mm_min": 250},
    {"tool_number": 14, "id": "TAP_M8", "type": "tap", "thread_spec": "M8", "diameter_mm": 8.0, "default_rpm": 600, "default_feed_mm_min": 750, "default_plunge_mm_min": 750},
    {"tool_number": 15, "id": "CH10_90", "type": "chamfer", "diameter_mm": 10.0, "default_rpm": 8000, "default_feed_mm_min": 1000, "default_plunge_mm_min": 300},
]

SAMPLE_PART_SPEC = {
    "part_name": "Montageplaat_SOP_Test",
    "material": "AlMgSi1 (6082-T6)",
    "stock": {"length_x": 200.0, "width_y": 100.0, "thickness_z": 20.0},
    "features": [
        {"id": "step_1", "type": "step_cut", "depth": 6.0},
        {"id": "pkt_1", "type": "pocket_rect", "length_x": 100.0, "width_y": 50.0, "depth": 8.0, "corner_radius": 6.0},
        {"id": "h_m8_1", "type": "hole", "center_x": 15.0, "center_y": 15.0, "diameter": 8.0, "depth": 18.0, "thread": "M8"},
        {"id": "h_m8_2", "type": "hole", "center_x": 185.0, "center_y": 15.0, "diameter": 8.0, "depth": 18.0, "thread": "M8"},
        {"id": "h_h7_1", "type": "hole", "center_x": 100.0, "center_y": 85.0, "diameter": 10.0, "through_all": True, "tolerance": "H7"},
    ],
    "edge_treatments": [{"id": "edge_1", "type": "chamfer", "size": 0.5}],
}


def test_full_7_step_sop_order_and_safety_rules():
    recipe = load_sop_recipe("standard_milling_alu_v1", sops_dir=SOPS_DIR)
    plan = compile_sop_execution_plan(
        job_id="job_sop_1",
        part_spec=SAMPLE_PART_SPEC,
        recipe=recipe,
        tools=SAMPLE_TOOLS,
        setup_index=1,
        clamp_bite_mm=4.0,
    )

    # Strict monotonic 1..7 SOP order covering all 7 steps
    steps_present = [op.sop_step for op in plan.operations]
    assert steps_present == sorted(steps_present)
    assert set(steps_present) == {1, 2, 3, 4, 5, 6, 7}

    by_phase = {op.sub_phase: op for op in plan.operations}

    # Step 1: One-way climb facing Z+1.0 -> Z0.0
    op1 = by_phase["face_one_way"]
    assert op1.z_top_mm == 1.0 and op1.z_bottom_mm == 0.0
    assert op1.params["direction"] == "one_way_climb"

    # Step 2 & 3: Perimeter rough (+0.2) -> finish (0.0, slower feed) respecting 4mm clamp + 2mm margin -> Z-14.0
    op2 = by_phase["perimeter_rough"]
    op3 = by_phase["perimeter_finish"]
    assert op2.radial_stock_mm == 0.2 and op3.radial_stock_mm == 0.0
    assert op2.z_bottom_mm == -14.0 and op3.z_bottom_mm == -14.0
    assert op3.feed_mm_min < op2.feed_mm_min
    assert op3.params["cutter_comp"] == "wear"

    # Step 4: Contours rough (+0.2) -> finish (0.0, slower feed)
    op4a = by_phase["contour_rough"]
    op4b = by_phase["contour_finish"]
    assert op4a.radial_stock_mm == 0.2 and op4b.radial_stock_mm == 0.0
    assert op4b.feed_mm_min < op4a.feed_mm_min

    # Step 5: Pockets rough (+0.2 radial, +0.15 axial) -> finish (0.0, D_finish <= 1.6 * R6 = 9.6 mm -> picks Ø8!)
    op5a = by_phase["pocket_rough"]
    op5b = by_phase["pocket_finish"]
    assert op5a.radial_stock_mm == 0.2 and op5a.axial_stock_mm == 0.15
    assert op5b.radial_stock_mm == 0.0 and op5b.tool_diameter_mm <= 9.6
    assert op5b.tool_diameter_mm == 8.0

    # Step 6: Spot drill ALL 3 holes -> drill Ø6.75 & Ø9.8 -> ream Ø10 -> tap M8x1.25 (F = 600*1.25 = 750)
    assert len(by_phase["hole_spot"].feature_ids) == 3
    assert "hole_ream" in by_phase and by_phase["hole_ream"].tool_diameter_mm == 10.0
    op_tap = by_phase["hole_tap"]
    assert op_tap.params["pitch_mm"] == 1.25 and op_tap.feed_mm_min == 750.0

    # Step 7: Chamfer all with mandatory tip_offset >= 1.2 mm and wall_clearance
    op7 = by_phase["chamfer_all"]
    assert op7.params["chamfer_width_mm"] == 0.5
    assert op7.params["tip_offset_mm"] == 1.5
    assert op7.params["wall_clearance_mm"] == 0.5


def test_freecad_and_fusion_sop_translators():
    recipe = load_sop_recipe("standard_milling_steel_v1", sops_dir=SOPS_DIR)
    plan = compile_sop_execution_plan("job_sop_steel", SAMPLE_PART_SPEC, recipe, SAMPLE_TOOLS)

    # FreeCAD translation (Heidenhain dialect -> Path.Op.Custom injects CYCL DEF 207!)
    fc_hh = translate_sop_to_freecad(plan, dialect="heidenhain_klartext")
    assert fc_hh["mode"] == "sop_7step"
    fc_ops = fc_hh["sop_operations"]
    assert fc_ops[0]["fc_op_type"] == "Path.Op.MillFace"
    assert fc_ops[0]["properties"]["Pattern"] == "Line"
    tap_ops = [o for o in fc_ops if o["sub_phase"] == "hole_tap"]
    assert len(tap_ops) == 1 and tap_ops[0]["fc_op_type"] == "Path.Op.Custom"
    assert any("CYCL DEF 207" in ln for ln in tap_ops[0]["properties"]["CustomGCodeLines"])
    assert fc_ops[-1]["fc_op_type"] == "Path.Op.Deburr"

    # FreeCAD translation (ISO dialect -> M29 + G84)
    fc_iso = translate_sop_to_freecad(plan, dialect="iso_gcode")
    tap_iso = next(o for o in fc_iso["sop_operations"] if o["sub_phase"] == "hole_tap")
    assert any("G98 G84" in ln for ln in tap_iso["properties"]["CustomGCodeLines"])

    # Fusion translation
    f360 = translate_sop_to_fusion(plan)
    assert f360["mode"] == "sop_7step"
    f_ops = f360["fusion_sop_operations"]
    assert f_ops[0]["strategy"] == "face" and f_ops[0]["parameters"]["passDirection"] == "oneWay"
    perim_fin = next(o for o in f_ops if o["sub_phase"] == "perimeter_finish")
    assert perim_fin["parameters"]["doSpringPass"] is True  # Steel SOP enables spring pass
    assert f_ops[-1]["strategy"] == "chamfer2d"
    assert f_ops[-1]["parameters"]["chamferTipOffset_mm"] == 1.5
