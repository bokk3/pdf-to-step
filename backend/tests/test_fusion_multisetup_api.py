"""v4.8 Agent 34: Multi-Setup Fusion Bridge v2 Queue, Collision Gate, Quote CAM-Override & Executor tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from tests.test_dual_input_api import _make_drawing_pdf
from tests.test_step_inspector import build_wheel_hub_step


def test_fusion_multisetup_queue_collision_gate_cam_verified_quote_and_approve(client_factory, tmp_path: Path):
    step_bytes = build_wheel_hub_step(tmp_path / "hub.step").read_bytes()
    pdf_bytes = _make_drawing_pdf(
        tmp_path / "hub.pdf",
        ["FORGED HUB", "Material: AlSi1MgMn (6061-T6)", "Ø66.6 H7", "5x M14x1.5 PCD 112"],
    )

    with client_factory() as c:
        up = c.post(
            "/api/jobs/dual-input",
            files={
                "step_file": ("hub.step", step_bytes, "application/step"),
                "pdf_file": ("hub.pdf", pdf_bytes, "application/pdf"),
            },
        )
        assert up.status_code == 201
        job_id = up.json()["job_id"]

        # 1. Accessibility analysis
        acc_r = c.post(f"/api/jobs/{job_id}/accessibility", json={})
        assert acc_r.status_code == 200, acc_r.text
        assert acc_r.json()["rotational_hint"] is True
        assert c.get(f"/api/jobs/{job_id}/accessibility").status_code == 200

        # 2. Multi-setup plan (Op 1 Turning -> Op 2 Milling with stock_from_preceding_setup=True)
        plan_r = c.post(f"/api/jobs/{job_id}/multi-setup/plan", json={})
        assert plan_r.status_code == 200, plan_r.text
        plan = plan_r.json()
        assert len(plan["setups"]) == 2
        assert plan["setups"][0]["process"] == "turning"
        assert plan["setups"][1]["stock_from_preceding_setup"] is True

        # 3. Enqueue for Fusion Bridge v2
        send_r = c.post(
            f"/api/jobs/{job_id}/multi-setup/send-to-fusion",
            json={"machine_profile_id": "hh_tnc640_5ax"},
            headers={"Tailscale-User-Login": "operator@shop.nl"},
        )
        assert send_r.status_code == 201, send_r.text
        handoff_id = send_r.json()["handoff_id"]

        # 4. Fusion Add-In claims multi-setup task -> receives full setups[] array
        nxt = c.get("/api/cam/fusion/queue/next")
        assert nxt.status_code == 200, nxt.text
        task = nxt.json()
        task_id = task["task_id"]
        assert task["handoff_id"] == handoff_id
        assert len(task["setups"]) == 2
        assert task["setups"][1]["stock_from_preceding_setup"] is True

        # 5. Fusion uploads .f3d + attempted NC + ERROR holder collision + verified cycle times
        collisions = [
            {
                "setup_index": 2,
                "operation_name": "Op2_SteepShallow",
                "severity": "ERROR",
                "kind": "holder_collision",
                "tool_number": 7,
                "tool_diameter_mm": 6.0,
                "stickout_mm": 48.0,
                "ld_ratio": 8.0,
                "message": "Houder-botsing gedetecteerd bij spaak-overgang.",
            }
        ]
        cycle_times = {"1": 720.0, "2": 1860.0}
        comp = c.post(
            f"/api/cam/fusion/queue/{task_id}/complete",
            data={
                "warnings_json": json.dumps(["Controleer opspanmal in Fusion."]),
                "holder_collisions_json": json.dumps(collisions),
                "setup_cycle_times_json": json.dumps(cycle_times),
                "estimated_cycle_sec": "2580.0",
            },
            files={
                "project_file": ("cam_multisetup.f3d", b"PK\x03\x04MULTI_F3D", "application/octet-stream"),
                "nc_file": ("blocked_auto.h", b"0 BEGIN PGM BLOCKED MM\n1 END PGM BLOCKED MM\n", "text/plain"),
            },
        )
        assert comp.status_code == 200, comp.text
        comp_body = comp.json()
        # HARD SAFETY GATE: Direct NC MUST be blocked because of ERROR holder collision!
        assert comp_body["project_filename"] == "cam_multisetup.f3d"
        assert comp_body["nc_filename"] is None
        assert any("85%-Handoff" in w for w in comp_body["warnings"])

        # Handoff state is READY_FOR_CAM_REVIEW with collisions + checklist + .f3d download URL
        st = c.get(f"/api/jobs/{job_id}/multi-setup").json()
        latest = st["latest_handoff"]
        assert latest["status"] == "READY_FOR_CAM_REVIEW"
        assert latest["can_auto_release_nc"] is False
        assert len(latest["collisions"]) == 1
        assert latest["f3d_download_url"] is not None
        assert c.get(latest["f3d_download_url"]).status_code == 200

        # Quote v2 was AUTOMATICALLY upgraded to source="cam_verified" using Fusion cycle times!
        q2 = c.get(f"/api/jobs/{job_id}/quote-v2")
        assert q2.status_code == 200, q2.text
        assert q2.json()["source"] == "cam_verified"
        assert all(sl["cycle_time_source"] == "cam_verified" for sl in q2.json()["setup_lines"])

        # 6. Programmer reviews in Fusion and approves checklist -> APPROVED
        app_r = c.post(
            f"/api/jobs/{job_id}/multi-setup/{handoff_id}/approve",
            json={"checked_item_ids": [it["item_id"] for it in latest["checklist"]]},
            headers={"Tailscale-User-Login": "operator@shop.nl"},
        )
        assert app_r.status_code == 200, app_r.text
        assert app_r.json()["status"] == "APPROVED"
        assert app_r.json()["can_auto_release_nc"] is True
        assert app_r.json()["approved_by"] == "operator@shop.nl"


def test_cam_executor_collision_extractor_and_no_messagebox():
    """Verify Fusion cam_executor.py extracts holder collisions & L/D ratios and never calls ui.messageBox."""
    addin_dir = Path(__file__).resolve().parents[2] / "fusion_addin" / "PdfToStepCamBridge"
    exec_src = (addin_dir / "cam_executor.py").read_text(encoding="utf-8")
    assert "messageBox" not in exec_src
    assert "fromPrecedingSetup" in exec_src
    assert "continueRestMachining" in exec_src

    sys.path.insert(0, str(addin_dir))
    try:
        import cam_executor  # type: ignore

        fake_ops = [
            SimpleNamespace(
                name="Op2_DeepSpoke",
                hasError=True,
                hasWarning=False,
                error="Tool holder collision detected with fixture",
                warning="",
                tool=SimpleNamespace(number=7, diameter_mm=6.0, body_length_mm=48.0),
            ),
            SimpleNamespace(
                name="Op2_Finish",
                hasError=False,
                hasWarning=True,
                error="",
                warning="Shaft rub proximity warning",
                tool=SimpleNamespace(number=8, diameter_mm=10.0, body_length_mm=56.0),
            ),
        ]
        fake_setup = SimpleNamespace(allOperations=fake_ops)
        findings = cam_executor.extract_holder_collisions_from_setup(fake_setup, setup_index=2)
        kinds = {(f["operation_name"], f["kind"], f["severity"]) for f in findings}
        assert ("Op2_DeepSpoke", "holder_collision", "ERROR") in kinds
        # v6.1: stickout (L/D 8.0) is advisory only - Fusion's own holder check (hasError) is what blocks the NC
        assert ("Op2_DeepSpoke", "excessive_stickout", "WARNING") in kinds
        assert ("Op2_DeepSpoke", "excessive_stickout", "ERROR") not in kinds
        assert ("Op2_Finish", "shaft_rub", "WARNING") in kinds
        assert ("Op2_Finish", "excessive_stickout", "WARNING") in kinds  # L/D = 5.6 >= 5.0
    finally:
        if str(addin_dir) in sys.path:
            sys.path.remove(str(addin_dir))
