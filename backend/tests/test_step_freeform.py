"""v6.1 'final boss' STEP intake: a blind countersunk drilled hole (crashed the recogniser) and the polygonal
hidden-line projection for heavy free-form parts (exact HLR blocked the CAD worker for many minutes)."""

from __future__ import annotations

from build123d import Box, Pos

from app.schemas.part_spec import PartSpec
from app.services import hlr
from app.services.cad_compiler import compile_part, export_step_file
from app.services.step_ingestor import analyze


def test_blind_countersunk_hole_with_drill_tip_is_recognised(tmp_path):
    spec = PartSpec.model_validate({
        "stock": {"length_x": 40, "width_y": 30, "thickness_z": 20},
        "features": [{"id": "H1", "type": "hole", "center_x": 20, "center_y": 15, "diameter": 6.8, "depth": 10,
                      "tip_angle_deg": 118, "countersink": {"diameter": 10, "angle_deg": 90}}]})
    p = tmp_path / "csk_blind.step"
    export_step_file(compile_part(spec).shape, p)
    _, a = analyze(p, "csk_blind")
    holes = [f for f in a.spec.features if f.type == "hole"]
    assert len(holes) == 1
    h = holes[0]
    assert abs(h.diameter - 6.8) < 1e-3 and h.countersink and abs(h.countersink.diameter - 10) < 1e-3
    assert h.tip_angle_deg and abs(h.tip_angle_deg - 118) < 0.5


def test_heavy_shapes_use_the_polygonal_projection(monkeypatch):
    part = Pos(20, 15, -10) * Box(40, 30, 20) - Pos(20, 15, 0) * Box(10, 10, 10)
    assert not hlr.is_heavy(part)
    monkeypatch.setattr(hlr, "HEAVY_FACES", 5)
    assert hlr.is_heavy(part)
    vis, hid = hlr.project_to_viewport(part, (20, 15, 500), (0, 1, 0), (20, 15, -10))
    assert len(vis) >= 8 and len(hid) == 0  # visible sharp edges + silhouettes, no hidden-line clutter
    xs = [p.X for e in vis for p in (e @ 0, e @ 1)]
    assert max(xs) - min(xs) > 39  # the 40 mm block, in viewport coordinates
