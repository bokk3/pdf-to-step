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
from app.services.printing.fleet_manager import (
    _parse_bambu_report,
    control_printer,
    match_compatible_printers,
    poll_printer_status,
)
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


@pytest.mark.asyncio
async def test_fleet_polling_controls_and_bambu_lan(tmp_path: Path):
    # 1) Moonraker polling + pause control
    p_moon = PrinterProfile(
        id="voron", name="Voron 2.4", bed_x_mm=350, bed_y_mm=350, bed_z_mm=330,
        enclosed=True, network_protocol="moonraker", network_url="http://192.168.1.80:7125",
    )
    moon_payload = {
        "result": {
            "status": {
                "extruder": {"temperature": 240.2, "target": 245.0},
                "heater_bed": {"temperature": 85.0, "target": 85.0},
                "print_stats": {"state": "printing", "filename": "bracket.gcode", "print_duration": 1800, "info": {"current_layer": 42, "total_layer": 120}},
                "virtual_sdcard": {"progress": 0.35},
            }
        }
    }
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.get = AsyncMock(return_value=MagicMock(status_code=200, json=lambda: moon_payload))
    mock_client.__aenter__.return_value.post = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
    with patch("app.services.printing.fleet_manager.httpx.AsyncClient", return_value=mock_client):
        st = await poll_printer_status(p_moon, bed_clear=False)
        assert st.online and st.state == "printing"
        assert st.nozzle_temp_c == 240.2 and st.bed_temp_c == 85.0
        assert st.progress_pct == 35.0 and st.layer_current == 42 and st.layer_total == 120
        assert st.camera_available and st.web_ui_url == "http://192.168.1.80:7125"

        ctrl = await control_printer(p_moon, "pause")
        assert ctrl.ok and ctrl.action == "pause"
        assert mock_client.__aenter__.return_value.post.call_args.args[0].endswith("/printer/print/pause")

    # 2) OctoPrint polling + cancel control
    p_octo = PrinterProfile(
        id="octo", name="Ender Octo", bed_x_mm=220, bed_y_mm=220, bed_z_mm=250,
        network_protocol="octoprint", network_url="http://192.168.1.70",
    )
    octo_printer = MagicMock(status_code=200, json=lambda: {
        "state": {"flags": {"paused": True}},
        "temperature": {"tool0": {"actual": 210.0, "target": 210.0}, "bed": {"actual": 60.0, "target": 60.0}},
    })
    octo_job = MagicMock(status_code=200, json=lambda: {
        "job": {"file": {"display": "gear.gcode"}},
        "progress": {"completion": 62.5, "printTime": 900, "printTimeLeft": 540},
    })
    mock_octo = AsyncMock()
    mock_octo.__aenter__.return_value.get = AsyncMock(side_effect=[octo_printer, octo_job])
    mock_octo.__aenter__.return_value.post = AsyncMock(return_value=MagicMock(status_code=204, text=""))
    with patch("app.services.printing.fleet_manager.httpx.AsyncClient", return_value=mock_octo):
        st_o = await poll_printer_status(p_octo, api_key_override="k")
        assert st_o.online and st_o.state == "paused" and st_o.current_file == "gear.gcode" and st_o.progress_pct == 62.5
        ctrl_o = await control_printer(p_octo, "cancel", api_key_override="k")
        assert ctrl_o.ok

    # 3) Bambu Lab LAN telemetry parser + FTPS/MQTT upload & control
    p_bambu = PrinterProfile(
        id="bambu_p1s", name="Bambu P1S", manufacturer="Bambu Lab", bed_x_mm=256, bed_y_mm=256, bed_z_mm=256,
        enclosed=True, network_protocol="bambu_lan", network_url="192.168.1.55", bambu_serial="01P00A3B1200001",
    )
    parsed = _parse_bambu_report(
        {
            "print": {
                "gcode_state": "RUNNING",
                "nozzle_temper": 255.0,
                "nozzle_target_temper": 255.0,
                "bed_temper": 90.0,
                "bed_target_temper": 90.0,
                "chamber_temper": 42.0,
                "mc_percent": 48,
                "mc_remaining_time": 25,
                "layer_num": 60,
                "total_layer_num": 125,
                "subtask_name": "housing_v2.3mf",
            }
        },
        await poll_printer_status(PrinterProfile(id="bambu_p1s", name="Bambu P1S", bed_x_mm=256, bed_y_mm=256, bed_z_mm=256)),
    )
    assert parsed.online and parsed.state == "printing" and parsed.chamber_temp_c == 42.0
    assert parsed.progress_pct == 48.0 and parsed.remaining_sec == 1500 and parsed.current_file == "housing_v2.3mf"

    threemf = tmp_path / "housing.3mf"
    threemf.write_bytes(b"PK\x03\x04fake-3mf")
    with (
        patch("app.services.printing.fleet_manager._upload_bambu_ftps_sync") as m_ftp,
        patch("app.services.printing.fleet_manager._bambu_mqtt_request_sync") as m_mqtt,
    ):
        res_b = await send_to_printer(
            p_bambu, threemf, remote_filename="housing.3mf", start_print=True, api_key_override="12345678"
        )
        assert res_b.ok and res_b.protocol == "bambu_lan" and res_b.started_print
        assert m_ftp.called and m_mqtt.called
        assert m_mqtt.call_args.args[3]["print"]["command"] == "project_file"

        ctrl_b = await control_printer(p_bambu, "pause", api_key_override="12345678")
        assert ctrl_b.ok and m_mqtt.call_args.args[3]["print"]["command"] == "pause"

    # 4) Auto-printer matching respects enclosure & bed volume
    asa = FilamentProfile(
        id="asa", name="ASA", polymer="ASA", density_g_cm3=1.07, cost_eur_kg=30.0,
        nozzle_temp_c=260, bed_temp_c=100, requires_enclosure=True,
    )
    matches = match_compatible_printers(
        part_bbox_mm=(200.0, 200.0, 50.0),
        filament=asa,
        printers=[p_octo, p_moon],
        statuses_by_id={},
        bed_states={},
    )
    assert matches[0].printer_id == "voron" and matches[0].compatible is True
    assert any(m.printer_id == "octo" and not m.compatible for m in matches)


def test_fleet_queue_bed_clear_gate_and_camera_proxy(tmp_path: Path):
    from app.schemas.printing import PrinterSendResponse

    with _make_client(tmp_path) as client:
        # Configure a Moonraker printer
        r_put = client.put(
            "/api/printers",
            json={
                "schema_version": "1.0",
                "profiles": [
                    {
                        "id": "klipper_1",
                        "name": "Voron Klipper",
                        "manufacturer": "Voron",
                        "kinematics": "corexy",
                        "bed_x_mm": 300,
                        "bed_y_mm": 300,
                        "bed_z_mm": 300,
                        "nozzle_mm": 0.4,
                        "enclosed": True,
                        "max_nozzle_c": 300,
                        "max_bed_c": 120,
                        "network_protocol": "moonraker",
                        "network_url": "http://192.168.1.88:7125",
                    }
                ],
            },
        )
        assert r_put.status_code == 200

        # Upload a mesh job and create a fake sliced gcode so dispatch can upload it
        box = trimesh.creation.box(extents=[40.0, 30.0, 15.0])
        r_up = client.post("/api/jobs/from-mesh", files={"file": ("clip.stl", trimesh.exchange.stl.export_stl(box), "model/stl")})
        assert r_up.status_code == 201
        job_id = r_up.json()["job_id"]
        gcode_path = tmp_path / "data" / "jobs" / job_id / "print" / "model_print.gcode"
        gcode_path.parent.mkdir(parents=True, exist_ok=True)
        gcode_path.write_text("; sliced\nG28\n", encoding="utf-8")

        # Enqueue 2 copies
        r_q = client.post(
            "/api/print/queue",
            json={"job_id": job_id, "printer_id": "klipper_1", "filament_id": "petg", "copies": 2, "priority": 8},
        )
        assert r_q.status_code == 200, r_q.text
        qid = r_q.json()["id"]
        assert r_q.json()["has_gcode"] is True

        # Mark bed occupied -> dispatch without confirm_bed_clear MUST be blocked with HTTP 409
        r_occ = client.post("/api/printers/klipper_1/bed-clear", json={"bed_clear": False})
        assert r_occ.status_code == 200 and r_occ.json()["bed_clear"] is False
        r_blocked = client.post(f"/api/print/queue/{qid}/dispatch", json={"confirm_bed_clear": False})
        assert r_blocked.status_code == 409

        # Confirm bed clear -> dispatch succeeds, starts print, marks bed occupied again
        mock_send = AsyncMock(
            return_value=PrinterSendResponse(
                ok=True, protocol="moonraker", printer_id="klipper_1",
                printer_name="Voron Klipper", remote_filename="clip.gcode",
                started_print=True, detail="Uploaded",
            )
        )
        with patch("app.api.printing.send_to_printer", mock_send):
            r_go = client.post(f"/api/print/queue/{qid}/dispatch", json={"confirm_bed_clear": True})
            assert r_go.status_code == 200, r_go.text
            assert r_go.json()["queue_item"]["status"] == "printing"

        # Mark copy 1/2 done -> moves to waiting_bed_clear
        r_c1 = client.patch(f"/api/print/queue/{qid}", json={"increment_completed": True})
        assert r_c1.status_code == 200
        assert r_c1.json()["copies_completed"] == 1
        assert r_c1.json()["status"] == "waiting_bed_clear"

        # Mark copy 2/2 done -> completed
        r_c2 = client.patch(f"/api/print/queue/{qid}", json={"increment_completed": True})
        assert r_c2.status_code == 200 and r_c2.json()["status"] == "completed"

        # Webcam snapshot proxy endpoint
        mock_cam = AsyncMock(return_value=(b"\xff\xd8\xff\xe0JPEG", "image/jpeg"))
        with patch("app.api.printing.fetch_camera_snapshot", mock_cam):
            r_cam = client.get("/api/printers/klipper_1/camera/snapshot")
            assert r_cam.status_code == 200 and r_cam.headers["content-type"] == "image/jpeg"
