"""REST API & Fusion Queue integration tests for v5.5 7-Step CAM SOP Engine (SPEC_V5_5 §6 Agent 41)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.schemas.part_spec import (
    EdgeTreatment,
    Hole,
    OuterProfile,
    PartSpec,
    PocketRect,
    StepCut,
    Stock,
)
from app.services.cam.safety_header import SENTINEL
from tests.test_nc_iso import _make_job


def _gate_plate_spec() -> PartSpec:
    """SPEC_V5_5 §7 Release Gate part: 200x100x20 Al plate, step_cut, R6 pocket, 4x M8, 2x Ø10 H7."""
    return PartSpec(
        schema_version="2.0",
        part_name="SOP_Gate_Plate_200x100x20",
        material="AlMgSi1 (6082-T6)",
        general_tolerance="ISO 2768-mK",
        datum_origin="bottom_left_top_face",
        stock=Stock(length_x=200.0, width_y=100.0, thickness_z=20.0),
        outer_profile=OuterProfile(type="rectangle", corner_radius=0.0),
        features=[
            StepCut(id="step_1", face="top", x_min=0.0, x_max=200.0, y_min=0.0, y_max=15.0, depth=6.0),
            PocketRect(
                id="pkt_1",
                face="top",
                center_x=100.0,
                center_y=55.0,
                length_x=100.0,
                width_y=50.0,
                depth=8.0,
                corner_radius=6.0,
            ),
            Hole(id="h_m8_1", face="top", center_x=20.0, center_y=25.0, diameter=8.0, depth=18.0, thread="M8"),
            Hole(id="h_m8_2", face="top", center_x=180.0, center_y=25.0, diameter=8.0, depth=18.0, thread="M8"),
            Hole(id="h_m8_3", face="top", center_x=20.0, center_y=85.0, diameter=8.0, depth=18.0, thread="M8"),
            Hole(id="h_m8_4", face="top", center_x=180.0, center_y=85.0, diameter=8.0, depth=18.0, thread="M8"),
            Hole(id="h_h7_1", face="top", center_x=60.0, center_y=85.0, diameter=10.0, through_all=True, tolerance="H7"),
            Hole(id="h_h7_2", face="top", center_x=140.0, center_y=85.0, diameter=10.0, through_all=True, tolerance="H7"),
        ],
        edge_treatments=[EdgeTreatment(id="ch_1", type="chamfer", size=0.4, target="top_outer_edges")],
    )


def test_sop_list_preview_overrides_and_clamp_protection(client_factory, settings):
    with client_factory() as c:
        # 1. GET /api/cam/sops
        r_list = c.get("/api/cam/sops")
        assert r_list.status_code == 200
        recipes = r_list.json()["recipes"]
        ids = {r["sop_id"] for r in recipes}
        assert "standard_milling_alu_v1" in ids
        assert "standard_milling_steel_v1" in ids

        # 2. POST /api/jobs/{job_id}/cam/sop/preview on the SPEC §7 200x100x20 plate
        job_id = _make_job(c, settings, _gate_plate_spec())
        r_prev = c.post(
            f"/api/jobs/{job_id}/cam/sop/preview",
            json={"setup_index": 1, "clamp_bite_mm": 4.0, "machine_profile_id": "hh_tnc640_5ax"},
        )
        assert r_prev.status_code == 200, r_prev.text
        body = r_prev.json()
        plan = body["plan"]
        assert plan["sop_id"] == "standard_milling_alu_v1"
        assert plan["max_safe_perimeter_z_mm"] == -14.0  # -(20 - 4 clamp - 2 margin)

        ops = plan["operations"]
        steps = [o["sop_step"] for o in ops]
        assert steps == sorted(steps)
        assert set(steps) == {1, 2, 3, 4, 5, 6, 7}

        by_phase = {o["sub_phase"]: o for o in ops}
        assert by_phase["face_one_way"]["z_top_mm"] == 1.0
        assert by_phase["face_one_way"]["z_bottom_mm"] == 0.0
        assert by_phase["perimeter_rough"]["radial_stock_mm"] == 0.2
        assert by_phase["perimeter_finish"]["radial_stock_mm"] == 0.0
        assert by_phase["perimeter_finish"]["feed_mm_min"] < by_phase["perimeter_rough"]["feed_mm_min"]
        assert by_phase["pocket_finish"]["tool_diameter_mm"] <= 9.6  # <= 1.6 * R6
        assert len(by_phase["hole_spot"]["feature_ids"]) == 6
        assert by_phase["hole_tap"]["params"]["pitch_mm"] == 1.25
        assert by_phase["chamfer_all"]["params"]["tip_offset_mm"] >= 1.2

        # 3. Thin-part / deep-clamp protection skips steps 2 & 3 cleanly
        r_thin = c.post(
            f"/api/jobs/{job_id}/cam/sop/preview",
            json={"setup_index": 1, "clamp_bite_mm": 18.0},
        )
        assert r_thin.status_code == 200
        thin_steps = {o["sop_step"] for o in r_thin.json()["plan"]["operations"]}
        assert 2 not in thin_steps and 3 not in thin_steps

        # 4. Per-step toggle override disables step 7 (chamfer_all)
        r_ov = c.post(
            f"/api/jobs/{job_id}/cam/sop/preview",
            json={"step_overrides": {"chamfer_all": False}},
        )
        assert r_ov.status_code == 200
        assert 7 not in {o["sop_step"] for o in r_ov.json()["plan"]["operations"]}


def test_sop_run_dispatches_to_tier2_and_tier3_fusion_queue(client_factory, settings, monkeypatch):
    with client_factory() as c:
        job_id = _make_job(c, settings, _gate_plate_spec())
        vdir = settings.jobs_dir / job_id / "versions" / "v1"
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "model.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")

        # Mock Tier 2 FreeCAD subprocess to verify `mode == "sop_7step"` manifest & safety header
        monkeypatch.setattr("app.services.cam.tier2_freecad_adapter.detect_freecad_cmd", lambda _="": "/fake/FreeCADCmd")
        captured_manifest: dict = {}

        def fake_fc_run(cmd, env=None, capture_output=True, text=True, timeout=180):
            m = json.loads(Path(env["FC_CAM_JOB_JSON"]).read_text(encoding="utf-8"))
            captured_manifest.update(m)
            Path(m["out_fcstd_path"]).write_bytes(b"PK\x03\x04SOP_FCSTD")
            Path(m["out_nc_path"]).write_text("0 BEGIN PGM SOP MM\n1 CYCL DEF 207 DRAADSN.\n2 END PGM SOP MM\n", encoding="utf-8")
            Path(m["out_manifest_path"]).write_text(
                json.dumps({"status": "ok", "freecad_version": "1.1.4", "estimated_cycle_sec": 185.0, "tools_used": [], "warnings": []}),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        monkeypatch.setattr(subprocess, "run", fake_fc_run)

        r_t2 = c.post(
            f"/api/jobs/{job_id}/cam/sop/run",
            json={"backend": "freecad_headless", "machine_profile_id": "hh_tnc640_5ax", "clamp_bite_mm": 4.0},
        )
        assert r_t2.status_code == 200, r_t2.text
        res_t2 = r_t2.json()
        assert res_t2["cam_result"]["status"] == "COMPLETED"
        assert captured_manifest["mode"] == "sop_7step"
        assert any(o["fc_op_type"] == "Path.Op.Custom" for o in captured_manifest["sop_operations"])
        assert captured_manifest["sop_operations"][-1]["fc_op_type"] == "Path.Op.Deburr"

        nc_dl = c.get(res_t2["nc_download_url"])
        assert nc_dl.status_code == 200 and SENTINEL in nc_dl.text

        # Dispatch same 7-step SOP to Tier 3 Fusion Bridge and verify claimed payload contains `fusion_sop_operations`
        r_t3 = c.post(
            f"/api/jobs/{job_id}/cam/sop/run",
            json={"backend": "fusion_bridge", "machine_profile_id": "hh_tnc640_5ax", "clamp_bite_mm": 4.0},
        )
        assert r_t3.status_code == 200, r_t3.text
        assert r_t3.json()["cam_result"]["status"] == "QUEUED"

        claim = c.get("/api/cam/fusion/queue/next")
        assert claim.status_code == 200
        claimed = claim.json()
        assert claimed["mode"] == "sop_7step"
        assert len(claimed["fusion_sop_operations"]) >= 10
        assert claimed["fusion_sop_operations"][0]["strategy"] == "face"
        assert claimed["fusion_sop_operations"][-1]["strategy"] == "chamfer2d"

        # GET /api/jobs/{job_id}/cam/sop/runs lists both runs cleanly
        r_runs = c.get(f"/api/jobs/{job_id}/cam/sop/runs")
        assert r_runs.status_code == 200
        runs = r_runs.json()
        assert len(runs) == 2
        assert {r["backend"] for r in runs} == {"freecad_headless", "fusion_bridge"}
