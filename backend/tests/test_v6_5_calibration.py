"""v6.5 Closed-Loop Shopfloor Optimization tests (QC drift & cycle times -> SOP recipes & Quoting v2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.api.cam_5ax import quoting_rates_v2_path
from app.api.cam_sop import list_all_sop_recipes, sops_dir_for_settings
from app.config import Settings
from app.db import JobStore
from app.schemas.calibration import CalibrationApplyRequest
from app.services.cam_5ax.quoting_v2 import load_quoting_rates
from app.services.shopfloor_calibration import (
    apply_calibration_proposal,
    build_calibration_dashboard,
    compute_cycle_calibration,
    compute_qc_sop_calibration,
)


def test_cycle_calibration_proposes_damped_quoting_updates(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    rates = load_quoting_rates(quoting_rates_v2_path(settings))

    # Single sample should not trigger noisy proposals
    _, props_one, _ = compute_cycle_calibration(
        [{"machine_class": "mill_3ax", "material_group": "steel", "estimated_cycle_sec": 600, "actual_cycle_sec": 900}],
        rates,
    )
    assert props_one == []

    # 3 samples consistently ~25% slower in steel with 45 min setup (vs default 30 min)
    logs = [
        {
            "machine_class": "mill_3ax",
            "material_group": "steel",
            "estimated_cycle_sec": 600,
            "actual_cycle_sec": 750,
            "actual_setup_min": 45.0,
        },
        {
            "machine_class": "mill_3ax",
            "material_group": "steel",
            "estimated_cycle_sec": 1200,
            "actual_cycle_sec": 1500,
            "actual_setup_min": 48.0,
        },
        {
            "machine_class": "mill_3ax",
            "material_group": "steel",
            "estimated_cycle_sec": 900,
            "actual_cycle_sec": 1125,
            "actual_setup_min": 42.0,
        },
    ]
    stats, props, err_pct = compute_cycle_calibration(logs, rates)
    assert len(stats) == 1
    assert stats[0].median_ratio == pytest.approx(1.25, abs=1e-3)
    assert err_pct == pytest.approx(25.0, abs=0.2)

    by_cat = {p.category: p for p in props}
    assert "quoting_buffer" in by_cat
    assert by_cat["quoting_buffer"].proposed_value > by_cat["quoting_buffer"].current_value
    assert "quoting_machinability" in by_cat
    assert by_cat["quoting_machinability"].parameter_path == "materials.steel.machinability_time_factor"
    assert by_cat["quoting_machinability"].proposed_value > by_cat["quoting_machinability"].current_value
    assert "quoting_setup" in by_cat
    assert by_cat["quoting_setup"].parameter_path == "machines.mill_3ax.setup_minutes"
    assert by_cat["quoting_setup"].proposed_value > by_cat["quoting_setup"].current_value


def test_qc_drift_proposes_sop_spring_pass_pocket_feed_and_ream_allowance(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    recipes = list_all_sop_recipes(settings)
    assert len(recipes) >= 1

    # Simulated QC measurements in aluminum (spring_pass=False by default) + steel (spring_pass=True):
    # - 3 outer_contour dims in alu drifting +25 um (deflection -> spring_pass=True)
    # - 3 outer_contour dims in steel drifting +25 um (already has spring_pass -> lower feed_factor)
    # - 3 pocket_wall dims in steel drifting -22 um (deflection -> lower pocket finish_feed_factor)
    # - 3 H7 reamed holes in steel drifting +13 um (oversize -> tighten ream_stock_allowance_mm)
    qc_rows = [
        {"job_id": "j_alu", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.024, "status": "PASS"},
        {"job_id": "j_alu", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.028, "status": "PASS"},
        {"job_id": "j_alu", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.023, "status": "PASS"},
        {"job_id": "j1", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.025, "status": "PASS"},
        {"job_id": "j1", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.026, "status": "PASS"},
        {"job_id": "j1", "feature_id": "step_1", "nominal_mm": 50.0, "min_mm": 49.97, "max_mm": 50.03, "measured_mm": 50.024, "status": "PASS"},
        {"job_id": "j1", "feature_id": "P1", "nominal_mm": 20.0, "min_mm": 19.98, "max_mm": 20.02, "measured_mm": 19.978, "status": "FAIL"},
        {"job_id": "j1", "feature_id": "P1", "nominal_mm": 20.0, "min_mm": 19.98, "max_mm": 20.02, "measured_mm": 19.976, "status": "FAIL"},
        {"job_id": "j1", "feature_id": "P1", "nominal_mm": 20.0, "min_mm": 19.98, "max_mm": 20.02, "measured_mm": 19.980, "status": "PASS"},
        {"job_id": "j1", "feature_id": "H1", "nominal_mm": 10.0, "min_mm": 10.000, "max_mm": 10.015, "measured_mm": 10.012, "status": "PASS"},
        {"job_id": "j1", "feature_id": "H1", "nominal_mm": 10.0, "min_mm": 10.000, "max_mm": 10.015, "measured_mm": 10.014, "status": "PASS"},
        {"job_id": "j1", "feature_id": "H1", "nominal_mm": 10.0, "min_mm": 10.000, "max_mm": 10.015, "measured_mm": 10.013, "status": "PASS"},
    ]
    job_ctx = {
        "j_alu": ("aluminum", {"step_1": {"id": "step_1", "type": "step"}}),
        "j1": (
            "steel",
            {
                "step_1": {"id": "step_1", "type": "step"},
                "P1": {"id": "P1", "type": "pocket_rect"},
                "H1": {"id": "H1", "type": "hole"},
            },
        ),
    }
    drift, props, pass_rate = compute_qc_sop_calibration(qc_rows, job_ctx, recipes)
    assert len(drift) == 4
    assert pass_rate == pytest.approx(10 / 12, abs=0.01)

    by_path = {p.parameter_path: p for p in props}
    assert "steps.outer_perimeter_finish.spring_pass" in by_path
    assert by_path["steps.outer_perimeter_finish.spring_pass"].proposed_value is True
    assert "steps.outer_perimeter_finish.feed_factor" in by_path
    assert by_path["steps.outer_perimeter_finish.feed_factor"].proposed_value < by_path["steps.outer_perimeter_finish.feed_factor"].current_value
    assert "steps.pockets_rough_finish.finish_feed_factor" in by_path
    assert by_path["steps.pockets_rough_finish.finish_feed_factor"].proposed_value < by_path["steps.pockets_rough_finish.finish_feed_factor"].current_value
    assert "steps.hole_sequence.ream_stock_allowance_mm" in by_path
    assert by_path["steps.hole_sequence.ream_stock_allowance_mm"].proposed_value < by_path["steps.hole_sequence.ream_stock_allowance_mm"].current_value

    hole_stat = next(d for d in drift if d.feature_category == "hole_fit")
    assert hole_stat.cpk is not None
    assert hole_stat.mean_bias_um == pytest.approx(13.0, abs=0.2)


@pytest.mark.asyncio
async def test_closed_loop_dashboard_and_safe_apply_with_audit(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    store = JobStore(tmp_path / "jobs.db")
    await store.init()

    job = await store.create_job("lagerblok.pdf")
    job_id = job["id"]
    await store.update_job(job_id, current_version=1, status="ready")

    # Write minimal PartSpec so material_group resolves to aluminum (spring_pass starts False)
    vdir = tmp_path / "jobs" / job_id / "versions" / "v1"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "part_spec.json").write_text(
        json.dumps({"material": "6082-T6 aluminium", "features": [{"id": "step_a", "type": "step"}]}),
        encoding="utf-8",
    )

    # Seed cycle logs & QC measurements in SQLite
    for est, act in ((600, 750), (900, 1100)):
        await store.add_cycle_log(
            job_id=job_id,
            machine_class="mill_3ax",
            material_group="steel",
            estimated_cycle_sec=est,
            actual_cycle_sec=act,
            actual_setup_min=45.0,
            operator="boris",
        )

    sess = await store.create_qc_session(
        session_id="qcs_cal_1",
        job_id=job_id,
        batch_id=None,
        serial_number="SN01",
        inspector="boris",
        notes=None,
        created_at="2026-12-12T00:00:00Z",
    )
    for i, val in enumerate((50.025, 50.027), 1):
        await store.upsert_qc_measurement(
            session_id=sess["id"],
            balloon_id=f"B{i}",
            feature_id="step_a",
            nominal_mm=50.0,
            min_mm=49.97,
            max_mm=50.03,
            measured_mm=val,
            bool_result=None,
            instrument="micrometer",
            status="PASS",
            recorded_at="2026-12-12T00:01:00Z",
        )

    class _FakePipeline:
        def spec_path(self, jid: str, v: int) -> Path:
            return tmp_path / "jobs" / jid / "versions" / f"v{v}" / "part_spec.json"

    rates_path = quoting_rates_v2_path(settings)
    sops_dir = sops_dir_for_settings(settings)
    recipes = list_all_sop_recipes(settings)

    dash = await build_calibration_dashboard(
        settings=settings,
        store=store,
        pipeline=_FakePipeline(),
        rates_path=rates_path,
        recipes=recipes,
        days=90,
    )
    assert dash.summary.cycle_log_count == 2
    assert dash.summary.qc_measurement_count == 2
    assert dash.summary.proposal_count >= 2

    # 1. Apply Quoting v2 buffer proposal and verify persisted JSON + audit record
    buf_prop = next(p for p in dash.proposals if p.category == "quoting_buffer")
    audit1 = await apply_calibration_proposal(
        CalibrationApplyRequest(
            proposal_id=buf_prop.proposal_id,
            target_kind=buf_prop.target_kind,
            target_id=buf_prop.target_id,
            parameter_path=buf_prop.parameter_path,
            new_value=buf_prop.proposed_value,
            sample_count=buf_prop.sample_count,
            rationale=buf_prop.rationale,
        ),
        settings=settings,
        store=store,
        rates_path=rates_path,
        sops_dir=sops_dir,
        applied_by="boris",
    )
    assert audit1.new_value == buf_prop.proposed_value
    updated_rates = load_quoting_rates(rates_path)
    assert updated_rates["cam_verified_shopfloor_buffer"] == pytest.approx(buf_prop.proposed_value)

    # 2. Apply SOP spring_pass proposal and verify validated JSON persistence
    sop_prop = next(p for p in dash.proposals if p.target_kind == "sop_recipe")
    audit2 = await apply_calibration_proposal(
        CalibrationApplyRequest(
            proposal_id=sop_prop.proposal_id,
            target_kind=sop_prop.target_kind,
            target_id=sop_prop.target_id,
            parameter_path=sop_prop.parameter_path,
            new_value=sop_prop.proposed_value,
            sample_count=sop_prop.sample_count,
            rationale=sop_prop.rationale,
        ),
        settings=settings,
        store=store,
        rates_path=rates_path,
        sops_dir=sops_dir,
        applied_by="boris",
    )
    assert audit2.new_value is True
    reloaded = {r.sop_id: r for r in list_all_sop_recipes(settings)}
    assert reloaded[sop_prop.target_id].steps.outer_perimeter_finish.spring_pass is True

    # 3. Safety guardrail rejects out-of-range buffer
    with pytest.raises(ValueError):
        await apply_calibration_proposal(
            CalibrationApplyRequest(
                proposal_id="bad_buf",
                target_kind="quoting_v2",
                target_id="quoting_rates_v2.json",
                parameter_path="cam_verified_shopfloor_buffer",
                new_value=9.99,
            ),
            settings=settings,
            store=store,
            rates_path=rates_path,
            sops_dir=sops_dir,
            applied_by="boris",
        )

    # Audit trail now has 2 records
    audits = await store.list_calibration_audits()
    assert len(audits) == 2
