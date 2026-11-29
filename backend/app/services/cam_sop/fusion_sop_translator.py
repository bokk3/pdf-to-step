"""Translate a backend-agnostic `SOPExecutionPlan` into Fusion 360 `adsk.cam` payload (v5.5)."""

from __future__ import annotations

from typing import Any

from app.schemas.cam_sop import SOPExecutionPlan


# SOP cutter_comp -> Fusion compensationType
FUSION_COMPENSATION = {"wear": "wear", "in_control": "control", "computer": "computer"}


def translate_sop_to_fusion(plan: SOPExecutionPlan) -> dict[str, Any]:
    """Convert `SOPExecutionPlan` into ordered Fusion 360 `adsk.cam` strategy specs."""
    fusion_ops: list[dict[str, Any]] = []

    for op in plan.operations:
        base = {
            "op_index": op.op_index,
            "sop_step": op.sop_step,
            "sub_phase": op.sub_phase,
            "name": op.op_name,
            "feature_ids": op.feature_ids,
            "tool": {
                "tool_number": op.tool_number,
                "tool_id": op.tool_id,
                "diameter_mm": op.tool_diameter_mm,
                "rpm": op.rpm,
                "feed_cutting_mm_min": op.feed_mm_min,
                "feed_plunge_mm_min": op.plunge_feed_mm_min,
            },
            "heights": {
                "top_mm": op.z_top_mm,
                "bottom_mm": op.z_bottom_mm,
            },
        }

        if op.sub_phase == "face_one_way":
            fusion_ops.append(
                {
                    **base,
                    "strategy": "face",
                    "parameters": {
                        "passDirection": "oneWay",
                        "direction": "climb" if op.params.get("direction") == "one_way_climb" else "conventional",
                        "maximumStepdown_mm": op.stepdown_mm,
                        "stepover_ratio": float(op.params.get("stepover_ratio", 0.70)),
                        "passExtension_mm": float(op.params.get("overtravel_mm", 5.0)),
                    },
                }
            )
        elif op.sub_phase in ("perimeter_rough", "perimeter_finish", "contour_rough", "contour_finish"):
            is_finish = op.sub_phase.endswith("_finish")
            fusion_ops.append(
                {
                    **base,
                    "strategy": "contour2d",
                    "parameters": {
                        "stockToLeave_mm": op.radial_stock_mm,
                        "verticalStockToLeave_mm": op.axial_stock_mm,
                        "compensationType": FUSION_COMPENSATION.get(op.params.get("cutter_comp", "wear"), "wear")
                        if is_finish else "computer",
                        "maximumRoughingStepdown_mm": op.stepdown_mm,
                        "doSpringPass": bool(op.params.get("spring_pass", False)),
                        "leadInRadius_mm": float(op.params.get("lead_in_arc_mm", 3.0)),
                    },
                }
            )
        elif op.sub_phase == "pocket_rough":
            strat = "adaptive2d" if op.params.get("strategy", "adaptive") == "adaptive" else "pocket2d"
            fusion_ops.append(
                {
                    **base,
                    "strategy": strat,
                    "parameters": {
                        "stockToLeave_mm": op.radial_stock_mm,
                        "verticalStockToLeave_mm": op.axial_stock_mm,
                        "rampType": "helix" if op.params.get("entry_mode") == "helical_ramp" else "zigZag",
                        "optimalLoad_mm": float(op.params.get("optimal_load_mm", op.tool_diameter_mm * 0.22)),
                        "maximumRoughingStepdown_mm": op.stepdown_mm,
                    },
                }
            )
        elif op.sub_phase == "pocket_finish":
            fusion_ops.append(
                {
                    **base,
                    "strategy": "pocket2d",
                    "parameters": {
                        "stockToLeave_mm": 0.0,
                        "verticalStockToLeave_mm": 0.0,
                        "compensationType": "wear",
                        "finishWallPass": True,
                    },
                }
            )
        elif op.sub_phase in ("hole_spot", "hole_drill", "hole_peck_drill", "hole_ream", "hole_countersink", "hole_tap"):
            cycle_map = {
                "hole_spot": "drilling",
                "hole_drill": "drilling",
                "hole_peck_drill": "deep-drilling",
                "hole_ream": "reaming",
                "hole_countersink": "drilling",
                "hole_tap": "tapping",
            }
            fusion_ops.append(
                {
                    **base,
                    "strategy": "drill",
                    "parameters": {
                        "cycleType": cycle_map[op.sub_phase],
                        "peckDepth_mm": float(op.params.get("peck_depth_mm", op.stepdown_mm)),
                        "pitch_mm": op.params.get("pitch_mm"),
                        "thread_spec": op.params.get("thread_spec"),
                    },
                }
            )
        elif op.sub_phase == "chamfer_all":
            fusion_ops.append(
                {
                    **base,
                    "strategy": "chamfer2d",
                    "parameters": {
                        "chamferWidth_mm": float(op.params.get("chamfer_width_mm", 0.4)),
                        "chamferTipOffset_mm": float(op.params.get("tip_offset_mm", 1.5)),
                        "chamferClearance_mm": float(op.params.get("wall_clearance_mm", 0.5)),
                        "skipExistingFillets": bool(op.params.get("skip_existing_fillets", True)),
                    },
                }
            )

    return {
        "mode": "sop_7step",
        "sop_id": plan.sop_id,
        "setup_index": plan.setup_index,
        "clamp_bite_mm": plan.clamp_bite_mm,
        "fusion_sop_operations": fusion_ops,
        "warnings": plan.warnings,
    }
