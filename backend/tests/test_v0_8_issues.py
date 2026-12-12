"""Regression tests for v0.8.0 issues #14, #16, #17, and #18."""

from __future__ import annotations

import asyncio
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

from app.auth_bridge import is_external_bridge_request
from app.auth_tailscale import _is_loopback_client, resolve_user
from app.config import Settings
from app.db import JobStore
from app.main import create_app
from app.schemas.part_spec import PartSpec, Stock
from app.services.deepseek_client import DeepSeekClient, LLMTrace, MockDeepSeekClient
from app.services.pipeline import CADWorkerCrashError, Pipeline


# --------------------------------------------------------------------------- #
# Issue #14: CHAMFER_TRUSTED_HOSTS + Tailscale loopback header trust
# --------------------------------------------------------------------------- #


def test_issue14_trusted_hosts_bypass_hmac_unless_cf_or_bridge_headers(tmp_path: Path):
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key=None,
        critic_enabled=False,
        bridge_shared_secret="0123456789abcdef" * 4,
        chamfer_trusted_hosts="chamfer.lan, chamfer.home.arpa:8443",
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    assert s.trusted_hosts_set == frozenset({"chamfer.lan", "chamfer.home.arpa"})

    # Direct unit checks on helper
    assert is_external_bridge_request({"host": "chamfer.lan:8620"}, s.trusted_hosts_set) is False
    assert is_external_bridge_request({"host": "chamfer.home.arpa"}, s.trusted_hosts_set) is False
    assert is_external_bridge_request({"host": "evil.example.com"}, s.trusted_hosts_set) is True
    # Cloudflare or bridge headers ALWAYS force HMAC even if host is listed
    assert is_external_bridge_request(
        {"host": "chamfer.lan", "cf-ray": "abc-AMS"}, s.trusted_hosts_set
    ) is True
    assert is_external_bridge_request(
        {"host": "chamfer.lan", "x-bridge-user": "spoof@example.com"}, s.trusted_hosts_set
    ) is True

    app = create_app(s, llm=MockDeepSeekClient([]), use_process_pool=False)
    with TestClient(app) as client:
        ok = client.get("/api/health", headers={"Host": "chamfer.lan"})
        assert ok.status_code == 200

        blocked_unlisted = client.get("/api/health", headers={"Host": "untrusted.example.com"})
        assert blocked_unlisted.status_code == 403

        blocked_cf = client.get(
            "/api/health",
            headers={"Host": "chamfer.lan", "CF-Ray": "9a1234-AMS"},
        )
        assert blocked_cf.status_code == 403


def test_issue14_tailscale_identity_headers_only_trusted_from_loopback():
    assert _is_loopback_client("127.0.0.1") is True
    assert _is_loopback_client("::1") is True
    assert _is_loopback_client("testclient") is True
    assert _is_loopback_client("100.64.12.34") is False
    assert _is_loopback_client("192.168.1.50") is False

    hdrs = {
        "Tailscale-User-Login": "spoofed@tailnet.example",
        "Tailscale-User-Name": "Spoofed Admin",
    }
    # Non-loopback peer -> headers ignored, falls back to local-user
    u_remote = resolve_user(hdrs, trust_tailscale_headers=False)
    assert u_remote.via_tailscale is False
    assert u_remote.login == "local-user"

    # Loopback (Tailscale Serve) -> headers honored
    u_local = resolve_user(hdrs, trust_tailscale_headers=True)
    assert u_local.via_tailscale is True
    assert u_local.login == "spoofed@tailnet.example"


# --------------------------------------------------------------------------- #
# Issue #18: LiteLLM thinking passthrough + visible warning & health degraded
# --------------------------------------------------------------------------- #


def _bad_request(msg: str) -> openai.BadRequestError:
    req = httpx.Request("POST", "https://gateway.local/v1/chat/completions")
    resp = httpx.Response(400, request=req, json={"error": {"message": msg}})
    return openai.BadRequestError(msg, response=resp, body={"error": {"message": msg}})


def _fake_completion(text: str = '{"ok": true}') -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=text, reasoning_content=None))],
        usage=SimpleNamespace(
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            model_dump=lambda: {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    )


def test_issue18_litellm_passthrough_succeeds_without_dropping_thinking(tmp_path: Path):
    s = Settings(_env_file=None, data_dir=tmp_path / "data", deepseek_api_key="sk-test", deepseek_thinking="enabled")
    client = DeepSeekClient(s)
    seen_extra_bodies: list[dict | None] = []

    async def fake_create(**kwargs):
        seen_extra_bodies.append(kwargs.get("extra_body"))
        if len(seen_extra_bodies) == 1:
            raise _bad_request("Unsupported parameter: 'thinking' (pass allowed_openai_params)")
        return _fake_completion('{"ok": true}')

    client.client.chat.completions.create = AsyncMock(side_effect=fake_create)
    trace = LLMTrace()
    content = asyncio.run(
        client._chat("deepseek-chat", [{"role": "user", "content": "hi"}], "test_stage", trace, thinking="enabled")
    )
    assert content == '{"ok": true}'
    assert len(seen_extra_bodies) == 2
    assert seen_extra_bodies[1] == {"thinking": {"type": "enabled"}, "allowed_openai_params": ["thinking"]}
    assert client.thinking_status()["thinking_dropped"] is False
    assert "allowed_openai_params" in client.thinking_status()["thinking_effective"]
    assert trace.warnings == []


def test_issue18_rejected_thinking_warns_trace_and_marks_health_degraded(tmp_path: Path):
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key="sk-test",
        deepseek_thinking="enabled",
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    client = DeepSeekClient(s)
    call_count = 0

    async def fake_create(**kwargs):
        nonlocal call_count
        call_count += 1
        if kwargs.get("extra_body") is not None:
            raise _bad_request("Unsupported parameter: thinking")
        return _fake_completion('{"ok": true}')

    client.client.chat.completions.create = AsyncMock(side_effect=fake_create)
    emitted: list[str] = []

    async def on_warn(msg: str) -> None:
        emitted.append(msg)

    trace = LLMTrace(on_warning=on_warn)
    content = asyncio.run(
        client._chat("deepseek-chat", [{"role": "user", "content": "hi"}], "extract", trace, thinking="enabled")
    )
    assert content == '{"ok": true}'
    assert call_count == 3  # 1: standard thinking -> 2: litellm passthrough -> 3: fallback without thinking
    assert client.thinking_status()["thinking_dropped"] is True
    assert "dropped" in client.thinking_status()["thinking_effective"]
    assert len(trace.warnings) == 1
    assert "thinking" in trace.warnings[0].lower()
    assert len(emitted) == 1

    # /api/health exposes degraded status and thinking_dropped reason
    app = create_app(s, llm=client, use_process_pool=False)
    with TestClient(app) as tc:
        r = tc.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["deepseek"]["thinking_dropped"] is True
        assert "dropped" in body["deepseek"]["thinking_effective"]
        assert body["services"]["optional"]["deepseek_ai"]["status"] == "degraded"
        assert body["services"]["optional"]["deepseek_ai"]["thinking_dropped"] is True


# --------------------------------------------------------------------------- #
# Issue #17: BrokenProcessPool native crash retries once & skips LLM heal loop
# --------------------------------------------------------------------------- #


class _CrashingPool:
    """Minimal Executor stand-in that always raises BrokenProcessPool with a fake SIGSEGV worker."""

    def __init__(self):
        self._processes = {4242: SimpleNamespace(exitcode=-11)}
        self.shutdown_called = False

    def submit(self, fn, *args, **kwargs):
        raise BrokenProcessPool("A process in the process pool was terminated abruptly")

    def shutdown(self, wait=True, cancel_futures=False):
        self.shutdown_called = True


def test_issue17_native_cad_crash_retries_once_and_skips_llm_self_heal(tmp_path: Path):
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key="sk-fake-real-flag",
        max_heal_retries=3,
        critic_enabled=False,
    )
    store = JobStore(s.db_path)

    class _CountingLLM(MockDeepSeekClient):
        def __init__(self):
            super().__init__([])
            self.correct_calls = 0

        async def correct_spec(self, *args, **kwargs):
            self.correct_calls += 1
            raise AssertionError("correct_spec must NOT be called after a native CAD worker crash")

    llm = _CountingLLM()
    pools_created = 0

    def factory(_n=None):
        nonlocal pools_created
        pools_created += 1
        return _CrashingPool()

    async def run():
        await store.init()
        pipe = Pipeline(s, store, llm, executor_factory=factory)
        job = await store.create_job("arm64_crash.pdf")
        job_id = job["id"]
        spec = PartSpec(part_name="CrashPart", stock=Stock(length_x=80, width_y=60, thickness_z=20))
        version = pipe.save_spec(job_id, spec, source="extraction", reason="test")
        trace = LLMTrace()

        # Verify _run_pool raises CADWorkerCrashError with exit code info
        with pytest.raises(CADWorkerCrashError) as ei:
            await pipe._run_pool(lambda: None)
        assert "-11" in str(ei.value)

        # Now run _heal_loop: _cad retries once (2 crashes total) and breaks with ZERO correct_spec calls
        await pipe._heal_loop(job_id, spec, version, "", [], trace, critic=False)
        final_job = await store.get_job(job_id)
        logs = pipe.iteration_logs(job_id)
        events = await store.get_events(job_id)
        await pipe.shutdown()
        return final_job, logs, events

    final_job, logs, events = asyncio.run(run())
    assert llm.correct_calls == 0
    assert final_job["status"] == "failed"
    assert len(logs) == 1
    assert logs[0]["action"] == "native_crash_abort"
    assert logs[0]["native_crash"] is True
    assert any("native CAD-kernelcrash" in e["message"] for e in events)
    assert pools_created >= 4  # initial executor + render_executor + recreations


# --------------------------------------------------------------------------- #
# Issue #16: Cancel a running job via POST /api/jobs/{id}/cancel
# --------------------------------------------------------------------------- #


def test_issue16_cancel_running_job_marks_cancelled_and_stops_task(tmp_path: Path):
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key=None,
        critic_enabled=False,
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    app = create_app(s, llm=MockDeepSeekClient([]), use_process_pool=False)

    with TestClient(app) as client:
        # 1. Create a blank job (fast -> ready) and confirm cancel on ready returns 409
        r_ready = client.post("/api/jobs/blank", json={"length_x": 50, "width_y": 40, "thickness_z": 10})
        assert r_ready.status_code in (200, 202)
        ready_id = r_ready.json()["job_id"]
        for _ in range(80):
            if client.get(f"/api/jobs/{ready_id}").json()["status"] == "ready":
                break
        r_conflict = client.post(f"/api/jobs/{ready_id}/cancel")
        assert r_conflict.status_code == 409

        # 2. Spawn a long-running guarded task inside pipeline and cancel it via HTTP
        pipeline: Pipeline = app.state.pipeline
        store: JobStore = app.state.store

        async def _spawn_slow():
            job = await store.create_job("slow_extraction.pdf")
            jid = job["id"]

            async def _slow_flow(_trace):
                await pipeline.emit(jid, "extracting_features", "Bezig met extraheren...", 0.25)
                await asyncio.sleep(30.0)

            pipeline._spawn(jid, pipeline._guard(jid, _slow_flow))
            await asyncio.sleep(0.05)
            return jid

        # Run inside the TestClient's active portal so task shares the app event loop
        slow_id = client.portal.call(_spawn_slow)
        assert client.get(f"/api/jobs/{slow_id}").json()["status"] == "extracting_features"

        r_cancel = client.post(f"/api/jobs/{slow_id}/cancel")
        assert r_cancel.status_code == 200
        assert r_cancel.json()["status"] == "cancelled"

        detail = client.get(f"/api/jobs/{slow_id}").json()
        assert detail["status"] == "cancelled"
        assert detail["running"] is False
        assert detail["error"] is None

        # Idempotent second cancel returns 200
        r_again = client.post(f"/api/jobs/{slow_id}/cancel")
        assert r_again.status_code == 200
        assert r_again.json()["already_cancelled"] is True
