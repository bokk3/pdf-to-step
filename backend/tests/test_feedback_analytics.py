"""v2.5 stream A: correction analytics + accuracy dashboard (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1, §3.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.feedback_analytics import _Acc, compare_specs, failure_tag
from tests.test_api import upload, wait_terminal


def spec(features, stock=(100, 60, 20), planes=None):
    return {"stock": {"length_x": stock[0], "width_y": stock[1], "thickness_z": stock[2]}, "features": features,
            "tilted_planes": planes or []}


def hole(fid, d, x=10, y=10, **kw):
    return {"id": fid, "type": "hole", "face": "top", "center_x": x, "center_y": y, "diameter": d, **kw}


def test_compare_specs_metrics():
    ai = spec([hole("H1", 6.0), hole("H2", 8.0, thread="M8"), hole("H3", 10.0, tolerance="H8"),
               hole("GHOST", 4.0),
               {"id": "P1", "type": "pocket_rect", "face": "top", "center_x": 50, "center_y": 30, "length_x": 20,
                "width_y": 10, "depth": 5}], stock=(100, 60, 20))
    ver = spec([hole("H1", 6.6, counterbore={"diameter": 11, "depth": 6.8}), hole("H2", 8.0, thread="M8"),
                hole("H3", 10.0, tolerance="H7"),
                {"id": "P1", "type": "pocket_rect", "face": "top", "center_x": 50, "center_y": 30, "length_x": 20,
                 "width_y": 10, "depth": 5},
                {"id": "S1", "type": "slot", "face": "top", "start_x": 10, "start_y": 50, "end_x": 40, "end_y": 50,
                 "width": 6, "depth": 3}], stock=(100, 60, 21))
    acc: dict[str, _Acc] = {}
    compare_specs(ai, ver, acc)
    m = {k: v.metric(k) for k, v in acc.items()}
    assert (m["stock"].verified_count, m["stock"].exact_match_rate, m["stock"].mae_mm) == (1, 0.0, pytest.approx(1 / 3, abs=1e-4))
    h = m["hole"]
    assert (h.verified_count, h.ai_count, h.matched) == (3, 4, 3)
    assert h.precision == 0.75 and h.recall == 1.0 and h.exact_match_rate == pytest.approx(1 / 3, abs=1e-4)
    assert m["pocket_rect"].exact_match_rate == 1.0 and m["pocket_rect"].mae_mm == 0.0
    assert (m["slot"].verified_count, m["slot"].matched, m["slot"].recall) == (1, 0, 0.0)
    assert (m["thread"].verified_count, m["thread"].exact_match_rate) == (1, 1.0)
    assert (m["tolerance"].verified_count, m["tolerance"].matched, m["tolerance"].exact_match_rate) == (1, 1, 0.0)
    assert (m["counterbore"].verified_count, m["counterbore"].matched, m["counterbore"].recall) == (1, 0, 0.0)


def test_failure_tags():
    assert failure_tag("hole", ["features", "H1", "counterbore"], {"before": None, "after": {"diameter": 11}})[0] \
        == "hole_counterbore_missed"
    assert failure_tag("hole", ["features", "H1", "counterbore", "depth"], {"before": 5, "after": 6.8})[0] \
        == "hole_counterbore_depth_changed"
    assert failure_tag("hole", ["features", "H3", "tolerance"], {"before": "H7", "after": None})[0] \
        == "hole_tolerance_spurious"
    assert failure_tag("slot", ["features", "S1"], {"change": "added"})[0] == "slot_feature_missed"
    assert failure_tag("stock", ["stock", "thickness_z"], {"before": 20, "after": 21})[0] == "stock_thickness_z_changed"
    assert failure_tag("tilted_planes", ["tilted_planes", "P1", "rot_b_deg"], {"before": 25, "after": 30})[0] \
        == "tilted_planes_rot_b_deg_changed"


def test_tilted_planes_diff_and_golden_lines():
    from app.services.golden_dataset import diff_lines
    from app.services.telemetry import spec_diff

    p_ai = [{"id": "P1", "origin_x": 140, "origin_y": 45, "origin_z": 0, "rot_a_deg": 0, "rot_b_deg": 25, "rot_c_deg": 0}]
    p_ver = [{"id": "P1", "origin_x": 140, "origin_y": 45, "origin_z": 0, "rot_a_deg": 0, "rot_b_deg": 30, "rot_c_deg": 0}]
    d = spec_diff(spec([], planes=p_ai), spec([], planes=p_ver))
    assert d["was_modified"] is True and d["changed_feature_types"] == ["tilted_planes"]
    assert d["field_diffs"] == [{"path": "tilted_planes.P1.rot_b_deg", "before": 25, "after": 30}]
    lines, tags = diff_lines(spec([], planes=p_ai), spec([], planes=p_ver))
    assert "tilted_planes_rot_b_deg_changed" in tags
    assert any("rot_b_deg" in ln for ln in lines)


def test_dashboard_from_seeded_corrections(client_factory, fixtures_dir: Path):
    with client_factory() as client:
        jobs = [upload(client, fixtures_dir) for _ in range(3)]
        specs = [wait_terminal(client, j)["part_spec"] for j in jobs]
        assert client.post(f"/api/jobs/{jobs[0]}/verify").status_code == 200  # untouched

        s = specs[1]  # operator fixes a counterbore depth and a pocket depth, then verifies
        cb = next(f for f in s["features"] if f["type"] == "hole" and f.get("counterbore"))
        cb["counterbore"]["depth"] += 1.0
        next(f for f in s["features"] if f["id"] == "P1")["depth"] += 0.5
        assert client.patch(f"/api/jobs/{jobs[1]}/spec", json=s).status_code == 200
        assert client.post(f"/api/jobs/{jobs[1]}/verify").status_code == 200
        # job 3 is edited but never verified: not in the dashboard
        specs[2]["stock"]["length_x"] += 1
        assert client.patch(f"/api/jobs/{jobs[2]}/spec", json=specs[2]).status_code == 200

        d = client.get("/api/feedback/dashboard", params={"days": 30}).json()
        assert d["total_verified_jobs"] == 2 and d["untouched_pass_rate"] == 0.5
        assert d["active_prompt_version"] == "v2.0" and d["by_prompt_version"]["v2.0"]["verified"] == 2
        by = {m["feature_type"]: m for m in d["by_feature_type"]}
        assert by["stock"]["exact_match_rate"] == 1.0
        assert by["pocket_rect"]["mae_mm"] > 0 and by["counterbore"]["exact_match_rate"] < 1
        tags = {f["tag"]: f for f in d["top_failure_modes"]}
        assert tags["hole_counterbore_depth_changed"]["occurrences"] == 1
        assert "of hole features" in tags["hole_counterbore_depth_changed"]["message"]
        assert client.get("/api/feedback/dashboard", params={"prompt_version": "v9"}).json()["total_verified_jobs"] == 0

        corr = client.get("/api/feedback/corrections").json()
        assert corr["total"] >= 2 and all(i["was_modified"] for i in corr["items"])
        assert {i["job_id"] for i in corr["items"]} >= {jobs[1], jobs[2]}
