"""v6.0c tests: Exact B-spline involute spur gear & DIN 5480 spline family + M_dk / W_k QC metrology."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas.product_families import FEM_MANDATORY_DISCLAIMER, FamilyId, InvoluteGearSplineParams
from app.services.families import DEFAULT_FAMILY_REGISTRY
from app.services.families.family_intake import extract_family_params_deterministic
from app.services.families.invariants import (
    compute_gear_metrology,
    run_analytical_stress_precheck,
    validate_family_invariants,
)
from app.services.families.involute_gear_spline_family import InvoluteGearSplineFamily


def test_gear_and_din5480_metrology_invariants_and_lewis_fem():
    # 1) Standard spur gear m=2, z=24, alpha=20°, x=0
    p_gear = InvoluteGearSplineParams(
        part_name="SpurGear_m2_z24",
        material="42CrMo4",
        kind="spur_gear",
        module_mm=2.0,
        teeth_count=24,
        pressure_angle_deg=20.0,
        profile_shift_x=0.0,
        face_width_mm=20.0,
        bore_diameter_mm=16.0,
        hub_od_mm=32.0,
        hub_extension_mm=10.0,
        keyway_width_mm=5.0,
        keyway_depth_mm=2.3,
        torque_nm=120.0,
    )
    met = compute_gear_metrology(p_gear)
    assert met["pitch_diam_mm"] == pytest.approx(48.0, abs=1e-4)
    assert met["tip_diam_mm"] == pytest.approx(52.0, abs=1e-4)
    assert met["root_diam_mm"] == pytest.approx(43.0, abs=1e-4)
    assert 52.5 < met["m_dk_mm"] < 53.5
    assert met["span_k_teeth"] == 3.0
    assert 15.1 < met["w_k_mm"] < 15.6

    inv = validate_family_invariants(p_gear)
    assert inv.is_valid is True

    # 2) Undercut warning for z=12, x=0 & ERROR for bore breaking into tooth root
    p_bad = p_gear.model_copy(update={"teeth_count": 12, "bore_diameter_mm": 18.0, "hub_od_mm": 0.0})
    inv_bad = validate_family_invariants(p_bad)
    assert not inv_bad.is_valid
    assert any(v.code == "GEAR_RIM_WALL_TOO_THIN" and v.severity == "ERROR" for v in inv_bad.violations)
    assert any(v.code == "INVOLUTE_UNDERCUT_WARNING" and v.severity == "WARNING" for v in inv_bad.violations)

    # 3) Analytical Lewis tooth-root bending stress pre-check
    fem = run_analytical_stress_precheck("job_gear", p_gear)
    assert fem.family_id == FamilyId.INVOLUTE_GEAR_SPLINE
    assert fem.max_von_mises_mpa > 0 and fem.min_safety_factor > 0
    assert fem.disclaimer == FEM_MANDATORY_DISCLAIMER


def test_exact_bspline_spur_gear_and_din5480_spline_build(tmp_path: Path):
    fam = InvoluteGearSplineFamily()

    # 1) Spur gear with raised hub, H7 bore & DIN 6885 keyway
    p_gear = InvoluteGearSplineParams(
        part_name="SpurGear_m2_z20",
        material="42CrMo4",
        kind="spur_gear",
        module_mm=2.0,
        teeth_count=20,
        pressure_angle_deg=20.0,
        face_width_mm=18.0,
        bore_diameter_mm=14.0,
        hub_od_mm=28.0,
        hub_extension_mm=8.0,
        keyway_width_mm=5.0,
        keyway_depth_mm=2.3,
    )
    out1 = tmp_path / "gear"
    res1 = fam.build_step(p_gear, job_id="job_g1", output_dir=out1)
    assert (out1 / "model.step").stat().st_size > 5000
    assert (out1 / "preview.glb").stat().st_size > 1000
    assert res1.bbox_mm[0] == pytest.approx(44.0, abs=0.2)
    assert res1.bbox_mm[2] == pytest.approx(26.0, abs=0.2)

    qc = json.loads((out1 / "qc_plan.json").read_text(encoding="utf-8"))
    labels = " | ".join(it["label"] for it in qc["items"])
    assert "M_dk" in labels
    assert "Tandwijdte W_" in labels
    assert "H7" in labels
    assert "DIN 6885" in labels

    # 2) DIN 5480 external spline shaft (solid, alpha=30°, bore=0)
    p_spline = InvoluteGearSplineParams(
        part_name="DIN5480_W36x2x18",
        material="42CrMo4",
        kind="din5480_external_spline",
        module_mm=2.0,
        teeth_count=18,
        pressure_angle_deg=30.0,
        face_width_mm=30.0,
        bore_diameter_mm=0.0,
    )
    out2 = tmp_path / "spline"
    res2 = fam.build_step(p_spline, job_id="job_g2", output_dir=out2)
    assert (out2 / "model.step").stat().st_size > 5000
    assert res2.bbox_mm[0] == pytest.approx(37.8, abs=0.25)
    assert res2.bbox_mm[2] == pytest.approx(30.0, abs=0.2)


def test_gear_spline_registry_intake_and_api(tmp_path: Path):
    assert FamilyId.INVOLUTE_GEAR_SPLINE.value in [m["family_id"] for m in DEFAULT_FAMILY_REGISTRY.list_metadata()]

    intake = extract_family_params_deterministic(
        FamilyId.INVOLUTE_GEAR_SPLINE,
        "DIN 5480 spline moduul 2.5, z=18 tanden in 42CrMo4, breedte 25 mm, boring Ø20",
    )
    assert intake.extracted_params["kind"] == "din5480_external_spline"
    assert intake.extracted_params["module_mm"] == 2.5
    assert intake.extracted_params["teeth_count"] == 18
    assert intake.extracted_params["face_width_mm"] == 25.0

    settings = Settings(data_dir=tmp_path / "data", llm_enabled=False)
    app = create_app(settings)
    with TestClient(app) as client:
        cat = client.get("/api/families")
        assert cat.status_code == 200
        fids = [f["family_id"] for f in cat.json()["families"]]
        assert "involute_gear_spline" in fids

        val = client.post(
            "/api/families/involute_gear_spline/validate",
            json={
                "params": {
                    "part_name": "GearAPI",
                    "material": "42CrMo4",
                    "kind": "spur_gear",
                    "module_mm": 2.0,
                    "teeth_count": 24,
                    "pressure_angle_deg": 20.0,
                    "face_width_mm": 20.0,
                    "bore_diameter_mm": 16.0,
                }
            },
        )
        assert val.status_code == 200, val.text
        body = val.json()
        assert body["invariants"]["is_valid"] is True
        assert body["invariants"]["derived_dimensions"]["m_dk_mm"] > 50.0
        assert body["invariants"]["derived_dimensions"]["w_k_mm"] > 14.0
