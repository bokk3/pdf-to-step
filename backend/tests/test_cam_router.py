"""v3.5 Agent 21: 3-Tier CAM router decisions, fallback logic & Tier 1 CAMBackend adapter."""

from __future__ import annotations

from app.schemas.part_spec import PartSpec
from app.services.cam.base import CAMBackendId, CAMHealthStatus, CAMRequest
from app.services.cam.cam_router import recommend_cam_tier
from app.services.cam.safety_header import SENTINEL
from tests.conftest import load_fixture, make_spec
from tests.test_nc_iso import _make_job


def _health(t1=True, t2=True, t3=True) -> dict[CAMBackendId, CAMHealthStatus]:
    return {
        CAMBackendId.CYCLE_TEMPLATE: CAMHealthStatus(backend=CAMBackendId.CYCLE_TEMPLATE, available=t1, detail="ok"),
        CAMBackendId.FREECAD_HEADLESS: CAMHealthStatus(backend=CAMBackendId.FREECAD_HEADLESS, available=t2, detail="ok"),
        CAMBackendId.FUSION_BRIDGE: CAMHealthStatus(backend=CAMBackendId.FUSION_BRIDGE, available=t3, detail="ok"),
    }


def test_router_prismatic_2_5d_selects_tier1():
    spec = make_spec([
        {"id": "P1", "type": "pocket_rect", "center_x": 50, "center_y": 30, "length_x": 40, "width_y": 20, "corner_radius": 5, "depth": 8},
        {"id": "H1", "type": "hole", "center_x": 15, "center_y": 15, "diameter": 8, "thread": "M8", "depth": 12},
    ])
    rec = recommend_cam_tier(spec, _health(True, True, True))
    assert rec.ideal_backend == CAMBackendId.CYCLE_TEMPLATE
    assert rec.recommended_backend == CAMBackendId.CYCLE_TEMPLATE
    assert rec.fallback_applied is False


def test_router_polygon_or_complex3d_selects_tier2_with_fallbacks():
    poly = make_spec([
        {"id": "PP1", "type": "pocket_polygon", "points_2d": [[10, 10], [80, 10], [70, 50], [20, 45]], "corner_radius": 4, "depth": 6},
    ])
    rec = recommend_cam_tier(poly, _health(True, True, True))
    assert rec.ideal_backend == CAMBackendId.FREECAD_HEADLESS
    assert rec.recommended_backend == CAMBackendId.FREECAD_HEADLESS
    assert rec.strategy_preset == "adaptive_rough_finish"

    # Tier 2 offline -> fallback to Tier 3
    rec_fb3 = recommend_cam_tier(poly, _health(True, False, True))
    assert rec_fb3.recommended_backend == CAMBackendId.FUSION_BRIDGE
    assert rec_fb3.fallback_applied is True

    # Tier 2 & 3 offline -> fallback to Tier 1
    rec_fb1 = recommend_cam_tier(poly, _health(True, False, False))
    assert rec_fb1.recommended_backend == CAMBackendId.CYCLE_TEMPLATE
    assert rec_fb1.fallback_applied is True

    c3d = make_spec([{"id": "C1", "type": "complex_3d", "description": "sculpted pocket"}])
    rec_3d = recommend_cam_tier(c3d, _health(True, True, True))
    assert rec_3d.recommended_backend == CAMBackendId.FREECAD_HEADLESS
    assert rec_3d.strategy_preset == "surface_3d"


def test_router_complex_3plus2_or_softjaws_op2_selects_tier3_with_fallback():
    spec = PartSpec.model_validate({
        "schema_version": "2.0",
        "stock": {"length_x": 100, "width_y": 60, "thickness_z": 25},
        "tilted_planes": [
            {"id": "A", "origin_x": 0, "origin_y": 0, "origin_z": 0, "rot_a_deg": 30},
            {"id": "B", "origin_x": 0, "origin_y": 60, "origin_z": 0, "rot_a_deg": -30},
        ],
        "features": [
            {"id": "H1", "type": "hole", "face": "plane:A", "center_x": 20, "center_y": 10, "diameter": 6, "depth": 8},
            {"id": "H2", "type": "hole", "face": "plane:B", "center_x": 20, "center_y": 10, "diameter": 6, "depth": 8},
        ],
    })
    rec = recommend_cam_tier(spec, _health(True, True, True))
    assert rec.ideal_backend == CAMBackendId.FUSION_BRIDGE
    assert rec.recommended_backend == CAMBackendId.FUSION_BRIDGE

    # Fusion offline -> fallback to Tier 2
    rec_fb = recommend_cam_tier(spec, _health(True, True, False))
    assert rec_fb.recommended_backend == CAMBackendId.FREECAD_HEADLESS
    assert rec_fb.fallback_applied is True


def test_tier1_cam_api_run_and_recommend(client_factory, settings):
    with client_factory() as c:
        health = c.get("/api/cam/health").json()
        assert health["cycle_template"]["available"] is True

        spec = load_fixture("v3_demo_3plus2")
        job_id = _make_job(c, settings, spec)

        rec = c.get(f"/api/jobs/{job_id}/cam/recommend").json()
        assert rec["recommended_backend"] == "cycle_template"

        res = c.post(
            f"/api/jobs/{job_id}/cam/run",
            json={"setup_index": 1, "backend": "cycle_template", "machine_profile_id": "hh_tnc640_5ax"},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "COMPLETED"
        assert data["nc_filename"].endswith(".h")

        tasks = c.get(f"/api/jobs/{job_id}/cam/tasks").json()
        assert len(tasks) == 1 and tasks[0]["task_id"] == data["task_id"]

        dl = c.get(tasks[0]["nc_download_url"])
        assert dl.status_code == 200
        assert SENTINEL in dl.text
        assert dl.text.startswith("0 BEGIN PGM ")
