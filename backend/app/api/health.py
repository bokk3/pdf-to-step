"""Detailed Health API: required core services + optional workshop/CAM/3D-print/remote services."""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import shutil
import time
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from app.config import PROJECT_ROOT, Settings
from app.db import JobStore
from app.services.pipeline import Pipeline
from app.version import get_version

router = APIRouter(prefix="/api", tags=["health"])

_PROCESS_STARTED_AT = time.monotonic()


def _app_version() -> str:
    return get_version()


def _occt_metadata() -> dict[str, Any]:
    """Fast import/version check for build123d + OCCT without running a boolean compile."""
    try:
        import build123d

        ocp = None
        for dist in ("cadquery-ocp-novtk", "cadquery-ocp"):
            try:
                ocp = pkg_version(dist)
                break
            except PackageNotFoundError:
                continue
        return {"ok": True, "build123d": getattr(build123d, "__version__", "unknown"), "ocp": ocp}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _occt_check() -> dict[str, Any]:
    """Deep boolean solid compile check (Box - Cylinder) to prove OCCT kernel health."""
    t0 = time.monotonic()
    try:
        import build123d
        from build123d import Box, Cylinder

        part = Box(10, 10, 10) - Cylinder(2, 20)
        ok = part.volume > 0 and part.is_valid
        ocp = None
        for dist in ("cadquery-ocp-novtk", "cadquery-ocp"):
            try:
                ocp = pkg_version(dist)
                break
            except PackageNotFoundError:
                continue
        return {
            "ok": bool(ok),
            "build123d": getattr(build123d, "__version__", "unknown"),
            "ocp": ocp,
            "ms": round((time.monotonic() - t0) * 1000),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


async def _check_database(store: JobStore, s: Settings) -> dict[str, Any]:
    t0 = time.monotonic()
    try:
        jobs = await store.list_jobs()
        return {
            "status": "ok",
            "required": True,
            "jobs_count": len(jobs),
            "db_exists": s.db_path.is_file(),
            "ms": round((time.monotonic() - t0) * 1000, 1),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "status": "error",
            "required": True,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _check_storage(s: Settings) -> dict[str, Any]:
    try:
        data_ok = s.data_dir.is_dir() and os.access(s.data_dir, os.W_OK)
        jobs_ok = s.jobs_dir.is_dir() and os.access(s.jobs_dir, os.W_OK)
        usage = shutil.disk_usage(s.data_dir if s.data_dir.exists() else PROJECT_ROOT)
        free_gb = round(usage.free / (1024**3), 2)
        ok = data_ok and jobs_ok
        return {
            "status": "ok" if ok else "error",
            "required": True,
            "data_dir_writable": data_ok,
            "jobs_dir_writable": jobs_ok,
            "free_gb": free_gb,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "required": True, "error": f"{type(exc).__name__}: {exc}"}


def _check_frontend_spa() -> dict[str, Any]:
    index_html = PROJECT_ROOT / "frontend" / "dist" / "index.html"
    exists = index_html.is_file()
    return {
        "status": "ok" if exists else "degraded",
        "required": False,
        "built": exists,
        "detail": "Built SPA ready" if exists else "frontend/dist/index.html missing (dev mode or unbuilt)",
    }


async def _check_fusion_bridge(store: JobStore, s: Settings) -> dict[str, Any]:
    try:
        hb = await store.get_latest_heartbeat("fusion_bridge")
        if not hb:
            return {
                "status": "offline",
                "required": False,
                "online": False,
                "detail": "No heartbeat received yet from ChamferCamBridge add-in",
            }
        last_seen_raw = str(hb.get("last_seen_at") or "")
        age_s: float | None = None
        online = False
        if last_seen_raw:
            try:
                ts = dt.datetime.fromisoformat(last_seen_raw.replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=dt.timezone.utc)
                age_s = round(max(0.0, (dt.datetime.now(dt.timezone.utc) - ts).total_seconds()), 1)
                online = age_s <= float(s.fusion_heartbeat_ttl_s)
            except ValueError:
                pass
        return {
            "status": "ok" if online else "offline",
            "required": False,
            "online": online,
            "worker_id": hb.get("worker_id"),
            "version": hb.get("version"),
            "hostname": hb.get("hostname"),
            "last_seen_age_s": age_s,
            "ttl_s": s.fusion_heartbeat_ttl_s,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "offline", "required": False, "online": False, "error": str(exc)}


def _check_freecad(s: Settings) -> dict[str, Any]:
    try:
        from app.services.cam.tier2_freecad_adapter import detect_freecad_cmd

        exe = detect_freecad_cmd(s.freecad_cmd)
        return {
            "status": "ok" if exe else "unconfigured",
            "required": False,
            "installed": bool(exe),
            "executable": exe,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "required": False, "installed": False, "error": str(exc)}


def _check_fem(s: Settings) -> dict[str, Any]:
    gmsh = s.gmsh_cmd if (s.gmsh_cmd and Path(s.gmsh_cmd).is_file()) else shutil.which("gmsh")
    ccx = s.ccx_cmd if (s.ccx_cmd and Path(s.ccx_cmd).is_file()) else shutil.which("ccx")
    both = bool(gmsh and ccx)
    return {
        "status": "ok" if both else "fallback",
        "required": False,
        "mode": "gmsh+calculix" if both else "analytical_fallback",
        "gmsh": gmsh,
        "ccx": ccx,
    }


def _check_slicer(s: Settings) -> dict[str, Any]:
    try:
        from app.services.printing.slicer_engine import detect_active_slicer

        tier, exe, ver = detect_active_slicer(s)
        return {
            "status": "ok" if exe else "unconfigured",
            "required": False,
            "installed": bool(exe),
            "slicer": tier.value if tier else None,
            "version": ver,
            "executable": exe,
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "required": False, "installed": False, "error": str(exc)}


async def _check_printer_fleet(s: Settings, store: JobStore, deep: bool) -> dict[str, Any]:
    try:
        from app.services.printing import load_printers

        lib = load_printers(s)
        total = len(lib.profiles)
        networked = [p for p in lib.profiles if p.network_protocol != "none" and p.network_url]
        res: dict[str, Any] = {
            "status": "ok" if networked else ("unconfigured" if total == 0 else "manual_only"),
            "required": False,
            "configured_printers": total,
            "networked_printers": len(networked),
        }
        if deep and networked:
            from app.services.printing.fleet_manager import poll_fleet_status

            fleet = await poll_fleet_status(s, store, lib.profiles)
            online = sum(1 for st in fleet.printers if st.online)
            printing = sum(1 for st in fleet.printers if st.state == "printing")
            res.update({
                "online_printers": online,
                "printing_printers": printing,
                "offline_printers": len(networked) - online,
                "status": "ok" if online > 0 else "offline",
            })
        return res
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "required": False, "error": str(exc)}


def _check_background_daemon(app_state: Any, attr: str, enabled: bool, label: str) -> dict[str, Any]:
    if not enabled:
        return {"status": "disabled", "required": False, "enabled": False, "running": False}
    svc = getattr(app_state, attr, None)
    task = getattr(svc, "_task", None) if svc is not None else None
    running = bool(task is not None and not task.done())
    return {
        "status": "ok" if running else "degraded",
        "required": False,
        "enabled": True,
        "running": running,
        "detail": f"{label} active" if running else f"{label} not running",
    }


def _check_remote_bridge(s: Settings) -> dict[str, Any]:
    ts = bool((s.public_tailscale_url or "").strip())
    cf = bool((s.bridge_shared_secret or "").strip())
    return {
        "status": "ok" if (ts or cf) else "local_only",
        "required": False,
        "in_container": os.environ.get("CHAMFER_IN_CONTAINER") == "1",
        "tailscale_configured": ts,
        "cloudflare_bridge_configured": cf,
        "public_bridge_url": s.public_bridge_url or None,
    }


def _summarize(group: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {"total": len(group), "ok": 0}
    for svc in group.values():
        st = str(svc.get("status") or "unknown")
        counts[st] = counts.get(st, 0) + 1
    return counts


@router.get("/health")
async def health(request: Request, deep: bool = False) -> dict[str, Any]:
    s: Settings = request.app.state.settings
    store: JobStore = request.app.state.store
    pipeline: Pipeline = request.app.state.pipeline

    # --- Required services ---------------------------------------------------
    db_info = await _check_database(store, s)
    storage_info = _check_storage(s)

    if deep:
        occt_info = await asyncio.to_thread(_occt_check)
    else:
        occt_info = _occt_metadata()

    cad_info: dict[str, Any] = {
        "status": "ok" if occt_info.get("ok") else "error",
        "required": True,
        "build123d": occt_info.get("build123d"),
        "ocp": occt_info.get("ocp"),
        "workers": s.cad_workers,
        "process_pool": pipeline.executor is not None,
    }
    if "ms" in occt_info:
        cad_info["ms"] = occt_info["ms"]
    if "error" in occt_info:
        cad_info["error"] = occt_info["error"]

    required_services: dict[str, dict[str, Any]] = {
        "database": db_info,
        "storage": storage_info,
        "cad_kernel": cad_info,
    }

    # --- Optional services ---------------------------------------------------
    thinking_meta = (
        pipeline.llm.thinking_status()
        if hasattr(pipeline.llm, "thinking_status")
        else {
            "thinking": s.deepseek_thinking,
            "thinking_effective": s.deepseek_thinking,
            "thinking_dropped": False,
            "thinking_dropped_reason": None,
        }
    )
    deepseek_block: dict[str, Any] = {
        "configured": bool(s.deepseek_api_key),
        "mock": not pipeline.llm_is_real,
        "vision_model": s.deepseek_vision_model,
        "code_model": s.deepseek_code_model,
        **thinking_meta,
        "files_api": s.deepseek_use_files_api,
    }
    if deep and pipeline.llm_is_real:
        deepseek_block.update(await pipeline.llm.ping())

    if not pipeline.llm_is_real:
        ai_status = "mock"
    elif (deep and deepseek_block.get("reachable") is False) or deepseek_block.get("thinking_dropped"):
        ai_status = "degraded"
    else:
        ai_status = "ok"

    fusion_info, fleet_info = await asyncio.gather(
        _check_fusion_bridge(store, s),
        _check_printer_fleet(s, store, deep=deep),
    )

    optional_services: dict[str, dict[str, Any]] = {
        "deepseek_ai": {"status": ai_status, "required": False, **deepseek_block},
        "frontend_spa": _check_frontend_spa(),
        "fusion_bridge": fusion_info,
        "freecad_headless": _check_freecad(s),
        "fem_solver": _check_fem(s),
        "slicer_cli": _check_slicer(s),
        "printer_fleet": fleet_info,
        "watchfolder": _check_background_daemon(request.app.state, "watchfolder", s.watchfolder_enabled, "Watch-folder"),
        "webhooks": _check_background_daemon(request.app.state, "webhook_dispatcher", s.webhook_worker_enabled, "Webhook dispatcher"),
        "remote_bridge": _check_remote_bridge(s),
    }

    required_ok = all(svc.get("status") == "ok" for svc in required_services.values())
    overall_status = "ok" if required_ok else "degraded"

    out: dict[str, Any] = {
        "status": overall_status,
        "version": _app_version(),
        "deep": deep,
        "runtime": {
            "environment": "docker" if os.environ.get("CHAMFER_IN_CONTAINER") == "1" else "native",
            "bind": f"{s.host}:{s.port}",
            "uptime_s": round(time.monotonic() - _PROCESS_STARTED_AT, 1),
        },
        "summary": {
            "required": _summarize(required_services),
            "optional": _summarize(optional_services),
        },
        "services": {
            "required": required_services,
            "optional": optional_services,
        },
        # Backwards-compatible top-level keys
        "bind": f"{s.host}:{s.port}",
        "deepseek": deepseek_block,
        "critic_enabled": s.critic_enabled,
        "max_heal_retries": s.max_heal_retries,
        "step_schema": s.step_schema,
        "dfm": {
            "bbox_tolerance_mm": s.dfm_bbox_tolerance_mm,
            "min_corner_radius_mm": s.dfm_min_corner_radius_mm,
            "max_hole_depth_ratio": s.dfm_max_hole_depth_ratio,
            "max_pocket_depth_per_radius": s.dfm_max_pocket_depth_per_radius,
            "min_wall_mm": s.dfm_min_wall_mm,
        },
    }
    if deep:
        out["occt"] = occt_info
    return out
