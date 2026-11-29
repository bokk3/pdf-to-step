"""v4.5 Agents 30 & 31: End-to-end Turning NC, G50 safety, Op 2 milling, Fusion Turning & Rotational QC tests."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from app.schemas.part_spec_v3 import (
    PartSpecV3,
    ProfileVertex,
    RevolveProfile,
    StockSpecV3,
    StockType,
)
from tests.test_turn_mill_compiler import make_stepped_shaft_spec, make_wheel_hub_spec


def _assert_g50_before_every_g96(nc_code: str, expected_rpm: int) -> None:
    lines = [ln.strip() for ln in nc_code.splitlines()]
    g96_count = 0
    for idx, ln in enumerate(lines):
        if ln.startswith("G96 "):
            g96_count += 1
            assert idx > 0 and lines[idx - 1].startswith(f"G50 S{expected_rpm}"), (
                f"SAFETY VIOLATION: G96 on line {idx + 1} preceded by {lines[idx - 1]!r}, expected G50 S{expected_rpm}"
            )
    assert g96_count >= 2


def test_stepped_shaft_end_to_end_turn_nc_op2_mill_and_rotational_qc(client_factory):
    """Release Gate #1: Ø20 g6 + M20x1.5 + groove + SW17 -> STEP, Op 1 Turning NC, Op 2 Heidenhain NC & QC."""
    shaft = make_stepped_shaft_spec()

    with client_factory() as c:
        # GET /api/lathes
        lathes = c.get("/api/lathes")
        assert lathes.status_code == 200
        assert any(p["id"] == "lathe_fanuc_2ax" for p in lathes.json()["profiles"])

        # POST /api/turn-mill/validate-profile
        val_r = c.post(
            "/api/turn-mill/validate-profile",
            json={"revolve_profile": shaft.revolve_profile.model_dump(mode="json")},
        )
        assert val_r.status_code == 200
        assert val_r.json()["is_valid"] is True
        assert val_r.json()["recommended_saw_length_mm"] == 109.0

        # Create & compile Turn-Mill job
        up = c.post("/api/jobs/turn-mill", json={"part_spec_v3": shaft.model_dump(mode="json")})
        assert up.status_code == 201, up.text
        body = up.json()
        job_id = body["job_id"]
        assert body["input_mode"] == "turn_mill"
        assert body["status"] == "ready"
        assert body["setup_plan"]["route"] == "split_lathe_then_mill"

        # Op 1 ISO Turning NC
        nc_r = c.post(
            f"/api/jobs/{job_id}/turn-mill/nc",
            json={"lathe_profile_id": "lathe_fanuc_2ax", "pgm_number": "2045"},
        )
        assert nc_r.status_code == 200, nc_r.text
        nc = nc_r.json()
        code = nc["code"]
        assert nc["max_css_rpm"] == 3200
        assert "DRAFT SIMULATOR SKELETON" in code
        assert "N100 G00 X20.000" in code
        assert "N200 G01 X30.000 Z-80.000" in code
        assert "G71 P100 Q200" in code and "G70 P100 Q200" in code
        assert "G75 X17.600" in code
        assert "G76 X18.160 Z-22.000" in code
        _assert_g50_before_every_g96(code, 3200)

        # Download generated .nc file
        dl = c.get(nc["download_url"])
        assert dl.status_code == 200 and "O2045" in dl.text

        # Op 2 Heidenhain milling skeleton for SW17 flats
        op2 = c.post(
            f"/api/jobs/{job_id}/nc/generate",
            json={
                "setup_index": 1,
                "machine_profile_id": "hh_tnc640_5ax",
                "allow_placeholder_tools": True,
            },
        )
        assert op2.status_code == 200, op2.text
        assert "BEGIN PGM" in op2.json()["code"]

        # Rotational EN ISO 286 QC Plan: Ø20 g6 (19.980..19.993) + runout ↗ + M20x1.5 ring gauge + SW17
        qc = c.get(f"/api/jobs/{job_id}/qc/plan")
        assert qc.status_code == 200, qc.text
        items = qc.json()["items"]
        g6_item = next(it for it in items if it.get("tolerance_class") == "g6")
        assert g6_item["nominal_mm"] == 20.0
        assert g6_item["min_mm"] == 19.98
        assert g6_item["max_mm"] == 19.993
        assert any("↗" in it["label"] for it in items)
        assert any("draadring" in it["suggested_instrument"].lower() for it in items)
        assert any("SW17" in it["label"] for it in items)


def test_wheel_hub_end_to_end_id_negative_u_op2_tap_and_fusion_turning_payload(client_factory):
    """Release Gate #2 + Fusion Turning payload: Ø66.6 H7 ID G71 (U-) + G74 + Op 2 5x112 + Fusion TurningOperation."""
    hub = make_wheel_hub_spec()

    with client_factory() as c:
        up = c.post("/api/jobs/turn-mill", json={"part_spec_v3": hub.model_dump(mode="json")})
        assert up.status_code == 201, up.text
        job_id = up.json()["job_id"]

        # Op 1 ISO Turning NC: must have G74 center drill + ID G71 with NEGATIVE U- + G70 P300 Q400
        nc_r = c.post(
            f"/api/jobs/{job_id}/turn-mill/nc",
            json={"lathe_profile_id": "lathe_fanuc_2ax"},
        )
        assert nc_r.status_code == 200, nc_r.text
        code = nc_r.json()["code"]
        assert "G74 Z-" in code
        assert "G71 P300 Q400 U-0.300" in code
        assert "N300 G00 X66.600" in code
        assert "G70 P300 Q400" in code
        _assert_g50_before_every_g96(code, 3200)

        # Op 2 Heidenhain NC for 5x112 M14x1.5 bolt circle
        op2 = c.post(
            f"/api/jobs/{job_id}/nc/generate",
            json={
                "setup_index": 1,
                "machine_profile_id": "hh_tnc640_5ax",
                "allow_placeholder_tools": True,
            },
        )
        assert op2.status_code == 200, op2.text
        assert "CYCL DEF 207" in op2.json()["code"] or "CALL LBL" in op2.json()["code"]

        # Fusion 360 Bridge Tier-3 task payload carries process='turning' + followup_milling=True
        run_f = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={
                "setup_index": 1,
                "backend": "fusion_bridge",
                "machine_profile_id": "hh_tnc640_5ax",
                "strategy_preset": "adaptive_rough_finish",
            },
        )
        assert run_f.status_code == 200, run_f.text
        nxt = c.get("/api/cam/fusion/queue/next")
        assert nxt.status_code == 200
        task = nxt.json()
        assert task["setup_plan"]["process"] == "turning"
        assert task["setup_plan"]["followup_milling"] is True
        assert task["setup_plan"]["stock_allowance_mm"]["chuck_grip_mm"] == 25.0

        # QC plan includes Ø66.6 H7 (66.600..66.630) and PCD 112
        qc = c.get(f"/api/jobs/{job_id}/qc/plan").json()
        h7 = next(it for it in qc["items"] if it.get("tolerance_class") == "H7")
        assert h7["min_mm"] == 66.6 and h7["max_mm"] == 66.63
        assert any("PCD Ø112" in it["label"] for it in qc["items"])


def test_turning_nc_safety_blocks_oversize_swing_and_tiny_bore(client_factory):
    # 1. Oversize OD (450 mm > 320 mm max_swing_mm on lathe_fanuc_2ax) -> HTTP 422
    huge = PartSpecV3(
        part_name="HugeRing",
        stock=StockSpecV3(stock_type=StockType.CYLINDER, outer_diameter_mm=460.0, length_mm=60.0),
        revolve_profile=RevolveProfile(
            od_vertices=[ProfileVertex(r_mm=225.0, z_mm=0.0), ProfileVertex(r_mm=225.0, z_mm=-40.0)]
        ),
    )
    # 2. Tiny bore (10 mm < 20 mm min_bore_mm of S16Q boring bar) -> HTTP 422
    tiny_bore = PartSpecV3(
        part_name="TinyBoreBushing",
        stock=StockSpecV3(stock_type=StockType.CYLINDER, outer_diameter_mm=40.0, length_mm=60.0),
        revolve_profile=RevolveProfile(
            od_vertices=[ProfileVertex(r_mm=18.0, z_mm=0.0), ProfileVertex(r_mm=18.0, z_mm=-30.0)],
            id_vertices=[ProfileVertex(r_mm=5.0, z_mm=0.0), ProfileVertex(r_mm=5.0, z_mm=-30.0)],
        ),
    )

    with client_factory() as c:
        j1 = c.post("/api/jobs/turn-mill", json={"part_spec_v3": huge.model_dump(mode="json")}).json()["job_id"]
        r1 = c.post(f"/api/jobs/{j1}/turn-mill/nc", json={"lathe_profile_id": "lathe_fanuc_2ax"})
        assert r1.status_code == 422
        assert "zwaai" in str(r1.json()).lower()

        j2 = c.post("/api/jobs/turn-mill", json={"part_spec_v3": tiny_bore.model_dump(mode="json")}).json()["job_id"]
        r2 = c.post(f"/api/jobs/{j2}/turn-mill/nc", json={"lathe_profile_id": "lathe_fanuc_2ax"})
        assert r2.status_code == 422
        assert "beiteldiameter" in str(r2.json()).lower()


def test_from_turn_mill_pdf_intake_compiles_and_generates_nc(client_factory, tmp_path: Path):
    pdf_path = tmp_path / "shaft_drawing.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    for idx, line in enumerate([
        "STEPPED DRIVE SHAFT",
        "Material: 42CrMo4",
        "Ø20 g6",
        "Ø30",
        "L=80",
        "M20x1.5",
        "SW17",
    ]):
        page.insert_text((72, 80 + idx * 22), line, fontsize=12)
    doc.save(pdf_path)
    doc.close()

    with client_factory() as c:
        r = c.post(
            "/api/jobs/from-turn-mill-pdf",
            files={"file": ("shaft_drawing.pdf", pdf_path.read_bytes(), "application/pdf")},
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["input_mode"] == "turn_mill"
        assert body["status"] == "ready"
        assert body["is_valid"] is True

        nc_r = c.post(
            f"/api/jobs/{body['job_id']}/turn-mill/nc",
            json={"lathe_profile_id": "lathe_fanuc_2ax"},
        )
        assert nc_r.status_code == 200, nc_r.text
        _assert_g50_before_every_g96(nc_r.json()["code"], 3200)
