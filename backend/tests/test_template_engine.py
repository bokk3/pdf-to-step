"""v2.5: parametric workshop templates -> PartSpec 2.0 -> STEP + ISO drawing, zero AI (SPEC_V2_5 §2.3)."""

from __future__ import annotations

import math
import time
from pathlib import Path

import pytest

from app.schemas.template import TemplateFromJobRequest
from app.services import template_engine as te
from app.services.cad_compiler import compile_part
from app.services.verifier import build_report
from tests.test_api import wait_terminal

BUILTINS = [
    "adapter_plate_rect",
    "bearing_pillow_block",
    "din_flange_en1092",
    "fixture_subplate",
    "flange_bolt_circle",
    "spacer_bushing",
]


def tpl(settings, tid):
    return te.get_template(settings, tid)


def test_five_builtins_are_shipped(settings):
    assert sorted(t.template_id for t in te.list_templates(settings)) == BUILTINS
    assert sorted(p.stem for p in (settings.data_dir / "templates" / "builtin").glob("*.json")) == BUILTINS
    for t in te.list_templates(settings):
        assert t.origin == "builtin" and 4 <= len(t.parameters) <= 12 and t.constraints


@pytest.mark.parametrize("tid", BUILTINS)
def test_builtin_compiles_to_a_valid_step_and_drawing(settings, tmp_path, tid):
    from app.services.drawing_engine import generate_drawing

    t0 = time.perf_counter()
    spec = te.instantiate(tpl(settings, tid), {})
    res = compile_part(spec, strict=True)
    elapsed = time.perf_counter() - t0
    assert elapsed < 2.0, elapsed
    assert len(res.shape.solids()) == 1 and res.shape.is_valid and not res.failed
    rep = build_report(spec, 1, res.shape, res.feature_status, settings)
    assert rep.passed, [i.message for i in rep.errors]
    assert spec.schema_version == "2.0" and spec.input_source == "manual"
    generate_drawing(spec, res.shape, tmp_path)
    pdf = tmp_path / "drawing.pdf"
    assert pdf.read_bytes()[:5] == b"%PDF-"


def test_flange_polar_pattern_and_constraints(settings):
    t = tpl(settings, "flange_bolt_circle")
    spec = te.instantiate(t, {"bolt_count": 8, "bolt_circle_dia": 90, "outer_size": 130, "counterbored": True})
    bolts = [f for f in spec.features if f.id.startswith("bolt_")]
    assert len(bolts) == 8 and spec.part_name == "Flens_BC90_8x"
    for i, b in enumerate(bolts):  # x_i = cx + R cos(2 pi i / N)
        a = 2 * math.pi * i / 8
        assert (b.center_x, b.center_y) == pytest.approx((65 + 45 * math.cos(a), 65 + 45 * math.sin(a)), abs=1e-6)
        assert b.counterbore and b.counterbore.diameter == pytest.approx(16.2)
    bore = next(f for f in spec.features if f.id == "center_bore")
    assert bore.tolerance == "H7"
    assert te.instantiate(t, {"center_bore_fit": "NONE"}).features[0].tolerance is None

    pv = te.preview(t, {"bolt_circle_dia": 50, "center_bore_dia": 40})
    assert not pv.ok and any("steekcirkel" in e.message_nl.lower() for e in pv.errors)
    pv = te.preview(t, {"bolt_count": 2, "outer_size": 9999, "material": "Gold"})
    keys = {e.key for e in pv.errors}
    assert {"bolt_count", "outer_size", "material"} <= keys
    assert te.preview(t, {"nope": 1}).errors[0].key == "nope"


def test_grid_mirror_and_when(settings):
    sub = te.instantiate(tpl(settings, "fixture_subplate"), {"length": 300, "width": 200, "pitch": 50, "margin": 25})
    grid = [f for f in sub.features if f.id.startswith("grid_")]
    assert len(grid) == 6 * 4 and {f.thread for f in grid} == {"M8"}
    xs = sorted({f.center_x for f in grid})
    assert xs == pytest.approx([25, 75, 125, 175, 225, 275])
    no_chamfer = te.instantiate(tpl(settings, "adapter_plate_rect"), {"chamfer": 0})
    assert no_chamfer.edge_treatments == []
    spec = {"features": [{"id": "A", "type": "hole", "center_x": 10, "center_y": 20, "diameter": 3}]}
    te.expand_patterns(spec, [{"kind": "mirror_pattern", "source_ids": ["A"], "axis": "xy", "about_x": 50, "about_y": 40}])
    assert [(f["id"], f["center_x"], f["center_y"]) for f in spec["features"][1:]] == [
        ("A_mx", 90, 20), ("A_my", 10, 60), ("A_mxy", 90, 60)]


def test_hex_bushing_and_multiside_pillow_block(settings):
    hexb = te.instantiate(tpl(settings, "spacer_bushing"), {"shape": "hex", "outer": 24})
    assert hexb.outer_profile.type == "polygon" and len(hexb.outer_profile.points_2d) == 6
    assert hexb.stock.length_x == pytest.approx(2 * 24 / math.sqrt(3))
    block = te.instantiate(tpl(settings, "bearing_pillow_block"), {})
    assert {f.face for f in block.features} == {"front", "bottom"}
    from app.services.setup_planner import plan_setups

    plan = plan_setups(block)
    assert plan.min_setups_3axis == 3 and plan.min_setups_5axis_3plus2 == 2


def test_template_api_zero_ai(client_factory, settings):
    from app.services.deepseek_client import MockDeepSeekClient

    llm = MockDeepSeekClient([])
    with client_factory(llm) as client:
        assert client.get("/api/templates/sketch-a4.pdf").status_code == 200  # v1.1 sketch template is not shadowed
        lst = client.get("/api/templates").json()
        assert [t["template_id"] for t in lst] == BUILTINS
        full = client.get("/api/templates/flange_bolt_circle").json()
        assert full["parameters"][0]["key"] == "shape"
        pv = client.post("/api/templates/flange_bolt_circle/preview", json={"params": {"bolt_count": 4}}).json()
        assert pv["ok"] and len(pv["part_spec"]["features"]) == 5
        bad = client.post("/api/templates/flange_bolt_circle/instantiate", json={"params": {"bolt_circle_dia": 30}})
        assert bad.status_code == 422 and bad.json()["detail"][0]["message_nl"]
        r = client.post("/api/templates/adapter_plate_rect/instantiate", json={"params": {"length": 120}})
        assert r.status_code == 202, r.text
        job = wait_terminal(client, r.json()["job_id"])
        assert job["status"] == "ready" and job["versions"][0]["source"] == "template"
        vdir = settings.jobs_dir / job["job_id"] / "versions" / "v1"
        for name in ("model.step", "preview.glb", "drawing.pdf", "setup_sheet.pdf"):
            assert (vdir / name).exists(), name

        saved = client.post(f"/api/templates/from-job/{job['job_id']}", json={
            "template_id": "my_plate", "name": "Mijn plaat",
            "parameters": [{"path": "stock.thickness_z", "key": "dikte"},
                           {"path": "features.center_bore.diameter", "key": "boring"}]})
        assert saved.status_code == 201, saved.text
        assert (settings.data_dir / "templates" / "custom" / "my_plate.json").exists()
        mine = client.post("/api/templates/my_plate/preview", json={"params": {"dikte": 12, "boring": 30}}).json()
        assert mine["ok"] and mine["part_spec"]["stock"]["thickness_z"] == 12
        assert next(f for f in mine["part_spec"]["features"] if f["id"] == "center_bore")["diameter"] == 30
        assert client.post(f"/api/templates/from-job/{job['job_id']}", json={
            "template_id": "flange_bolt_circle", "name": "x"}).status_code == 422  # built-in id

        blank = client.post("/api/jobs/blank", json={"length_x": 150, "width_y": 80, "thickness_z": 20})
        assert blank.status_code == 202
        b = wait_terminal(client, blank.json()["job_id"])
        assert b["status"] == "ready" and b["part_spec"]["schema_version"] == "2.0" and b["part_spec"]["features"] == []
        assert llm.calls == []  # templates and blank parts never call the model


def test_template_from_spec_rejects_non_numbers(settings):
    spec = te.instantiate(tpl(settings, "adapter_plate_rect"), {})
    with pytest.raises(te.TemplateFailure):
        te.template_from_spec(spec, TemplateFromJobRequest(template_id="x1", name="x", parameters=[
            {"path": "material", "key": "m"}]), "job")
    t = te.template_from_spec(spec, TemplateFromJobRequest(template_id="x1", name="x"), "job")
    assert [p.key for p in t.parameters] == ["length_x", "width_y", "thickness_z"]
    again = te.instantiate(t, {})
    assert again.stock == spec.stock and len(again.features) == len(spec.features)
    assert Path(te.BUILTIN_DIR).name == "builtin"
