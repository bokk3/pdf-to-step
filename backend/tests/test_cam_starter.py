"""Starter verification tests for v3.5 CAM base, safety_header, and Fusion multipart encoder."""

import json
import sys
from pathlib import Path

from app.services.cam.base import CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.cam.safety_header import SENTINEL, ensure_safety_header


def test_cam_request_and_result_models():
    req = CAMRequest(
        job_id="job_123",
        setup_index=1,
        backend=CAMBackendId.FREECAD_HEADLESS,
        machine_profile_id="hh_tnc640_5ax",
        strategy_preset="adaptive_rough_finish",
    )
    assert req.backend == CAMBackendId.FREECAD_HEADLESS

    res = CAMResult(
        task_id="task_1",
        job_id="job_123",
        setup_index=1,
        backend=CAMBackendId.FUSION_BRIDGE,
        status="QUEUED",
    )
    assert res.status == "QUEUED"

    health = CAMHealthStatus(
        backend=CAMBackendId.CYCLE_TEMPLATE,
        available=True,
        version="3.0.0",
        detail="Built-in Jinja2 engine",
    )
    assert health.available is True


def test_safety_header_heidenhain_preserves_begin_pgm_and_continuation_lines():
    raw_hh = (
        "0 BEGIN PGM TEST_PART MM\n"
        "1 CYCL DEF 200 BOREN ~\n"
        "    Q200=+2 ;VEILIGHEIDSAFSTAND ~\n"
        "    Q201=-15 ;DIEPTE\n"
        "2 END PGM TEST_PART MM\n"
    )
    out = ensure_safety_header(
        nc_text=raw_hh,
        dialect="heidenhain_klartext",
        backend_label="Tier 2 (FreeCAD 1.1 Headless)",
        part_name="TestPart",
        setup_index=1,
        machine_profile_id="hh_tnc640_5ax",
        warnings=["Controleer klemhoogte 4 mm"],
    )
    lines = out.splitlines()
    assert lines[0] == "0 BEGIN PGM TEST_PART MM"
    assert any(SENTINEL in ln for ln in lines)
    assert any("WAARSCHUWING: Controleer klemhoogte 4 mm" in ln for ln in lines)
    # Continuation lines inside CYCL DEF MUST stay unnumbered
    q200_line = next(ln for ln in lines if "Q200=+2" in ln)
    q201_line = next(ln for ln in lines if "Q201=-15" in ln)
    assert q200_line.startswith("    Q200=")
    assert q201_line.startswith("    Q201=")
    assert lines[-1].endswith("END PGM TEST_PART MM")

    # Idempotent: calling twice does not duplicate banner
    assert ensure_safety_header(
        out, "heidenhain_klartext", "Tier 2", "TestPart", 1, "hh_tnc640_5ax"
    ) == out


def test_safety_header_iso_preserves_percent_and_o_number():
    raw_iso = "%\nO1001 (TEST)\nG90 G21\nM30\n%\n"
    out = ensure_safety_header(
        nc_text=raw_iso,
        dialect="iso_gcode",
        backend_label="Tier 3 (Fusion Bridge)",
        part_name="TestPart",
        setup_index=1,
        machine_profile_id="iso_haas_3ax",
    )
    lines = out.splitlines()
    assert lines[0] == "%"
    assert lines[1] == "O1001 (TEST)"
    assert lines[2].startswith("(")
    assert any(SENTINEL in ln for ln in lines)
