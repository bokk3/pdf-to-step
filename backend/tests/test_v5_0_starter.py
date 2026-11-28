"""Starter verification tests for v5.0 Parametric Product Families & FEM Pre-Check."""

from pathlib import Path

from app.schemas.product_families import (
    FEM_MANDATORY_DISCLAIMER,
    FamilyId,
    FlangeHubParams,
    MonoblockWheelParams,
    OpenImpellerParams,
)
from app.services.families.fem_inp_builder import (
    build_calculix_deck,
    compute_von_mises,
    parse_calculix_frd_summary,
)
from app.services.families.invariants import (
    load_etrto_data,
    run_analytical_stress_precheck,
    validate_family_invariants,
)

ETRTO_PATH = Path(__file__).resolve().parents[2] / "data/etrto_rim_profiles.json"


def test_flange_hub_invariants_valid_and_invalid():
    good = FlangeHubParams(
        outer_diameter_mm=180.0,
        flange_thickness_mm=18.0,
        hub_od_mm=95.0,
        total_height_mm=45.0,
        bore_diameter_mm=62.0,
        bolt_count=6,
        pcd_mm=140.0,
        bolt_hole_diam_mm=10.5,
    )
    res_good = validate_family_invariants(good)
    assert res_good.is_valid is True
    assert res_good.derived_dimensions["hub_wall_mm"] == 16.5

    # Invalid: PCD collides with hub OD + root fillet
    bad = good.model_copy(update={"pcd_mm": 104.0})
    res_bad = validate_family_invariants(bad)
    assert res_bad.is_valid is False
    assert any(v.code == "BOLT_COLLIDES_WITH_HUB_FILLET" for v in res_bad.violations)


def test_monoblock_wheel_invariants_and_analytical_fem():
    etrto = load_etrto_data(ETRTO_PATH)
    wheel = MonoblockWheelParams(
        rim_diameter_inch=19,
        rim_width_j=8.5,
        offset_et_mm=42.0,
        lug_count=5,
        pcd_mm=112.0,
        centerbore_mm=66.6,
        hub_od_mm=152.0,
        spoke_count=10,
        spoke_width_root_mm=24.0,
        spoke_thickness_mm=20.0,
        max_wheel_load_kg=750.0,
    )
    inv = validate_family_invariants(wheel)
    assert inv.is_valid is True
    assert inv.derived_dimensions["etrto_bead_seat_diam_mm"] == 482.6

    fem = run_analytical_stress_precheck("job_wheel_v5", wheel, etrto_data=etrto)
    assert fem.method == "analytical_precheck"
    assert fem.disclaimer == FEM_MANDATORY_DISCLAIMER
    assert fem.verdict == "PASS" and fem.min_safety_factor >= 2.5

    # Undersized thin spokes (10 mm) MUST fail the safety pre-check
    thin_wheel = wheel.model_copy(update={"spoke_thickness_mm": 10.0, "spoke_width_root_mm": 12.0})
    fem_thin = run_analytical_stress_precheck("job_wheel_thin", thin_wheel, etrto_data=etrto)
    assert fem_thin.verdict == "FAIL" and fem_thin.min_safety_factor < 1.8

    # Invalid: overlapping spokes + centerbore collision
    bad_wheel = wheel.model_copy(update={"spoke_count": 20, "spoke_width_root_mm": 30.0, "centerbore_mm": 96.0})
    bad_inv = validate_family_invariants(bad_wheel)
    assert bad_inv.is_valid is False
    codes = {v.code for v in bad_inv.violations}
    assert "SPOKES_OVERLAP_AT_HUB" in codes
    assert "LUG_BREAKS_INTO_CENTERBORE" in codes


def test_open_impeller_invariants_and_centrifugal_precheck():
    etrto = load_etrto_data(ETRTO_PATH)
    imp = OpenImpellerParams(
        outer_diameter_mm=160.0,
        hub_diameter_mm=52.0,
        bore_diameter_mm=25.0,
        blade_count=7,
        blade_thickness_mm=3.5,
        keyway_width_mm=8.0,
        keyway_depth_mm=3.3,
        operating_rpm=8000.0,
    )
    inv = validate_family_invariants(imp)
    assert inv.is_valid is True
    fem = run_analytical_stress_precheck("job_imp_v5", imp, etrto_data=etrto)
    assert fem.family_id == FamilyId.OPEN_IMPELLER
    assert fem.verdict == "PASS"
    assert FEM_MANDATORY_DISCLAIMER in fem.disclaimer


def test_calculix_deck_builder_and_frd_parser():
    deck = build_calculix_deck(
        mesh_include_filename="mesh.inp",
        material_name="AlSi1MgMn (6061-T6)",
        youngs_modulus_mpa=68900.0,
        poisson_nu=0.33,
        density_tonne_mm3=2.7e-9,
        load_node_count=10,
        total_force_n=14715.0,
        rotational_rpm=1200.0,
    )
    assert "*INCLUDE, INPUT=mesh.inp" in deck
    assert "68900.0, 0.330" in deck
    assert "*CLOAD" in deck and "LOAD_NODES, 3, -1471.5000" in deck
    assert "*DLOAD" in deck and "CENTRIF" in deck
    assert "GEEN FORMELE CERTIFICERING" in deck

    # Pure uniaxial tension 100 MPa -> Von Mises MUST equal 100.0 MPa
    assert abs(compute_von_mises(100.0, 0.0, 0.0, 0.0, 0.0, 0.0) - 100.0) < 1e-6

    sample_frd = (
        " -4  DISP        4    1\n"
        " -1         1 1.00000E-01 0.00000E+00 0.00000E+00\n"
        " -1         2 3.00000E-01 4.00000E-01 0.00000E+00\n"
        " -3\n"
        " -4  STRESS      6    1\n"
        " -1         1 5.00000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
        " -1         2 1.20000E+02 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
        " -3\n"
    )
    parsed = parse_calculix_frd_summary(sample_frd)
    assert parsed["max_displacement_mm"] == 0.5
    assert parsed["max_von_mises_mpa"] == 120.0
