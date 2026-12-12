"""Tests for the expanded /api/health endpoint (required + optional services breakdown)."""

from __future__ import annotations

from app.version import get_version


def test_health_reports_required_and_optional_services(client_factory):
    with client_factory() as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()

        assert body["status"] == "ok"
        assert body["version"] == get_version()
        assert body["deep"] is False
        assert body["runtime"]["environment"] in ("native", "docker")
        assert body["runtime"]["uptime_s"] >= 0

        # Required services must all be present and healthy
        req = body["services"]["required"]
        assert set(req.keys()) == {"database", "storage", "cad_kernel"}
        assert req["database"]["status"] == "ok"
        assert req["storage"]["status"] == "ok"
        assert req["cad_kernel"]["status"] == "ok"
        assert body["summary"]["required"]["total"] == 3
        assert body["summary"]["required"]["ok"] == 3

        # Optional services must all be reported cleanly without breaking overall status
        opt = body["services"]["optional"]
        expected_optional = {
            "deepseek_ai",
            "frontend_spa",
            "fusion_bridge",
            "freecad_headless",
            "fem_solver",
            "slicer_cli",
            "printer_fleet",
            "watchfolder",
            "webhooks",
            "remote_bridge",
        }
        assert set(opt.keys()) == expected_optional
        assert body["summary"]["optional"]["total"] == len(expected_optional)
        assert opt["deepseek_ai"]["status"] == "mock"
        assert opt["fusion_bridge"]["status"] == "offline"
        assert opt["fem_solver"]["status"] in ("ok", "fallback")
        assert opt["printer_fleet"]["status"] != "error"

        # Never leak secrets in health payload
        raw_text = r.text.lower()
        assert "bridge_shared_secret" not in raw_text
        assert "deepseek_api_key" not in raw_text


def test_health_deep_runs_occt_boolean_and_keeps_compat_keys(client_factory):
    with client_factory() as client:
        r = client.get("/api/health", params={"deep": True})
        assert r.status_code == 200
        body = r.json()

        assert body["status"] == "ok"
        assert body["deep"] is True
        assert body["occt"]["ok"] is True
        assert body["occt"]["ms"] >= 0
        assert body["services"]["required"]["cad_kernel"]["ms"] >= 0
        # Legacy top-level keys remain intact
        assert "deepseek" in body and "dfm" in body and "bind" in body
