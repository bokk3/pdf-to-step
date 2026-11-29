"""Starter verification tests for v4.5 PartSpecV3, profile_validator & iso_turning.nc.j2."""

from pathlib import Path
from jinja2 import Environment, StrictUndefined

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
from app.services.turn_mill.profile_validator import validate_revolve_profile


def test_part_spec_v3_stepped_shaft_and_profile_validator():
    """Stepped shaft: Ø20 g6 bearing journal + Ø30 shoulder + M20x1.5 + SW17 flats."""
    profile = RevolveProfile(
        od_vertices=[
            ProfileVertex(r_mm=10.0, z_mm=0.0, edge_break_kind="chamfer", edge_break_mm=1.5),
            ProfileVertex(r_mm=10.0, z_mm=-40.0, iso_fit="g6", roughness_ra=0.8, runout_tol_mm=0.015),
            ProfileVertex(r_mm=15.0, z_mm=-40.0),
            ProfileVertex(r_mm=15.0, z_mm=-80.0),
        ]
    )
    spec = PartSpecV3(
        part_name="DriveShaft_20g6",
        material="42CrMo4",
        stock=StockSpecV3(stock_type=StockType.CYLINDER, outer_diameter_mm=35.0, length_mm=110.0),
        revolve_profile=profile,
        turn_grooves=[TurnGroove(id="grv_1", location="od", z_start_mm=-38.0, width_mm=2.5, depth_mm=1.2)],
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
        wrench_flats=[WrenchFlat(id="flat_1", kind="two_flats", across_flats_mm=17.0, z_start_mm=-50.0, z_end_mm=-75.0)],
    )
    assert spec.is_rotational is True
    assert spec.requires_milling_ops is True

    val = validate_revolve_profile(profile)
    assert val.is_valid is True
    assert val.max_od_mm == 30.0
    assert val.min_id_mm == 0.0
    assert val.total_length_mm == 80.0
    # Exact analytic volume = pi*10^2*40 + pi*15^2*40 = pi*(4000 + 9000) = 40840.70 mm^3
    assert abs(val.revolved_volume_mm3 - 40840.70) < 1.0
    assert val.recommended_raw_stock_type == "cylinder"
    assert val.recommended_raw_od_mm == 35.0
    assert val.recommended_saw_length_mm == 109.0  # 80 + 1 face + 25 grip + 3 parting


def test_part_spec_v3_wheel_hub_flange_recommends_tube():
    """Wheel hub flange: Ø150 OD, Ø66.6 H7 through-bore, 5x112 M14x1.5 axial PCD."""
    profile = RevolveProfile(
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
    )
    spec = PartSpecV3(
        part_name="WheelHub_5x112",
        material="AlMgSi1 (6082-T6)",
        stock=StockSpecV3(
            stock_type=StockType.TUBE, outer_diameter_mm=160.0, inner_diameter_mm=60.0, length_mm=65.0
        ),
        revolve_profile=profile,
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
    assert spec.is_rotational is True
    val = validate_revolve_profile(profile)
    assert val.is_valid is True
    assert val.max_od_mm == 150.0
    assert val.min_id_mm == 66.6
    # Bore 66.6 mm >= 35 mm and 66.6/150 = 44.4% -> cylinder (just under 45% threshold)
    assert val.recommended_raw_od_mm == 160.0


def test_profile_validator_catches_self_intersection_and_undercut():
    # Invalid: ID radius > OD radius (self-crossing wall)
    bad = RevolveProfile(
        od_vertices=[ProfileVertex(r_mm=10.0, z_mm=0.0), ProfileVertex(r_mm=10.0, z_mm=-20.0)],
        id_vertices=[ProfileVertex(r_mm=12.0, z_mm=0.0), ProfileVertex(r_mm=12.0, z_mm=-20.0)],
    )
    res_bad = validate_revolve_profile(bad)
    assert res_bad.is_valid is False
    assert any("boringradius" in e.lower() for e in res_bad.errors)

    # Undercut OD shoulder (step down going towards chuck) -> flags Op 1B flip
    undercut = RevolveProfile(
        od_vertices=[
            ProfileVertex(r_mm=20.0, z_mm=0.0),
            ProfileVertex(r_mm=20.0, z_mm=-15.0),
            ProfileVertex(r_mm=12.0, z_mm=-15.0),
            ProfileVertex(r_mm=12.0, z_mm=-40.0),
        ]
    )
    res_uc = validate_revolve_profile(undercut)
    assert res_uc.is_valid is True
    assert res_uc.requires_op1b_flip is True


def test_iso_turning_template_safety_g50_and_diameter_coords():
    tmpl_path = Path(__file__).resolve().parents[1] / "app/services/nc_templates/iso_turning.nc.j2"
    env = Environment(undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    tmpl = env.from_string(tmpl_path.read_text(encoding="utf-8"))

    rendered = tmpl.render(
        pgm_number="2045",
        pgm_name="DRIVESHAFT_OP1",
        part_name="DriveShaft_20g6",
        revision="A",
        material="42CrMo4",
        machine_profile_id="lathe_fanuc_2ax",
        raw_od_mm=35.0,
        saw_length_mm=109.0,
        total_length_mm=80.0,
        work_offset="G54",
        generated_at="2026-11-27T22:30:00Z",
        warnings=["Controleer uitsteeklengte 84 mm uit klauwplaat."],
        max_css_rpm=3200,
        spindle_cw="M03",
        spindle_stop="M05",
        coolant_on="M08",
        coolant_off="M09",
        safe_tool_change_code="G28 U0. W0.",
        program_end="M30",
        facing={
            "tool_station": "0101",
            "tool_description": "CNMG 120408 OD RUW",
            "vc_m_min": 180,
            "z_start_mm": 1.0,
            "z_passes": [0.0],
            "feed_mm_rev": 0.2,
        },
        od_rough={
            "tool_station": "0101",
            "tool_description": "CNMG 120408 OD RUW",
            "vc_m_min": 180,
            "doc_radial_mm": 1.5,
            "retract_mm": 1.0,
            "finish_allow_x_diam_mm": 0.4,
            "finish_allow_z_mm": 0.1,
            "feed_mm_rev": 0.25,
        },
        od_finish={
            "tool_station": "0202",
            "tool_description": "DNMG 110404 OD NA",
            "vc_m_min": 220,
            "feed_mm_rev": 0.12,
        },
        od_profile=[
            {"g_code": "G01", "x_diam_mm": 20.0, "z_mm": 0.0},
            {"g_code": "G01", "x_diam_mm": 20.0, "z_mm": -40.0},
            {"g_code": "G01", "x_diam_mm": 30.0, "z_mm": -40.0},
            {"g_code": "G01", "x_diam_mm": 30.0, "z_mm": -80.0},
        ],
        center_drill=None,
        id_profile=None,
        id_turn=None,
        grooves=[
            {
                "id": "grv_1",
                "tool_station": "0505",
                "tool_description": "STEEKBEITEL B=3.0",
                "vc_m_min": 100,
                "z_start_mm": -38.0,
                "z_end_mm": -38.0,
                "width_mm": 2.5,
                "approach_x_diam_mm": 22.0,
                "bottom_x_diam_mm": 17.6,
                "peck_radial_mm": 0.5,
                "step_z_mm": 2.0,
                "feed_mm_rev": 0.08,
            }
        ],
        threads=[
            {
                "id": "thr_1",
                "thread_spec": "M20x1.5",
                "tool_station": "0606",
                "tool_description": "DRAADBEITEL 60 DEG",
                "rpm": 900,
                "approach_x_diam_mm": 22.0,
                "z_start_mm": 0.0,
                "z_end_mm": -22.0,
                "final_x_diam_mm": 18.16,
                "thread_height_um": 920,
                "first_doc_um": 300,
                "min_doc_um": 80,
                "finish_allow_mm": 0.05,
                "pitch_mm": 1.5,
            }
        ],
    )

    lines = rendered.splitlines()
    assert lines[0] == "%"
    assert lines[-1] == "%"
    assert "DRAFT SIMULATOR SKELETON" in rendered
    assert "G71 P100 Q200" in rendered and "N100 G00 X20.000" in rendered and "N200 G01 X30.000 Z-80.000" in rendered
    assert "G70 P100 Q200" in rendered
    assert "G76 X18.160 Z-22.000 P920 Q300 F1.500" in rendered

    # HARD SAFETY INVARIANT: Every G96 line MUST be immediately preceded by G50 S<max_css_rpm>
    for idx, line in enumerate(lines):
        if line.startswith("G96 "):
            assert idx > 0 and lines[idx - 1].startswith("G50 S3200"), (
                f"SAFETY VIOLATION: G96 on line {idx} not preceded by G50 S3200: {lines[idx-1]!r}"
            )
