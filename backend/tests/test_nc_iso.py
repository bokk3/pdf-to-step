"""v3.0 Agent 17: ISO G-code skeleton + NC REST API."""

from __future__ import annotations

import json

from app.schemas.part_spec import PartSpec
from app.services.nc_generator import generate_nc_skeleton
from app.services.nc_planner import get_machine_profile
from tests.conftest import load_fixture


def _plate() -> PartSpec:
    d = load_fixture("v3_demo_3plus2").model_dump(mode="json")
    d["tilted_planes"] = []
    d["features"] = [f for f in d["features"] if not f["face"].startswith("plane:")]
    return PartSpec.model_validate(d)


def test_iso_gcode_plate(settings):
    prof = get_machine_profile(settings, "iso_haas_3ax")
    fname, code, plan = generate_nc_skeleton(_plate(), prof, job_id="j1", settings=settings)
    assert fname.endswith(".nc")
    lines = code.splitlines()
    assert lines[0] == "%" and lines[-1] == "%"
    assert lines[1].startswith("O1001 (")
    assert "DRAFT SIMULATOR SKELETON" in code
    for token in ("G54", "G81", "G84", "G80", "M30", "M06", "G43 H"):
        assert token in code, token
    assert "M29 S" in code
    # 4 M8 positions in one canned cycle block: first line + 3 continuation positions
    assert code.count("G98 G84") == 1


def test_iso_peck_drill_for_deep_holes(settings):
    spec = PartSpec.model_validate({"stock": {"length_x": 80, "width_y": 40, "thickness_z": 30},
                                    "material": "AlMg3",
                                    "features": [{"id": "D", "type": "hole", "center_x": 40, "center_y": 20,
                                                  "diameter": 6.8, "through_all": True}]})
    prof = get_machine_profile(settings, "iso_haas_3ax")
    _, code, _ = generate_nc_skeleton(spec, prof, job_id="j1", settings=settings)
    assert "G83" in code


def _make_job(c, settings, spec: PartSpec) -> str:
    """Create a job row + spec file directly (no CAD needed for NC/QC planning)."""
    import asyncio

    store = c.app.state.store
    pipeline = c.app.state.pipeline
    loop = asyncio.new_event_loop()
    try:
        job = loop.run_until_complete(store.create_job("demo.pdf"))
        v = pipeline.save_spec(job["id"], spec, "manual")
        loop.run_until_complete(store.update_job(job["id"], current_version=v, status="ready", stage="ready"))
    finally:
        loop.close()
    return job["id"]


def test_nc_api_roundtrip(client_factory, settings):
    with client_factory() as c:
        assert c.get("/api/machines").json()["profiles"]
        job_id = _make_job(c, settings, _plate())
        r = c.post(f"/api/jobs/{job_id}/nc/generate", json={"machine_profile_id": "hh_tnc620_3ax"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["code"].startswith("0 BEGIN PGM")
        assert body["created_by"] == "local-user"
        lst = c.get(f"/api/jobs/{job_id}/nc").json()
        assert len(lst) == 1
        dl = c.get(lst[0]["download_url"])
        assert dl.status_code == 200 and dl.text == body["code"]

        # tilted planes on 3-axis -> 422
        job2 = _make_job(c, settings, load_fixture("v3_demo_3plus2"))
        r2 = c.post(f"/api/jobs/{job2}/nc/generate", json={"machine_profile_id": "hh_tnc620_3ax"})
        assert r2.status_code == 422
        assert "errors" in json.dumps(r2.json())
        r3 = c.post(f"/api/jobs/{job2}/nc/generate",
                    json={"machine_profile_id": "hh_tnc640_5ax"},
                    headers={"Tailscale-User-Login": "eng@shop.nl"})
        assert r3.status_code == 200
        assert r3.json()["created_by"] == "eng@shop.nl"
