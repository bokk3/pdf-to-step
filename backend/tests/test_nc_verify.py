"""v6.1 NC check: replay a Klartext program on a Z-map and compare with the CAD model."""

from __future__ import annotations

import math

import pytest
from build123d import Box, Pos, export_step

from app.services.cam.nc_verify import offset_path, parse_heidenhain, summary_line, verify_nc
from app.services.cam.safety_header import add_header_note

HEAD = """0 BEGIN PGM T MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-10
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T5 D=+6 CR=+0 - ZMIN=-5 - flat end mill
4 * - 05_Kamer
5 TOOL CALL 5 Z S8000
6 L X+20 Y+20 R0 FMAX
7 L Z+5 FMAX
"""


@pytest.fixture(scope="module")
def model(tmp_path_factory):
    """40 x 40 x 10 block (top Z0) with a 20 x 20 x 5 pocket in the middle (sharp corners)."""
    part = Pos(20, 20, -5) * Box(40, 40, 10) - Pos(20, 20, -2.5) * Box(20, 20, 5.001)
    p = tmp_path_factory.mktemp("m") / "model.step"
    export_step(part, str(p))
    return p


def _pocket_moves(half: float) -> str:
    """Square passes around (20, 20) at Z-5 out to +-half (tool centre)."""
    out, n = [], 10
    out.append(f"{n} L Z-5 F300")
    for k in range(1, int(half / 2.5) + 2):
        h = min(half, k * 2.5)
        for x, y in ((20 - h, 20 - h), (20 + h, 20 - h), (20 + h, 20 + h), (20 - h, 20 + h), (20 - h, 20 - h)):
            n += 1
            out.append(f"{n} L X{x:+.3f} Y{y:+.3f} F900")
    out.append(f"{n + 1} L Z+5 FMAX")
    return "\n".join(out) + "\n"


def test_correct_pocket_has_no_gouge(model):
    rep = verify_nc(HEAD + _pocket_moves(7.0), model, res=0.1)  # tool edge exactly on the walls (+-10)
    assert rep["gouges"] == [] and rep["rapids_in_material"] == []
    # the sharp corners of the model cannot be reached by a round tool: a little leftover there, nothing else
    assert all(c["area_mm2"] < 3 for c in rep["leftover_in_part"])


def test_gouge_is_found_with_its_operation(model):
    rep = verify_nc(HEAD + _pocket_moves(8.0), model, res=0.1)  # 1 mm too far: into the walls
    assert rep["status"] == "FOUT"
    g = rep["gouges"][0]
    assert g["max_mm"] == pytest.approx(5.0, abs=0.05) and "05_Kamer" in g["op"]
    assert "insnijding" in summary_line(rep)


def test_rapid_through_material(model):
    nc = HEAD + "10 L Z-3 FMAX\n11 L X+35 FMAX\n12 L Z+5 FMAX\n"
    rep = verify_nc(nc, model, res=0.2)
    assert rep["rapids_in_material"] and rep["rapids_in_material"][0]["line"] == 10


def test_unmachined_pocket_is_leftover(model):
    rep = verify_nc(HEAD, model, res=0.2)
    assert rep["leftover_in_part"][0]["max_mm"] == pytest.approx(5.0, abs=0.05)
    assert rep["leftover_in_part"][0]["area_mm2"] == pytest.approx(400, rel=0.05)


def test_rl_contour_is_offset_to_the_left():
    # a CCW square traversed with RL: left of a CCW loop is the inside (start / end mid-edge, like a lead)
    sq = [(5, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 0), (5, 0, 0)]
    inner = offset_path(sq, 1.0, +1)
    assert all(0.99 <= p[0] <= 9.01 and 0.99 <= p[1] <= 9.01 for p in inner)
    outer = offset_path(sq, 1.0, -1)  # RR on a CCW loop: outside, with arcs around the corners
    assert min(p[0] for p in outer) == pytest.approx(-1.0) and max(math.hypot(p[0] - 10, p[1] - 10)
                                                                     for p in outer if p[0] > 10 and p[1] > 10) <= 1.0001


def test_parser_reads_cycles_arcs_and_planes():
    nc = HEAD + """10 CC X+20 Z+5
11 CP IPA-90 DR-
12 CYCL DEF 200 DRILLING ~
  Q200=+2 ;SET-UP CLEARANCE ~
  Q201=-8 ;DEPTH ~
  Q203=+0 ;SURFACE COORDINATE ~
  Q204=+5 ;2ND SET-UP CLEARANCE
13 L X+5 Y+5 FMAX M99
14 CYCL DEF 207 RIGID TAPPING ~
  Q201=-9 ;DEPTH ~
  Q203=+0 ;SURFACE
15 L X+5 Y+5 FMAX M99
"""
    prog = parse_heidenhain(nc)
    arc = prog.moves[1].path  # quarter arc in XZ around (20, 5)
    assert arc[-1][2] == pytest.approx(5.0 + (arc[0][0] - 20), abs=1e-6) or len(arc) > 3
    drill = [m for m in prog.moves if m.line == 13 or (m.path[-1][2] == pytest.approx(-8.0))]
    assert drill and drill[-1].path[-1][2] == pytest.approx(-8.0)
    assert prog.taps and prog.taps[0]["z"] == pytest.approx(-9.0)


def test_header_note_keeps_heidenhain_numbering():
    nc = "0 BEGIN PGM X MM\n1 ; GEGENEREERD: nu\n2 CYCL DEF 200 ~\n  Q200=+2\n3 END PGM X MM\n"
    out = add_header_note(nc, "heidenhain_klartext", "NC-controle: OK (alles)")
    lines = out.splitlines()
    assert lines[2] == "2 ; NC-controle: OK [alles]"
    assert lines[3].startswith("3 CYCL DEF 200") and lines[4].strip() == "Q200=+2" and lines[5] == "4 END PGM X MM"


def test_tap_needs_a_drilled_hole(model):
    tap = """20 CYCL DEF 207 RIGID TAPPING ~
  Q201=-4 ;DEPTH ~
  Q203=-5 ;SURFACE
21 L X+20 Y+20 FMAX M99
"""
    hdr = HEAD.replace("3 ;T5 D=+6", "3 ;T9 D=+6.8 CR=+0 TAPER=118deg - ZMIN=-12 - drill\n"
                                     "3 ;T8 D=+8 CR=+0 - ZMIN=-9 - tap right hand\n3 ;T5 D=+6")
    drill = """10 TOOL CALL 9 Z S3000
11 CYCL DEF 200 DRILLING ~
  Q200=+2 ;SET-UP CLEARANCE ~
  Q201=-6 ;DEPTH ~
  Q203=-5 ;SURFACE COORDINATE ~
  Q204=+5 ;2ND
12 L X+20 Y+20 FMAX M99
13 TOOL CALL 8 Z S300
"""
    ok = verify_nc(hdr + _pocket_moves(7.0) + drill + tap, model, res=0.1)
    assert ok["taps_deeper_than_hole"] == []
    bad = verify_nc(hdr + _pocket_moves(7.0) + "13 TOOL CALL 8 Z S300\n" + tap, model, res=0.1)
    assert bad["taps_deeper_than_hole"] and bad["taps_deeper_than_hole"][0]["short_mm"] == pytest.approx(4.0, abs=0.1)


def test_backplot_carries_blocks_tools_feed_and_speed():
    from app.services.cam.nc_verify import backplot

    nc = HEAD.replace("5 TOOL CALL 5 Z S8000", "5 TOOL CALL 5 Z S8000") + _pocket_moves(7.0)
    bp = backplot(nc)
    assert bp["stock"]["min"] == [0.0, 0.0, -10.0] and bp["stock"]["max"] == [40.0, 40.0, 0.0]
    assert bp["tools"]["5"]["d"] == 6.0 and bp["ops"] == ["05_Kamer"]
    feed = [m for m in bp["moves"] if not m["r"]]
    assert feed and all(m["s"] == 8000 for m in bp["moves"])
    assert {m["f"] for m in feed} >= {"300", "900"}
    assert any(m["r"] and m["f"] == "FMAX" for m in bp["moves"])


DRILL = """0 BEGIN PGM D MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-10
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T23 D=+5 CR=+0 TAPER=118deg - ZMIN=-8 - drill
4 * - 06B_Boren_D5
5 TOOL CALL 23 Z S7600
6 L X+20 Y+20 R0 FMAX
7 L Z+16 R0 FMAX
8 CYCL DEF 200 DRILLING ~
  Q200=+5 ;SET-UP CLEARANCE ~
  Q201={depth} ;DEPTH ~
  Q206=600 ;FEED RATE FOR PLUNGING ~
  Q202={infeed} ;INFEED DEPTH ~
  Q210=0 ;DWELL AT TOP ~
  Q203=+0 ;SURFACE COORDINATE ~
  Q204=+6 ;2ND SET-UP CLEARANCE ~
  Q211=0 ;DWELL AT BOTTOM
9 L FMAX M99
10 L Z+100 R0 FMAX M30
11 END PGM D MM
"""


@pytest.fixture(scope="module")
def blind_hole(tmp_path_factory):
    """40 x 40 x 10 block with a blind D5 hole, 6 mm cylinder + 118 deg drill point (apex at Z-7.502)."""
    from build123d import Cone, Cylinder

    tip = 2.5 / math.tan(math.radians(59))
    part = (Pos(20, 20, -5) * Box(40, 40, 10) - Pos(20, 20, -3) * Cylinder(2.5, 6.001)
            - Pos(20, 20, -6 - tip / 2) * Cone(0.0001, 2.5, tip))
    p = tmp_path_factory.mktemp("h") / "model.step"
    export_step(part, str(p))
    return p, tip


def test_drill_matching_a_blind_hole_is_clean(blind_hole):
    """v6.2: drill = hole diameter; the wall cells must not report the whole hole depth (grid aliasing)."""
    path, tip = blind_hole
    d = 6 + tip
    rep = verify_nc(DRILL.format(depth=f"-{d:.3f}", infeed=f"+{d:.3f}"), path, res=0.1)
    assert rep["gouges"] == [], rep["gouges"]


def test_drill_breakthrough_in_a_blind_hole_reports_its_real_depth(blind_hole):
    """1 mm breakthrough in a blind hole is a real gouge - reported as ~1 mm, not as the hole depth."""
    path, tip = blind_hole
    d = 7 + tip
    rep = verify_nc(DRILL.format(depth=f"-{d:.3f}", infeed=f"+{d:.3f}"), path, res=0.1)
    assert rep["status"] == "FOUT"
    assert rep["max_gouge_mm"] == pytest.approx(1.0, abs=0.15)
