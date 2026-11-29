"""v4.5 Agent 29: Tests for build123d Turn-Mill Compiler, XCAF colors & Multi-Process SetupPlan."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.schemas.part_spec_v3 import (
    PartSpecV3,
    PolarPattern,
    PolarPatternFeature,
    ProfileVertex,
    RevolveProfile,
    StockSpecV3,
    StockType,
    TurnGroove,
    TurnThread,
    WrenchFlat,
)
from app.services.step_xcaf_exporter import read_step_colors
from app.services.turn_mill.turn_mill_compiler import compile_turn_mill
from app.services.turn_mill.turn_mill_planner import plan_turn_mill_setups


def make_stepped_shaft_spec() -> PartSpecV3:
    return PartSpecV3(
        part_name="DriveShaft_20g6",
        material="42CrMo4",
        stock=StockSpecV3(stock_type=StockType.CYLINDER, outer_diameter_mm=35.0, length_mm=110.0),
        revolve_profile=RevolveProfile(
            od_vertices=[
                ProfileVertex(r_mm=10.0, z_mm=0.0, edge_break_kind="chamfer", edge_break_mm=1.5),
                ProfileVertex(r_mm=10.0, z_mm=-40.0, iso_fit="g6", roughness_ra=0.8, runout_tol_mm=0.015),
                ProfileVertex(r_mm=15.0, z_mm=-40.0),
                ProfileVertex(r_mm=15.0, z_mm=-80.0),
            ]
        ),
        turn_grooves=[TurnGroove(id="grv_1", location="od", z_start_mm=-37.0, width_mm=2.5, depth_mm=1.2)],
        turn_threads=[
            TurnThread(
                id="thr_1",
                location="od",
                thread_spec="M20x1.5",
                nominal_diameter_mm=20.0,
                pitch_mm=1.5,
                z_start_mm=0.0,
                z_end_mm=-22.0,
            )
        ],
        wrench_flats=[
            WrenchFlat(id="flat_1", kind="two_flats", across_flats_mm=17.0, z_start_mm=-50.0, z_end_mm=-75.0)
        ],
    )


def make_wheel_hub_spec() -> PartSpecV3:
    return PartSpecV3(
        part_name="WheelHub_5x112",
        material="AlMgSi1 (6082-T6)",
        stock=StockSpecV3(
            stock_type=StockType.TUBE, outer_diameter_mm=160.0, inner_diameter_mm=60.0, length_mm=65.0
        ),
        revolve_profile=RevolveProfile(
            od_vertices=[
                ProfileVertex(r_mm=50.0, z_mm=0.0),
                ProfileVertex(r_mm=50.0, z_mm=-12.0),
                ProfileVertex(r_mm=75.0, z_mm=-12.0),
                ProfileVertex(r_mm=75.0, z_mm=-32.0),
            ],
            id_vertices=[
                ProfileVertex(r_mm=33.3, z_mm=0.0, iso_fit="H7", roughness_ra=0.8),
                ProfileVertex(r_mm=33.3, z_mm=-32.0),
            ],
        ),
        polar_patterns=[
            PolarPattern(
                id="pat_5x112",
                orientation="axial",
                face="front",
                count=5,
                pcd_mm=112.0,
                z_mm=-12.0,
                feature=PolarPatternFeature(
                    feature_type="hole", diameter_mm=12.5, through_all=True, thread_spec="M14x1.5"
                ),
            )
        ],
    )


def test_compile_stepped_shaft_with_groove_wrench_flats_and_xcaf(tmp_path: Path, settings):
    spec = make_stepped_shaft_spec()
    step_out = tmp_path / "shaft.step"
    glb_out = tmp_path / "shaft.glb"

    res = compile_turn_mill(spec, out_step=step_out, out_glb=glb_out, settings=settings)

    assert res.is_valid is True
    assert res.solid_count == 1
    assert abs(res.measured_od_mm - 30.0) <= 0.01
    assert abs(res.measured_length_mm - 80.0) <= 0.01
    # Volume must be strictly less than un-grooved/un-flatted revolved volume (40840.7 mm^3)
    assert 30000.0 < res.volume_mm3 < res.validation.revolved_volume_mm3
    assert step_out.is_file() and glb_out.is_file() and glb_out.stat().st_size > 200

    # Verify XCAF colors survive STEP re-import
    solids, colors = read_step_colors(step_out)
    assert solids == 1
    assert len(colors) >= 1
    assert res.colored_faces.get("thread", 0) >= 1 or res.colored_faces.get("tight_fit", 0) >= 1


def test_compile_wheel_hub_flange_with_5x112_and_xcaf(tmp_path: Path, settings):
    spec = make_wheel_hub_spec()
    step_out = tmp_path / "hub.step"

    res = compile_turn_mill(spec, out_step=step_out, settings=settings)

    assert res.is_valid is True
    assert res.solid_count == 1
    assert abs(res.measured_od_mm - 150.0) <= 0.01
    assert abs(res.measured_length_mm - 32.0) <= 0.01
    assert res.volume_mm3 < res.validation.revolved_volume_mm3
    assert res.colored_faces.get("tight_fit", 0) >= 1  # Ø66.6 H7 bore
    assert res.colored_faces.get("thread", 0) >= 5  # 5x M14x1.5 bolt circle

    solids, colors = read_step_colors(step_out)
    assert solids == 1 and len(colors) >= 6


def test_compile_rejects_invalid_profile_before_occt(settings):
    bad_spec = PartSpecV3(
        part_name="InvalidBushing",
        stock=StockSpecV3(stock_type=StockType.TUBE, outer_diameter_mm=25.0, inner_diameter_mm=10.0, length_mm=30.0),
        revolve_profile=RevolveProfile(
            od_vertices=[ProfileVertex(r_mm=10.0, z_mm=0.0), ProfileVertex(r_mm=10.0, z_mm=-20.0)],
            id_vertices=[ProfileVertex(r_mm=12.0, z_mm=0.0), ProfileVertex(r_mm=12.0, z_mm=-20.0)],
        ),
    )
    with pytest.raises(ValueError, match="Ongeldig RevolveProfile"):
        compile_turn_mill(bad_spec, settings=settings)


def test_turn_mill_planner_routes_a_and_b(settings):
    shaft = make_stepped_shaft_spec()

    # Route A: 2-axis lathe -> Op 1 Turning + Op 2 Milling
    plan_a = plan_turn_mill_setups(shaft, lathe_profile_id="lathe_fanuc_2ax", settings=settings)
    assert plan_a.route == "split_lathe_then_mill"
    assert [s.op_code for s in plan_a.steps] == ["OP1", "OP2"]
    assert plan_a.steps[0].process == "turning"
    assert plan_a.steps[1].process == "milling"
    assert plan_a.bar_stock.raw_od_mm == 35.0
    assert plan_a.bar_stock.saw_length_mm == 109.0

    # Route B: C/Y-axis Turn-Mill center -> single combined Op 1 Turn-Mill setup
    plan_b = plan_turn_mill_setups(shaft, lathe_profile_id="turnmill_cy_5ax", settings=settings)
    assert plan_b.route == "integrated_turn_mill"
    assert len(plan_b.steps) == 1
    assert plan_b.steps[0].process == "turn_mill"
    assert "flat_1" in plan_b.steps[0].feature_ids
