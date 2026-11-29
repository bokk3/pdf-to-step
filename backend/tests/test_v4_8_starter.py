"""Starter verification tests for v4.8 5-Axis Accessibility & Multi-Machine Quoting v2."""

import math
from pathlib import Path

from app.schemas.dual_input import StepFaceSummary, StepGeometryInventory
from app.schemas.multi_setup_5ax import (
    KinematicConfig,
    MachineClass,
    MultiMachineQuoteRequest,
    RecommendedMachineRoute,
    SetupQuoteInput,
)
from app.services.cam_5ax.accessibility import analyze_5ax_accessibility, vector_to_trunnion_ac
from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote, load_quoting_rates


def test_vector_to_trunnion_ac_and_limits():
    kin = KinematicConfig(a_min_deg=-110.0, a_max_deg=110.0)

    # +Z vertical
    a, c, spa, spb, spc, ok = vector_to_trunnion_ac((0.0, 0.0, 1.0), kin)
    assert a == 0.0 and c == 0.0 and spa == 0.0 and ok is True

    # 45 deg tilted towards -Y (front) -> A=45, C=0
    a, c, spa, spb, spc, ok = vector_to_trunnion_ac((0.0, -math.sqrt(0.5), math.sqrt(0.5)), kin)
    assert abs(a - 45.0) < 0.05 and abs(c - 0.0) < 0.05 and ok is True

    # +X side -> A=90, C=90
    a, c, spa, spb, spc, ok = vector_to_trunnion_ac((1.0, 0.0, 0.0), kin)
    assert abs(a - 90.0) < 0.05 and abs(c - 90.0) < 0.05 and ok is True

    # -Z bottom -> A=180 exceeds [-110, 110] -> requires reclamp Op 2!
    a, c, spa, spb, spc, ok = vector_to_trunnion_ac((0.0, 0.0, -1.0), kin)
    assert abs(a - 180.0) < 0.05 and ok is False


def test_accessibility_3plus2_block_vs_sculpted_wheel():
    # Case 1: 3+2 bracket with +Z top, +X side hole, 30 deg tilted face, and -Z bottom
    bracket = StepGeometryInventory(
        bbox_min=(0, 0, 0),
        bbox_max=(120, 80, 50),
        volume_mm3=380_000.0,
        surface_area_mm2=42_000.0,
        rotational_hint=False,
        faces=[
            StepFaceSummary(face_index=0, surface_type="plane", area_mm2=9600, centroid=(60, 40, 50), normal=(0, 0, 1)),
            StepFaceSummary(face_index=1, surface_type="plane", area_mm2=9600, centroid=(60, 40, 0), normal=(0, 0, -1)),
            StepFaceSummary(face_index=2, surface_type="cylinder", area_mm2=600, centroid=(120, 40, 25), axis=(1, 0, 0), diameter_mm=10, is_internal=True),
            StepFaceSummary(face_index=3, surface_type="plane", area_mm2=2500, centroid=(60, 10, 40), normal=(0, -0.5, 0.866025)),
        ],
    )
    rep_b = analyze_5ax_accessibility("job_bracket", bracket)
    assert rep_b.recommended_route == RecommendedMachineRoute.THREE_PLUS_TWO
    assert rep_b.requires_5ax_simultaneous is False
    assert rep_b.setup_count_5ax == 2  # Op 1 covers +Z, +X, 30deg; Op 2 reclamps for -Z bottom
    assert rep_b.setup_count_3ax == 4  # 3-axis needs 4 separate setups

    # Case 2: Forged car wheel (rotational + sculpted b-spline spokes)
    wheel = StepGeometryInventory(
        bbox_min=(-240, -240, 0),
        bbox_max=(240, 240, 215),
        volume_mm3=4_200_000.0,
        surface_area_mm2=650_000.0,
        rotational_surface_ratio=0.58,
        rotational_hint=True,
        faces=[
            StepFaceSummary(face_index=1, surface_type="plane", area_mm2=14000, centroid=(0, 0, 0), normal=(0, 0, 1)),
            StepFaceSummary(face_index=2, surface_type="cylinder", area_mm2=5200, centroid=(0, 0, 12), axis=(0, 0, 1), diameter_mm=66.6, is_internal=True),
            StepFaceSummary(face_index=10, surface_type="bspline", area_mm2=4500, centroid=(120, 0, 80), normal=(0.3, 0.4, 0.86)),
            StepFaceSummary(face_index=11, surface_type="bspline", area_mm2=4500, centroid=(-120, 0, 80), normal=(-0.3, 0.4, 0.86)),
        ],
    )
    rep_w = analyze_5ax_accessibility("job_wheel", wheel, dfm_undercut_face_indices=[10, 11])
    assert rep_w.recommended_route == RecommendedMachineRoute.LATHE_PLUS_5AX
    assert rep_w.requires_5ax_simultaneous is True
    assert rep_w.simultaneous_5ax_face_indices == [10, 11]


def test_multi_machine_quoting_v2_lathe_plus_5ax_and_cam_override():
    rates_path = Path(__file__).resolve().parents[2] / "data/quoting_rates_v2.json"
    rates = load_quoting_rates(rates_path)

    # Op 1 Lathe (removes 1800 cm3 from forging) + Op 2 5-Ax Mill (removes 1400 cm3 for spokes)
    req_est = MultiMachineQuoteRequest(
        job_id="job_wheel_quote",
        material="AlSi1MgMn (6061-T6)",
        raw_stock_volume_cm3=7400.0,
        finished_part_volume_cm3=4200.0,
        critical_qc_features=8,
        setups=[
            SetupQuoteInput(
                setup_index=1,
                name="Op 1 Turning (Rim Barrel & Centerbore)",
                machine_class=MachineClass.LATHE_2AX,
                removed_volume_cm3=1800.0,
                finished_surface_cm2=2200.0,
                tool_count=5,
                complexity_mode="prismatic_2_5d",
            ),
            SetupQuoteInput(
                setup_index=2,
                name="Op 2 5-Axis Milling (Spokes & 5x112 PCD)",
                machine_class=MachineClass.MILL_5AX,
                removed_volume_cm3=1400.0,
                finished_surface_cm2=4300.0,
                tool_count=7,
                complexity_mode="simultaneous_5ax",
            ),
        ],
    )
    res_est = calculate_multi_machine_quote(req_est, rates=rates)
    assert res_est.source == "mrr_estimated"
    assert res_est.matched_material_key == "aluminum"
    assert res_est.raw_weight_kg == round(7.4 * 2.70, 3)
    assert res_est.chip_weight_kg > 0
    assert len(res_est.setup_lines) == 2
    assert len(res_est.quantity_breaks) == 6
    # Unit price MUST strictly decrease as batch size grows (amortized setup/programming)
    prices = [qb.unit_price_eur for qb in res_est.quantity_breaks]
    assert prices == sorted(prices, reverse=True) and prices[0] > prices[-1]

    # Now supply CAM-verified cycle times from Fusion Bridge -> flips source to cam_verified
    req_cam = req_est.model_copy(
        update={
            "setups": [
                req_est.setups[0].model_copy(update={"cam_verified_cycle_sec": 1800.0}),
                req_est.setups[1].model_copy(update={"cam_verified_cycle_sec": 4200.0}),
            ]
        }
    )
    res_cam = calculate_multi_machine_quote(req_cam, rates=rates)
    assert res_cam.source == "cam_verified"
    assert all(s.cycle_time_source == "cam_verified" for s in res_cam.setup_lines)
