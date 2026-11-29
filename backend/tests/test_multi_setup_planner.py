"""v4.8 Agent 33: Multi-Setup Planner (Turn->5Ax & 3+2->Softjaw), 85%-Handoff Gate & ERP Quote v2 consistency tests."""

from __future__ import annotations

from pathlib import Path

from app.schemas.dual_input import StepFaceSummary, StepGeometryInventory
from app.schemas.multi_setup_5ax import HolderCollisionFinding, MachineClass
from app.services.cam_5ax.accessibility import analyze_5ax_accessibility
from app.services.cam_5ax.handoff_evaluator import evaluate_handoff
from app.services.cam_5ax.multi_setup_planner import build_multi_setup_plan, build_quote_request_from_plan
from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote, load_quoting_rates
from tests.test_dual_input_api import _make_drawing_pdf
from tests.test_step_inspector import build_wheel_hub_step


def test_multi_setup_planner_wheel_turn_to_5ax_and_block_3plus2_to_softjaw():
    # 1. Forged wheel (rotational + b-spline spokes) -> Op 1 Turning -> Op 2 5-Axis Milling
    wheel = StepGeometryInventory(
        bbox_min=(-240, -240, 0),
        bbox_max=(240, 240, 215),
        volume_mm3=4_200_000.0,
        surface_area_mm2=650_000.0,
        rotational_surface_ratio=0.58,
        rotational_hint=True,
        faces=[
            StepFaceSummary(face_index=1, surface_type="plane", area_mm2=14000, centroid=(0, 0, 0), normal=(0, 0, 1)),
            StepFaceSummary(face_index=10, surface_type="bspline", area_mm2=4500, centroid=(120, 0, 80), normal=(0.3, 0.4, 0.86)),
        ],
    )
    acc_w = analyze_5ax_accessibility("job_w", wheel, dfm_undercut_face_indices=[10])
    plan_w = build_multi_setup_plan(
        job_id="job_w",
        part_name="ForgedWheel_19",
        material="AlSi1MgMn (6061-T6)",
        accessibility=acc_w,
        has_softjaws=False,
    )
    assert len(plan_w.setups) == 2
    assert plan_w.setups[0].process == "turning"
    assert plan_w.setups[0].machine_class == MachineClass.LATHE_2AX
    assert plan_w.setups[0].stock_from_preceding_setup is False
    assert plan_w.setups[1].process == "milling_5ax"
    assert plan_w.setups[1].machine_class == MachineClass.MILL_5AX
    assert plan_w.setups[1].stock_from_preceding_setup is True
    assert plan_w.setups[1].fixture_artifact == "chuck_fixture.step"
    assert plan_w.requires_cam_human_review is True

    # 85%-Handoff Gate MUST block auto NC release when requires_5ax_simultaneous=True
    hof_w = evaluate_handoff(handoff_id="hof_w", job_id="job_w", plan=plan_w, accessibility=acc_w)
    assert hof_w.status == "READY_FOR_CAM_REVIEW"
    assert hof_w.can_auto_release_nc is False
    assert any(it.category == "simultaneous_5ax" for it in hof_w.checklist)

    # 2. 6-sided 3+2 block -> Op 1 3+2 Mill -> Op 2 Softjaw Mill (softjaws.step)
    block = StepGeometryInventory(
        bbox_min=(0, 0, 0),
        bbox_max=(120, 80, 50),
        volume_mm3=380_000.0,
        surface_area_mm2=42_000.0,
        rotational_hint=False,
        faces=[
            StepFaceSummary(face_index=0, surface_type="plane", area_mm2=9600, centroid=(60, 40, 50), normal=(0, 0, 1)),
            StepFaceSummary(face_index=1, surface_type="plane", area_mm2=9600, centroid=(60, 40, 0), normal=(0, 0, -1)),
            StepFaceSummary(face_index=2, surface_type="plane", area_mm2=2500, centroid=(60, 10, 40), normal=(0, -0.5, 0.866025)),
        ],
    )
    acc_b = analyze_5ax_accessibility("job_b", block)
    plan_b = build_multi_setup_plan(
        job_id="job_b",
        part_name="Bracket3Plus2",
        material="42CrMo4",
        accessibility=acc_b,
        has_softjaws=True,
    )
    assert len(plan_b.setups) == 2
    assert plan_b.setups[0].process == "milling_3plus2"
    assert plan_b.setups[1].stock_from_preceding_setup is True
    assert plan_b.setups[1].fixture_artifact == "softjaws.step"

    # Holder collision ERROR MUST block auto NC release even without 5-axis simultaneous!
    hof_err = evaluate_handoff(
        handoff_id="hof_b",
        job_id="job_b",
        plan=plan_b,
        accessibility=acc_b,
        collisions=[
            HolderCollisionFinding(
                setup_index=2,
                operation_name="Op2_Pocket",
                severity="ERROR",
                kind="holder_collision",
                tool_number=5,
                tool_diameter_mm=8.0,
                stickout_mm=64.0,
                ld_ratio=8.0,
                message="Houder raakt softjaw op Z-18.",
            )
        ],
    )
    assert hof_err.status == "READY_FOR_CAM_REVIEW"
    assert hof_err.can_auto_release_nc is False
    assert any(it.category == "collision" and it.severity == "ERROR" for it in hof_err.checklist)

    # Removed volume split never double-counts stock removal
    q_req = build_quote_request_from_plan(plan_w, wheel)
    total_removed = sum(s.removed_volume_cm3 for s in q_req.setups)
    assert abs(total_removed - (q_req.raw_stock_volume_cm3 - q_req.finished_part_volume_cm3)) < 0.2
    rates = load_quoting_rates(Path(__file__).resolve().parents[2] / "data/quoting_rates_v2.json")
    q_res = calculate_multi_machine_quote(q_req, rates=rates)
    assert q_res.setup_lines[0].hourly_rate_eur == 75.0
    assert q_res.setup_lines[1].hourly_rate_eur == 125.0


def test_quote_v2_api_and_erp_export_consistency(client_factory, tmp_path: Path):
    """Multi-Machine Quote v2 persists in SQLite and feeds v3.0 ERP export consistently."""
    step_bytes = build_wheel_hub_step(tmp_path / "hub.step").read_bytes()
    pdf_bytes = _make_drawing_pdf(
        tmp_path / "hub.pdf",
        ["WHEEL HUB", "Material: AlSi1MgMn (6061-T6)", "Ø66.6 H7", "5x M14x1.5 PCD 112"],
    )

    with client_factory() as c:
        up = c.post(
            "/api/jobs/dual-input",
            files={
                "step_file": ("hub.step", step_bytes, "application/step"),
                "pdf_file": ("hub.pdf", pdf_bytes, "application/pdf"),
            },
        )
        assert up.status_code == 201
        job_id = up.json()["job_id"]

        # Run Quote v2
        q_r = c.post(f"/api/jobs/{job_id}/quote-v2", json={})
        assert q_r.status_code == 200, q_r.text
        q_body = q_r.json()
        assert q_body["source"] == "mrr_estimated"
        assert len(q_body["quantity_breaks"]) == 6
        qty1_price = q_body["quantity_breaks"][0]["unit_price_eur"]

        # GET /quote-v2 returns persisted quote
        q_get = c.get(f"/api/jobs/{job_id}/quote-v2")
        assert q_get.status_code == 200
        assert q_get.json()["quantity_breaks"][0]["unit_price_eur"] == qty1_price

        # v3.0 ERP JSON & CSV export use the exact Quote v2 numbers!
        erp_j = c.get(f"/api/jobs/{job_id}/export/erp.json")
        assert erp_j.status_code == 200, erp_j.text
        erp_data = erp_j.json()
        assert erp_data["estimated_unit_price_qty1"] == qty1_price
        assert erp_data["estimated_material_cost"] == q_body["material_cost_per_part_eur"]
        assert erp_data["estimated_cycle_min"] == q_body["total_cycle_minutes_per_part"]

        erp_csv = c.get(f"/api/jobs/{job_id}/export/erp.csv")
        assert erp_csv.status_code == 200
        assert str(qty1_price) in erp_csv.text
