"""Deterministic Multi-Setup Linked CAM Planner & Quote Request Builder (SPEC_V4_8 §4.1).

Chains sequential Fusion 360 setups:
- Pattern A (Rotational / Wheel / Flange): Op 1 Turning (chuck) -> Op 2 5-Axis / 3-Axis Milling
  with `stock_from_preceding_setup = True` and active fixture body (`softjaws.step` / `chuck_fixture.step`).
- Pattern B (Multi-sided Prismatic / 6-Sided Block): Op 1 Milling (3+2 / 3-Ax vise) ->
  Op 2 Softjaw Milling (`stock_from_preceding_setup = True`, `softjaws.step`).
"""

from __future__ import annotations

import math
from typing import Any

from app.schemas.dual_input import StepGeometryInventory
from app.schemas.multi_setup_5ax import (
    AccessibilityReport,
    LinkedSetupSpec,
    MachineClass,
    MultiMachineQuoteRequest,
    MultiSetupPlan,
    RecommendedMachineRoute,
    SetupQuoteInput,
)


def build_multi_setup_plan(
    *,
    job_id: str,
    part_name: str,
    material: str,
    accessibility: AccessibilityReport,
    has_softjaws: bool = False,
    dfm_3d: dict[str, Any] | None = None,
    prefer_turnmill_cy: bool = False,
) -> MultiSetupPlan:
    """Build a deterministic `MultiSetupPlan` with linked rest-stock & fixtures."""
    route = accessibility.recommended_route
    oris = list(accessibility.orientations)
    setups: list[LinkedSetupSpec] = []
    review_reasons: list[str] = []

    if accessibility.requires_5ax_simultaneous:
        review_reasons.append(
            f"{len(accessibility.simultaneous_5ax_face_indices)} vlak(ken) vereisen 5-assig simultaan — "
            "directe NC-export geblokkeerd totdat Fusion Machine Simulation is geverifieerd."
        )
    if accessibility.unreachable_face_indices:
        review_reasons.append(
            f"{len(accessibility.unreachable_face_indices)} vlak(ken) niet direct bereikbaar in standaard 3+2 — "
            "controleer speciaalgereedschap of extra opspanning."
        )

    dfm_findings = (dfm_3d or {}).get("findings") or []
    thin_walls = [
        f for f in dfm_findings
        if f.get("category") == "thin_wall" and (f.get("measured_value_mm") is None or float(f["measured_value_mm"]) < 2.0)
    ]
    if thin_walls:
        min_w = min(float(f.get("measured_value_mm") or 1.5) for f in thin_walls)
        review_reasons.append(f"Dunne wand gedetecteerd ({min_w:.2f} mm < 2,0 mm) — verifieer opspankracht & snijdiepte.")

    # Pattern A: Rotational / Wheel / Flange -> Op 1 Turning + Op 2 Milling (or integrated Turn-Mill)
    if route in (RecommendedMachineRoute.LATHE_PLUS_5AX, RecommendedMachineRoute.LATHE_PLUS_3AX) or accessibility.rotational_hint:
        if prefer_turnmill_cy and not accessibility.requires_5ax_simultaneous:
            setups.append(
                LinkedSetupSpec(
                    setup_index=1,
                    name="Op 1 Turn-Mill C/Y-As (Draaien + Frezen)",
                    process="turning",
                    machine_class=MachineClass.TURNMILL_CY,
                    stock_from_preceding_setup=False,
                    fixture_artifact="chuck_3jaw",
                    fusion_template_name="turn_od_id_standard.f3dhsm-template",
                    indexed_orientations=oris,
                    estimated_tool_count=8,
                    stock_removal_share=1.0,
                    complexity_mode="indexed_3plus2" if len(oris) > 1 else "prismatic_2_5d",
                )
            )
        else:
            setups.append(
                LinkedSetupSpec(
                    setup_index=1,
                    name="Op 1 Draaien (Buiten-/Binnencontour & Centergat)",
                    process="turning",
                    machine_class=MachineClass.LATHE_2AX,
                    stock_from_preceding_setup=False,
                    fixture_artifact="chuck_3jaw",
                    fusion_template_name="turn_od_id_standard.f3dhsm-template",
                    indexed_orientations=[],
                    estimated_tool_count=5,
                    stock_removal_share=0.55,
                    complexity_mode="prismatic_2_5d",
                )
            )
            is_5ax_op2 = route == RecommendedMachineRoute.LATHE_PLUS_5AX or accessibility.requires_5ax_simultaneous
            op2_process = (
                "milling_5ax"
                if accessibility.requires_5ax_simultaneous
                else "milling_3plus2"
                if is_5ax_op2
                else "milling_3ax"
            )
            op2_complexity = (
                "simultaneous_5ax"
                if accessibility.requires_5ax_simultaneous
                else "indexed_3plus2"
                if is_5ax_op2
                else "prismatic_2_5d"
            )
            setups.append(
                LinkedSetupSpec(
                    setup_index=2,
                    name=(
                        "Op 2 5-Assig Frezen (Spaken / 3+2 & Steekcirkel)"
                        if is_5ax_op2
                        else "Op 2 3-Assig Frezen (Steekcirkel & Sleuven)"
                    ),
                    process=op2_process,
                    machine_class=MachineClass.MILL_5AX if is_5ax_op2 else MachineClass.MILL_3AX,
                    stock_from_preceding_setup=True,
                    fixture_artifact="softjaws.step" if has_softjaws else "chuck_fixture.step",
                    fusion_template_name=(
                        "5ax_adaptive_steep_shallow.f3dhsm-template"
                        if is_5ax_op2
                        else "3ax_adaptive_standard.f3dhsm-template"
                    ),
                    indexed_orientations=oris,
                    estimated_tool_count=7 if is_5ax_op2 else 4,
                    stock_removal_share=0.45,
                    complexity_mode=op2_complexity,
                )
            )
            if is_5ax_op2 and not review_reasons:
                review_reasons.append(
                    "Multi-setup keten (Op 1 Draaien -> Op 2 5-Assig): controleer rest-stock en opspanmal in Fusion."
                )
    else:
        # Pattern B: Multi-sided prismatic / 3+2 / 5-axis simultaneous
        op1_oris = [o for o in oris if not o.requires_reclamp_setup]
        op2_oris = [o for o in oris if o.requires_reclamp_setup]
        needs_op2 = bool(op2_oris) or accessibility.setup_count_5ax >= 2 or has_softjaws

        is_5ax = route in (RecommendedMachineRoute.THREE_PLUS_TWO, RecommendedMachineRoute.FIVE_AXIS_SIMULTANEOUS)
        op1_proc = (
            "milling_5ax"
            if accessibility.requires_5ax_simultaneous
            else "milling_3plus2"
            if is_5ax
            else "milling_3ax"
        )
        op1_comp = (
            "simultaneous_5ax"
            if accessibility.requires_5ax_simultaneous
            else "indexed_3plus2"
            if is_5ax
            else "prismatic_2_5d"
        )
        setups.append(
            LinkedSetupSpec(
                setup_index=1,
                name="Op 1 5-Assig / 3+2 Frezen (Boven- & Zijvlakken)" if is_5ax else "Op 1 3-Assig Frezen (Klem)",
                process=op1_proc,
                machine_class=MachineClass.MILL_5AX if is_5ax else MachineClass.MILL_3AX,
                stock_from_preceding_setup=False,
                fixture_artifact="vise_hardjaws",
                fusion_template_name=(
                    "5ax_adaptive_steep_shallow.f3dhsm-template"
                    if is_5ax
                    else "3ax_adaptive_standard.f3dhsm-template"
                ),
                indexed_orientations=op1_oris or oris,
                estimated_tool_count=6 if is_5ax else 4,
                stock_removal_share=0.75 if needs_op2 else 1.0,
                complexity_mode=op1_comp,
            )
        )

        if needs_op2:
            setups.append(
                LinkedSetupSpec(
                    setup_index=2,
                    name="Op 2 Softjaw Omspannen (Onderzijde -Z)",
                    process="milling_3plus2" if len(op2_oris) > 1 else "milling_3ax",
                    machine_class=MachineClass.MILL_5AX if is_5ax else MachineClass.MILL_3AX,
                    stock_from_preceding_setup=True,
                    fixture_artifact="softjaws.step",
                    fusion_template_name="3ax_op2_softjaw_deck.f3dhsm-template",
                    indexed_orientations=op2_oris,
                    estimated_tool_count=3,
                    stock_removal_share=0.25,
                    complexity_mode="indexed_3plus2" if len(op2_oris) > 1 else "prismatic_2_5d",
                )
            )
            if is_5ax and not review_reasons:
                review_reasons.append(
                    "Multi-setup 3+2/Softjaw handoff: controleer opspanhoogte op softjaws.step in Fusion."
                )

    requires_review = bool(review_reasons) or accessibility.requires_5ax_simultaneous

    return MultiSetupPlan(
        job_id=job_id,
        part_name=part_name,
        material=material,
        setups=setups,
        requires_cam_human_review=requires_review,
        review_reasons=review_reasons,
    )


def build_quote_request_from_plan(
    plan: MultiSetupPlan,
    inventory: StepGeometryInventory,
    *,
    critical_qc_features: int = 4,
    setup_cycle_times_sec: dict[str, float] | dict[int, float] | None = None,
    quantity_breaks: list[int] | None = None,
) -> MultiMachineQuoteRequest:
    """Translate `MultiSetupPlan` + `StepGeometryInventory` into a non-double-counted `MultiMachineQuoteRequest`."""
    dx = max(1.0, inventory.bbox_max[0] - inventory.bbox_min[0])
    dy = max(1.0, inventory.bbox_max[1] - inventory.bbox_min[1])
    dz = max(1.0, inventory.bbox_max[2] - inventory.bbox_min[2])

    finished_vol_cm3 = max(0.5, inventory.volume_mm3 / 1000.0)
    finished_surf_cm2 = max(1.0, inventory.surface_area_mm2 / 100.0)

    if inventory.rotational_hint:
        # Raw cylindrical bar/forging allowance (+4 mm OD, +30 mm chuck/face/parting)
        raw_r_mm = max(dx, dy) / 2.0 + 2.0
        raw_l_mm = dz + 30.0
        raw_vol_cm3 = max(finished_vol_cm3 * 1.15, (math.pi * raw_r_mm * raw_r_mm * raw_l_mm) / 1000.0)
    else:
        # Raw prismatic saw block (+4 mm XY, +4 mm Z)
        raw_vol_cm3 = max(finished_vol_cm3 * 1.15, ((dx + 4.0) * (dy + 4.0) * (dz + 4.0)) / 1000.0)

    total_removed_cm3 = max(0.0, raw_vol_cm3 - finished_vol_cm3)

    # Normalize stock_removal_share so total removed volume is never double-counted
    share_sum = sum(s.stock_removal_share for s in plan.setups) or 1.0
    cycles = {str(k): float(v) for k, v in (setup_cycle_times_sec or {}).items() if v and float(v) > 0}

    setup_inputs: list[SetupQuoteInput] = []
    for st in plan.setups:
        norm_share = st.stock_removal_share / share_sum
        cam_sec = cycles.get(str(st.setup_index))
        setup_inputs.append(
            SetupQuoteInput(
                setup_index=st.setup_index,
                name=st.name,
                machine_class=st.machine_class,
                removed_volume_cm3=round(total_removed_cm3 * norm_share, 2),
                finished_surface_cm2=round(finished_surf_cm2 * norm_share, 2),
                tool_count=st.estimated_tool_count,
                complexity_mode=st.complexity_mode,
                cam_verified_cycle_sec=cam_sec,
            )
        )

    return MultiMachineQuoteRequest(
        job_id=plan.job_id,
        material=plan.material,
        raw_stock_volume_cm3=round(raw_vol_cm3, 2),
        finished_part_volume_cm3=round(finished_vol_cm3, 2),
        critical_qc_features=critical_qc_features,
        setups=setup_inputs,
        quantity_breaks=quantity_breaks,
    )
