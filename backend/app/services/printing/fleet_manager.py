"""Vendor-agnostic 3D Printer Fleet Manager service.

Supports live telemetry, safe job controls (pause/resume/cancel), proxied webcam snapshots,
auto-printer matching, and Bambu Lab LAN-mode (implicit FTPS + local MQTT via paho-mqtt)
alongside Moonraker (Klipper), OctoPrint, and PrusaLink.
"""

from __future__ import annotations

import asyncio
import ftplib
import json
import os
import re
import socket
import ssl
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.schemas.printing import (
    FilamentProfile,
    FleetStatusResponse,
    PrinterControlAction,
    PrinterControlResponse,
    PrinterLiveStatus,
    PrinterMatchCandidate,
    PrinterProfile,
    PrinterSendResponse,
    PrinterState,
)


def _utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def resolve_printer_api_key(printer: PrinterProfile, api_key_override: str | None = None) -> str:
    if api_key_override and api_key_override.strip():
        return api_key_override.strip()
    env_var = (printer.network_api_key_env or printer.prusalink_api_key_env or "").strip()
    return os.environ.get(env_var, "").strip() if env_var else ""


def resolve_bambu_host(network_url: str) -> str:
    raw = (network_url or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urlparse(raw)
        return parsed.hostname or ""
    return raw.split("/")[0].split(":")[0].strip()


def resolve_camera_url(printer: PrinterProfile) -> str | None:
    if (printer.camera_url or "").strip():
        return printer.camera_url.strip()
    base = (printer.network_url or printer.prusalink_url or "").strip().rstrip("/")
    if not base or not base.startswith(("http://", "https://")):
        return None
    if printer.network_protocol in ("moonraker", "octoprint"):
        return f"{base}/webcam/?action=snapshot"
    if printer.network_protocol == "prusalink":
        return f"{base}/api/v1/cameras/snap"
    return None


def resolve_web_ui_url(printer: PrinterProfile) -> str | None:
    if (printer.web_ui_url or "").strip():
        return printer.web_ui_url.strip()
    base = (printer.network_url or printer.prusalink_url or "").strip().rstrip("/")
    if not base:
        return None
    if printer.network_protocol in ("moonraker", "octoprint", "prusalink") and base.startswith(("http://", "https://")):
        return base
    return None


def _base_status(printer: PrinterProfile, *, bed_clear: bool) -> PrinterLiveStatus:
    cam_url = resolve_camera_url(printer)
    return PrinterLiveStatus(
        printer_id=printer.id,
        printer_name=printer.name,
        manufacturer=printer.manufacturer,
        protocol=printer.network_protocol,
        online=False,
        state="unconfigured" if printer.network_protocol == "none" else "offline",
        bed_clear=bed_clear,
        camera_available=bool(cam_url),
        camera_snapshot_url=f"/api/printers/{printer.id}/camera/snapshot" if cam_url else None,
        web_ui_url=resolve_web_ui_url(printer),
        checked_at=_utc_now_iso(),
    )


# ---- Protocol status pollers -----------------------------------------------------------------------------


async def _poll_moonraker(printer: PrinterProfile, status: PrinterLiveStatus, api_key: str) -> PrinterLiveStatus:
    base = (printer.network_url or "").strip().rstrip("/")
    headers = {"X-Api-Key": api_key} if api_key else {}
    url = f"{base}/printer/objects/query?heater_bed&extruder&print_stats&virtual_sdcard&display_status"
    async with httpx.AsyncClient(timeout=4.0) as client:
        resp = await client.get(url, headers=headers)
    if resp.status_code >= 400:
        status.error = f"Moonraker HTTP {resp.status_code}"
        return status

    data = (resp.json().get("result") or {}).get("status") or {}
    extruder = data.get("extruder") or {}
    bed = data.get("heater_bed") or {}
    pstats = data.get("print_stats") or {}
    vsd = data.get("virtual_sdcard") or {}
    info = pstats.get("info") or {}

    raw_state = str(pstats.get("state") or "standby").lower()
    state_map: dict[str, PrinterState] = {
        "standby": "idle",
        "ready": "idle",
        "cancelled": "idle",
        "printing": "printing",
        "paused": "paused",
        "complete": "finished",
        "error": "error",
    }
    status.online = True
    status.state = state_map.get(raw_state, "idle")
    status.nozzle_temp_c = _opt_float(extruder.get("temperature"))
    status.nozzle_target_c = _opt_float(extruder.get("target"))
    status.bed_temp_c = _opt_float(bed.get("temperature"))
    status.bed_target_c = _opt_float(bed.get("target"))
    status.current_file = str(pstats.get("filename") or "") or None
    prog = _raw_float(vsd.get("progress"))
    if prog is not None:
        status.progress_pct = round(max(0.0, min(100.0, prog * 100.0)), 1)
    dur = _raw_float(pstats.get("print_duration"))
    if dur is not None and dur > 0:
        status.elapsed_sec = int(dur)
        if prog is not None and 0.01 < prog < 1.0:
            status.remaining_sec = int(dur * (1.0 - prog) / prog)
    status.layer_current = _opt_int(info.get("current_layer"))
    status.layer_total = _opt_int(info.get("total_layer"))
    return status


async def _poll_octoprint(printer: PrinterProfile, status: PrinterLiveStatus, api_key: str) -> PrinterLiveStatus:
    base = (printer.network_url or "").strip().rstrip("/")
    headers = {"X-Api-Key": api_key} if api_key else {}
    async with httpx.AsyncClient(timeout=4.0) as client:
        r_printer, r_job = await asyncio.gather(
            client.get(f"{base}/api/printer", headers=headers),
            client.get(f"{base}/api/job", headers=headers),
            return_exceptions=True,
        )
    if isinstance(r_printer, Exception):
        status.error = f"OctoPrint niet bereikbaar: {r_printer}"
        return status
    if r_printer.status_code == 409:
        # OctoPrint responds 409 when printer serial is not operational, yet OctoPrint itself is online
        status.online = True
        status.state = "offline"
        status.error = "OctoPrint online, maar printer niet verbonden"
        return status
    if r_printer.status_code >= 400:
        status.error = f"OctoPrint HTTP {r_printer.status_code}"
        return status

    pdata = r_printer.json()
    flags = (pdata.get("state") or {}).get("flags") or {}
    temps = pdata.get("temperature") or {}
    tool0 = temps.get("tool0") or {}
    bed = temps.get("bed") or {}
    chamber = temps.get("chamber") or {}

    status.online = True
    if flags.get("error"):
        status.state = "error"
    elif flags.get("paused") or flags.get("pausing"):
        status.state = "paused"
    elif flags.get("printing"):
        status.state = "printing"
    else:
        status.state = "idle"

    status.nozzle_temp_c = _opt_float(tool0.get("actual"))
    status.nozzle_target_c = _opt_float(tool0.get("target"))
    status.bed_temp_c = _opt_float(bed.get("actual"))
    status.bed_target_c = _opt_float(bed.get("target"))
    status.chamber_temp_c = _opt_float(chamber.get("actual"))

    if not isinstance(r_job, Exception) and r_job.status_code == 200:
        jdata = r_job.json()
        finfo = (jdata.get("job") or {}).get("file") or {}
        prog = jdata.get("progress") or {}
        status.current_file = str(finfo.get("display") or finfo.get("name") or "") or None
        comp = _opt_float(prog.get("completion"))
        if comp is not None:
            status.progress_pct = round(max(0.0, min(100.0, comp)), 1)
        status.elapsed_sec = _opt_int(prog.get("printTime"))
        status.remaining_sec = _opt_int(prog.get("printTimeLeft"))
    return status


async def _poll_prusalink(printer: PrinterProfile, status: PrinterLiveStatus, api_key: str) -> PrinterLiveStatus:
    base = (printer.network_url or printer.prusalink_url or "").strip().rstrip("/")
    headers = {"X-Api-Key": api_key} if api_key else {}
    async with httpx.AsyncClient(timeout=4.0) as client:
        r_status, r_job = await asyncio.gather(
            client.get(f"{base}/api/v1/status", headers=headers),
            client.get(f"{base}/api/v1/job", headers=headers),
            return_exceptions=True,
        )
    if isinstance(r_status, Exception):
        status.error = f"PrusaLink niet bereikbaar: {r_status}"
        return status
    if r_status.status_code >= 400:
        status.error = f"PrusaLink HTTP {r_status.status_code}"
        return status

    sdata = r_status.json()
    pinfo = sdata.get("printer") or {}
    raw_state = str(pinfo.get("state") or "IDLE").upper()
    state_map: dict[str, PrinterState] = {
        "IDLE": "idle",
        "READY": "idle",
        "STOPPED": "idle",
        "PRINTING": "printing",
        "BUSY": "printing",
        "PAUSED": "paused",
        "FINISHED": "finished",
        "ERROR": "error",
        "ATTENTION": "error",
    }
    status.online = True
    status.state = state_map.get(raw_state, "idle")
    status.nozzle_temp_c = _opt_float(pinfo.get("temp_nozzle"))
    status.nozzle_target_c = _opt_float(pinfo.get("target_nozzle"))
    status.bed_temp_c = _opt_float(pinfo.get("temp_bed"))
    status.bed_target_c = _opt_float(pinfo.get("target_bed"))

    # Status response sometimes embeds job summary directly; /api/v1/job adds filename
    sjob = sdata.get("job") or {}
    if sjob:
        status.progress_pct = _opt_float(sjob.get("progress"))
        status.elapsed_sec = _opt_int(sjob.get("time_printing"))
        status.remaining_sec = _opt_int(sjob.get("time_remaining"))
    if not isinstance(r_job, Exception) and r_job.status_code == 200:
        jdata = r_job.json()
        finfo = jdata.get("file") or {}
        status.current_file = str(finfo.get("display_name") or finfo.get("name") or "") or status.current_file
        if status.progress_pct is None:
            status.progress_pct = _opt_float(jdata.get("progress"))
        if status.elapsed_sec is None:
            status.elapsed_sec = _opt_int(jdata.get("time_printing"))
        if status.remaining_sec is None:
            status.remaining_sec = _opt_int(jdata.get("time_remaining"))
    return status


def _parse_bambu_report(payload: dict[str, Any], status: PrinterLiveStatus) -> PrinterLiveStatus:
    """Parse a Bambu Lab LAN MQTT `print` telemetry payload into PrinterLiveStatus."""
    p = payload.get("print") if isinstance(payload.get("print"), dict) else payload
    raw_state = str(p.get("gcode_state") or "IDLE").upper()
    state_map: dict[str, PrinterState] = {
        "IDLE": "idle",
        "RUNNING": "printing",
        "PREPARE": "printing",
        "PAUSE": "paused",
        "FINISH": "finished",
        "FAILED": "error",
    }
    status.online = True
    status.state = state_map.get(raw_state, "idle")
    status.nozzle_temp_c = _opt_float(p.get("nozzle_temper"))
    status.nozzle_target_c = _opt_float(p.get("nozzle_target_temper"))
    status.bed_temp_c = _opt_float(p.get("bed_temper"))
    status.bed_target_c = _opt_float(p.get("bed_target_temper"))
    status.chamber_temp_c = _opt_float(p.get("chamber_temper"))
    pct = _opt_float(p.get("mc_percent"))
    if pct is not None:
        status.progress_pct = round(max(0.0, min(100.0, pct)), 1)
    rem_min = _opt_float(p.get("mc_remaining_time"))
    if rem_min is not None and rem_min >= 0:
        status.remaining_sec = int(rem_min * 60)
    status.layer_current = _opt_int(p.get("layer_num"))
    status.layer_total = _opt_int(p.get("total_layer_num"))
    fname = str(p.get("subtask_name") or p.get("gcode_file") or "").strip()
    status.current_file = Path(fname).name if fname else None
    return status


def _bambu_mqtt_request_sync(
    host: str,
    serial: str,
    access_code: str,
    command_payload: dict[str, Any],
    *,
    wait_report: bool = False,
    timeout_s: float = 3.5,
) -> dict[str, Any] | None:
    """Connect to a Bambu Lab printer over local LAN MQTT (TLS port 8883) via paho-mqtt."""
    try:
        import paho.mqtt.client as mqtt  # type: ignore[import-untyped]
    except ImportError as exc:
        raise RuntimeError(
            "paho-mqtt is niet geïnstalleerd in de backend-omgeving (installeer met: pip install paho-mqtt)"
        ) from exc

    received: dict[str, Any] = {}
    done_ev = threading.Event()
    connect_err: list[str] = []

    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311)
    client.username_pw_set("bblp", access_code)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    client.tls_set_context(ctx)

    req_topic = f"device/{serial}/request"
    rep_topic = f"device/{serial}/report"

    def on_connect(c, _userdata, _flags, reason_code, _properties=None):
        if getattr(reason_code, "is_failure", False):
            connect_err.append(str(reason_code))
            done_ev.set()
            return
        if wait_report:
            c.subscribe(rep_topic)
        c.publish(req_topic, json.dumps(command_payload), qos=0)
        if not wait_report:
            done_ev.set()

    def on_message(_c, _userdata, msg):
        try:
            data = json.loads(msg.payload.decode("utf-8", errors="ignore"))
            if isinstance(data, dict) and isinstance(data.get("print"), dict):
                received.update(data)
                done_ev.set()
        except Exception:  # noqa: BLE001
            pass

    client.on_connect = on_connect
    client.on_message = on_message

    client.connect(host, 8883, keepalive=15)
    client.loop_start()
    try:
        done_ev.wait(timeout=timeout_s)
    finally:
        client.loop_stop()
        try:
            client.disconnect()
        except Exception:  # noqa: BLE001
            pass

    if connect_err:
        raise RuntimeError(f"Bambu LAN MQTT geweigerd: {connect_err[0]}")
    return received if received else None


async def _poll_bambu_lan(printer: PrinterProfile, status: PrinterLiveStatus, access_code: str) -> PrinterLiveStatus:
    host = resolve_bambu_host(printer.network_url)
    serial = (printer.bambu_serial or "").strip()
    if not host or not serial:
        status.error = "Vul IP-adres en Bambu serienummer in via /settings/printers"
        return status
    if not access_code:
        status.error = f"Geen LAN Access Code gevonden (env: {printer.network_api_key_env or 'BAMBU_ACCESS_CODE'})"
        return status
    try:
        payload = await asyncio.to_thread(
            _bambu_mqtt_request_sync,
            host,
            serial,
            access_code,
            {"pushing": {"sequence_id": "0", "command": "pushall"}},
            wait_report=True,
            timeout_s=3.5,
        )
    except Exception as exc:  # noqa: BLE001
        status.error = f"Bambu LAN niet bereikbaar: {exc}"
        return status

    if not payload:
        status.error = "Geen statusrapport ontvangen binnen 3.5s (staat LAN-only mode aan?)"
        return status
    return _parse_bambu_report(payload, status)


async def poll_printer_status(
    printer: PrinterProfile,
    *,
    bed_clear: bool = True,
    api_key_override: str | None = None,
) -> PrinterLiveStatus:
    status = _base_status(printer, bed_clear=bed_clear)
    if printer.network_protocol == "none":
        return status
    base = (printer.network_url or printer.prusalink_url or "").strip()
    if not base:
        status.state = "unconfigured"
        status.error = "Geen netwerkadres ingevuld"
        return status

    api_key = resolve_printer_api_key(printer, api_key_override)
    try:
        if printer.network_protocol == "moonraker":
            return await _poll_moonraker(printer, status, api_key)
        if printer.network_protocol == "octoprint":
            return await _poll_octoprint(printer, status, api_key)
        if printer.network_protocol == "prusalink":
            return await _poll_prusalink(printer, status, api_key)
        if printer.network_protocol == "bambu_lan":
            return await _poll_bambu_lan(printer, status, api_key)
    except Exception as exc:  # noqa: BLE001
        status.online = False
        status.state = "offline"
        status.error = str(exc)
    return status


async def poll_fleet_status(
    printers: list[PrinterProfile],
    bed_states: dict[str, dict[str, Any]],
) -> FleetStatusResponse:
    """Poll all configured printers concurrently and compute fleet KPI summary."""
    tasks = [
        poll_printer_status(
            p,
            bed_clear=bool((bed_states.get(p.id) or {}).get("bed_clear", True)),
        )
        for p in printers
    ]
    results = list(await asyncio.gather(*tasks)) if tasks else []
    summary = {
        "total": len(results),
        "online": sum(1 for r in results if r.online),
        "printing": sum(1 for r in results if r.state == "printing"),
        "paused": sum(1 for r in results if r.state == "paused"),
        "idle_ready": sum(1 for r in results if r.online and r.state == "idle" and r.bed_clear),
        "needs_bed_clear": sum(1 for r in results if (not r.bed_clear) or r.state == "finished"),
        "offline": sum(1 for r in results if not r.online),
    }
    return FleetStatusResponse(printers=results, summary=summary, checked_at=_utc_now_iso())


# ---- Safe Printer Controls (Pause / Resume / Cancel) -----------------------------------------------------


async def control_printer(
    printer: PrinterProfile,
    action: PrinterControlAction,
    *,
    api_key_override: str | None = None,
) -> PrinterControlResponse:
    proto = printer.network_protocol
    if proto == "none":
        raise ValueError(f"{printer.name} heeft geen actieve netwerkkoppeling")
    api_key = resolve_printer_api_key(printer, api_key_override)

    if proto == "bambu_lan":
        host = resolve_bambu_host(printer.network_url)
        serial = (printer.bambu_serial or "").strip()
        if not host or not serial or not api_key:
            raise ValueError("Bambu LAN vereist IP-adres, serienummer en LAN Access Code")
        bambu_cmd = {"pause": "pause", "resume": "resume", "cancel": "stop"}[action]
        await asyncio.to_thread(
            _bambu_mqtt_request_sync,
            host,
            serial,
            api_key,
            {"print": {"sequence_id": "0", "command": bambu_cmd}},
            wait_report=False,
        )
        return PrinterControlResponse(
            ok=True,
            printer_id=printer.id,
            protocol=proto,
            action=action,
            detail=f"Commando '{action}' verstuurd naar {printer.name} via Bambu LAN MQTT.",
        )

    base = (printer.network_url or printer.prusalink_url or "").strip().rstrip("/")
    if not base:
        raise ValueError(f"Geen endpoint geconfigureerd voor {printer.name}")
    headers = {"X-Api-Key": api_key} if api_key else {}

    async with httpx.AsyncClient(timeout=8.0) as client:
        if proto == "moonraker":
            resp = await client.post(f"{base}/printer/print/{action}", headers=headers)
        elif proto == "octoprint":
            if not api_key:
                raise ValueError("OctoPrint vereist een API-sleutel voor printbediening")
            payload = (
                {"command": "cancel"}
                if action == "cancel"
                else {"command": "pause", "action": action}
            )
            resp = await client.post(f"{base}/api/job", headers=headers, json=payload)
        elif proto == "prusalink":
            if not api_key:
                raise ValueError("PrusaLink vereist een API-sleutel voor printbediening")
            r_job = await client.get(f"{base}/api/v1/job", headers=headers)
            if r_job.status_code != 200:
                raise RuntimeError(f"Geen actieve PrusaLink-print gevonden (HTTP {r_job.status_code})")
            job_num = r_job.json().get("id")
            if job_num is None:
                raise RuntimeError("Geen actieve print-ID geretourneerd door PrusaLink")
            if action == "cancel":
                resp = await client.delete(f"{base}/api/v1/job/{job_num}", headers=headers)
            else:
                resp = await client.put(f"{base}/api/v1/job/{job_num}/{action}", headers=headers)
        else:
            raise ValueError(f"Onbekend protocol: {proto}")

    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"{proto} antwoordde HTTP {resp.status_code}: {resp.text[:200]}")

    return PrinterControlResponse(
        ok=True,
        printer_id=printer.id,
        protocol=proto,
        action=action,
        detail=f"Commando '{action}' uitgevoerd op {printer.name} ({proto}).",
    )


# ---- Bambu Lab LAN Implicit FTPS (port 990) + MQTT Print Start -------------------------------------------


class _ImplicitFTP_TLS(ftplib.FTP_TLS):
    """Implicit FTPS client (TLS immediately on connect + SSL session reuse for Bambu Lab vsftpd)."""

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(
                conn,
                server_hostname=self.host,
                session=self.sock.session,
            )
        return conn, size


def _upload_bambu_ftps_sync(host: str, access_code: str, safe_name: str, file_path: Path) -> None:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ftp = _ImplicitFTP_TLS(context=ctx)
    ftp.connect(host=host, port=990, timeout=20)
    try:
        ftp.login(user="bblp", passwd=access_code)
        ftp.prot_p()
        with file_path.open("rb") as fh:
            ftp.storbinary(f"STOR /{safe_name}", fh)
    finally:
        try:
            ftp.quit()
        except Exception:  # noqa: BLE001
            ftp.close()


async def send_to_bambu_lan(
    printer: PrinterProfile,
    file_path: Path,
    *,
    remote_filename: str,
    start_print: bool = False,
    api_key_override: str | None = None,
) -> PrinterSendResponse:
    """Upload .3mf or .gcode to a Bambu Lab printer over local LAN FTPS (990) and optionally start via MQTT."""
    host = resolve_bambu_host(printer.network_url)
    serial = (printer.bambu_serial or "").strip()
    access_code = resolve_printer_api_key(printer, api_key_override)
    if not host:
        raise ValueError(f"Geen LAN IP-adres geconfigureerd voor {printer.name}")
    if not access_code:
        raise ValueError(
            f"Geen Bambu LAN Access Code gevonden (stel env '{printer.network_api_key_env or 'BAMBU_ACCESS_CODE'}' in of vul tijdelijk in)"
        )
    if start_print and not serial:
        raise ValueError("Bambu serienummer is vereist om de print via LAN MQTT te starten (vul in via /settings/printers)")
    if not file_path.is_file():
        raise FileNotFoundError(f"Bestand niet gevonden voor Bambu upload: {file_path.name}")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", remote_filename)
    size_kb = file_path.stat().st_size / 1024.0
    try:
        await asyncio.to_thread(_upload_bambu_ftps_sync, host, access_code, safe_name, file_path)
    except (ftplib.all_errors, socket.error, OSError) as exc:
        raise RuntimeError(f"Bambu LAN FTPS upload mislukt ({host}:990): {exc}") from exc

    if start_print:
        if safe_name.lower().endswith(".3mf"):
            cmd = {
                "print": {
                    "sequence_id": "0",
                    "command": "project_file",
                    "param": "Metadata/plate_1.gcode",
                    "url": f"ftp:///{safe_name}",
                    "subtask_name": Path(safe_name).stem,
                    "bed_leveling": True,
                    "flow_cali": False,
                    "vibration_cali": False,
                    "layer_inspect": False,
                    "use_ams": False,
                }
            }
        else:
            cmd = {
                "print": {
                    "sequence_id": "0",
                    "command": "gcode_file",
                    "param": f"/sdcard/{safe_name}",
                }
            }
        await asyncio.to_thread(
            _bambu_mqtt_request_sync,
            host,
            serial,
            access_code,
            cmd,
            wait_report=False,
        )

    return PrinterSendResponse(
        ok=True,
        protocol="bambu_lan",
        printer_id=printer.id,
        printer_name=printer.name,
        remote_filename=safe_name,
        started_print=start_print,
        detail=f"{safe_name} ({size_kb:.1f} KB) via Bambu LAN FTPS geüpload naar {printer.name}"
        + (" en print gestart via lokale MQTT." if start_print else " (op SD-kaart opgeslagen)."),
    )


# ---- Proxied Webcam Snapshot -----------------------------------------------------------------------------


async def fetch_camera_snapshot(
    printer: PrinterProfile,
    *,
    api_key_override: str | None = None,
) -> tuple[bytes, str]:
    """Fetch a single JPEG/PNG snapshot from the printer's webcam endpoint server-side."""
    cam_url = resolve_camera_url(printer)
    if not cam_url:
        raise ValueError(f"Geen webcam-URL geconfigureerd voor {printer.name}")
    api_key = resolve_printer_api_key(printer, api_key_override)
    headers = {"X-Api-Key": api_key} if api_key else {}
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
        resp = await client.get(cam_url, headers=headers)
    if resp.status_code >= 400:
        raise RuntimeError(f"Webcam antwoordde HTTP {resp.status_code}")
    ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0].strip()
    if not ctype.startswith("image/"):
        raise RuntimeError(f"Webcam gaf geen afbeelding terug ({ctype})")
    return resp.content, ctype


# ---- Auto-Printer Matching for Queue ---------------------------------------------------------------------


def match_compatible_printers(
    *,
    part_bbox_mm: tuple[float, float, float] | None,
    filament: FilamentProfile | None,
    printers: list[PrinterProfile],
    statuses_by_id: dict[str, PrinterLiveStatus],
    bed_states: dict[str, dict[str, Any]],
) -> list[PrinterMatchCandidate]:
    """Rank configured printers by physical fit, material compatibility, and live readiness."""
    candidates: list[PrinterMatchCandidate] = []
    for p in printers:
        reasons: list[str] = []
        compatible = True

        if part_bbox_mm is not None:
            bx, by, bz = part_bbox_mm
            fits_0 = bx <= p.bed_x_mm and by <= p.bed_y_mm and bz <= p.bed_z_mm
            fits_90 = by <= p.bed_x_mm and bx <= p.bed_y_mm and bz <= p.bed_z_mm
            if not (fits_0 or fits_90):
                compatible = False
                reasons.append(
                    f"Past niet op bouwbed ({bx:.0f}×{by:.0f}×{bz:.0f} > {p.bed_x_mm:.0f}×{p.bed_y_mm:.0f}×{p.bed_z_mm:.0f} mm)"
                )

        if filament is not None:
            if filament.requires_enclosure and not p.enclosed:
                compatible = False
                reasons.append(f"{filament.polymer} vereist een gesloten kamer")
            if filament.nozzle_temp_c > p.max_nozzle_c:
                compatible = False
                reasons.append(f"Nozzle-temp {filament.nozzle_temp_c}°C > max {p.max_nozzle_c}°C")
            if filament.bed_temp_c > p.max_bed_c:
                compatible = False
                reasons.append(f"Bed-temp {filament.bed_temp_c}°C > max {p.max_bed_c}°C")

        st = statuses_by_id.get(p.id)
        state: PrinterState = st.state if st else ("unconfigured" if p.network_protocol == "none" else "offline")
        bed_clear = bool((bed_states.get(p.id) or {}).get("bed_clear", True)) and state != "finished"
        online = bool(st.online) if st else False
        ready_now = compatible and online and state == "idle" and bed_clear

        if compatible:
            if ready_now:
                reasons.append("Direct beschikbaar (vrij & bed leeg)")
            elif online and state == "idle" and not bed_clear:
                reasons.append("Vrij, wacht op 'Bed leeg'-bevestiging")
            elif online and state == "printing":
                reasons.append("Bezig met printen")
            elif p.network_protocol == "none":
                reasons.append("Geen netwerkkoppeling (handmatig SD/USB)")
            else:
                reasons.append("Compatibel (momenteel offline)")

        candidates.append(
            PrinterMatchCandidate(
                printer_id=p.id,
                printer_name=p.name,
                compatible=compatible,
                ready_now=ready_now,
                bed_clear=bed_clear,
                state=state,
                reasons=reasons,
            )
        )

    candidates.sort(
        key=lambda c: (
            0 if c.ready_now else 1,
            0 if c.compatible else 1,
            0 if c.state == "idle" else 1,
            0 if c.bed_clear else 1,
            c.printer_name.lower(),
        )
    )
    return candidates


def _raw_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _opt_float(val: Any) -> float | None:
    raw = _raw_float(val)
    return round(raw, 1) if raw is not None else None


def _opt_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return None
