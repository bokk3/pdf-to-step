"""v3.5 Agent 23: Tier 3 Fusion Bridge queue lifecycle, heartbeat, multipart upload & threading rules."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from app.config import PROJECT_ROOT
from app.services.cam.safety_header import SENTINEL
from tests.conftest import load_fixture
from tests.test_nc_iso import _make_job


def test_fusion_addin_threading_contract_static():
    """Verify Add-In obeys Fusion 360 threading & zero-dependency rules."""
    addin_dir = PROJECT_ROOT / "fusion_addin" / "PdfToStepCamBridge"
    bridge_src = (addin_dir / "PdfToStepCamBridge.py").read_text(encoding="utf-8")
    assert "daemon=True" in bridge_src
    assert "fireCustomEvent(" in bridge_src
    assert "CustomEventHandler" in bridge_src
    assert "unregisterCustomEvent(" in bridge_src
    assert "import requests" not in bridge_src
    assert (addin_dir / "PdfToStepCamBridge.manifest").is_file()
    assert (addin_dir / "README.md").is_file()


def test_fusion_addin_multipart_encoder(tmp_path: Path):
    """Test the stdlib multipart encoder used by Fusion's cam_executor.py."""
    addin_dir = PROJECT_ROOT / "fusion_addin" / "PdfToStepCamBridge"
    sys.path.insert(0, str(addin_dir))
    try:
        import cam_executor  # type: ignore

        f1 = tmp_path / "cam_op1.f3d"
        f1.write_bytes(b"FAKE_F3D_BYTES")
        body, ctype = cam_executor.build_multipart_body({"warnings_json": "[]"}, {"project_file": f1})
        assert ctype.startswith("multipart/form-data; boundary=")
        assert b"FAKE_F3D_BYTES" in body
        assert b'name="project_file"; filename="cam_op1.f3d"' in body
    finally:
        sys.path.remove(str(addin_dir))


def test_fusion_bridge_queue_lifecycle_and_offline_resilience(client_factory, settings):
    with client_factory() as c:
        # Initially offline
        h0 = c.get("/api/cam/health").json()["fusion_bridge"]
        assert h0["available"] is False
        assert "Offline" in h0["detail"]

        # Place a dummy .f3dhsm-template
        tdir = settings.data_dir / "fusion_templates"
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / "alu_3ax_default.f3dhsm-template").write_text("<template/>", encoding="utf-8")
        tmpls = c.get("/api/cam/fusion/templates").json()["templates"]
        assert "alu_3ax_default.f3dhsm-template" in tmpls

        # Enqueue while Fusion is OFFLINE -> stays cleanly QUEUED with warning
        job_id = _make_job(c, settings, load_fixture("v3_demo_3plus2"))
        r_enq = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={
                "setup_index": 1,
                "backend": "fusion_bridge",
                "machine_profile_id": "hh_tnc640_5ax",
                "fusion_template_name": "alu_3ax_default.f3dhsm-template",
            },
        )
        assert r_enq.status_code == 200
        task = r_enq.json()
        assert task["status"] == "QUEUED"
        assert any("offline" in w.lower() for w in task["warnings"])

        # Fusion Add-In sends heartbeat -> Online
        hb = c.post(
            "/api/cam/fusion/heartbeat",
            json={"worker_id": "fusion_bridge_default", "status": "IDLE", "version": "2.0.20981", "hostname": "CAM-PC"},
        )
        assert hb.status_code == 200
        h1 = c.get("/api/cam/health").json()["fusion_bridge"]
        assert h1["available"] is True and h1["version"] == "2.0.20981"

        # Atomic claim: first poll gets the task, second poll gets 204 No Content
        claim1 = c.get("/api/cam/fusion/queue/next", params={"worker_id": "fusion_bridge_default"})
        assert claim1.status_code == 200
        claimed = claim1.json()
        assert claimed["task_id"] == task["task_id"]
        assert claimed["template_download_url"] == "/api/cam/fusion/templates/alu_3ax_default.f3dhsm-template"
        assert c.get(claimed["template_download_url"]).status_code == 200

        claim2 = c.get("/api/cam/fusion/queue/next", params={"worker_id": "fusion_bridge_default"})
        assert claim2.status_code == 204

        # Multipart completion upload -> safety header injected on NC + .f3d saved
        comp = c.post(
            f"/api/cam/fusion/queue/{task['task_id']}/complete",
            data={"warnings_json": json.dumps(["Fusion check OK"]), "estimated_cycle_sec": "312.4"},
            files={
                "project_file": ("cam_op1_fusion.f3d", b"PK\x03\x04FUSION_ARCHIVE", "application/octet-stream"),
                "nc_file": ("cam_op1_fusion.h", b"0 BEGIN PGM FUSION1 MM\n1 L Z+50 R0 FMAX\n2 END PGM FUSION1 MM\n", "text/plain"),
            },
        )
        assert comp.status_code == 200, comp.text
        done = comp.json()
        assert done["status"] == "COMPLETED"
        assert done["project_filename"] == "cam_op1_fusion.f3d"
        assert done["nc_filename"] == "cam_op1_fusion.h"
        assert done["estimated_cycle_sec"] == 312.4

        nc_dl = c.get(f"/api/jobs/{job_id}/cam/tasks/{task['task_id']}/artifact/nc")
        assert nc_dl.status_code == 200
        assert SENTINEL in nc_dl.text
        assert nc_dl.text.startswith("0 BEGIN PGM FUSION1 MM")

        # Enqueue another task and test /fail
        t2 = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={"setup_index": 1, "backend": "fusion_bridge", "machine_profile_id": "iso_haas_3ax"},
        ).json()
        assert c.get("/api/cam/fusion/queue/next").status_code == 200
        f_res = c.post(
            f"/api/cam/fusion/queue/{t2['task_id']}/fail",
            json={"error_message": "Post-processor heidenhain.cps ontbreekt", "traceback": "Traceback..."},
        )
        assert f_res.status_code == 200
        assert f_res.json()["status"] == "FAILED"
        assert "heidenhain.cps" in f_res.json()["error_message"]
