"""Translate a backend-agnostic `SOPExecutionPlan` into a FreeCAD 1.1 worker manifest (v5.5)."""

from __future__ import annotations

import math
from typing import Any

from app.schemas.cam_sop import SOPExecutionPlan, SOPOperation


def _build_custom_tap_gcode(op: SOPOperation, dialect: str) -> list[str]:
    """Generate native rigid-tapping block injected via `Path.Op.Custom` in FreeCAD."""
    pitch = float(op.params.get("pitch_mm", 1.25))
    depth = abs(op.z_bottom_mm)
    holes = op.params.get("holes", [])

    if dialect == "heidenhain_klartext":
        lines = [
            f"; SOP 06D RIGID TAPPING {op.params.get('thread_spec', '')} P={pitch:g}",
            f"TOOL CALL {op.tool_number} Z S{op.rpm}",
            "CYCL DEF 207 DRAADSN. GS NIEUW ~",
            "    Q200=+2.000 ;VEILIGHEIDSAFSTAND ~",
            f"    Q201=-{depth:.3f} ;SCHROEFDRAADDIEPTE ~",
            f"    Q239=+{pitch:.3f} ;SPOED ~",
            "    Q203=+0.000 ;OPPERVLAKTECOORDINAAT ~",
            "    Q204=+50.000 ;2E VEILIGHEIDSAFSTAND",
        ]
        for h in holes:
            cx = float(h.get("center_x", 0.0))
            cy = float(h.get("center_y", 0.0))
            lines.append(f"L X{cx:+.3f} Y{cy:+.3f} R0 FMAX M99")
        lines.append("L Z+50.000 R0 FMAX")
        return lines

    # ISO G-code (Fanuc / Haas M29 + G84)
    lines = [
        f"(SOP 06D RIGID TAPPING {op.params.get('thread_spec', '')} P={pitch:g})",
        f"T{op.tool_number:02d} M06",
        f"S{op.rpm} M03",
        f"G00 G43 H{op.tool_number:02d} Z50.000 M08",
        f"M29 S{op.rpm}",
    ]
    for idx, h in enumerate(holes):
        cx = float(h.get("center_x", 0.0))
        cy = float(h.get("center_y", 0.0))
        if idx == 0:
            lines.append(f"G98 G84 X{cx:.3f} Y{cy:.3f} Z-{depth:.3f} R2.000 F{op.feed_mm_min:.1f}")
        else:
            lines.append(f"X{cx:.3f} Y{cy:.3f}")
    lines.append("G80")
    lines.append("G00 Z50.000 M09")
    return lines


def translate_sop_to_freecad(
    plan: SOPExecutionPlan,
    dialect: str = "heidenhain_klartext",
) -> dict[str, Any]:
    """Convert `SOPExecutionPlan` into `freecad_cam_worker.py` `mode='sop_7step'` payload."""
    fc_ops: list[dict[str, Any]] = []

    for op in plan.operations:
        base = {
            "op_index": op.op_index,
            "sop_step": op.sop_step,
            "sub_phase": op.sub_phase,
            "op_name": op.op_name,
            "feature_ids": op.feature_ids,
            "tool_controller": {
                "key": f"T{op.tool_number:02d}_S{op.rpm}_F{int(op.feed_mm_min)}",
                "tool_number": op.tool_number,
                "tool_id": op.tool_id,
                "diameter_mm": op.tool_diameter_mm,
                "rpm": op.rpm,
                "horiz_feed_mm_min": op.feed_mm_min,
                "vert_feed_mm_min": op.plunge_feed_mm_min,
            },
            "start_depth_mm": op.z_top_mm,
            "final_depth_mm": op.z_bottom_mm,
            "step_down_mm": op.stepdown_mm,
        }

        if op.sub_phase == "face_one_way":
            fc_ops.append(
                {
                    **base,
                    "fc_op_type": "Path.Op.MillFace",
                    "properties": {
                        "Pattern": "Line",
                        "CutMode": "Climb" if op.params.get("direction") == "one_way_climb" else "Conventional",
                        "BoundaryShape": "Boundbox",
                        "StepOver": int(round(float(op.params.get("stepover_ratio", 0.7)) * 100)),
                        "PassExtension": float(op.params.get("overtravel_mm", 5.0)),
                        "AxialStockToLeave": op.axial_stock_mm,
                    },
                }
            )
        elif op.sub_phase in ("perimeter_rough", "perimeter_finish", "contour_rough", "contour_finish"):
            is_finish = op.sub_phase.endswith("_finish")
            final_z = round(op.z_bottom_mm + op.axial_stock_mm, 3) if op.axial_stock_mm > 0 else op.z_bottom_mm
            fc_ops.append(
                {
                    **base,
                    "final_depth_mm": final_z,
                    "fc_op_type": "Path.Op.Profile",
                    "properties": {
                        "Side": "Outside",
                        "Direction": "CW",
                        "ExtraOffset": op.radial_stock_mm,
                        "AxialStockToLeave": op.axial_stock_mm,
                        "UseComp": is_finish and op.params.get("cutter_comp") == "wear",
                        "SpringPass": bool(op.params.get("spring_pass", False)),
                        "LeadInOutArcMm": float(op.params.get("lead_in_arc_mm", 3.0)),
                    },
                }
            )
        elif op.sub_phase == "pocket_rough":
            strategy = op.params.get("strategy", "adaptive")
            final_z = round(op.z_bottom_mm + op.axial_stock_mm, 3) if op.axial_stock_mm > 0 else op.z_bottom_mm
            fc_ops.append(
                {
                    **base,
                    "final_depth_mm": final_z,
                    "fc_op_type": "Path.Op.Adaptive" if strategy == "adaptive" else "Path.Op.PocketShape",
                    "properties": {
                        "StockToLeave": op.radial_stock_mm,
                        "AxialStockToLeave": op.axial_stock_mm,
                        "HelixRamp": op.params.get("entry_mode") == "helical_ramp",
                        "StepOver": 22,
                    },
                }
            )
        elif op.sub_phase == "pocket_finish":
            final_z = round(op.z_bottom_mm + op.axial_stock_mm, 3) if op.axial_stock_mm > 0 else op.z_bottom_mm
            fc_ops.append(
                {
                    **base,
                    "final_depth_mm": final_z,
                    "fc_op_type": "Path.Op.PocketShape",
                    "properties": {
                        "ExtraOffset": op.radial_stock_mm,
                        "AxialStockToLeave": op.axial_stock_mm,
                        "UseComp": op.radial_stock_mm == 0.0,
                        "FinishWallPass": True,
                    },
                }
            )
        elif op.sub_phase in ("hole_spot", "hole_drill", "hole_peck_drill", "hole_ream", "hole_countersink"):
            holes = op.params.get("holes") or []
            all_through = bool(holes) and all(bool(h.get("through_all")) for h in holes)
            point_angle = float(op.params.get("point_angle_deg", 118.0))
            drill_tip_offset_mm = 0.0
            if op.sub_phase in ("hole_drill", "hole_peck_drill") and not all_through:
                half_rad = math.radians(max(60.0, min(170.0, point_angle)) / 2.0)
                drill_tip_offset_mm = round((op.tool_diameter_mm / 2.0) / math.tan(half_rad), 3)
            final_z = round(op.z_bottom_mm - drill_tip_offset_mm, 3)
            fc_ops.append(
                {
                    **base,
                    "final_depth_mm": final_z,
                    "fc_op_type": "Path.Op.Drilling",
                    "properties": {
                        "PeckEnabled": op.sub_phase == "hole_peck_drill",
                        "PeckDepth": float(op.params.get("peck_depth_mm", op.stepdown_mm)),
                        "RetractHeight": 2.0,
                        "DrillTipOffsetMm": drill_tip_offset_mm,
                        "AddTipLength": False,  # tip offset is baked directly into final_depth_mm
                    },
                }
            )
        elif op.sub_phase == "hole_tap":
            fc_ops.append(
                {
                    **base,
                    "fc_op_type": "Path.Op.Custom",
                    "properties": {
                        "CustomGCodeLines": _build_custom_tap_gcode(op, dialect=dialect),
                    },
                }
            )
        elif op.sub_phase == "chamfer_all":
            fc_ops.append(
                {
                    **base,
                    "fc_op_type": "Path.Op.Deburr",
                    "properties": {
                        "Width": float(op.params.get("chamfer_width_mm", 0.4)),
                        "ExtraDepth": float(op.params.get("tip_offset_mm", 1.5)),
                        "WallClearanceMm": float(op.params.get("wall_clearance_mm", 0.5)),
                        "SkipFillets": bool(op.params.get("skip_existing_fillets", True)),
                    },
                }
            )

    return {
        "mode": "sop_7step",
        "sop_id": plan.sop_id,
        "setup_index": plan.setup_index,
        "dialect": dialect,
        "sop_operations": fc_ops,
        "warnings": plan.warnings,
    }
