"""Verify containerization configuration, host loopback guardrails, and Docker stack hygiene."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings


def test_host_loopback_guardrail_preserved_outside_container(monkeypatch):
    monkeypatch.delenv("CHAMFER_IN_CONTAINER", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, host="0.0.0.0")


def test_host_zero_bind_allowed_only_inside_container(monkeypatch):
    monkeypatch.setenv("CHAMFER_IN_CONTAINER", "1")
    s = Settings(_env_file=None, host="0.0.0.0")
    assert s.host == "0.0.0.0"


def test_docker_files_exist_and_keep_host_loopback_and_secrets_safe():
    dockerfile = PROJECT_ROOT / "Dockerfile"
    dockerignore = PROJECT_ROOT / ".dockerignore"
    compose = PROJECT_ROOT / "docker-compose.yml"
    compose_dev = PROJECT_ROOT / "docker-compose.dev.yml"
    docker_doc = PROJECT_ROOT / "docs" / "DOCKER.md"

    for p in (dockerfile, dockerignore, compose, compose_dev, docker_doc):
        assert p.is_file(), f"Missing container file: {p}"

    df_text = dockerfile.read_text(encoding="utf-8")
    assert "CHAMFER_IN_CONTAINER=1" in df_text
    assert "HEALTHCHECK" in df_text
    assert "USER chamfer" in df_text

    di_text = dockerignore.read_text(encoding="utf-8")
    for secret_pat in (".env", "data/", "docs/Examples/"):
        assert secret_pat in di_text

    cmp_text = compose.read_text(encoding="utf-8")
    assert "127.0.0.1:${CHAMFER_PORT:-${PORT:-8620}}:8000" in cmp_text
    assert "./data:/app/data" in cmp_text
    assert 'profiles: ["tunnel"]' in cmp_text
    assert "CLOUDFLARE_TUNNEL_TOKEN" in cmp_text
