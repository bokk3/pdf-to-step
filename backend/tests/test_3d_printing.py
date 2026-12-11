"""Comprehensive tests for Chamfer's 3D Printing (FDM / Prusa) workflow."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import trimesh
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas.printing import FilamentProfile, PrintSettings, PrinterProfile
from app.services.deepseek_client import MockDeepSeekClient
from app.services.printing.mesh_io import (
    export_binary_stl,
    export_threemf,
    inspect_mesh_stats,
    load_mesh_bytes,
    repair_mesh,
    tessellate_step_to_mesh,
)
from app.services.printing.orientation_advisor import recommend_orientations
from app.services.printing.print_dfm import analyze_printability
from app.services.printing.quoting_print import compute_print_quote, parts_per_build_plate
from app.services.printing.slicer_engine import (
    estimate_fdm_metrics,
    parse_slicer_gcode_metrics,
    send_to_printer,
)


def _make_client(tmp_path: Path) -> TestClient:
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key=None,
        critic_enabled=False,
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    app = create_app(s, llm=MockDeepSeekClient([]), use_process_pool=False)
    return TestClient(app)


def _t_bracket_upside_down() -> trimesh.Trimesh:
    """Create a T-shaped solid standing on its narrow stem (huge 90° overhangs when Z-up, 0% overhang flipped 180°)."""
    stem = trimesh.creation.box(extents=[12.0, 20.0, 30.0])
    stem.apply_translation([0.0, 0.0, 15.0])
    top = trimesh.creation.box(extents=[60.0, 20.0, 8.0])
    top.apply_translation([0.0, 0.0, 34.0])
    return trimesh.util.concatenate([stem, top])


def _sample_step_file(path: Path) -> Path:
    from build123d import Box, Cylinder, Mode, export_step

    part = Box(60, 40, 15) - Cylinder(5, 20)
    export_step(part, str(path))
    return path


def test_step_tessellation_and_stl_3mf_roundtrip(tmp_path: Path):
    step_path = _sample_step_file(tmp_path / "block.step")
    m_draft = tessellate_step_to_mesh(step_path, resolution="draft")
    m_fine = tessellate_step_to_mesh(step_path, resolution="fine")
    assert len(m_fine.faces) >= len(m_draft.faces) > 0
    assert m_draft.is_watertight

    stl_path = tmp_path / "out.stl"
    t3mf_path = tmp_path / "out.3mf"
    stl_n = export_binary_stl(m_draft, stl_path)
    t3mf_n = export_threemf(m_draft, t3mf_path, part_name="test_block", metadata={"Printer": "Prusa CORE One"})
    assert stl_n > 84
    assert t3mf_n > 200

    # Verify OPC 3MF structure and millimeter units
    with zipfile.ZipFile(t3mf_path, "r") as zf:
        names = set(zf.namelist())
        assert {"[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"} <= names
        xml_text = zf.read("3D/3dmodel.model").decode("utf-8")
        assert 'unit="millimeter"' in xml_text
        assert "Prusa CORE One" in xml_text

    # Round-trip load both binary STL and 3MF
    reloaded_stl = load_mesh_bytes(stl_path.read_bytes(), "out.stl")
    reloaded_3mf = load_mesh_bytes(t3mf_path.read_bytes(), "out.3mf")
    assert len(reloaded_stl.faces) == len(m_draft.faces)
    assert len(reloaded_3mf.faces) == len(m_draft.faces)


def test_print_dfm_overhang_bed_fit_enclosure_thin_wall_and_inserts(tmp_path: Path):
    mini = PrinterProfile(
        id="prusa_mini_plus", name="Prusa MINI+", bed_x_mm=180, bed_y_mm=180, bed_z_mm=180,
        nozzle_mm=0.4, enclosed=False, max_nozzle_c=280, max_bed_c=100,
    )
    xl = PrinterProfile(
        id="prusa_xl", name="Prusa XL", bed_x_mm=360, bed_y_mm=360, bed_z_mm=360,
        nozzle_mm=0.4, enclosed=True, max_nozzle_c=290, max_bed_c=120,
    )
    asa = FilamentProfile(
        id="prusament_asa", name="Prusament ASA", polymer="ASA",
        density_g_cm3=1.07, cost_eur_kg=34.9, nozzle_temp_c=260, bed_temp_c=105,
        requires_enclosure=True, max_overhang_deg=45.0,
    )

    # 1) Upside-down T-bracket -> overhangs detected + auto-orientation flips it flat-side down!
    t_mesh = _t_bracket_upside_down()
    ov_glb = tmp_path / "print_overhang.glb"
    rep = analyze_printability(
        "job1",
        t_mesh,
        mini,
        asa,
        PrintSettings(printer_id=mini.id, filament_id=asa.id, nozzle_mm=0.4),
        part_spec={
            "features": [
                {"id": "H1", "type": "hole", "diameter": 4.0, "thread": "M4"},
                {"id": "H2", "type": "hole", "diameter": 10.0, "tolerance": "H7"},
            ]
        },
        overhang_glb_path=ov_glb,
        overhang_glb_url="/api/jobs/job1/artifacts/print/print_overhang.glb",
    )
    codes = {i.code for i in rep.issues}
    assert ov_glb.is_file() and ov_glb.stat().st_size > 200
    assert "OVERHANGS_NEED_SUPPORTS" in codes or "MINOR_OVERHANGS" in codes
    assert "ENCLOSURE_RECOMMENDED" in codes
    assert "TEMP_EXCEEDS_PRINTER" in codes  # ASA bed 105°C > MINI+ 100°C
    assert "FDM_THREADS_HEATSET_INSERTS" in codes
    assert "FDM_TIGHT_TOLERANCE_FIT" in codes

    # Auto-orientation must rank a 0%-overhang flat orientation (side-down 8.4 cm² / H=20 mm or flipped 12 cm²)
    # strictly ahead of the upside-down starting pose!
    orients = recommend_orientations(t_mesh, xl, overhang_deg=45.0)
    assert orients[0].overhang_pct == 0.0
    assert orients[0].bed_contact_cm2 >= 8.0
    assert orients[0].id != "z_up"

    # 2) Oversized box fails MINI+ but passes XL
    big = trimesh.creation.box(extents=[220.0, 100.0, 40.0])
    petg = FilamentProfile(id="prusament_petg", name="Prusament PETG", polymer="PETG", density_g_cm3=1.27, cost_eur_kg=29.9)
    rep_mini = analyze_printability("job2", big, mini, petg, PrintSettings(printer_id=mini.id, filament_id=petg.id))
    rep_xl = analyze_printability("job2", big, xl, petg, PrintSettings(printer_id=xl.id, filament_id=petg.id))
    assert not rep_mini.fits_bed and any(i.code == "EXCEEDS_BUILD_VOLUME" for i in rep_mini.issues)
    assert rep_xl.fits_bed and rep_xl.passed

    # 3) Thin wall (0.5 mm plate) triggers THIN_WALL_FOR_NOZZLE for 0.4 mm nozzle
    thin = trimesh.creation.box(extents=[40.0, 40.0, 0.5])
    rep_thin = analyze_printability("job3", thin, xl, petg, PrintSettings(printer_id=xl.id, filament_id=petg.id, nozzle_mm=0.4))
    assert any(i.code == "THIN_WALL_FOR_NOZZLE" for i in rep_thin.issues)


def test_mesh_repair_and_rescale():
    box = trimesh.creation.box(extents=[2.0, 1.0, 0.5])  # inches!
    # Delete 1 face to make it non-watertight
    broken = trimesh.Trimesh(vertices=box.vertices.copy(), faces=box.faces[:-1].copy(), process=False)
    assert not broken.is_watertight
    fixed, notes = repair_mesh(broken, fill_holes=True, fix_normals=True, scale_factor=25.4)
    assert fixed.is_watertight
    stats = inspect_mesh_stats(fixed)
    assert stats.bbox_mm == pytest.approx((50.8, 25.4, 12.7), abs=0.05)
    assert len(notes) >= 2


def test_gcode_header_parser_and_quoting_nesting():
    sample_gcode = (
        "; generated by PrusaSlicer 2.8.1\n"
        "; filament used [mm] = 14250.5\n"
        "; filament used [g] = 42.35\n"
        "; estimated printing time (normal mode) = 1h 32m 30s\n"
        "G28\n"
    )
    parsed = parse_slicer_gcode_metrics(sample_gcode)
    assert parsed["time_min"] == pytest.approx(92.5, abs=0.1)
    assert parsed["grams"] == pytest.approx(42.35, abs=0.01)
    assert parsed["meters"] == pytest.approx(14.25, abs=0.01)

    # Also test CuraEngine G-code header parsing
    cura_gcode = ";FLAVOR:Marlin\n;TIME:5400\n;Filament used: 12.8m\nG28\n"
    parsed_cura = parse_slicer_gcode_metrics(cura_gcode)
    assert parsed_cura["time_min"] == pytest.approx(90.0, abs=0.1)
    assert parsed_cura["meters"] == pytest.approx(12.8, abs=0.01)

    printer = PrinterProfile(
        id="prusa_core_one", name="Prusa CORE One", bed_x_mm=250, bed_y_mm=220, bed_z_mm=270,
        hourly_rate_eur=2.5, speed_factor=1.35,
    )
    filament = FilamentProfile(id="prusament_petg", name="Prusament PETG", polymer="PETG", density_g_cm3=1.27, cost_eur_kg=29.9)
    # 50x40 mm part on 250x220 bed (usable 230x200 with 6 mm gap): 4 x 4 = 16 parts/plate!
    assert parts_per_build_plate(50.0, 40.0, printer) >= 12

    mesh = trimesh.creation.box(extents=[50.0, 40.0, 20.0])
    settings = PrintSettings(printer_id=printer.id, filament_id=filament.id, infill_pct=20)
    est = estimate_fdm_metrics(mesh, printer, filament, settings)
    assert est["total_grams"] > 5.0 and est["estimated_time_min"] > 5.0

    q = compute_print_quote(
        "job_q", mesh, printer, filament, settings,
        cnc_quote_v2={
            "recommended_machine_label": "CNC 3-Assig",
            "material": "EN AW-6082 T6",
            "quantity_breaks": [{"quantity": 1, "unit_price_eur": 65.0}, {"quantity": 10, "unit_price_eur": 24.0}],
        },
    )
    assert q.unit_cost_qty1_eur > 0
    assert q.quantity_breaks[-1].unit_cost_eur < q.quantity_breaks[0].unit_cost_eur
    assert q.cnc_comparison is not None and q.cnc_comparison.available
    assert q.cnc_comparison.savings_qty1_eur == pytest.approx(65.0 - q.unit_cost_qty1_eur, abs=0.02)


@pytest.mark.asyncio
async def test_network_printer_uploads_moonraker_octoprint_and_prusalink(tmp_path: Path):
    gcode = tmp_path / "bracket.gcode"
    gcode.write_text("; Open-source slicer\nG28\n", encoding="utf-8")

    # 1) PrusaLink (HTTP PUT)
    p_prusa = PrinterProfile(
        id="p1", name="Prusa Printer", bed_x_mm=250, bed_y_mm=210, bed_z_mm=220,
        network_protocol="prusalink", network_url="http://192.168.1.99",
    )
    mock_resp = MagicMock(status_code=201, text="Created")
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.put = AsyncMock(return_value=mock_resp)
    mock_client.__aenter__.return_value.post = AsyncMock(return_value=mock_resp)
    with patch("app.services.printing.slicer_engine.httpx.AsyncClient", return_value=mock_client):
        res1 = await send_to_printer(
            p_prusa, gcode, remote_filename="my bracket.gcode", start_print=True, api_key_override="secret-key"
        )
        assert res1.ok and res1.protocol == "prusalink" and res1.started_print
        assert mock_client.__aenter__.return_value.put.call_args.args[0] == "http://192.168.1.99/api/v1/files/local/my_bracket.gcode"

        # 2) Moonraker / Klipper (HTTP POST multipart, no API key required on LAN)
        p_klipper = PrinterProfile(
            id="p2", name="Voron 2.4", bed_x_mm=350, bed_y_mm=350, bed_z_mm=330,
            network_protocol="moonraker", network_url="http://192.168.1.80:7125",
        )
        res2 = await send_to_printer(p_klipper, gcode, remote_filename="part.gcode", start_print=False)
        assert res2.ok and res2.protocol == "moonraker" and not res2.started_print
        assert mock_client.__aenter__.return_value.post.call_args.args[0] == "http://192.168.1.80:7125/server/files/upload"

        # 3) OctoPrint (HTTP POST multipart with X-Api-Key)
        p_octo = PrinterProfile(
            id="p3", name="Ender OctoPrint", bed_x_mm=220, bed_y_mm=220, bed_z_mm=250,
            network_protocol="octoprint", network_url="http://192.168.1.70",
        )
        res3 = await send_to_printer(p_octo, gcode, remote_filename="part.gcode", start_print=True, api_key_override="octo-key")
        assert res3.ok and res3.protocol == "octoprint" and res3.started_print
        assert mock_client.__aenter__.return_value.post.call_args.args[0] == "http://192.168.1.70/api/files/local"


def test_end_to_end_mesh_upload_export_slice_quote_and_mode_switch(tmp_path: Path):
    with _make_client(tmp_path) as client:
        # 1) Printers, filaments & print health endpoints (vendor-neutral defaults)
        h = client.get("/api/print/health")
        assert h.status_code == 200 and h.json()["estimator"]["available"] is True
        assert "cli_slicer" in h.json()
        printers = client.get("/api/printers").json()
        assert any(p["id"] == "generic_fdm_250" for p in printers["profiles"])
        filaments = client.get("/api/filaments").json()
        assert any(f["id"] == "petg" for f in filaments["filaments"])

        # 2) Upload binary STL -> instant ready job in fdm_print mode
        box = trimesh.creation.box(extents=[40.0, 30.0, 15.0])
        stl_bytes = trimesh.exchange.stl.export_stl(box)
        r_up = client.post("/api/jobs/from-mesh", files={"file": ("holder.stl", stl_bytes, "model/stl")})
        assert r_up.status_code == 201, r_up.text
        body = r_up.json()
        job_id = body["job_id"]
        assert body["status"] == "ready"
        assert body["input_mode"] == "mesh"
        assert body["manufacturing_mode"] == "fdm_print"
        assert body["analysis"]["mesh"]["watertight"] is True

        # 3) Downloadable artifacts (preview.glb, print_overhang.glb)
        detail = client.get(f"/api/jobs/{job_id}").json()
        assert detail["manufacturing_mode"] == "fdm_print"
        assert "preview.glb" in detail["artifacts"]
        assert "print/print_overhang.glb" in detail["artifacts"]

        # 4) Export oriented STL + 3MF
        r_exp = client.post(
            f"/api/jobs/{job_id}/print/export",
            json={"resolution": "standard", "rotation_xyz_deg": [90, 0, 0]},
        )
        assert r_exp.status_code == 200, r_exp.text
        exp = r_exp.json()
        assert exp["stl_bytes"] > 84 and exp["threemf_bytes"] > 200
        dl_3mf = client.get(exp["threemf_url"])
        assert dl_3mf.status_code == 200 and dl_3mf.content[:2] == b"PK"

        # 5) Slice (Tier 1 estimator when PrusaSlicer CLI absent) & check history
        r_sl = client.post(f"/api/jobs/{job_id}/print/slice?prefer_cli=false", json={"infill_pct": 25})
        assert r_sl.status_code == 200, r_sl.text
        sl = r_sl.json()
        assert sl["tier"] == "estimator" and sl["total_grams"] > 1.0
        runs = client.get(f"/api/jobs/{job_id}/print/runs").json()
        assert len(runs) == 1

        # 6) Quote
        r_q = client.post(f"/api/jobs/{job_id}/print/quote", json={"infill_pct": 25})
        assert r_q.status_code == 200 and r_q.json()["unit_cost_qty1_eur"] > 0

        # 7) Mesh repair / rescale creates v2
        r_rep = client.post(f"/api/jobs/{job_id}/print/repair", json={"fill_holes": True, "fix_normals": True, "scale_factor": 2.0})
        assert r_rep.status_code == 200
        assert r_rep.json()["job"]["current_version"] == 2
        assert r_rep.json()["analysis"]["mesh"]["bbox_mm"] == pytest.approx([80.0, 60.0, 30.0], abs=0.1)

        # 8) Upload a B-Rep STEP job (starts in cnc), switch to fdm_print, export 3MF, switch back to cnc!
        step_path = _sample_step_file(tmp_path / "cnc_and_print.step")
        r_step = client.post("/api/jobs/from-step", files={"file": ("cnc_and_print.step", step_path.read_bytes(), "application/step")})
        assert r_step.status_code == 202
        step_job_id = r_step.json()["job_id"]
        assert client.get(f"/api/jobs/{step_job_id}").json()["manufacturing_mode"] == "cnc"

        r_mode_p = client.patch(f"/api/jobs/{step_job_id}/manufacturing-mode", json={"manufacturing_mode": "fdm_print"})
        assert r_mode_p.status_code == 200 and r_mode_p.json()["manufacturing_mode"] == "fdm_print"
        r_step_exp = client.post(f"/api/jobs/{step_job_id}/print/export", json={"resolution": "draft"})
        assert r_step_exp.status_code == 200 and r_step_exp.json()["threemf_bytes"] > 200

        r_mode_c = client.patch(f"/api/jobs/{step_job_id}/manufacturing-mode", json={"manufacturing_mode": "cnc"})
        assert r_mode_c.status_code == 200 and r_mode_c.json()["manufacturing_mode"] == "cnc"

        # 9) Save custom printer via PUT /api/printers & custom filament via PUT /api/filaments
        printers["profiles"].append({
            "id": "custom_voron",
            "name": "Voron 2.4 350",
            "bed_x_mm": 350, "bed_y_mm": 350, "bed_z_mm": 350,
            "enclosed": True, "hourly_rate_eur": 3.0, "speed_factor": 1.5,
            "network_protocol": "moonraker",
        })
        r_put = client.put("/api/printers", json=printers)
        assert r_put.status_code == 200
        assert any(p["id"] == "custom_voron" for p in client.get("/api/printers").json()["profiles"])

        filaments["filaments"].append({
            "id": "custom_petg_cf", "name": "PETG-CF", "polymer": "PETG-CF",
            "density_g_cm3": 1.29, "cost_eur_kg": 42.0,
        })
        assert client.put("/api/filaments", json=filaments).status_code == 200
        assert any(f["id"] == "custom_petg_cf" for f in client.get("/api/filaments").json()["filaments"])

        # 10) LinuxCNC (.ngc) open-source CNC machine profile accepted by PUT /api/machines
        machines = client.get("/api/machines").json()
        machines["profiles"].append({
            "id": "linuxcnc_3ax",
            "name": "LinuxCNC 3-As",
            "dialect": "iso_gcode",
            "file_extension": ".ngc",
            "axes": 3,
            "max_rpm": 12000,
            "max_feed_mm_min": 5000,
            "travel_limits_mm": {"x": 600, "y": 400, "z": 350},
        })
        assert client.put("/api/machines", json=machines).status_code == 200
