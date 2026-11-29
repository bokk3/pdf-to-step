"""v6.1 vector-first extraction: exact geometry from the PDF vectors, the contour feature, SL-cycle NC."""

from __future__ import annotations

import math
import time
from pathlib import Path

import pytest

from app.schemas.part_spec import PartSpec
from app.services.cad_compiler import compile_part
from app.services.vector_reader import read_vector_drawing
from app.services.vector_semantics import relock_geometry, validate_semantics
from app.services.vector_spec_builder import build_part_spec
from tests.conftest import make_spec
from tests.vector_drawing import make_vector_drawing


@pytest.fixture(scope="module")
def reading(tmp_path_factory):
    pdf = make_vector_drawing(tmp_path_factory.mktemp("vec") / "synthetic_plate.pdf")
    return read_vector_drawing(pdf)


def _loop(rd, shape: str, near: tuple[float, float]):
    def centre(li):
        s = li.shape
        if s["shape"] in ("circle", "rect"):
            return s["center"]
        if s["shape"] == "slot":
            return [(s["start"][0] + s["end"][0]) / 2, (s["start"][1] + s["end"][1]) / 2]
        return [(li.bbox[0] + li.bbox[2]) / 2, (li.bbox[1] + li.bbox[3]) / 2]
    cands = [li for li in rd.loops if li.shape["shape"] == shape]
    return min(cands, key=lambda li: math.dist(centre(li), near))


def test_reader_scale_stock_and_views(reading):
    assert reading.ok, reading.reason
    assert reading.scale == 1.0
    assert reading.stock == (120.0, 80.0)
    assert reading.thickness == 15.0
    assert set(reading.views) >= {"plan", "front"}


def test_reader_exact_shapes(reading):
    hole = _loop(reading, "circle", (20, 60))
    assert hole.shape["center"] == [20.0, 60.0] and hole.shape["diameter"] == 10.0
    stack = [li for li in reading.loops if li.group]
    assert sorted(li.shape["diameter"] for li in stack) == [6.8, 8.5]
    assert len({li.group for li in stack}) == 1
    slot = _loop(reading, "slot", (50, 20))
    assert sorted([slot.shape["start"], slot.shape["end"]]) == [[40.0, 20.0], [60.0, 20.0]]
    assert slot.shape["width"] == 10.0
    pocket = _loop(reading, "rect", (85, 25))
    assert pocket.shape["center"] == [85.0, 25.0]
    assert (pocket.shape["length_x"], pocket.shape["width_y"], pocket.shape["corner_radius"]) == (30.0, 20.0, 5.0)
    assert "z-5" in pocket.texts
    d = _loop(reading, "contour", (47, 55))
    arcs = [g for g in d.shape["segments"] if g["type"] == "arc"]
    assert len(arcs) == 1 and (arcs[0]["cx"], arcs[0]["cy"]) == (50.0, 55.0)


def test_spec_from_reading_compiles(reading):
    big = max((li for li in reading.loops if li.group), key=lambda li: li.shape["diameter"])
    small = min((li for li in reading.loops if li.group), key=lambda li: li.shape["diameter"])
    sem = {"loops": {big.id: {"role": "hole", "through": True, "thread": "M8", "countersink": {"diameter": 8.5}},
                     small.id: {"role": "ignore"}}}
    spec = PartSpec.model_validate(build_part_spec(reading, sem, name="synthetic"))
    types = sorted(f.type for f in spec.features)
    assert types.count("hole") == 2 and "slot" in types and "pocket_rect" in types and "contour" in types
    pocket = next(f for f in spec.features if f.type == "pocket_rect")
    assert pocket.depth == 5.0  # from the "z-5" text inside the loop
    csk = next(f for f in spec.features if f.type == "hole" and f.countersink)
    assert csk.countersink.diameter == 8.5 and csk.thread == "M8" and (csk.center_x, csk.center_y) == (100.0, 60.0)
    res = compile_part(spec)
    assert not res.failed, [s.error for s in res.failed]
    assert res.shape.volume < 120 * 80 * 15


def test_semantics_validation_and_geometry_lock(reading):
    with pytest.raises(ValueError, match="unknown loop"):
        validate_semantics({"loops": {"L99": {"role": "hole"}}}, reading)
    with pytest.raises(ValueError, match="island needs"):
        validate_semantics({"loops": {reading.loops[0].id: {"role": "island"}}}, reading)
    locked = build_part_spec(reading, {}, name="synthetic")
    moved = {**locked, "features": [{**f, "center_x": f["center_x"] + 3} if "center_x" in f else f
                                    for f in locked["features"]][1:]}
    back = relock_geometry(moved, locked)
    assert {f["id"]: f.get("center_x") for f in back["features"]} == {f["id"]: f.get("center_x") for f in locked["features"]}


def _square_contour(mode: str, depth: float, **extra) -> dict:
    return {"id": "C1", "type": "contour", "mode": mode, "start_x": 25, "start_y": 25, "depth": depth,
            "segments": [{"type": "line", "x": 75, "y": 25}, {"type": "line", "x": 75, "y": 75},
                         {"type": "line", "x": 25, "y": 75}, {"type": "line", "x": 25, "y": 25}], **extra}


def test_contour_island_and_pocket_volumes():
    island = compile_part(make_spec([_square_contour("island", 5)], L=100, W=100, T=10))
    assert not island.failed
    assert island.shape.volume == pytest.approx(100 * 100 * 10 - (100 * 100 - 50 * 50) * 5, rel=1e-6)
    pocket = compile_part(make_spec([_square_contour("pocket", 4)], L=100, W=100, T=10))
    assert pocket.shape.volume == pytest.approx(100 * 100 * 10 - 50 * 50 * 4, rel=1e-6)
    # a full-round end: line + 180 deg arc ("D"), pocket area = 10*20 + pi*10^2/2
    d = {"id": "D", "type": "contour", "start_x": 40, "start_y": 45, "depth": 2, "segments": [
        {"type": "line", "x": 50, "y": 45}, {"type": "arc", "x": 50, "y": 65, "cx": 50, "cy": 55, "dir": "ccw"},
        {"type": "line", "x": 40, "y": 65}, {"type": "line", "x": 40, "y": 45}]}
    res = compile_part(make_spec([d], L=100, W=100, T=10))
    assert res.shape.volume == pytest.approx(100 * 100 * 10 - (200 + math.pi * 50) * 2, rel=1e-4)


def test_all_top_edges_chamfer_breaks_rims_not_floors():
    from app.services.cad_compiler import _top_edge_loops

    pocket = {"id": "P1", "type": "pocket_rect", "center_x": 50, "center_y": 50, "length_x": 30, "width_y": 20,
              "corner_radius": 5, "depth": 5}
    plain = compile_part(make_spec([pocket], L=100, W=100, T=10))
    spec = make_spec([pocket], L=100, W=100, T=10,
                     edge_treatments=[{"id": "E1", "type": "chamfer", "size": 0.5, "target": "all_top_edges"}])
    res = compile_part(spec)
    assert not res.failed and not res.warnings
    assert res.shape.volume < plain.shape.volume  # outline + pocket rim chamfered
    # the pocket floor (an up-facing face with only concave edges) contributes no loop
    loops = _top_edge_loops(plain.shape)
    zs = {round(e.center().Z, 3) for lp in loops for e in lp}
    assert zs == {0.0}


def test_contour_validation():
    with pytest.raises(ValueError, match="not closed"):
        make_spec([{**_square_contour("pocket", 4), "segments": _square_contour("pocket", 4)["segments"][:3]}])
    bad_arc = {"id": "A", "type": "contour", "start_x": 0, "start_y": 0, "depth": 1, "segments": [
        {"type": "arc", "x": 10, "y": 0, "cx": 4, "cy": 0, "dir": "ccw"}, {"type": "line", "x": 0, "y": 0}]}
    with pytest.raises(ValueError, match="not on one circle"):
        make_spec([bad_arc])


def test_contour_tool_limit():
    spec = make_spec([_square_contour("pocket", 4)], L=100, W=100, T=10)
    assert spec.features[0].tool_limit() == (None, 4)  # four sharp convex corners the cutter cannot reach
    spec = make_spec([_square_contour("island", 4)], L=100, W=100, T=10)
    assert spec.features[0].tool_limit() == (None, 0)  # cutter outside a square island: corners are fine


def test_nc_sl_cycles_for_island_and_steps(settings):
    from app.services.nc_generator import generate_nc_skeleton
    from app.services.nc_planner import load_machine_profiles

    spec = make_spec([_square_contour("island", 5),
                      {"id": "S1", "type": "step_cut", "x_min": 0, "x_max": 20, "y_min": 0, "y_max": 100, "depth": 2}],
                     L=100, W=100, T=10)
    profiles = {p.id: p for p in load_machine_profiles(settings).profiles}
    hh = next(p for k, p in profiles.items() if k.startswith("hh_"))
    _, code, plan = generate_nc_skeleton(spec, hh, job_id="t", settings=settings, allow_placeholder_tools=True)
    assert "CYCL DEF 14.1 CONTOUR LABEL" in code and "CYCL DEF 22" in code and "CYCL DEF 24" in code
    assert " RR" in code and " RL" in code  # island label with RR, frame / step labels with RL
    assert "FN 0: Q1 =" in code.split("CYCL DEF 24")[1]  # globals restored after CYCL 20
    assert len(plan.contour_programs) == 3  # step + island frame + island contour
    iso = next(p for k, p in profiles.items() if k.startswith("iso"))
    _, gcode, _ = generate_nc_skeleton(spec, iso, job_id="t", settings=settings, allow_placeholder_tools=True)
    assert "G42" in gcode and "G40" in gcode


def test_upload_vector_pdf_without_fixture_uses_vector_geometry(client_factory, fixtures_dir, tmp_path):
    from app.services.deepseek_client import MockDeepSeekClient

    pdf = make_vector_drawing(tmp_path / "unknown_vector_part.pdf")
    with client_factory(MockDeepSeekClient([fixtures_dir], vector_defaults=True)) as c:
        r = c.post("/api/jobs", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")})
        assert r.status_code in (200, 201, 202), r.text
        jid = r.json()["job_id"]
        t0 = time.time()
        while time.time() - t0 < 240:
            job = c.get(f"/api/jobs/{jid}").json()
            if job["status"] in ("ready", "failed", "awaiting_dimensions") and not job["running"]:
                break
            time.sleep(0.3)
        assert job["status"] == "ready", job.get("error")
        spec = job["part_spec"]
        assert spec["stock"] == {**spec["stock"], "length_x": 120.0, "width_y": 80.0, "thickness_z": 15.0}
        assert any(f["type"] == "contour" for f in spec["features"])
        assert job["versions"][0]["source"] == "vector"
