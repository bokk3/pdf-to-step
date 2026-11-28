"""Tests for v5.0 Local Headless FEM Runner (mocked CalculiX + analytical fallback) & Families REST API."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import trimesh
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas.product_families import (
    FEM_MANDATORY_DISCLAIMER,
    FamilyId,
    FlangeHubParams,
    MonoblockWheelParams,
)
from app.services.deepseek_client import MockDeepSeekClient
from app.services.families.fem_runner import (
    export_stress_heatmap_glb,
    parse_abaqus_mesh_inp,
    run_fem_precheck,
    stress_to_rgba,
)

SAMPLE_ABAQUS_MESH = """*NODE
1, 30.0, 0.0, 0.0
2, 90.0, 0.0, 0.0
3, 60.0, 50.0, 0.0
4, 60.0, 15.0, 20.0
*ELEMENT, TYPE=C3D4, ELSET=Volume1
1, 1, 2, 3, 4
"""

SAMPLE_CALCULIX_FRD = (
    " -4  DISP        4    1\n"
    " -1         1 0.00000E+00 0.00000E+00 0.00000E+00\n"
    " -1         2 1.20000E-01 0.00000E+00-2.50000E-01\n"
    " -1         3 5.00000E-02 0.00000E+00-1.00000E-01\n"
    " -1         4 8.00000E-02 0.00000E+00-1.50000E-01\n"
    " -3\n"
    " -4  STRESS      6    1\n"
    " -1         1 2.00000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
    " -1         2 9.50000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
    " -1         3 5.50000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
    " -1         4 7.00000E+01 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00 0.00000E+00\n"
    " -3\n"
)


def test_analytical_fallback_and_stress_heatmap_glb(tmp_path: Path):
    """When gmsh/ccx are absent, run_fem_precheck transparently falls back to analytical_precheck."""
    wheel = MonoblockWheelParams(
        rim_diameter_inch=19,
        rim_width_j=8.5,
        offset_et_mm=42.0,
        lug_count=5,
        pcd_mm=112.0,
        centerbore_mm=66.6,
        hub_od_mm=152.0,
        spoke_count=10,
        spoke_width_root_mm=24.0,
        spoke_thickness_mm=20.0,
        max_wheel_load_kg=750.0,
    )
    report = run_fem_precheck(job_id="job_fallback", params=wheel, prefer_calculix=True)
    assert report.method == "analytical_precheck"
    assert report.verdict == "PASS"
    assert report.disclaimer == FEM_MANDATORY_DISCLAIMER

    # Verify stress color ramp (blue at 0 MPa, red at >= 80% yield)
    c_low = stress_to_rgba(0.0, 276.0)
    c_high = stress_to_rgba(250.0, 276.0)
    assert c_low[2] > c_low[0]    # Blue dominant
    assert c_high[0] > c_high[2]  # Red dominant

    # Verify Abaqus mesh parsing & vertex-colored GLB export
    nodes, tets, surf_tris = parse_abaqus_mesh_inp(SAMPLE_ABAQUS_MESH)
    assert len(nodes) == 4 and len(tets) == 1 and len(surf_tris) == 4

    out_glb = tmp_path / "fem_stress.glb"
    export_stress_heatmap_glb(
        nodes,
        surf_tris,
        {1: 20.0, 2: 240.0, 3: 110.0, 4: 60.0},
        yield_strength_mpa=276.0,
        out_glb=out_glb,
    )
    assert out_glb.is_file() and out_glb.stat().st_size > 200
    loaded = trimesh.load(str(out_glb))
    assert isinstance(loaded, trimesh.Scene) and len(loaded.geometry) == 1


def test_mocked_calculix_fem_pipeline(monkeypatch, tmp_path: Path):
    """Verify full Gmsh -> fem_inp_builder -> CalculiX ccx -> .frd -> fem_stress.glb path."""
    from app.services.families import fem_runner

    step_dummy = tmp_path / "model.step"
    step_dummy.write_text("ISO-10303-21;END-ISO-10303-21;", encoding="utf-8")
    work_dir = tmp_path / "fem_work"
    stress_glb = tmp_path / "fem_stress.glb"

    monkeypatch.setattr(
        fem_runner,
        "probe_fem_engines",
        lambda _s=None: {
            "gmsh_available": True,
            "gmsh_mode": "cli",
            "gmsh_path": "fake_gmsh",
            "ccx_available": True,
            "ccx_path": "fake_ccx",
            "calculix_ready": True,
            "active_method": "calculix_fem",
        },
    )

    def _fake_run(cmd, **kwargs):
        exe = str(cmd[0])
        if exe == "fake_gmsh":
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text(SAMPLE_ABAQUS_MESH, encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="ok", stderr="")
        if exe == "fake_ccx":
            cwd = Path(kwargs["cwd"])
            assert (cwd / "mesh.inp").is_file()
            deck = (cwd / "fem_job.inp").read_text(encoding="utf-8")
            assert "*INCLUDE, INPUT=mesh.inp" in deck
            assert "GEEN FORMELE CERTIFICERING" in deck
            (cwd / "fem_job.frd").write_text(SAMPLE_CALCULIX_FRD, encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="Job finished", stderr="")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr(fem_runner.subprocess, "run", _fake_run)

    flange = FlangeHubParams(
        outer_diameter_mm=180.0,
        flange_thickness_mm=18.0,
        hub_od_mm=95.0,
        total_height_mm=45.0,
        bore_diameter_mm=62.0,
        bolt_count=6,
        pcd_mm=140.0,
        bolt_hole_diam_mm=10.5,
        axial_load_n=5000.0,
    )
    report = run_fem_precheck(
        job_id="job_ccx_mock",
        params=flange,
        step_path=step_dummy,
        work_dir=work_dir,
        stress_glb_out=stress_glb,
        prefer_calculix=True,
    )
    assert report.method == "calculix_fem"
    assert report.max_von_mises_mpa == 95.0
    assert report.min_safety_factor == round(260.0 / 95.0, 2)  # 6082-T6 Rp0.2 = 260 MPa -> SF 2.74
    assert report.verdict == "PASS"
    assert report.stress_glb_filename == "fem_stress.glb"
    assert stress_glb.is_file()
    assert report.disclaimer == FEM_MANDATORY_DISCLAIMER


def test_families_rest_api_end_to_end(tmp_path: Path):
    """End-to-end API check: list, AI intake, live validate, HTTP 422 invariant block, build, QC, Quote v2 & FEM."""
    settings = Settings(
        data_dir=tmp_path / "data",
        deepseek_mock=True,
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    app = create_app(settings=settings, llm=MockDeepSeekClient(), use_process_pool=False)

    with TestClient(app) as client:
        # 1. GET /api/families
        r_list = client.get("/api/families")
        assert r_list.status_code == 200
        data_list = r_list.json()
        assert len(data_list["families"]) == 3
        assert data_list["fem_disclaimer"] == FEM_MANDATORY_DISCLAIMER
        assert "common_bolt_presets" in data_list["etrto_profiles"]

        # 2. POST /api/families/monoblock_wheel/intake (SPEC §4 Audi RS3 customer email)
        r_in = client.post(
            "/api/families/monoblock_wheel/intake",
            json={
                "text": (
                    "Klant vraagt een 19x8.5J gesmede 10-spaaks velg in 6061-T6 voor Audi RS3: "
                    "5x112, ET42, naaf 57.1, 60 graden conisch"
                )
            },
        )
        assert r_in.status_code == 200
        intake = r_in.json()
        assert intake["extracted_params"]["rim_diameter_inch"] == 19
        assert intake["extracted_params"]["rim_width_j"] == 8.5
        assert intake["extracted_params"]["pcd_mm"] == 112.0
        assert intake["extracted_params"]["lug_count"] == 5
        assert intake["extracted_params"]["offset_et_mm"] == 42.0
        assert intake["extracted_params"]["centerbore_mm"] == 57.1
        assert intake["extracted_params"]["spoke_count"] == 10
        assert "spoke_thickness_mm" in intake["missing_params"]
        assert "max_wheel_load_kg" in intake["missing_params"]

        # 3. POST /api/families/monoblock_wheel/build with invalid overlapping spokes -> HTTP 422 BEFORE OCCT
        bad_wheel = {
            "rim_diameter_inch": 19,
            "rim_width_j": 8.5,
            "offset_et_mm": 42.0,
            "lug_count": 5,
            "pcd_mm": 112.0,
            "centerbore_mm": 96.0,
            "hub_od_mm": 152.0,
            "spoke_count": 20,
            "spoke_width_root_mm": 30.0,
            "spoke_thickness_mm": 18.0,
        }
        r_bad = client.post("/api/families/monoblock_wheel/build", json=bad_wheel)
        assert r_bad.status_code == 422
        assert r_bad.json()["detail"]["error"] == "invariant_violation"

        # 4. POST /api/families/precision_flange_hub/validate + build (SPEC §8 Gate 1)
        flange_payload = {
            "part_name": "GateFlange_D180",
            "material": "AlMgSi1 (6082-T6)",
            "outer_diameter_mm": 180.0,
            "flange_thickness_mm": 18.0,
            "hub_od_mm": 95.0,
            "total_height_mm": 45.0,
            "bore_diameter_mm": 62.0,
            "bore_iso_fit": "H7",
            "bolt_count": 6,
            "pcd_mm": 140.0,
            "bolt_hole_diam_mm": 10.5,
            "axial_load_n": 5000.0,
        }
        r_val = client.post("/api/families/precision_flange_hub/validate", json=flange_payload)
        assert r_val.status_code == 200
        assert r_val.json()["invariants"]["is_valid"] is True
        assert r_val.json()["analytical_preview"]["disclaimer"] == FEM_MANDATORY_DISCLAIMER

        r_build = client.post("/api/families/precision_flange_hub/build", json=flange_payload)
        assert r_build.status_code == 200
        built = r_build.json()
        job_id = built["job_id"]
        assert built["build"]["recommended_route"] == "LATHE_PLUS_3AX"
        assert built["qc_items_count"] >= 5
        assert built["quote_v2"]["unit_price_qty1_eur"] > 0

        # 5. Downstream v3.0 QC plan + v4.8 Quote v2 + v5.0 FEM pre-check all linked cleanly
        r_qc = client.get(f"/api/jobs/{job_id}/qc/plan")
        assert r_qc.status_code == 200
        assert any("H7" in (it.get("tolerance_class") or "") for it in r_qc.json()["items"])

        r_q2 = client.get(f"/api/jobs/{job_id}/quote-v2")
        assert r_q2.status_code == 200

        r_fem_post = client.post(f"/api/jobs/{job_id}/fem-precheck", json={"prefer_calculix": True})
        assert r_fem_post.status_code == 200
        fem_data = r_fem_post.json()["report"]
        assert fem_data["method"] == "analytical_precheck"
        assert fem_data["verdict"] == "PASS"
        assert fem_data["disclaimer"] == FEM_MANDATORY_DISCLAIMER

        r_fem_get = client.get(f"/api/jobs/{job_id}/fem-precheck")
        assert r_fem_get.status_code == 200
        assert r_fem_get.json()["report"]["disclaimer"] == FEM_MANDATORY_DISCLAIMER
