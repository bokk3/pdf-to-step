"""v3.5 Agent 22: Tier 2 FreeCAD 1.1 headless adapter tests (mocked + optional live FreeCADCmd)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.services.cam.base import CAMBackendId, CAMRequest
from app.services.cam.safety_header import SENTINEL
from app.services.cam.tier2_freecad_adapter import (
    Tier2FreeCADAdapter,
    build_freecad_command,
    detect_freecad_cmd,
)
from tests.conftest import load_fixture
from tests.test_nc_iso import _make_job


def test_freecad_command_avoids_script_import_pitfall():
    cmd = build_freecad_command(r"C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe")
    assert cmd[1] == "-c"
    assert "import freecad_cam_worker; freecad_cam_worker.run_from_env()" in cmd[2]
    assert "freecad_cam_worker.py" not in cmd


def test_tier2_adapter_mocked_success_and_safety_header(client_factory, settings, monkeypatch):
    with client_factory() as c:
        spec = load_fixture("v3_demo_3plus2")
        job_id = _make_job(c, settings, spec)
        vdir = settings.jobs_dir / job_id / "versions" / "v1"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "model.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

        monkeypatch.setattr("app.services.cam.tier2_freecad_adapter.detect_freecad_cmd", lambda _="": "/fake/FreeCADCmd")

        seen_cmd = []

        def fake_run(cmd, env=None, capture_output=True, text=True, timeout=180):
            seen_cmd.append((cmd, env))
            manifest_in = json.loads(Path(env["FC_CAM_JOB_JSON"]).read_text(encoding="utf-8"))
            Path(manifest_in["out_fcstd_path"]).write_bytes(b"PK\x03\x04FAKE_FCSTD")
            Path(manifest_in["out_nc_path"]).write_text(
                "0 BEGIN PGM FC_OUT MM\n1 L Z+50 R0 FMAX\n2 END PGM FC_OUT MM\n",
                encoding="utf-8",
            )
            Path(manifest_in["out_manifest_path"]).write_text(
                json.dumps({
                    "status": "ok",
                    "freecad_version": "1.1.0",
                    "ocl_available": True,
                    "estimated_cycle_sec": 142.5,
                    "tools_used": [{"tool_number": 3, "id": "T03", "diameter_mm": 10.0}],
                    "warnings": ["Adaptive roughing gebruikt"],
                }),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)

        r = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={
                "setup_index": 1,
                "backend": "freecad_headless",
                "machine_profile_id": "hh_tnc640_5ax",
                "strategy_preset": "adaptive_rough_finish",
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "COMPLETED"
        assert body["project_filename"] == "cam_op1_freecad.FCStd"
        assert body["nc_filename"] == "cam_op1_freecad.h"
        assert body["estimated_cycle_sec"] == 142.5
        assert seen_cmd[0][0][1] == "-c"
        assert "FC_CAM_JOB_JSON" in seen_cmd[0][1]

        # Download NC and confirm mandatory safety header was injected
        nc_dl = c.get(f"/api/jobs/{job_id}/cam/tasks/{body['task_id']}/artifact/nc")
        assert nc_dl.status_code == 200
        assert SENTINEL in nc_dl.text
        assert nc_dl.text.startswith("0 BEGIN PGM FC_OUT MM")

        proj_dl = c.get(f"/api/jobs/{job_id}/cam/tasks/{body['task_id']}/artifact/project")
        assert proj_dl.status_code == 200 and proj_dl.content.startswith(b"PK")


def test_tier2_adapter_fails_if_manifest_missing_even_on_exit_zero(client_factory, settings, monkeypatch):
    """Explicitly catches the FreeCAD 1.1 silent exit-0 pitfall if manifest_out is absent."""
    with client_factory() as c:
        spec = load_fixture("v3_demo_3plus2")
        job_id = _make_job(c, settings, spec)
        vdir = settings.jobs_dir / job_id / "versions" / "v1"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "model.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

        monkeypatch.setattr("app.services.cam.tier2_freecad_adapter.detect_freecad_cmd", lambda _="": "/fake/FreeCADCmd")
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="did nothing", stderr=""),
        )

        r = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={"setup_index": 1, "backend": "freecad_headless", "machine_profile_id": "hh_tnc620_3ax"},
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "FAILED"
        assert "job_manifest_out.json" in (body["error_message"] or "")


@pytest.mark.freecad
def test_freecad_live_probe_if_installed():
    cmd = detect_freecad_cmd()
    if not cmd:
        pytest.skip("FreeCADCmd niet geïnstalleerd op dit systeem")
    from app.services.cam.tier2_freecad_adapter import probe_freecad_sync

    ok, ver, _, detail = probe_freecad_sync(cmd)
    assert ok, detail
    assert ver
