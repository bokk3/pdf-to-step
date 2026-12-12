"""Defense-in-depth HMAC authentication middleware for the Cloudflare Worker gateway.

Any request arriving via Cloudflare (``CF-Ray`` / ``CF-Connecting-IP`` / ``CF-Visitor``),
carrying ``X-Bridge-*`` headers, or targeting a non-loopback / non-``.ts.net`` Host MUST
carry a valid HMAC-SHA256 signature created by ``cloudflare-gateway/src/index.ts`` using
``BRIDGE_SHARED_SECRET``.

If ``BRIDGE_SHARED_SECRET`` is unset or the signature / timestamp is invalid, the request
is rejected fail-closed with ``403 Forbidden`` before any router executes, and any spoofed
``Tailscale-User-*`` headers are completely ignored.

Local loopback callers (Fusion 360 Add-In on ``127.0.0.1:8620``, local browser) and
Tailscale Serve callers (``*.ts.net`` without Cloudflare headers) continue untouched.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from fastapi import APIRouter, Depends
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth_tailscale import VALID_ROLES, Role, TailscaleUser, _load_roles, get_current_user
from app.config import Settings, get_settings

router = APIRouter(prefix="/api", tags=["auth"])

_LOCAL_HOSTS: frozenset[str] = frozenset({"", "127.0.0.1", "localhost", "::1", "testserver"})
_BRIDGE_TRIGGER_HEADERS: tuple[str, ...] = (
    "cf-ray",
    "cf-connecting-ip",
    "cf-visitor",
    "x-bridge-sig",
    "x-bridge-ts",
    "x-bridge-user",
    "x-bridge-role",
)


def _extract_hostname(host_header: str) -> str:
    h = host_header.strip().lower()
    if not h:
        return ""
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    return h.split(":", 1)[0]


def is_external_bridge_request(
    headers: Headers,
    trusted_hosts: frozenset[str] = frozenset(),
) -> bool:
    """Return True when a request came through Cloudflare / public bridge (not direct local, Tailscale, or trusted host).

    Cloudflare (``CF-*``) or ``X-Bridge-*`` headers ALWAYS force HMAC verification, even for listed trusted hosts.
    """
    for key in _BRIDGE_TRIGGER_HEADERS:
        if headers.get(key):
            return True
    hostname = _extract_hostname(headers.get("host") or "")
    if hostname in _LOCAL_HOSTS or hostname.endswith(".ts.net") or (hostname and hostname in trusted_hosts):
        return False
    return True


def compute_bridge_signature(secret: str, ts: str, method: str, path_and_query: str, user: str) -> str:
    canonical = f"{ts}.{method.upper()}.{path_and_query}.{user}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()


def verify_bridge_headers(
    headers: Headers,
    method: str,
    path_and_query: str,
    settings: Settings,
    now_s: float | None = None,
) -> tuple[TailscaleUser | None, str | None]:
    """Verify Worker HMAC headers. Returns ``(user, None)`` or ``(None, error_detail)``."""
    secret = (settings.bridge_shared_secret or "").strip()
    if not secret:
        return None, "Publieke bridge is niet geconfigureerd op de backend (BRIDGE_SHARED_SECRET ontbreekt)."

    user_login = (headers.get("x-bridge-user") or "").strip()
    ts_raw = (headers.get("x-bridge-ts") or "").strip()
    sig = (headers.get("x-bridge-sig") or "").strip().lower()
    role_hdr = (headers.get("x-bridge-role") or "").strip().lower()

    if not user_login or not ts_raw or not sig:
        return None, "Ontbrekende bridge-authenticatieheaders."

    try:
        ts_val = int(ts_raw)
    except ValueError:
        return None, "Ongeldige bridge-timestamp."

    now = time.time() if now_s is None else now_s
    if abs(now - ts_val) > settings.bridge_max_skew_s:
        return None, "Bridge-handtekening is verlopen."

    expected = compute_bridge_signature(secret, ts_raw, method, path_and_query, user_login)
    if not hmac.compare_digest(sig, expected):
        return None, "Ongeldige bridge-handtekening."

    roles_cfg = _load_roles(settings)
    if roles_cfg is not None:
        mapping, default_role = roles_cfg
        role: Role = mapping.get(user_login.lower(), default_role)
    elif role_hdr in VALID_ROLES:
        role = role_hdr  # type: ignore[assignment]
    else:
        role = "engineer"

    return TailscaleUser(
        login=user_login,
        name=user_login,
        role=role,
        via_tailscale=False,
        via_bridge=True,
    ), None


class BridgeAuthMiddleware:
    """Pure ASGI middleware (SSE- and streaming-safe) enforcing fail-closed bridge HMAC auth."""

    def __init__(self, app: ASGIApp, settings: Settings | None = None) -> None:
        self.app = app
        self._fallback_settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        app_obj = scope.get("app")
        settings: Settings = (
            getattr(getattr(app_obj, "state", None), "settings", None)
            or self._fallback_settings
            or get_settings()
        )

        headers = Headers(scope=scope)
        if not is_external_bridge_request(headers, settings.trusted_hosts_set):
            await self.app(scope, receive, send)
            return

        raw_path = scope.get("raw_path")
        path = raw_path.decode("latin-1") if isinstance(raw_path, (bytes, bytearray)) and raw_path else scope.get("path", "/")
        qs_bytes = scope.get("query_string") or b""
        qs = qs_bytes.decode("latin-1") if isinstance(qs_bytes, (bytes, bytearray)) else str(qs_bytes)
        path_and_query = f"{path}?{qs}" if qs else path

        user, err = verify_bridge_headers(headers, scope.get("method", "GET"), path_and_query, settings)
        if user is None:
            resp = JSONResponse({"detail": err or "Verboden"}, status_code=403)
            await resp(scope, receive, send)
            return

        scope.setdefault("state", {})["bridge_user"] = user
        await self.app(scope, receive, send)


@router.get("/auth/me")
async def auth_me(user: TailscaleUser = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "login": user.login,
        "name": user.name,
        "role": user.role,
        "via_tailscale": user.via_tailscale,
        "via_bridge": user.via_bridge,
    }
