"""Fusion 360 Resident Python Add-In — PDF-to-STEP Tier 3 CAM Bridge.

THREADING CONTRACT (NON-NEGOTIABLE):
- Background thread (`_BridgePollerThread`, `daemon=True`) uses ONLY Python
  stdlib (`urllib.request`) and NEVER touches any `adsk.*` API except
  `app.fireCustomEvent(CUSTOM_EVENT_ID, payload_json)`.
- All `adsk.fusion` / `adsk.cam` calls execute strictly inside
  `_ExecuteTaskEventHandler.notify(...)` on Fusion's main UI thread.
- No blocking `ui.messageBox` calls during batch execution; errors are logged
  to `bridge.log` and posted back to FastAPI `/fail`.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

import adsk.core  # type: ignore

import importlib

from . import cam_executor
from .cam_executor import post_json

ADDIN_DIR = Path(__file__).resolve().parent
CONFIG_PATH = ADDIN_DIR / "config.json"
LOG_PATH = ADDIN_DIR / "bridge.log"
CUSTOM_EVENT_ID = "PdfToStepCamBridgeExecuteTaskEvent"

_app: Optional[adsk.core.Application] = None
_ui: Optional[adsk.core.UserInterface] = None
_custom_event: Optional[adsk.core.CustomEvent] = None
_event_handler: Optional["_ExecuteTaskEventHandler"] = None
_poller: Optional["_BridgePollerThread"] = None
_stop_event = threading.Event()
_busy_flag = threading.Event()


def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("PdfToStepCamBridge")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        fh = logging.FileHandler(str(LOG_PATH), encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        logger.addHandler(fh)
    return logger


def _load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


class _ExecuteTaskEventHandler(adsk.core.CustomEventHandler):
    """Runs strictly on Fusion's main UI thread when fired by the poller."""

    def __init__(self, config: dict[str, Any], logger: logging.Logger) -> None:
        super().__init__()
        self._config = config
        self._logger = logger

    def notify(self, args: adsk.core.CustomEventArgs) -> None:
        task_id = "unknown"
        try:
            task = json.loads(args.additionalInfo)
            task_id = str(task.get("task_id", "unknown"))
            self._logger.info("Main thread starting CAM task %s", task_id)
            try:  # pick up executor changes without restarting the add-in
                importlib.reload(cam_executor)
            except Exception as exc:
                self._logger.warning("cam_executor reload failed (using loaded version): %s", exc)
            cam_executor.execute_cam_task_on_main_thread(
                app=_app,
                task=task,
                config=self._config,
                logger=self._logger,
            )
            self._logger.info("Main thread completed CAM task %s", task_id)
        except Exception as exc:
            tb = traceback.format_exc()
            self._logger.error("CAM task %s failed: %s\n%s", task_id, exc, tb)
            try:
                base = self._config["api_base_url"].rstrip("/")
                post_json(
                    f"{base}/api/cam/fusion/queue/{task_id}/fail",
                    {"error_message": str(exc), "traceback": tb},
                    timeout=float(self._config.get("request_timeout_sec", 15.0)),
                )
            except Exception as report_exc:
                self._logger.error("Failed to report error for %s: %s", task_id, report_exc)
        finally:
            _busy_flag.clear()


class _BridgePollerThread(threading.Thread):
    """Daemon thread sending heartbeats and pulling queued Tier-3 CAM tasks."""

    def __init__(
        self,
        app: adsk.core.Application,
        config: dict[str, Any],
        logger: logging.Logger,
        fusion_version: str,
    ) -> None:
        super().__init__(name="PdfToStepBridgePoller", daemon=True)
        self._app = app
        self._config = config
        self._logger = logger
        self._fusion_version = fusion_version
        self._hostname = socket.gethostname()

    def _send_heartbeat(self) -> None:
        base = self._config["api_base_url"].rstrip("/")
        payload = {
            "worker_id": self._config.get("worker_id", "fusion_bridge_default"),
            "status": "BUSY" if _busy_flag.is_set() else "IDLE",
            "version": self._fusion_version,
            "hostname": self._hostname,
            "capabilities": {"turning": True, "milling_3plus2": True, "templates": True},
        }
        try:
            post_json(
                f"{base}/api/cam/fusion/heartbeat",
                payload,
                timeout=float(self._config.get("request_timeout_sec", 15.0)),
            )
        except Exception as exc:
            self._logger.debug("Heartbeat skipped (server offline?): %s", exc)

    def _poll_next_task(self) -> Optional[dict[str, Any]]:
        base = self._config["api_base_url"].rstrip("/")
        worker_id = self._config.get("worker_id", "fusion_bridge_default")
        url = f"{base}/api/cam/fusion/queue/next?worker_id={worker_id}"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(
                req, timeout=float(self._config.get("request_timeout_sec", 15.0))
            ) as resp:
                if resp.status == 204:
                    return None
                raw = resp.read().decode("utf-8").strip()
                if not raw:
                    return None
                data = json.loads(raw)
                return data if data and data.get("task_id") else None
        except urllib.error.HTTPError as http_err:
            if http_err.code == 204:
                return None
            self._logger.debug("Queue poll HTTP %s", http_err.code)
            return None
        except Exception as exc:
            self._logger.debug("Queue poll skipped: %s", exc)
            return None

    def run(self) -> None:
        poll_interval = float(self._config.get("poll_interval_sec", 2.0))
        hb_interval = float(self._config.get("heartbeat_interval_sec", 10.0))
        last_hb = 0.0

        while not _stop_event.is_set():
            now = time.monotonic()
            if now - last_hb >= hb_interval:
                self._send_heartbeat()
                last_hb = now

            if not _busy_flag.is_set():
                task = self._poll_next_task()
                if task is not None:
                    _busy_flag.set()
                    self._send_heartbeat()
                    try:
                        # Hand off safely to Fusion main UI thread
                        self._app.fireCustomEvent(CUSTOM_EVENT_ID, json.dumps(task))
                    except Exception as exc:
                        _busy_flag.clear()
                        self._logger.error("fireCustomEvent failed: %s", exc)

            _stop_event.wait(poll_interval)


def run(context: dict[str, Any]) -> None:
    global _app, _ui, _custom_event, _event_handler, _poller
    logger = _setup_logger()
    try:
        _app = adsk.core.Application.get()
        _ui = _app.userInterface
        config = _load_config()

        _stop_event.clear()
        _busy_flag.clear()

        # Re-register cleanly in case of hot reload
        try:
            _app.unregisterCustomEvent(CUSTOM_EVENT_ID)
        except Exception:
            pass

        _custom_event = _app.registerCustomEvent(CUSTOM_EVENT_ID)
        _event_handler = _ExecuteTaskEventHandler(config, logger)
        _custom_event.add(_event_handler)

        fusion_version = getattr(_app, "version", "unknown")
        _poller = _BridgePollerThread(_app, config, logger, fusion_version)
        _poller.start()
        logger.info("PdfToStepCamBridge Add-In started (Fusion %s)", fusion_version)
    except Exception:
        logger.error("Add-In startup failed:\n%s", traceback.format_exc())


def stop(context: dict[str, Any]) -> None:
    global _custom_event, _event_handler, _poller
    logger = _setup_logger()
    try:
        _stop_event.set()
        if _poller is not None and _poller.is_alive():
            _poller.join(timeout=3.0)
        if _custom_event is not None and _event_handler is not None:
            try:
                _custom_event.remove(_event_handler)
            except Exception:
                pass
        if _app is not None:
            try:
                _app.unregisterCustomEvent(CUSTOM_EVENT_ID)
            except Exception:
                pass
        _poller = None
        _event_handler = None
        _custom_event = None
        logger.info("PdfToStepCamBridge Add-In stopped cleanly.")
    except Exception:
        logger.error("Add-In shutdown error:\n%s", traceback.format_exc())
