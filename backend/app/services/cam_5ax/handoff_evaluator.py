"""85%-Handoff Gate & 5-Minute CAM Programmer Checklist Evaluator (SPEC_V4_8 §4.2 #4).

HARD SAFETY RULE #1:
When `requires_5ax_simultaneous=True` OR any `HolderCollisionFinding` has `severity == "ERROR"`,
automatic direct NC release MUST be blocked (`can_auto_release_nc = False`,
status `READY_FOR_CAM_REVIEW`) until a CAM programmer verifies the `.f3d` in Fusion
and explicitly approves the handoff (`Tailscale-User-Login`).
"""

from __future__ import annotations

from typing import Any

from app.schemas.multi_setup_5ax import (
    AccessibilityReport,
    HandoffChecklistItem,
    HolderCollisionFinding,
    MultiSetupHandoffStatus,
    MultiSetupPlan,
)


def evaluate_handoff(
    *,
    handoff_id: str,
    job_id: str,
    plan: MultiSetupPlan,
    accessibility: AccessibilityReport | None = None,
    collisions: list[HolderCollisionFinding] | None = None,
    dfm_3d: dict[str, Any] | None = None,
    f3d_filename: str | None = None,
    approved_by: str | None = None,
    approved_at: str | None = None,
    base_status: str = "READY_FOR_CAM_REVIEW",
) -> MultiSetupHandoffStatus:
    """Build the concrete 5-minute handoff checklist and enforce the 85%-handoff release gate."""
    col_list = list(collisions or [])
    checklist: list[HandoffChecklistItem] = []
    idx = 0

    def add_item(
        severity: str,
        category: str,
        description: str,
    ) -> None:
        nonlocal idx
        idx += 1
        checklist.append(
            HandoffChecklistItem(
                item_id=f"chk_{idx:02d}",
                severity=severity,  # type: ignore[arg-type]
                category=category,  # type: ignore[arg-type]
                description=description,
                checked=bool(approved_by),
            )
        )

    f3d_label = f3d_filename or "cam_multisetup.f3d"
    add_item(
        "INFO",
        "simulation",
        f"Open {f3d_label} in Fusion Manufacture en controleer alle {len(plan.setups)} gekoppelde opspanningen.",
    )

    # 1. Fixture & Rest-Stock verification for Op 2+
    for st in plan.setups:
        if st.stock_from_preceding_setup or st.fixture_artifact:
            fix_txt = st.fixture_artifact or "opspanfixture"
            rest_txt = " met rest-stock (From Preceding Setup)" if st.stock_from_preceding_setup else ""
            add_item(
                "INFO",
                "fixture",
                f"Setup {st.setup_index} ({st.name}): bevestig opspanhoogte & botsingsvrijloop op {fix_txt}{rest_txt}.",
            )

    # 2. Holder collision & tool stickout findings
    has_collision_error = False
    for col in col_list:
        if col.severity == "ERROR":
            has_collision_error = True
        ld_txt = f" (stickout L/D = {col.ld_ratio:.1f})" if col.ld_ratio is not None else ""
        add_item(
            col.severity,
            "collision",
            f"Setup {col.setup_index} · {col.operation_name}{ld_txt}: {col.message}",
        )

    # 3. 5-axis simultaneous zones
    requires_5ax_sim = bool(accessibility and accessibility.requires_5ax_simultaneous)
    if requires_5ax_sim and accessibility is not None:
        faces = accessibility.simultaneous_5ax_face_indices
        preview = (
            f"faces {faces[0]}..{faces[-1]} ({len(faces)} vlakken)"
            if len(faces) > 4
            else f"faces {', '.join(str(f) for f in faces)}"
        )
        add_item(
            "ERROR",
            "simultaneous_5ax",
            f"Verifieer 5-assige simultaan-zones ({preview}) in Fusion Machine Simulation (botsings- & kantellimieten).",
        )

    # 4. Thin-wall DFM findings (< 2.0 mm)
    dfm_findings = (dfm_3d or {}).get("findings") or []
    has_thin_wall_risk = False
    for f in dfm_findings:
        if f.get("category") == "thin_wall":
            val_mm = f.get("measured_value_mm")
            if val_mm is None or float(val_mm) < 2.0:
                has_thin_wall_risk = True
                add_item(
                    "WARNING",
                    "thin_wall",
                    f"Dunne wand ({float(val_mm):.2f} mm): controleer snijdiepte, opspankracht en trillingsrisico."
                    if val_mm is not None
                    else f"Dunne wand gedetecteerd: {f.get('message', '')}",
                )

    # Hard Gate: NEVER auto-release direct NC when 5-axis simultaneous or collision ERROR is present
    hard_block = requires_5ax_sim or has_collision_error
    needs_review = hard_block or has_thin_wall_risk or plan.requires_cam_human_review

    if approved_by:
        final_status: str = "APPROVED"
        can_auto_release = True
    elif base_status in ("PLANNED", "RUNNING", "FAILED"):
        final_status = base_status
        can_auto_release = False
    elif needs_review:
        final_status = "READY_FOR_CAM_REVIEW"
        can_auto_release = not hard_block and not has_thin_wall_risk
    else:
        final_status = "READY_FOR_CAM_REVIEW"
        can_auto_release = True

    return MultiSetupHandoffStatus(
        handoff_id=handoff_id,
        job_id=job_id,
        status=final_status,  # type: ignore[arg-type]
        can_auto_release_nc=can_auto_release,
        f3d_filename=f3d_filename,
        collisions=col_list,
        checklist=checklist,
        approved_by=approved_by,
        approved_at=approved_at,
    )
