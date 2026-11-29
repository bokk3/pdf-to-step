"""v4.0 Agent 27: End-to-end Dual-Input API, Binding Confirmation, XCAF, QC Bridge & Gatekeeper tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pymupdf

from app.services.step_xcaf_exporter import read_step_colors
from tests.test_step_inspector import build_wheel_hub_step


def _make_drawing_pdf(path: Path, lines: list[str], *, splines: int = 0) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    y = 72
    for ln in lines:
        page.insert_text((72, y), ln, fontsize=11)
        y += 20
    if splines > 0:
        shape = page.new_shape()
        for k in range(splines):
            x0 = 200 + (k % 20) * 10
            y0 = 200 + (k // 20) * 15
            shape.draw_bezier((x0, y0), (x0 + 3, y0 - 8), (x0 + 7, y0 + 8), (x0 + 10, y0))
        shape.finish(color=(0, 0, 0), width=0.5)
        shape.commit()
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    doc.close()
    return path.read_bytes()


def test_dual_input_end_to_end_upload_bind_xcaf_qc(client_factory, tmp_path: Path, settings):
    step_path = build_wheel_hub_step(tmp_path / "hub.step")
    step_bytes = step_path.read_bytes()
    pdf_bytes = _make_drawing_pdf(
        tmp_path / "hub.pdf",
        [
            "FORGED WHEEL HUB 19x8.5J",
            "Material: AlSi1MgMn (6061-T6)",
            "General tolerance: ISO 2768-mK",
            "Centerbore: Ø66.6 H7",
            "Bolt circle: 5x M14x1.5 PCD 112",
            "Mounting face roughness: Ra 1.6",
        ],
    )

    with client_factory() as c:
        r = c.post(
            "/api/jobs/dual-input",
            files={
                "step_file": ("hub.step", step_bytes, "application/step"),
                "pdf_file": ("hub.pdf", pdf_bytes, "application/pdf"),
            },
        )
        assert r.status_code == 201, r.text
        body = r.json()
        job_id = body["job_id"]
        assert body["input_mode"] == "dual_input"
        assert body["status"] == "ready"

        # Inventory & preview_faces.glb
        inv_res = c.get(f"/api/jobs/{job_id}/dual-input/inventory").json()
        assert inv_res["inventory"]["rotational_hint"] is True
        glb_resp = c.get(inv_res["preview_faces_url"])
        assert glb_resp.status_code == 200 and len(glb_resp.content) > 100

        # Bindings: Ø66.6 H7 and 5x M14x1.5 PCD 112 auto-matched; Ra 1.6 ambiguous
        b_res = c.get(f"/api/jobs/{job_id}/dual-input/bindings").json()
        assert b_res["auto_matched_count"] == 2
        assert b_res["ambiguous_count"] >= 1
        by_text = {b["callout"]["raw_text"]: b for b in b_res["bindings"]}
        ra_binding = next(b for k, b in by_text.items() if "Ra" in k)
        assert ra_binding["status"] == "AMBIGUOUS"
        cand_face = ra_binding["candidate_face_indices"][0]

        # Engineer confirms Ra 1.6 face in 3D viewer
        patched = c.patch(
            f"/api/jobs/{job_id}/dual-input/bindings/{ra_binding['callout']['callout_id']}",
            json={"status": "USER_CONFIRMED", "bound_face_indices": [cand_face]},
            headers={"Tailscale-User-Login": "operator@shop.nl"},
        ).json()
        assert patched["ambiguous_count"] == b_res["ambiguous_count"] - 1

        # Export AP214 XCAF colored STEP
        xcaf = c.post(f"/api/jobs/{job_id}/dual-input/export-xcaf").json()
        assert xcaf["colored_faces"]["hole_tolerance"] >= 1
        assert xcaf["colored_faces"]["thread"] >= 5
        assert xcaf["colored_faces"]["surface_roughness"] == 1
        ann_dl = c.get(xcaf["annotated_step_url"])
        assert ann_dl.status_code == 200
        tmp_ann = tmp_path / "dl_ann.step"
        tmp_ann.write_bytes(ann_dl.content)
        solids, colors = read_step_colors(tmp_ann)
        assert solids == 1 and len(colors) >= 7

        # QC plan works directly WITHOUT PartSpec!
        qc_plan = c.get(f"/api/jobs/{job_id}/qc/plan").json()
        labels = " | ".join(it["label"] for it in qc_plan["items"])
        assert "66.6 H7" in labels
        assert "M14x1.5" in labels
        bore_qc = next(it for it in qc_plan["items"] if "66.6 H7" in it["label"])
        assert bore_qc["min_mm"] == 66.6 and bore_qc["max_mm"] == 66.63

        # 3D-DFM endpoint
        dfm3d = c.get(f"/api/jobs/{job_id}/dfm-3d").json()
        assert dfm3d["rotational_hint"] is True
        assert "+Z" in dfm3d["recommended_axes"]


def test_complexity_gatekeeper_pauses_single_pdf_and_attaches_step(client_factory, tmp_path: Path):
    freeform_pdf = _make_drawing_pdf(
        tmp_path / "wheel_freeform.pdf",
        ["FORGED WHEEL 19x8.5J ETRTO PROFILE", "3D MODEL IS MASTER", "REFER TO STEP", "Ø66.6 H7"],
        splines=60,
    )
    step_bytes = build_wheel_hub_step(tmp_path / "wheel.step").read_bytes()

    with client_factory() as c:
        up = c.post("/api/jobs", files={"file": ("wheel_freeform.pdf", freeform_pdf, "application/pdf")})
        assert up.status_code == 202
        job_id = up.json()["job_id"]

        # Wait briefly for background gatekeeper check to pause in awaiting_step
        detail = None
        for _ in range(30):
            detail = c.get(f"/api/jobs/{job_id}").json()
            if detail["status"] == "awaiting_step":
                break
            time.sleep(0.1)
        assert detail is not None and detail["status"] == "awaiting_step"
        assert detail["complexity_report"]["verdict"] == "BLOCK_REQUIRES_STEP"

        # Now attach .step -> transitions smoothly to dual_input ready!
        att = c.post(
            f"/api/jobs/{job_id}/attach-step",
            files={"step_file": ("wheel.step", step_bytes, "application/step")},
        )
        assert att.status_code == 200, att.text
        att_body = att.json()
        assert att_body["input_mode"] == "dual_input"
        assert att_body["status"] == "ready"
        assert att_body["bindings"]["auto_matched_count"] >= 1


def test_dual_input_cam_recommend_and_tier2_without_partspec(client_factory, tmp_path: Path, monkeypatch):
    """Dual-Input jobs (without PartSpec) must support CAM recommendation, Tier 1 clean failure & Tier 2 FreeCAD."""
    from types import SimpleNamespace

    from app.services.cam import tier2_freecad_adapter as t2

    step_bytes = build_wheel_hub_step(tmp_path / "hub.step").read_bytes()
    pdf_bytes = _make_drawing_pdf(
        tmp_path / "hub.pdf",
        ["WHEEL HUB", "Material: AlMgSi1 (6082-T6)", "Centerbore: Ø66.6 H7", "5x M14x1.5 PCD 112"],
    )

    captured_manifest: dict = {}

    def fake_run(cmd, env=None, capture_output=True, text=True, timeout=180):
        in_path = Path(env["FC_CAM_JOB_JSON"])
        data = json.loads(in_path.read_text(encoding="utf-8"))
        captured_manifest.update(data)
        Path(data["out_nc_path"]).write_text("0 BEGIN PGM HUB MM\n1 END PGM HUB MM\n", encoding="utf-8")
        Path(data["out_fcstd_path"]).write_bytes(b"PK\x03\x04FAKE_FCSTD")
        Path(data["out_manifest_path"]).write_text(
            json.dumps({
                "status": "ok",
                "task_id": data["task_id"],
                "freecad_version": "1.1.0",
                "ocl_available": True,
                "out_fcstd_path": data["out_fcstd_path"],
                "out_nc_path": data["out_nc_path"],
                "estimated_cycle_sec": 240.0,
                "tools_used": [{"tool_number": 10, "id": "T10", "diameter_mm": 50.0, "type": "facemill"}],
                "warnings": [],
            }),
            encoding="utf-8",
        )
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(t2, "detect_freecad_cmd", lambda _cfg="": "C:/FakeFreeCAD/bin/FreeCADCmd.exe")
    monkeypatch.setattr(t2.subprocess, "run", fake_run)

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

        # 1. CAM recommendation succeeds (HTTP 200, not 409) and recommends Tier 3 for rotational wheel hub
        rec = c.get(f"/api/jobs/{job_id}/cam/recommend")
        assert rec.status_code == 200, rec.text
        rec_body = rec.json()
        assert rec_body["ideal_backend"] == "fusion_bridge"
        assert rec_body["recommended_backend"] in ("fusion_bridge", "freecad_headless")

        # 2. Tier 1 fails cleanly (no unhandled 500 FileNotFoundError)
        t1 = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={"setup_index": 1, "backend": "cycle_template", "machine_profile_id": "hh_tnc640_5ax"},
        )
        assert t1.status_code == 200
        assert t1.json()["status"] == "FAILED"
        assert "Dual-Input" in (t1.json()["error_message"] or "")

        # 3. Tier 2 FreeCAD succeeds WITHOUT PartSpec using synthesized inventory + material
        t2_res = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={
                "setup_index": 1,
                "backend": "freecad_headless",
                "machine_profile_id": "hh_tnc640_5ax",
                "strategy_preset": "adaptive_rough_finish",
            },
        )
        assert t2_res.status_code == 200, t2_res.text
        t2_body = t2_res.json()
        assert t2_body["status"] == "COMPLETED"
        assert captured_manifest["part_spec"]["source_mode"] == "dual_input"
        assert captured_manifest["part_spec"]["stock"]["length_x"] > 150.0
        # Internal Z-axis holes (centerbore + 5 bolt holes) synthesized for FreeCAD drilling ops
        assert len(captured_manifest["part_spec"]["features"]) >= 6
        nc_dl = c.get(f"/api/jobs/{job_id}/cam/tasks/{t2_body['task_id']}/artifact/nc")
        assert nc_dl.status_code == 200
        assert "SIMULATOR" in nc_dl.text.upper() or "WAARSCHUWING" in nc_dl.text.upper()
