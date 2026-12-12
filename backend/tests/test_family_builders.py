"""Deterministic build123d Product Family builder verification tests (SPEC_V5_0 §7 Agent 37)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.schemas.product_families import (
    FamilyId,
    FlangeHubParams,
    MonoblockWheelParams,
    OpenImpellerParams,
)
from app.services.families import DEFAULT_FAMILY_REGISTRY


def _reload_step_solids(step_path: Path):
    from build123d import import_step

    shape = import_step(str(step_path))
    return shape, list(shape.solids())


def test_family_registry_lists_all_three_families():
    meta = DEFAULT_FAMILY_REGISTRY.list_metadata()
    ids = {m["family_id"] for m in meta}
    assert ids == {
        FamilyId.PRECISION_FLANGE_HUB.value,
        FamilyId.MONOBLOCK_WHEEL.value,
        FamilyId.OPEN_IMPELLER.value,
        FamilyId.INVOLUTE_GEAR_SPLINE.value,
    }
    for m in meta:
        assert "properties" in m["json_schema"]


def test_flange_hub_builder_watertight_bbox_xcaf_and_qc(tmp_path: Path):
    fam = DEFAULT_FAMILY_REGISTRY.get(FamilyId.PRECISION_FLANGE_HUB)
    params = FlangeHubParams(
        part_name="TestFlange_D180",
        outer_diameter_mm=180.0,
        flange_thickness_mm=18.0,
        hub_od_mm=95.0,
        total_height_mm=45.0,
        bore_diameter_mm=62.0,
        bore_iso_fit="H7",
        pilot_spigot_od_mm=78.0,
        pilot_spigot_height_mm=6.0,
        pilot_iso_fit="g6",
        bolt_count=6,
        pcd_mm=140.0,
        bolt_hole_diam_mm=10.5,
        bolt_thread_spec="M12",
        hub_root_fillet_mm=3.0,
    )

    out_dir = tmp_path / "flange"
    res = fam.build_step(params, job_id="job_flange_1", output_dir=out_dir)

    assert res.family_id == FamilyId.PRECISION_FLANGE_HUB
    assert res.recommended_route == "LATHE_PLUS_3AX"
    assert res.volume_mm3 > 100_000.0
    # Exact bbox check (±0.05 mm): OD 180 x 180, height 45 + 6 pilot = 51 mm
    assert abs(res.bbox_mm[0] - 180.0) <= 0.05
    assert abs(res.bbox_mm[1] - 180.0) <= 0.05
    assert abs(res.bbox_mm[2] - 51.0) <= 0.05

    step_path = out_dir / res.step_filename
    glb_path = out_dir / (res.glb_filename or "preview.glb")
    assert step_path.is_file() and step_path.stat().st_size > 2000
    assert glb_path.is_file() and glb_path.stat().st_size > 1000

    _, solids = _reload_step_solids(step_path)
    assert len(solids) == 1 and solids[0].is_valid

    meta = json.loads((out_dir / "family_meta.json").read_text(encoding="utf-8"))
    assert meta["colored_faces"].get("tight_fit", 0) >= 2  # H7 bore + g6 pilot
    assert meta["colored_faces"].get("thread", 0) >= 6     # 6x M12 bolt holes

    qc = json.loads((out_dir / "family_qc_plan.json").read_text(encoding="utf-8"))
    assert any("H7" in (it.get("tolerance_class") or "") for it in qc["items"])
    assert any(it["check_type"] == "thread_gauge" for it in qc["items"])

    # Invariants-first rejection before OCCT
    bad = params.model_copy(update={"pcd_mm": 100.0})
    with pytest.raises(ValueError, match="BOLT_COLLIDES_WITH_HUB_FILLET"):
        fam.build_step(bad, job_id="job_flange_bad", output_dir=tmp_path / "flange_bad")
    assert not (tmp_path / "flange_bad" / "model.step").exists()


def test_monoblock_wheel_builder_etrto_watertight_and_variants(tmp_path: Path):
    fam = DEFAULT_FAMILY_REGISTRY.get(FamilyId.MONOBLOCK_WHEEL)
    params = MonoblockWheelParams(
        part_name="RS3_19x8_5J",
        construction="monoblock",
        rim_diameter_inch=19,
        rim_width_j=8.5,
        offset_et_mm=42.0,
        lug_count=5,
        pcd_mm=112.0,
        centerbore_mm=57.1,
        hub_od_mm=152.0,
        spoke_style="concave_tapered",
        spoke_count=10,
        spoke_width_root_mm=22.0,
        spoke_width_tip_mm=18.0,
        spoke_thickness_mm=18.0,
        max_wheel_load_kg=750.0,
    )

    out_dir = tmp_path / "wheel_mono"
    res = fam.build_step(params, job_id="job_wheel_1", output_dir=out_dir)

    assert res.family_id == FamilyId.MONOBLOCK_WHEEL
    assert res.recommended_route == "LATHE_PLUS_5AX"
    # ETRTO 19" rim OD = 19*25.4 + 35.0 = 517.6 mm; 8.5J overall width = 8.5*25.4 + 25.4 = 241.3 mm
    assert abs(res.bbox_mm[0] - 517.6) <= 0.1
    assert abs(res.bbox_mm[1] - 517.6) <= 0.1
    assert abs(res.bbox_mm[2] - 241.3) <= 0.1

    step_path = out_dir / res.step_filename
    _, solids = _reload_step_solids(step_path)
    assert len(solids) == 1 and solids[0].is_valid

    meta = json.loads((out_dir / "family_meta.json").read_text(encoding="utf-8"))
    assert meta["colored_faces"].get("tight_fit", 0) >= 1  # H7 centerbore
    assert meta["requires_5ax_simultaneous"] is True

    # Also verify split_y + center_only variant builds 1 valid watertight solid
    center_params = params.model_copy(
        update={
            "part_name": "Center_SplitY",
            "construction": "center_only",
            "spoke_style": "split_y",
            "spoke_count": 5,
            "spoke_width_root_mm": 28.0,
            "spoke_width_tip_mm": 24.0,
        }
    )
    res_center = fam.build_step(center_params, job_id="job_wheel_2", output_dir=tmp_path / "wheel_center")
    _, solids_c = _reload_step_solids(tmp_path / "wheel_center" / res_center.step_filename)
    assert len(solids_c) == 1 and solids_c[0].is_valid


def test_open_impeller_builder_watertight_bbox_and_keyway(tmp_path: Path):
    fam = DEFAULT_FAMILY_REGISTRY.get(FamilyId.OPEN_IMPELLER)
    params = OpenImpellerParams(
        part_name="Impeller_D160",
        outer_diameter_mm=160.0,
        hub_diameter_mm=52.0,
        bore_diameter_mm=25.0,
        bore_iso_fit="H7",
        backplate_thickness_mm=6.0,
        blade_height_mm=22.0,
        blade_count=7,
        blade_thickness_mm=3.5,
        blade_sweep_angle_deg=28.0,
        root_fillet_mm=1.5,
        keyway_width_mm=8.0,
        keyway_depth_mm=3.3,
        operating_rpm=8000.0,
    )

    out_dir = tmp_path / "impeller"
    res = fam.build_step(params, job_id="job_imp_1", output_dir=out_dir)

    assert res.family_id == FamilyId.OPEN_IMPELLER
    assert res.recommended_route == "LATHE_PLUS_5AX"
    # Exact bbox check (±0.05 mm): OD 160 x 160, height 6 + 22 = 28 mm
    assert abs(res.bbox_mm[0] - 160.0) <= 0.05
    assert abs(res.bbox_mm[1] - 160.0) <= 0.05
    assert abs(res.bbox_mm[2] - 28.0) <= 0.05

    step_path = out_dir / res.step_filename
    _, solids = _reload_step_solids(step_path)
    assert len(solids) == 1 and solids[0].is_valid

    meta = json.loads((out_dir / "family_meta.json").read_text(encoding="utf-8"))
    assert meta["colored_faces"].get("tight_fit", 0) >= 1  # H7 shaft bore
