"""v6.1 3+2 CAM payload for free-form parts: setups, orientations, tools and phases."""

from __future__ import annotations

from app.schemas.multi_setup_5ax import IndexedOrientation, LinkedSetupSpec, MultiSetupPlan
from app.services.cam_5ax.fusion_3plus2 import build_3plus2_payload


def _o(oid, label, v, area, a=0.0, c=0.0):
    return IndexedOrientation(orientation_id=oid, label=label, approach_vector=v, a_deg=a, c_deg=c, spa_deg=a,
                              spb_deg=0.0, spc_deg=c, covered_area_mm2=area)


def _t(num, kind, d, desc):
    return {"type": kind, "description": desc, "geometry": {"DC": d}, "post-process": {"number": num}}


LIB = {"data": [_t(1, "face mill", 63, "VLAKFREES63"), _t(30, "flat end mill", 16, "VHMALU16"),
                _t(24, "flat end mill", 4, "VHMALU4"), _t(5, "flat end mill", 4, "VHM 2-Flute Ø4"),
                _t(2, "flat end mill", 12, "VHM 3-Flute Alu Ø12"), _t(12, "spot drill", 8, "CENTERBOOR8"),
                _t(22, "drill", 4.2, "boor 4.2"), _t(360, "drill", 6, "BOOR_6.0")]}

PLAN = MultiSetupPlan(job_id="j", part_name="kop", material="6082", requires_cam_human_review=True, setups=[
    LinkedSetupSpec(setup_index=1, name="Op 1", process="milling_3plus2", machine_class="mill_5ax",
                    complexity_mode="indexed_3plus2", indexed_orientations=[
                        _o("o2", "FRONT (-Y)", (0, -1, 0), 3700, 90, 0), _o("o6", "TOP (+Z)", (0, 0, 1), 2300),
                        _o("o9", "TILT_6 (A45 C0)", (0, -0.70711, 0.70711), 6.1, 45, 0)]),
    LinkedSetupSpec(setup_index=2, name="Op 2", process="milling_3plus2", machine_class="mill_5ax",
                    stock_from_preceding_setup=True, fixture_artifact="softjaws.step",
                    complexity_mode="indexed_3plus2", indexed_orientations=[
                        _o("o1", "BOTTOM (-Z)", (0, 0, -1), 8100, 180, 0),
                        _o("o5", "TILT_1 (A150 C90)", (0.5, 0, -0.86603), 640, 150, 90)])])


def test_setups_orientations_tools_and_phases():
    pay = build_3plus2_payload(PLAN, LIB)
    assert pay["mode"] == "3plus2"
    s1, s2 = pay["setups_3plus2"]
    assert s1["axis_z"] == [0.0, 0.0, 1.0] and s1["stock"]["mode"] == "relative" and s1["stock"]["bottom_mm"] == 10.0
    assert s2["axis_z"] == [0.0, 0.0, -1.0] and s2["stock"]["mode"] == "previoussetup"
    n1 = [o["name"] for o in s1["operations"]]
    # the setup's own direction first, then by area; tiny orientations get no own roughing / finishing
    assert n1[:2] == ["R1_TOP", "R1_FRONT"] and not any("TILT" in n for n in n1)
    assert n1.index("R2_TOP") > n1.index("R1_FRONT") and n1.index("F_TOP") > n1.index("R2_FRONT")
    assert n1[-1] == "S_D_gaten"
    ops = {o["name"]: o for o in s1["operations"]}
    assert ops["R1_TOP"]["tool_axis"] is None  # = the setup WCS
    assert ops["R1_FRONT"]["tool_axis"] == [0.0, -1.0, 0.0]
    assert ops["R1_TOP"]["fusion_tool"]["post-process"]["number"] == 30  # shop alu Ø16 for roughing
    assert ops["R2_TOP"]["fusion_tool"]["post-process"]["number"] == 24  # shop alu Ø4, not the generic Ø4
    assert ops["R2_TOP"]["parameters"]["restMachining"]
    n2 = [o["name"] for o in s2["operations"]]
    assert n2[0] == "00_Vlakken_klemmateriaal" and "R1_BOTTOM" in n2
    tilt = next(o for o in s2["operations"] if o["name"].startswith("R1_TILT"))
    assert all(abs(a - b) < 1e-4 for a, b in zip(tilt["tool_axis"], [0.5, 0.0, -0.86603]))
    assert {t["post-process"]["number"] for t in pay["drill_tools"]} == {22, 360}
