"""v4.0 Agent 27: 3D-DFM Engine v3 real B-Rep/mesh raycasting tests (thin walls, undercuts, tool reach)."""

from __future__ import annotations

from pathlib import Path

from build123d import Align, Box, Cylinder, Pos, export_step

from app.services.dual_input.dfm_3d import analyze_step_dfm_3d


def test_dfm_3d_detects_thin_wall_in_aluminum(tmp_path: Path, settings):
    # 100 x 60 x 20 block with 80 x 40 x 18.8 pocket -> 1.2 mm floor web
    part = Box(100, 60, 20, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Pos(0, 0, 1.2) * Box(80, 40, 18.8, align=(Align.CENTER, Align.CENTER, Align.MIN))
    step = tmp_path / "thin_wall.step"
    export_step(part, str(step))

    rep = analyze_step_dfm_3d(step, job_id="j_tw", material="AlMgSi1 (6082-T6)", settings=settings)
    tw = [f for f in rep.findings if f.category == "thin_wall"]
    assert tw, f"Expected thin_wall finding, got {rep.findings}"
    assert any(f.measured_value_mm is not None and abs(f.measured_value_mm - 1.2) < 0.2 for f in tw)


def test_dfm_3d_detects_t_slot_undercut(tmp_path: Path, settings):
    # Block 100 x 60 x 30 with blind T-slot (neck 10mm wide at top, wider 24mm undercut at bottom)
    part = Box(100, 60, 30, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Blind top neck: X [-5,5], Y [-20,20], Z [22,30]
    part -= Pos(0, 0, 22) * Box(10, 40, 8, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Blind wider undercut: X [-12,12], Y [-20,20], Z [10,22]
    part -= Pos(0, 0, 10) * Box(24, 40, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))
    step = tmp_path / "tslot_undercut.step"
    export_step(part, str(step))

    rep = analyze_step_dfm_3d(step, job_id="j_uc", material="AlMgSi1", settings=settings)
    uc = [f for f in rep.findings if f.category == "undercut"]
    assert uc, f"Expected undercut finding, got {rep.findings}"
    assert uc[0].face_indices


def test_dfm_3d_detects_tool_reach_error_on_deep_small_hole(tmp_path: Path, settings):
    # 60 x 60 x 60 block with a 50 mm deep Ø4.0 hole (tools.json T05 Ø4 only has 11 mm flute)
    part = Box(60, 60, 60, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Pos(0, 0, 10) * Cylinder(radius=2.0, height=50.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    step = tmp_path / "deep_hole.step"
    export_step(part, str(step))

    rep = analyze_step_dfm_3d(step, job_id="j_tr", material="AlMgSi1", settings=settings)
    tr = [f for f in rep.findings if f.category == "tool_reach"]
    assert any(f.severity == "ERROR" and (f.measured_value_mm or 0) >= 49.0 for f in tr), rep.findings
    assert rep.error_count >= 1
