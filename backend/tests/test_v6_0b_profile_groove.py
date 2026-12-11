"""v6.0b tests: Generic ProfileGroove (revolve/sweep, proud top extension, DIN presets & undercut DFM)."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from app.config import Settings
from app.schemas.part_spec import (
    Hole,
    PartSpec,
    ProcessAttribute,
    ProfileGroove,
    Severity,
    Stock,
)
from app.services.cad_compiler import compile_part
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan, load_sop_recipe
from app.services.drawing_engine import callout_lines
from app.services.iso_template import DrawingFont
from app.services.qc_planner import build_qc_plan
from app.services.step_xcaf_exporter import classify_faces, load_palette
from app.services.verifier import dfm_rules


def test_tslot_din650_geometry_and_undercut_entry_exit_dfm():
    s = Settings()
    # 1) Open DIN 650 M10 T-slot (0..100 across stock length 100)
    tslot = ProfileGroove(
        id="G_TSLOT",
        face="top",
        section_type="t_slot",
        path_type="line",
        standard_preset="DIN650_M10",
        width=10.5,
        base_width=18.0,
        neck_depth=8.0,
        depth=18.0,
        start_x=0.0,
        start_y=35.0,
        end_x=100.0,
        end_y=35.0,
    )
    spec_open = PartSpec(
        part_name="T_Slot_Block",
        material="S355J2",
        stock=Stock(length_x=100, width_y=70, thickness_z=30),
        features=[tslot],
    )
    res = compile_part(spec_open)
    assert len(res.shape.solids()) == 1 and res.shape.solids()[0].is_valid
    expected_cut_vol = (10.5 * 8.0 + 18.0 * 10.0) * 100.0
    assert (100 * 70 * 30 - res.shape.volume) == pytest.approx(expected_cut_vol, rel=0.02)

    issues_open = dfm_rules(spec_open, s)
    assert not any(i.code == "UNDERCUT_NO_ENTRY" for i in issues_open)
    assert any(i.code == "UNDERCUT_GROOVE" and i.severity == Severity.info for i in issues_open)

    # 2) Blind closed T-slot (20..80) without start hole -> MUST emit DFM ERROR!
    blind_tslot = tslot.model_copy(update={"start_x": 20.0, "end_x": 80.0})
    spec_blind = PartSpec(stock=Stock(length_x=100, width_y=70, thickness_z=30), features=[blind_tslot])
    issues_blind = dfm_rules(spec_blind, s)
    err = next((i for i in issues_blind if i.code == "UNDERCUT_NO_ENTRY"), None)
    assert err is not None and err.severity == Severity.error
    assert "Ø18" in (err.suggestion or "")

    # 3) Same blind T-slot WITH relief entry hole Ø18 depth 18 at (20, 35) -> DFM error cleared!
    spec_relief = PartSpec(
        stock=Stock(length_x=100, width_y=70, thickness_z=30),
        features=[
            blind_tslot,
            Hole(id="H_ENTRY", face="top", center_x=20.0, center_y=35.0, diameter=18.0, depth=18.0, through_all=False),
        ],
    )
    issues_relief = dfm_rules(spec_relief, s)
    assert not any(i.code == "UNDERCUT_NO_ENTRY" for i in issues_relief)


def test_circular_oring_revolve_dovetail_semicircle_and_polyline(tmp_path: Path):
    # 1) Circular O-ring groove built via revolve() — exact torus-rectangular volume 2*pi*R*w*d
    oring = ProfileGroove(
        id="G_ORING",
        face="top",
        section_type="rectangular",
        path_type="circle",
        standard_preset="ORING_D40",
        center_x=50.0,
        center_y=40.0,
        radius=20.0,
        width=2.6,
        depth=2.0,
    )
    spec_oring = PartSpec(stock=Stock(length_x=100, width_y=80, thickness_z=20), features=[oring])
    res_o = compile_part(spec_oring)
    assert len(res_o.shape.solids()) == 1 and res_o.shape.solids()[0].is_valid
    expected_oring_vol = 2.0 * math.pi * 20.0 * 2.6 * 2.0
    assert (100 * 80 * 20 - res_o.shape.volume) == pytest.approx(expected_oring_vol, rel=0.02)

    # 2) Combined plate: 60° dovetail + semicircle oil groove + L-polyline V-groove + Layer-0 grinding on dovetail
    dove = ProfileGroove(
        id="G_DOVE",
        face="top",
        section_type="dovetail",
        path_type="line",
        standard_preset="DOVETAIL_60",
        width=12.0,
        depth=8.0,
        dovetail_angle_deg=60.0,
        start_x=0.0,
        start_y=20.0,
        end_x=100.0,
        end_y=20.0,
    )
    oil_semi = ProfileGroove(
        id="G_OIL",
        face="top",
        section_type="semicircle",
        path_type="line",
        width=4.0,
        depth=2.0,
        start_x=15.0,
        start_y=55.0,
        end_x=85.0,
        end_y=55.0,
    )
    v_poly = ProfileGroove(
        id="G_POLY",
        face="top",
        section_type="v_groove",
        path_type="polyline",
        width=4.0,
        depth=2.0,
        points_2d=[(15.0, 65.0), (50.0, 65.0), (50.0, 75.0)],
    )
    spec_mix = PartSpec(
        part_name="Groove_Test_Plate",
        material="42CrMo4",
        stock=Stock(length_x=100, width_y=80, thickness_z=25),
        features=[dove, oil_semi, v_poly],
        process_attributes=[
            ProcessAttribute(id="PM_DOVE", process="surface_grinding", target="feature:G_DOVE:wall", ra_um=0.4)
        ],
    )
    res_mix = compile_part(spec_mix)
    assert len(res_mix.shape.solids()) == 1 and res_mix.shape.solids()[0].is_valid
    assert res_mix.shape.volume < 100 * 80 * 25

    # XCAF coloring picks up Layer-0 grinding bound to the dovetail groove walls
    palette = load_palette(Settings(data_dir=tmp_path / "data"))
    coloring = classify_faces(res_mix.shape, spec_mix, palette)
    assert coloring.counts.get("grinding", 0) >= 2

    # 7-step SOP warns about 2-step undercut cutter for dovetail
    recipe = load_sop_recipe("standard_milling_steel")
    plan = compile_sop_execution_plan("job_v60b", spec_mix.model_dump(mode="json"), recipe, [])
    assert any("G_DOVE" in w and "dovetail" in w for w in plan.warnings)

    # QC planner adds width & depth checks for ProfileGroove
    qc = build_qc_plan(spec_mix, job_id="job_v60b", version=1)
    assert any("G_DOVE" in it.label and "breedte" in it.label and it.critical for it in qc.items)

    # Drawing callouts format cleanly
    font = DrawingFont()
    assert "DOVETAIL DOVETAIL_60 60°" in callout_lines(dove, font, ".")[0]
    assert "GROOVE ORING_D40 Ø40" in callout_lines(oring, font, ".")[0]
