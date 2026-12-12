"""Spoor 1 CAM upgrades verification:
1. Ball end mills in tools.json, tools_sync.py (Fusion + FreeCAD), fusion_3plus2.py & nc_verify.py.
2. Deterministic 3D Op 1 CNC vise fixture STEP generator & Fusion adapter wiring.
3. 3+2 Indexed Voxel NC Verification (PLANE SPATIAL / PLANE RESET + fixture collision checks).
4. Isolated FreeCAD 1.1 7-Step SOP parity (blind-hole drill-point depth + Layer-0 stock allowances).
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from build123d import Box, Pos, export_step, import_step

from app.config import Settings
from app.schemas.cam_sop import SOPExecutionPlan, SOPOperation
from app.schemas.multi_setup_5ax import IndexedOrientation, LinkedSetupSpec, MultiSetupPlan
from app.schemas.tooling import ToolLibrary, ToolSpec
from app.services.cam.fixture_model import DEFAULT_VISE, build_vise_fixture_step, choose_vise_for_stock
from app.services.cam.nc_verify import Tool, backplot, parse_heidenhain, summary_line, verify_nc
from app.services.cam.tools_sync import export_fusion_tool_library, sync_to_freecad_toolbits
from app.services.cam_5ax.fusion_3plus2 import build_3plus2_payload
from app.services.cam_sop.freecad_sop_translator import translate_sop_to_freecad
from app.services.tool_library import load_tools


# ---------------------------------------------------------------------------
# 1. Ball end mills (tools.json, tools_sync, fusion_3plus2, nc_verify)
# ---------------------------------------------------------------------------


def test_default_tools_include_ball_endmills_and_sync_cleanly(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    lib = load_tools(settings)
    balls = [t for t in lib.tools if t.tool_type == "ball_endmill"]
    assert len(balls) >= 3
    ids = {t.id for t in balls}
    assert {"T41", "T42", "T43"} <= ids

    # Fusion export must emit "ball end mill" with RE = D/2 (even if corner_radius_mm is omitted)
    custom_lib = ToolLibrary(
        tools=[
            *balls,
            ToolSpec(
                id="T49",
                name="Balfrees Custom Ø8",
                tool_type="ball_endmill",
                diameter_mm=8.0,
                flute_length_mm=16.0,
                corner_radius_mm=0.0,
                flutes=2,
            ),
        ]
    )
    fusion_lib = export_fusion_tool_library(settings, lib=custom_lib)
    by_id = {e["product-id"]: e for e in fusion_lib["data"]}
    assert by_id["T41"]["type"] == "ball end mill"
    assert by_id["T41"]["geometry"]["RE"] == pytest.approx(3.0)
    assert by_id["T49"]["type"] == "ball end mill"
    assert by_id["T49"]["geometry"]["RE"] == pytest.approx(4.0)

    # FreeCAD ToolBit export must use ballend.fcstd with CornerRadius = D/2
    fc_dir = tmp_path / "fc_tools"
    sync_to_freecad_toolbits(settings, lib=custom_lib, out_dir=fc_dir)
    t49_fctb = json.loads((fc_dir / "T49.fctb").read_text(encoding="utf-8"))
    assert t49_fctb["shape"] == "ballend.fcstd"
    assert t49_fctb["parameter"]["CornerRadius"] == "4 mm"

    # nc_verify Tool.profile treats ball end mill as a hemisphere even when CR=0
    bt = Tool(number=41, diameter=6.0, corner_radius=0.0, kind="ball end mill")
    prof = bt.profile(np.array([0.0, 1.5, 3.0]))
    assert prof[0] == pytest.approx(0.0, abs=1e-6)
    assert prof[1] == pytest.approx(3.0 - math.sqrt(9.0 - 2.25), abs=1e-5)
    assert prof[2] == pytest.approx(3.0, abs=1e-6)


def test_fusion_3plus2_prefers_ball_endmill_for_steep_and_shallow(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    fusion_lib = export_fusion_tool_library(settings)

    plan = MultiSetupPlan(
        job_id="job_3p2",
        part_name="test_block",
        material="6082-T6",
        setups=[
            LinkedSetupSpec(
                setup_index=1,
                name="OP1_5AX",
                process="milling_3plus2",
                machine_class="mill_5ax",
                fixture_artifact="fixture_vise.step",
                indexed_orientations=[
                    IndexedOrientation(
                        orientation_id="O1",
                        label="TOP",
                        approach_vector=(0.0, 0.0, 1.0),
                        a_deg=0.0,
                        c_deg=0.0,
                        spa_deg=0.0,
                        spb_deg=0.0,
                        spc_deg=0.0,
                        covered_area_mm2=2500.0,
                    ),
                    IndexedOrientation(
                        orientation_id="O2",
                        label="TILT 30",
                        approach_vector=(0.0, 0.5, math.sqrt(3) / 2),
                        a_deg=30.0,
                        c_deg=0.0,
                        spa_deg=30.0,
                        spb_deg=0.0,
                        spc_deg=0.0,
                        covered_area_mm2=800.0,
                    ),
                ],
            )
        ],
    )
    payload = build_3plus2_payload(plan, fusion_lib)
    ops = payload["setups_3plus2"][0]["operations"]
    finish_ops = [o for o in ops if o["strategy"] == "steep_and_shallow"]
    assert len(finish_ops) == 2
    assert all(o["fusion_tool"]["type"] == "ball end mill" for o in finish_ops)

    # Graceful fallback to flat end mill when a custom shop library has no ball end mills
    no_ball_lib = {
        **fusion_lib,
        "data": [t for t in fusion_lib["data"] if str(t.get("type", "")).lower() != "ball end mill"],
    }
    fallback_payload = build_3plus2_payload(plan, no_ball_lib)
    fb_finish = [o for o in fallback_payload["setups_3plus2"][0]["operations"] if o["strategy"] == "steep_and_shallow"]
    assert len(fb_finish) == 2
    assert all(o["fusion_tool"]["type"] == "flat end mill" for o in fb_finish)


# ---------------------------------------------------------------------------
# 2. Deterministic 3D Op 1 CNC Vise Fixture STEP + Fusion Adapter
# ---------------------------------------------------------------------------


def test_build_vise_fixture_step_positions_jaws_below_part(tmp_path: Path):
    part = Pos(30, 20, -10) * Box(60, 40, 20)  # X:[0..60], Y:[0..40], Z:[-20..0]
    part_step = tmp_path / "model.step"
    export_step(part, str(part_step))

    out_step = tmp_path / "fixtures" / "fixture_vise.step"
    meta = build_vise_fixture_step(
        part_step,
        out_step,
        vise=DEFAULT_VISE,
        stock_allowance={"x_each_side": 1.0, "y_each_side": 1.0, "z_top": 1.0, "z_bottom": 5.0},
    )
    assert out_step.is_file()
    assert meta["clamp_axis"] == "Y"
    assert meta["solid_count"] >= 3
    # Jaws grip only the bottom allowance (Z <= -20.1) so side milling down to Z=-20 stays clear
    assert meta["jaw_top_z_mm"] < -20.0
    assert meta["stock_z_min_mm"] == pytest.approx(-25.0)

    loaded = import_step(str(out_step))
    solids = list(loaded.solids())
    assert len(solids) == meta["solid_count"]
    bb = loaded.bounding_box()
    assert float(bb.max.Z) <= -20.05

    # Oversized Y triggers X-axis fallback clamping
    _, axis = choose_vise_for_stock([DEFAULT_VISE], stock_x_mm=80.0, stock_y_mm=180.0)
    assert axis == "X"


@pytest.mark.asyncio
async def test_tier3_fusion_adapter_attaches_op1_vise_fixture(tmp_path: Path):
    from app.db import JobStore
    from app.services.cam.base import CAMBackendId, CAMRequest
    from app.services.cam.tier3_fusion_adapter import Tier3FusionAdapter
    from app.services.nc_planner import load_machine_profiles

    settings = Settings(data_dir=tmp_path)
    store = JobStore(tmp_path / "jobs.db")
    await store.init()

    job = await store.create_job("blok.pdf")
    job_id = job["id"]
    vdir = tmp_path / "jobs" / job_id / "versions" / "v1"
    vdir.mkdir(parents=True, exist_ok=True)
    part = Pos(25, 20, -10) * Box(50, 40, 20)
    export_step(part, str(vdir / "model.step"))
    await store.update_job(job_id, current_version=1, status="ready")

    class _FakePipeline:
        def job_dir(self, jid: str) -> Path:
            return tmp_path / "jobs" / jid

        def spec_path(self, jid: str, v: int) -> Path:
            return tmp_path / "jobs" / jid / "versions" / f"v{v}" / "part_spec.json"

        def load_spec(self, jid: str, v: int):
            return None

    profile_id = load_machine_profiles(settings).profiles[0].id
    adapter = Tier3FusionAdapter(settings, store, _FakePipeline())
    res = await adapter.run(
        CAMRequest(
            job_id=job_id,
            setup_index=1,
            backend=CAMBackendId.FUSION_BRIDGE,
            machine_profile_id=profile_id,
            strategy_preset="standard",
        ),
        created_by="test",
    )
    assert res.status == "QUEUED"

    task = await adapter.claim_next_task()
    assert task is not None
    assert task["fixture_download_url"] == f"/api/jobs/{job_id}/artifacts/versions/v1/fixtures/fixture_vise.step"
    assert (vdir / "fixtures" / "fixture_vise.step").is_file()
    # Op 1 does not clobber softjaws_download_url
    assert task["softjaws_download_url"] is None


# ---------------------------------------------------------------------------
# 3. 3+2 Indexed Voxel NC Verification (PLANE SPATIAL + fixture collision)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def tilted_block_step(tmp_path_factory) -> Path:
    """40 x 40 x 20 block (X:0..40, Y:0..40, Z:-20..0) with a 10 mm deep side pocket on +Y face (Y=30..40)."""
    # Main block 40x40x20 minus a centered side pocket on the +Y face (X:12..28, Y:32..40, Z:-14..-6)
    base = Pos(20, 20, -10) * Box(40, 40, 20)
    side_pocket = Pos(20, 36.5, -10) * Box(16, 9, 8)
    part = base - side_pocket
    p = tmp_path_factory.mktemp("v3p2") / "tilted_part.step"
    export_step(part, str(p))
    return p


def test_parse_plane_spatial_is_supported_and_tracks_plane():
    nc = """0 BEGIN PGM T3P2 MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-20
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T5 D=+6 CR=+0 - flat end mill
4 * - F_SIDE
5 TOOL CALL 5 Z S8000
6 PLANE SPATIAL SPA-90 SPB+0 SPC+0 TURN FMAX
7 L X+20 Y+10 R0 FMAX
8 L Z+45 FMAX
9 L Z+35 F500
10 PLANE RESET STAY
11 END PGM T3P2 MM
"""
    prog = parse_heidenhain(nc)
    assert prog.unsupported == []
    assert prog.has_tilted_planes is True
    assert (-90.0, 0.0, 0.0) in prog.planes_used
    tilted_moves = [m for m in prog.moves if m.plane == (-90.0, 0.0, 0.0)]
    assert len(tilted_moves) >= 2

    # Backplot transforms tilted coordinates to global 3D space and emits tool axis + plane
    bp = backplot(nc)
    assert bp["unsupported"] == []
    assert bp["is_multiaxis"] is True
    assert bp["has_simultaneous_5ax"] is False
    # In Rx(-90°): local (20, 10, 35) -> global (20, 35, -10), tool axis -> (0, 1, 0)
    tilted_bp = [m for m in bp["moves"] if m.get("pl") == [-90.0, 0.0, 0.0]]
    assert tilted_bp
    assert tilted_bp[-1]["ax"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-4)
    last_pt = tilted_bp[-1]["p"][-1]
    assert last_pt[0] == pytest.approx(20.0, abs=0.05)
    assert last_pt[1] == pytest.approx(35.0, abs=0.05)
    assert last_pt[2] == pytest.approx(-10.0, abs=0.05)


def test_backplot_supports_simultaneous_5ax_tcpm_and_fixture_glb(tmp_path: Path):
    from app.api.cam import _ensure_fixture_glb

    nc_5ax = """0 BEGIN PGM SIM5X MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-20
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T41 D=+6 CR=+3 - ball end mill
4 * - F_SWARF_5AX
5 TOOL CALL 41 Z S12000
6 M128
7 L X+10 Y+20 Z+5 A+0 C+0 R0 FMAX
8 L X+30 Y+20 Z-5 A+30 C+0 F800
9 M129
10 END PGM SIM5X MM
"""
    bp = backplot(nc_5ax)
    assert bp["is_multiaxis"] is True
    assert bp["has_simultaneous_5ax"] is True
    m5_moves = [m for m in bp["moves"] if m.get("m5")]
    assert len(m5_moves) >= 2
    # Move 8 tilts A from 0° -> +30°: tool axis changes from (0,0,1) to (0, -sin30, cos30)
    tilt_mv = m5_moves[-1]
    assert tilt_mv["pl"] == [30.0, 0.0, 0.0]
    assert tilt_mv["ax"] == pytest.approx([0.0, 0.0, 1.0], abs=1e-4)
    assert tilt_mv["ax1"] == pytest.approx([0.0, -0.5, math.sqrt(3) / 2], abs=1e-4)

    # Fixture STEP -> GLB conversion for NcBackplot 3D overlay
    part = Pos(20, 20, -10) * Box(40, 40, 20)
    p_step = tmp_path / "m.step"
    export_step(part, str(p_step))
    v_step = tmp_path / "fixture_vise.step"
    v_glb = tmp_path / "fixture_vise.glb"
    build_vise_fixture_step(p_step, v_step, vise=DEFAULT_VISE)
    assert _ensure_fixture_glb(v_step, v_glb) is True
    assert v_glb.read_bytes()[:4] == b"glTF"


def test_voxel_3plus2_verifies_clean_side_pocket_and_catches_gouge(tilted_block_step: Path):
    # Under PLANE SPATIAL SPA-90 SPB0 SPC0:
    # Rx(-90) maps local (x, y, z) -> global (x, z, -y)
    # So global pocket X:[12..28], Y:[32..40], Z:[-14..-6] is local:
    #   x in [12..28], y in [6..14], z in [32..40] (with tool axis along global +Y!)
    # With T5 D=6 (R=3), tool center sweeps x in [15..25], y in [9..11], down to z=32.0!
    header = """0 BEGIN PGM T3P2 MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-20
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T5 D=+6 CR=+0 - flat end mill
4 * - R1_BACK_POCKET
5 TOOL CALL 5 Z S8000
6 PLANE SPATIAL SPA-90 SPB+0 SPC+0 TURN FMAX
7 L X+15 Y+10 R0 FMAX
8 L Z+45 FMAX
"""
    clean_moves = """9 L Z+36 F300
10 L X+25 Y+10 F600
11 L Z+32 F300
12 L X+15 Y+10 F600
13 L X+15 Y+11 F600
14 L X+25 Y+11 F600
15 L X+25 Y+9 F600
16 L X+15 Y+9 F600
17 L Z+45 FMAX
18 PLANE RESET STAY
19 END PGM T3P2 MM
"""
    rep_ok = verify_nc(header + clean_moves, tilted_block_step, res=0.5)
    assert rep_ok["engine"] == "voxel_3plus2"
    assert rep_ok["unsupported"] == []
    assert rep_ok["gouges"] == []
    assert rep_ok["rapids_in_material"] == []
    assert rep_ok["status"] == "OK"
    assert "3+2 voxel" in summary_line(rep_ok)

    # Now plunge 4 mm too deep (local Z+28 -> global Y=28, 4 mm past the pocket back wall at Y=32!)
    gouge_moves = clean_moves.replace("11 L Z+32 F300", "11 L Z+28 F300")
    rep_bad = verify_nc(header + gouge_moves, tilted_block_step, res=0.5)
    assert rep_bad["engine"] == "voxel_3plus2"
    assert rep_bad["status"] == "FOUT"
    assert len(rep_bad["gouges"]) >= 1
    assert rep_bad["max_gouge_mm"] >= 2.5
    assert "SPA-90" in rep_bad["gouges"][0]["op"]
    assert "insnijding" in summary_line(rep_bad)


def test_voxel_3plus2_and_zmap_detect_fixture_collision(tmp_path: Path, tilted_block_step: Path):
    vise_step = tmp_path / "fixture_vise.step"
    build_vise_fixture_step(
        tilted_block_step,
        vise_step,
        vise=DEFAULT_VISE,
        stock_allowance={"x_each_side": 1.0, "y_each_side": 1.0, "z_top": 1.0, "z_bottom": 4.0},
    )

    # 3+2 program that plunges straight into the fixed vise jaw at Y=-10, Z=-28
    crash_3p2 = """0 BEGIN PGM CRASH MM
1 BLK FORM 0.1 Z X+0 Y+0 Z-20
2 BLK FORM 0.2 X+40 Y+40 Z+0
3 ;T5 D=+10 CR=+0 - flat end mill
4 * - TILT_CRASH
5 TOOL CALL 5 Z S6000
6 PLANE SPATIAL SPA+5 SPB+0 SPC+0 TURN FMAX
7 L X+20 Y-10 R0 FMAX
8 L Z+10 FMAX
9 L Z-30 F400
10 L Z+10 FMAX
11 PLANE RESET STAY
12 END PGM CRASH MM
"""
    rep = verify_nc(crash_3p2, tilted_block_step, fixture_step=vise_step, res=0.8)
    assert rep["engine"] == "voxel_3plus2"
    assert rep["status"] == "FOUT"
    assert len(rep["fixture_collisions"]) >= 1
    assert "opspanning-botsing" in summary_line(rep)


# ---------------------------------------------------------------------------
# 4. Isolated FreeCAD 1.1 7-Step SOP Parity
# ---------------------------------------------------------------------------


def test_freecad_sop_translator_drill_point_depth_and_pmi_stock_allowance():
    plan = SOPExecutionPlan(
        sop_id="sop_test_fc",
        job_id="job_fc",
        part_name="blok_fc",
        material="S355",
        max_safe_perimeter_z_mm=-16.0,
        setup_index=1,
        operations=[
            SOPOperation(
                op_index=1,
                sop_step=5,
                sub_phase="pocket_finish",
                op_name="05B_Kamer_Na_P1",
                feature_ids=["P1"],
                tool_number=5,
                tool_id="T05",
                tool_type="flat_endmill",
                tool_diameter_mm=8.0,
                rpm=6000,
                feed_mm_min=900.0,
                plunge_feed_mm_min=250.0,
                z_top_mm=0.0,
                z_bottom_mm=-10.0,
                stepdown_mm=10.0,
                radial_stock_mm=0.25,
                axial_stock_mm=0.15,
            ),
            SOPOperation(
                op_index=2,
                sop_step=6,
                sub_phase="hole_drill",
                op_name="06B_Boren_D10",
                feature_ids=["H1"],
                tool_number=18,
                tool_id="T18",
                tool_type="drill",
                tool_diameter_mm=10.0,
                rpm=3000,
                feed_mm_min=300.0,
                plunge_feed_mm_min=300.0,
                z_top_mm=0.0,
                z_bottom_mm=-15.0,
                stepdown_mm=15.0,
                params={"holes": [{"id": "H1", "center_x": 20.0, "center_y": 20.0, "through_all": False}]},
            ),
            SOPOperation(
                op_index=3,
                sop_step=6,
                sub_phase="hole_ream",
                op_name="06C_Ruimen_D10_H7",
                feature_ids=["H1"],
                tool_number=37,
                tool_id="T37",
                tool_type="reamer",
                tool_diameter_mm=10.0,
                rpm=800,
                feed_mm_min=160.0,
                plunge_feed_mm_min=160.0,
                z_top_mm=0.0,
                z_bottom_mm=-15.0,
                stepdown_mm=15.0,
                params={"holes": [{"id": "H1", "center_x": 20.0, "center_y": 20.0, "through_all": False}]},
            ),
        ],
    )

    fc = translate_sop_to_freecad(plan, dialect="heidenhain_klartext")
    ops = {o["op_name"]: o for o in fc["sop_operations"]}

    # Layer-0 grinding/heat-treat stock allowance respected in pocket_finish
    pf = ops["05B_Kamer_Na_P1"]
    assert pf["properties"]["ExtraOffset"] == pytest.approx(0.25)
    assert pf["properties"]["AxialStockToLeave"] == pytest.approx(0.15)
    assert pf["final_depth_mm"] == pytest.approx(-9.85)

    # Blind twist drill includes 118° drill-point cone (~3.004 mm for Ø10) without double AddTipLength
    dr = ops["06B_Boren_D10"]
    expected_tip = round(5.0 / math.tan(math.radians(59.0)), 3)
    assert dr["properties"]["DrillTipOffsetMm"] == pytest.approx(expected_tip)
    assert dr["properties"]["AddTipLength"] is False
    assert dr["final_depth_mm"] == pytest.approx(-15.0 - expected_tip)

    # Reamer stops strictly at cylindrical depth (zero drill-point extension)
    rm = ops["06C_Ruimen_D10_H7"]
    assert rm["properties"]["DrillTipOffsetMm"] == 0.0
    assert rm["final_depth_mm"] == pytest.approx(-15.0)


# ---------------------------------------------------------------------------
# 5. Machine-Agnostic ISO G-code (Fanuc/Haas/Generic ISO + G68.2 + G43.4)
# ---------------------------------------------------------------------------


def test_iso_gcode_3plus2_g682_verify_and_backplot(tilted_block_step: Path):
    iso_ok = """%
O1001
(STOCK MIN X0 Y0 Z-20 MAX X40 Y40 Z0)
(T5 D=6.0 CR=0.0 - flat end mill)
(R1_ISO_SIDE_POCKET)
G21 G90 G17 G40 G80
T05 M06
S8000 M03
G68.2 X0 Y0 Z0 I-90 J0 K0
N10 G00 X15.0 Y10.0
N20 G00 Z45.0
N30 G01 Z36.0 F300
N40 G01 X25.0 Y10.0 F600
N50 G01 Z32.0 F300
N60 G01 X15.0 Y10.0 F600
N70 G01 X15.0 Y11.0
N80 G01 X25.0 Y11.0
N90 G01 X25.0 Y9.0
N100 G01 X15.0 Y9.0
N110 G00 Z45.0
G69
M30
%
"""
    rep_ok = verify_nc(iso_ok, tilted_block_step, res=0.5)
    assert rep_ok["engine"] == "voxel_3plus2"
    assert rep_ok["unsupported"] == []
    assert rep_ok["gouges"] == []
    assert rep_ok["status"] == "OK"

    bp = backplot(iso_ok)
    assert bp["is_multiaxis"] is True
    assert bp["unsupported"] == []
    tilted = [m for m in bp["moves"] if m.get("pl") == [-90.0, 0.0, 0.0]]
    assert tilted and tilted[0]["ax"] == pytest.approx([0.0, 1.0, 0.0], abs=1e-4)
    assert tilted[0]["s"] == 8000

    # Deliberate gouge in ISO G68.2 (Z28 -> 4 mm past the pocket back wall)
    iso_bad = iso_ok.replace("N50 G01 Z32.0 F300", "N50 G01 Z28.0 F300")
    rep_bad = verify_nc(iso_bad, tilted_block_step, res=0.5)
    assert rep_bad["status"] == "FOUT"
    assert len(rep_bad["gouges"]) >= 1
    assert rep_bad["max_gouge_mm"] >= 2.5


def test_iso_gcode_canned_cycles_and_5ax_tcpm_backplot():
    iso_5ax = """%
(T18 D=8.5 CR=0 TAPER=118deg - drill)
(T41 D=6.0 CR=3.0 - ball end mill)
G21 G90 G17
T18 M06
S3000 M03
G83 X10.0 Y10.0 Z-15.0 R2.0 Q3.0 F250
X30.0 Y10.0
G80
T41 M06
S10000 M03
G43.4 H41
N100 G00 X10.0 Y20.0 Z5.0 A0.0 C0.0
N110 G01 X30.0 Y20.0 Z-5.0 A30.0 C0.0 F800
G49
M30
%
"""
    bp = backplot(iso_5ax)
    assert bp["is_multiaxis"] is True
    assert bp["has_simultaneous_5ax"] is True
    m5 = [m for m in bp["moves"] if m.get("m5")]
    assert len(m5) >= 2
    assert m5[-1]["pl"] == [30.0, 0.0, 0.0]
    assert m5[-1]["ax1"] == pytest.approx([0.0, -0.5, math.sqrt(3) / 2], abs=1e-4)


def test_dfm_large_steel_bore_interpolates_without_drill_tip_false_alarm(tmp_path: Path):
    """Real production check (Photo 1/2/3): large through-bores (Ø34.5 / Ø91 / Ø168.3) in 20 mm steel
    must be classified as [info] circular interpolation with the Ø10 steel end mill (not a warning
    caused by adding a nonexistent 0.3*D twist-drill point cone to a flat end mill)."""
    from app.schemas.part_spec import Hole, OuterProfile, PartSpec, Stock
    from app.services.tool_library import tool_checks

    settings = Settings(data_dir=tmp_path)
    lib = load_tools(settings)
    spec = PartSpec(
        part_name="Brandplaat 20mm",
        material="S235JR",
        stock=Stock(length_x=142.0, width_y=148.0, thickness_z=20.0),
        outer_profile=OuterProfile(type="rounded_rectangle", corner_radius=18.0),
        features=[
            Hole(id="feat_bore_91", face="top", center_x=71.0, center_y=74.0, diameter=91.0, through_all=True),
        ],
    )
    checks, _, issues = tool_checks(spec, lib, group="steel")
    bore_checks = [c for c in checks if c.feature_id == "feat_bore_91"]
    assert bore_checks and bore_checks[0].operation == "interpolate"
    assert bore_checks[0].status == "info"
    assert all(i.severity != "warning" for i in issues if i.feature_id == "feat_bore_91")


