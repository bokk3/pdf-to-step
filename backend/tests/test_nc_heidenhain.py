"""v3.0 Agent 17: deterministic Heidenhain TNC skeleton generation (SPEC_V3_0 §2)."""

from __future__ import annotations

import re

import pytest

from app.schemas.part_spec import DFMIssue, DFMReport, PartSpec, Severity
from app.services.nc_generator import NCSafetyError, generate_nc_skeleton, number_heidenhain_blocks
from app.services.nc_planner import get_machine_profile, load_machine_profiles
from app.services.tool_library import load_tools
from tests.conftest import load_fixture, make_spec


@pytest.fixture
def demo_spec() -> PartSpec:
    return load_fixture("v3_demo_3plus2")


def _plate_no_tilt(demo: PartSpec) -> PartSpec:
    d = demo.model_dump(mode="json")
    d["tilted_planes"] = []
    d["features"] = [f for f in d["features"] if not f["face"].startswith("plane:")]
    return PartSpec.model_validate(d)


def _assert_block_numbering(code: str) -> None:
    lines = [ln for ln in code.splitlines() if ln.strip()]
    assert lines[0] == f"0 {lines[0][2:]}" and lines[0].startswith("0 BEGIN PGM ")
    expected, prev_tilde = 0, False
    for ln in lines:
        if prev_tilde:
            assert not re.match(r"^\d+ ", ln), f"continuation line numbered: {ln!r}"
            assert ln.startswith("    Q"), ln
        else:
            m = re.match(r"^(\d+) ", ln)
            assert m, f"missing block number: {ln!r}"
            assert int(m.group(1)) == expected
            expected += 1
        prev_tilde = ln.endswith("~")
    assert "END PGM" in lines[-1]


def test_block_numbering_rule_unit():
    raw = "BEGIN PGM X MM\nCYCL DEF 200 BOREN ~\n    Q200=+2 ;A ~\n    Q201=-5 ;B\n\nCYCL CALL\nEND PGM X MM\n"
    out = number_heidenhain_blocks(raw).splitlines()
    assert out == ["0 BEGIN PGM X MM", "1 CYCL DEF 200 BOREN ~", "    Q200=+2 ;A ~", "    Q201=-5 ;B",
                   "2 CYCL CALL", "3 END PGM X MM"]


def test_heidenhain_2_5d_plate(settings, demo_spec):
    spec = _plate_no_tilt(demo_spec)
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    fname, code, plan = generate_nc_skeleton(spec, prof, job_id="j1", settings=settings)
    assert fname.endswith(".h")
    _assert_block_numbering(code)
    assert "DRAFT SIMULATOR SKELETON" in code
    assert "BLK FORM 0.1 Z X+0.000 Y+0.000 Z-20.000" in code
    for cyc in ("CYCL DEF 232", "CYCL DEF 251", "CYCL DEF 200", "CYCL DEF 207"):
        assert cyc in code, cyc
    # shared LBL: M8 pattern called by spot, core drill and tap
    m8 = next(p for p in plan.hole_patterns if "M8" in p.description)
    assert len(m8.points) == 4
    assert code.count(f"CALL LBL {m8.lbl}") == 3
    assert code.count(f"LBL {m8.lbl}\n") == 1 or re.search(rf"^\d+ LBL {m8.lbl}$", code, re.M)
    h7 = next(p for p in plan.hole_patterns if "H7" in p.description)
    assert len(h7.points) == 2
    assert "RUIMEN 2x" in code
    assert "Q239=+1.250" in code  # M8 coarse pitch
    assert "PLANE SPATIAL" not in code
    assert not any(t.is_placeholder for t in plan.used_tools)


def test_tilted_plane_5ax(settings, demo_spec):
    prof = get_machine_profile(settings, "hh_tnc640_5ax")
    _, code, plan = generate_nc_skeleton(demo_spec, prof, job_id="j1", settings=settings)
    _assert_block_numbering(code)
    assert "PLANE SPATIAL SPA+30.000 SPB+0.000 SPC+0.000 STAY SEQ- TABLE ROT" in code
    assert code.count("PLANE RESET STAY") >= 3
    assert plan.has_tilted_planes


def test_tilted_plane_rejected_on_3ax(settings, demo_spec):
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    with pytest.raises(NCSafetyError) as ei:
        generate_nc_skeleton(demo_spec, prof, job_id="j1", settings=settings)
    assert any("PLANE SPATIAL" in e for e in ei.value.errors)


def test_dfm_error_blocks(settings, demo_spec):
    spec = _plate_no_tilt(demo_spec)
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    rep = DFMReport(spec_version=1, passed=False,
                    issues=[DFMIssue(code="GEOM_INVALID", severity=Severity.error, message="kapot")])
    with pytest.raises(NCSafetyError) as ei:
        generate_nc_skeleton(spec, prof, job_id="j1", settings=settings, report=rep)
    assert any("GEOM_INVALID" in e for e in ei.value.errors)


def test_travel_limit_blocks(settings):
    spec = make_spec(L=900.0, W=100.0, T=20.0)
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    with pytest.raises(NCSafetyError) as ei:
        generate_nc_skeleton(spec, prof, job_id="j1", settings=settings)
    assert any("machinebereik" in e for e in ei.value.errors)


def test_missing_tool_and_placeholder(settings):
    spec = make_spec([{"id": "M20", "type": "hole", "center_x": 50, "center_y": 30, "diameter": 20.0,
                       "thread": "M20", "depth": 15.0}], material="AlMg3")
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    with pytest.raises(NCSafetyError) as ei:
        generate_nc_skeleton(spec, prof, job_id="j1", settings=settings)
    assert any("Ontbrekend gereedschap" in e for e in ei.value.errors)
    _, code, plan = generate_nc_skeleton(spec, prof, job_id="j1", settings=settings, allow_placeholder_tools=True)
    assert "TOOL CALL 99 Z" in code
    assert "PLACEHOLDER TOOL T99" in code
    assert any("T99" in w for w in plan.safety.warnings)
    _assert_block_numbering(code)


def test_complex_3d_todo(settings):
    spec = make_spec([{"id": "C1", "type": "complex_3d", "description": "vrije vorm holte"}], material="AlMg3")
    prof = get_machine_profile(settings, "hh_tnc620_3ax")
    _, code, _ = generate_nc_skeleton(spec, prof, job_id="j1", settings=settings)
    assert "TODO IN CAM: C1" in code
    _assert_block_numbering(code)


def test_profiles_and_tools_seeded(settings):
    assert {p.id for p in load_machine_profiles(settings).profiles} >= {"hh_tnc640_5ax", "iso_haas_3ax"}
    assert load_tools(settings).tools
