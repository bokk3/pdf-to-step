"""Security and compatibility tests for Cloudflare Worker bridge HMAC authentication."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.auth_bridge import compute_bridge_signature
from app.config import Settings
from app.main import create_app
from app.services.deepseek_client import MockDeepSeekClient

SECRET = "0123456789abcdef" * 4


def _make_client(tmp_path: Path, secret: str = SECRET) -> TestClient:
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key=None,
        critic_enabled=False,
        bridge_shared_secret=secret,
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    app = create_app(s, llm=MockDeepSeekClient([]), use_process_pool=False)
    return TestClient(app)


def _signed_headers(
    method: str,
    path_and_query: str,
    *,
    user: str = "operator@example.com",
    role: str = "engineer",
    secret: str = SECRET,
    ts: int | None = None,
) -> dict[str, str]:
    ts_str = str(int(time.time()) if ts is None else ts)
    sig = compute_bridge_signature(secret, ts_str, method, path_and_query, user)
    return {
        "Host": "cad.example.com",
        "CF-Ray": "8f1234567890abcd-AMS",
        "CF-Connecting-IP": "198.51.100.42",
        "X-Bridge-User": user,
        "X-Bridge-Role": role,
        "X-Bridge-Ts": ts_str,
        "X-Bridge-Sig": sig,
    }


def test_local_loopback_and_fusion_requests_remain_unblocked(tmp_path: Path):
    with _make_client(tmp_path) as c:
        r = c.get("/api/auth/me", headers={"Host": "127.0.0.1:8620"})
        assert r.status_code == 200
        body = r.json()
        assert body["login"] == "local-user"
        assert body["via_bridge"] is False
        assert body["via_tailscale"] is False


def test_tailscale_serve_requests_remain_unblocked(tmp_path: Path):
    with _make_client(tmp_path) as c:
        r = c.get(
            "/api/auth/me",
            headers={
                "Host": "workstation.tailnet-example.ts.net:8445",
                "X-Forwarded-For": "100.64.0.12",
                "Tailscale-User-Login": "operator@tailnet.example",
                "Tailscale-User-Name": "Operator",
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert body["login"] == "operator@tailnet.example"
        assert body["via_tailscale"] is True
        assert body["via_bridge"] is False


def test_cloudflare_request_without_signature_rejected_fail_closed(tmp_path: Path):
    # Even if BRIDGE_SHARED_SECRET is unset, Cloudflare-proxied requests MUST be rejected.
    with _make_client(tmp_path, secret="") as c:
        r = c.get(
            "/api/health",
            headers={"Host": "cad.example.com", "CF-Ray": "abc-AMS", "CF-Connecting-IP": "203.0.113.5"},
        )
        assert r.status_code == 403

    # With secret configured, unsigned request + spoofed Tailscale header is STILL rejected.
    with _make_client(tmp_path, secret=SECRET) as c:
        r = c.get(
            "/api/jobs",
            headers={
                "Host": "cad.example.com",
                "CF-Ray": "abc-AMS",
                "CF-Connecting-IP": "203.0.113.5",
                "Tailscale-User-Login": "admin@example.com",
            },
        )
        assert r.status_code == 403


def test_valid_bridge_signature_succeeds_and_ignores_spoofed_tailscale_header(tmp_path: Path):
    with _make_client(tmp_path) as c:
        hdrs = _signed_headers("GET", "/api/auth/me?check=1", user="operator@example.com", role="engineer")
        hdrs["Tailscale-User-Login"] = "spoofed@evil.example"
        r = c.get("/api/auth/me?check=1", headers=hdrs)
        assert r.status_code == 200
        body = r.json()
        assert body["login"] == "operator@example.com"
        assert body["role"] == "engineer"
        assert body["via_bridge"] is True
        assert body["via_tailscale"] is False


def test_tampered_path_or_expired_timestamp_rejected(tmp_path: Path):
    with _make_client(tmp_path) as c:
        # Signed for /api/health, replayed against /api/jobs
        hdrs = _signed_headers("GET", "/api/health")
        assert c.get("/api/jobs", headers=hdrs).status_code == 403

        # Expired timestamp (5 minutes old, default skew 120s)
        old_hdrs = _signed_headers("GET", "/api/health", ts=int(time.time()) - 300)
        assert c.get("/api/health", headers=old_hdrs).status_code == 403

        # Wrong secret
        bad_hdrs = _signed_headers("GET", "/api/health", secret="wrong-secret")
        assert c.get("/api/health", headers=bad_hdrs).status_code == 403
