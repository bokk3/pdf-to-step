"""Tailscale identity header extraction and optional role mapping (SPEC_V3_0 §6.1).

When served behind ``tailscale serve``, Tailscale injects:
- ``Tailscale-User-Login`` (e.g. ``jan@bedrijf.nl``)
- ``Tailscale-User-Name`` (e.g. ``Jan Jansen``)

For local development (without Tailscale headers), falls back to
``TailscaleUser(login="local-user", name="local-user", role="engineer")``.
"""

from __future__ import annotations

import ipaddress
import json
import logging
from pathlib import Path
from typing import Literal

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel

from app.config import Settings, get_settings

log = logging.getLogger(__name__)

Role = Literal["operator", "engineer", "admin"]
VALID_ROLES: frozenset[str] = frozenset({"operator", "engineer", "admin"})


class TailscaleUser(BaseModel):
    login: str
    name: str
    role: Role = "engineer"
    via_tailscale: bool = False
    via_bridge: bool = False


def _roles_path(settings: Settings) -> Path | None:
    for candidate in (settings.data_dir / "roles.json", settings.data_dir / "config" / "roles.json"):
        if candidate.is_file():
            return candidate
    return None


def _load_roles(settings: Settings) -> tuple[dict[str, Role], Role] | None:
    """Return ``({lowercase_login: role}, default_role)`` or ``None`` if no roles.json is configured."""
    path = _roles_path(settings)
    if path is None:
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning("Could not parse %s: %s", path, exc)
        return None

    mapping: dict[str, Role] = {}
    default_role: Role = "operator"

    if isinstance(raw, dict):
        if "users" in raw and isinstance(raw["users"], dict):
            dr = str(raw.get("default_role", "operator")).strip().lower()
            if dr in VALID_ROLES:
                default_role = dr  # type: ignore[assignment]
            source = raw["users"]
        else:
            source = raw
        for k, v in source.items():
            if k in ("default_role", "schema_version"):
                continue
            role = str(v).strip().lower()
            if role in VALID_ROLES:
                mapping[str(k).strip().lower()] = role  # type: ignore[assignment]
    return mapping, default_role


def _is_loopback_client(client_host: str | None) -> bool:
    """Only trust Tailscale-User-* headers when arriving from loopback (Tailscale Serve) or Starlette TestClient."""
    if not client_host or client_host in ("testclient", "localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        return False


def resolve_user(headers, settings: Settings | None = None, *, trust_tailscale_headers: bool = True) -> TailscaleUser:
    """Resolve the current user from request headers + optional ``data/roles.json``."""
    settings = settings or get_settings()
    if not trust_tailscale_headers:
        return TailscaleUser(login="local-user", name="local-user", role="engineer", via_tailscale=False)
    login = (headers.get("Tailscale-User-Login") or headers.get("tailscale-user-login") or "").strip()
    name = (headers.get("Tailscale-User-Name") or headers.get("tailscale-user-name") or "").strip()

    if not login:
        return TailscaleUser(login="local-user", name=name or "local-user", role="engineer", via_tailscale=False)

    roles_cfg = _load_roles(settings)
    if roles_cfg is None:
        role: Role = "engineer"
    else:
        mapping, default_role = roles_cfg
        role = mapping.get(login.lower(), default_role)

    return TailscaleUser(login=login, name=name or login, role=role, via_tailscale=True)


async def get_current_user(request: Request) -> TailscaleUser:
    bridge_user = getattr(request.state, "bridge_user", None)
    if isinstance(bridge_user, TailscaleUser):
        return bridge_user
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    client_host = request.client.host if request.client else None
    return resolve_user(request.headers, settings, trust_tailscale_headers=_is_loopback_client(client_host))


def require_roles(*allowed: Role):
    """FastAPI dependency enforcing Tailscale role membership."""

    async def _check(user: TailscaleUser = Depends(get_current_user)) -> TailscaleUser:
        if user.role not in allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Actie vereist rol {'/'.join(allowed)} (huidige gebruiker: {user.login}, rol: {user.role}).",
            )
        return user

    return _check


require_engineer = require_roles("engineer", "admin")
require_admin = require_roles("admin")
