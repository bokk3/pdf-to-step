"""v3.0 Agent 18: ballooned EN ISO 286 QC plans, live sessions with audit trail, and PDFs."""

from __future__ import annotations

import pymupdf

from app.services.qc_planner import build_qc_plan, resolve_dimension_tolerance
from tests.conftest import load_fixture
from tests.test_nc_iso import _make_job


def test_qc_plan_from_partspec():
    spec = load_fixture("v3_demo_3plus2")
    plan = build_qc_plan(spec, job_id="j1", version=1)
    ids = [i.balloon_id for i in plan.items]
    assert ids[0] == "QC-01" and ids == [f"QC-{n:02d}" for n in range(1, len(ids) + 1)]
    h7 = next(i for i in plan.items if i.feature_id == "H7")
    assert h7.tolerance_class == "H7"
    assert h7.min_mm == 10.0 and h7.max_mm == 10.015  # EN ISO 286: Ø10 H7 = +15/0 µm
    assert h7.critical and h7.quantity == 2
    thr = next(i for i in plan.items if i.check_type == "thread_gauge")
    assert "M8" in thr.label and "GO / NO-GO" in thr.suggested_instrument
    length = next(i for i in plan.items if "Lengte" in i.label)
    assert length.tolerance_class == "ISO 2768-m" and length.min_mm == 119.7 and length.max_mm == 120.3
    assert any(i.check_type == "visual" and "ISO 13715" in (i.tolerance_class or "") for i in plan.items)


def test_explicit_numeric_tolerances():
    assert resolve_dimension_tolerance(20.0, "±0.02")[1:3] == (19.98, 20.02)
    assert resolve_dimension_tolerance(20.0, "+0.015/0")[1:3] == (20.0, 20.015)
    lbl, lo, hi, *_ = resolve_dimension_tolerance(20.0, "H7")
    assert (lbl, lo, hi) == ("H7", 20.0, 20.021)


def test_qc_session_api_flow(client_factory, settings):
    spec = load_fixture("v3_demo_3plus2")
    d = spec.model_dump(mode="json")
    d["features"].append({"id": "B20", "type": "hole", "face": "top", "center_x": 60, "center_y": 70,
                          "diameter": 20.0, "tolerance": "H7", "depth": 5.0})
    from app.schemas.part_spec import PartSpec

    spec = PartSpec.model_validate(d)
    with client_factory() as c:
        assert c.get("/api/iso286/lookup", params={"nominal": 20, "fit": "H7"}).json()["max_mm"] == 20.021
        assert c.get("/api/iso286/lookup", params={"nominal": 20, "fit": "Q9"}).status_code == 422

        job_id = _make_job(c, settings, spec)
        plan = c.get(f"/api/jobs/{job_id}/qc/plan").json()
        pdf = c.get(f"/api/jobs/{job_id}/qc/plan.pdf")
        assert pdf.status_code == 200 and pdf.content[:5] == b"%PDF-"

        hdr = {"Tailscale-User-Login": "piet@shop.nl", "Tailscale-User-Name": "Piet"}
        s = c.post(f"/api/jobs/{job_id}/qc/sessions", json={"serial_number": "SN001", "batch_id": "B1"},
                   headers=hdr).json()
        assert s["inspector"] == "piet@shop.nl" and s["overall_status"] == "IN_PROGRESS"

        b20 = next(i for i in plan["items"] if i["feature_id"] == "B20")
        r = c.patch(f"/api/qc/sessions/{s['id']}/measurements",
                    json={"measurements": [{"balloon_id": b20["balloon_id"], "measured_mm": 20.014}]}, headers=hdr)
        m = next(x for x in r.json()["measurements"] if x["balloon_id"] == b20["balloon_id"])
        assert m["status"] == "PASS" and m["deviation_um"] == 14.0
        assert r.json()["overall_status"] == "IN_PROGRESS"

        # fill everything -> PASSED
        entries = []
        for it in plan["items"]:
            if it["check_type"] == "dimension" and it["min_mm"] is not None:
                entries.append({"balloon_id": it["balloon_id"], "measured_mm": (it["min_mm"] + it["max_mm"]) / 2})
            else:
                entries.append({"balloon_id": it["balloon_id"], "bool_result": True})
        r = c.patch(f"/api/qc/sessions/{s['id']}/measurements", json={"measurements": entries}, headers=hdr)
        assert r.json()["overall_status"] == "PASSED" and r.json()["completed_at"]

        # an out-of-tolerance value -> FAILED
        r = c.patch(f"/api/qc/sessions/{s['id']}/measurements",
                    json={"measurements": [{"balloon_id": b20["balloon_id"], "measured_mm": 20.030}]}, headers=hdr)
        assert r.json()["overall_status"] == "FAILED"
        assert r.json()["failed_count"] == 1

        rep = c.get(f"/api/qc/sessions/{s['id']}/report.pdf")
        assert rep.status_code == 200 and rep.content[:5] == b"%PDF-"
        text = "".join(p.get_text() for p in pymupdf.open(stream=rep.content, filetype="pdf"))
        assert "SN001" in text and "piet@shop.nl" in text and "FAILED" in text
        assert len(c.get(f"/api/jobs/{job_id}/qc/sessions").json()) == 1
        assert c.patch(f"/api/qc/sessions/{s['id']}/measurements",
                       json={"measurements": [{"balloon_id": "QC-99", "measured_mm": 1}]}).status_code == 422
