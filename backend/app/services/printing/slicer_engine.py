"""Vendor-agnostic 2-Tier Additive Slicing Engine (Tier 1 estimator + Tier 2 free CLI slicers: OrcaSlicer / PrusaSlicer / CuraEngine)
and universal local network printer connectors (Moonraker/Klipper, OctoPrint, PrusaLink)."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import trimesh

from app.config import Settings
from app.schemas.printing import (
    FilamentProfile,
    PrintSettings,
    PrintSliceResult,
    PrinterProfile,
    PrinterSendResponse,
    SlicerTier,
)
from app.services.printing.mesh_io import (
    export_binary_stl,
    export_threemf,
    inspect_mesh_stats,
    orient_and_ground_mesh,
)
from app.services.printing.print_dfm import _build_overhang_face_colors


def _probe_slicer_version(exe: str, kind: str) -> str | None:
    flag = "--version" if kind in ("orcaslicer_cli", "cura_cli") else "--help-fff"
    try:
        proc = subprocess.run([exe, flag], capture_output=True, text=True, timeout=8)
        out = (proc.stdout or proc.stderr or "").strip()
        for ln in out.splitlines()[:4]:
            m = re.search(r"(OrcaSlicer|PrusaSlicer|CuraEngine)[\s_-]*v?([\d.]+[^\s]*)", ln, re.I)
            if m:
                return f"{m.group(1)} {m.group(2)}"
        return {"orcaslicer_cli": "OrcaSlicer", "prusaslicer_cli": "PrusaSlicer", "cura_cli": "CuraEngine"}.get(kind, kind)
    except Exception:  # noqa: BLE001
        return None


def _classify_slicer_exe(path_str: str) -> SlicerTier:
    low = Path(path_str).name.lower()
    if "orca" in low:
        return "orcaslicer_cli"
    if "cura" in low:
        return "cura_cli"
    return "prusaslicer_cli"


def detect_all_slicers(s: Settings) -> dict[str, dict[str, Any]]:
    """Detect all installed free open-source CLI slicers (OrcaSlicer, PrusaSlicer, CuraEngine)."""
    explicit = (s.slicer_cmd or s.prusaslicer_cmd or "").strip()
    candidates_by_kind: dict[SlicerTier, list[str]] = {
        "orcaslicer_cli": [
            shutil.which("orca-slicer") or "",
            shutil.which("OrcaSlicer") or "",
            r"C:\Program Files\OrcaSlicer\orca-slicer.exe",
            r"C:\Program Files\OrcaSlicer\OrcaSlicer.exe",
            "/Applications/OrcaSlicer.app/Contents/MacOS/OrcaSlicer",
            "/usr/bin/orca-slicer",
        ],
        "prusaslicer_cli": [
            shutil.which("prusa-slicer-console") or "",
            shutil.which("prusa-slicer") or "",
            shutil.which("prusaslicer") or "",
            r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe",
            r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer.exe",
            "/Applications/Original Prusa Drivers/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
            "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
            "/usr/bin/prusa-slicer",
        ],
        "cura_cli": [
            shutil.which("CuraEngine") or "",
            shutil.which("curaengine") or "",
            r"C:\Program Files\UltiMaker Cura 5.8.0\CuraEngine.exe",
            "/usr/bin/CuraEngine",
        ],
    }
    if explicit:
        explicit_kind = _classify_slicer_exe(explicit)
        candidates_by_kind[explicit_kind].insert(0, explicit)

    found: dict[str, dict[str, Any]] = {}
    for kind, cands in candidates_by_kind.items():
        exe_found: str | None = None
        ver_found: str | None = None
        for c in cands:
            if not c or not Path(c).is_file():
                continue
            ver = _probe_slicer_version(c, kind)
            if ver:
                exe_found = c
                ver_found = ver
                break
        found[kind] = {
            "backend": kind,
            "available": exe_found is not None,
            "version": ver_found,
            "executable": exe_found,
        }
    return found


def detect_active_slicer(s: Settings) -> tuple[SlicerTier | None, str | None, str | None]:
    """Return the highest-priority installed open-source CLI slicer (explicit -> OrcaSlicer -> PrusaSlicer -> CuraEngine)."""
    explicit = (s.slicer_cmd or s.prusaslicer_cmd or "").strip()
    all_s = detect_all_slicers(s)
    order: list[SlicerTier] = ["orcaslicer_cli", "prusaslicer_cli", "cura_cli"]
    if explicit:
        ek = _classify_slicer_exe(explicit)
        order = [ek] + [k for k in order if k != ek]
    for kind in order:
        info = all_s[kind]
        if info["available"]:
            return kind, info["executable"], info["version"]
    return None, None, None


def get_print_health(s: Settings) -> dict[str, Any]:
    """Return live status of Tier 1 estimator and Tier 2 open-source CLI slicers."""
    all_s = detect_all_slicers(s)
    active_kind, active_exe, active_ver = detect_active_slicer(s)
    prusa_info = all_s["prusaslicer_cli"]
    return {
        "estimator": {
            "backend": "estimator",
            "available": True,
            "version": "1.0.0",
            "detail": "Ingebouwde deterministische FDM-schatter + universele .3MF/.STL export (altijd online)",
        },
        "cli_slicer": {
            "backend": active_kind or "none",
            "available": active_exe is not None,
            "version": active_ver,
            "detail": f"{active_ver} gereed ({active_exe})"
            if active_exe
            else "Geen lokale CLI-slicer gevonden — installeer een gratis open-source slicer (OrcaSlicer, PrusaSlicer of CuraEngine) of zet SLICER_CMD in .env. .3MF/.STL export werkt altijd!",
            "executable": active_exe,
            "slicers": all_s,
        },
        # Backward-compatible alias
        "prusaslicer_cli": {
            "backend": "prusaslicer_cli",
            "available": prusa_info["available"],
            "version": prusa_info["version"],
            "detail": f"{prusa_info['version']} gereed ({prusa_info['executable']})"
            if prusa_info["available"]
            else "PrusaSlicer niet gevonden (OrcaSlicer / CuraEngine / universele .3MF werken ook)",
            "executable": prusa_info["executable"],
        },
    }


def parse_slicer_gcode_metrics(gcode_text: str) -> dict[str, float | None]:
    """Extract estimated printing time (min) and filament usage (g / m) from OrcaSlicer, PrusaSlicer, or Cura G-code."""
    time_min: float | None = None
    grams: float | None = None
    meters: float | None = None

    # PrusaSlicer / OrcaSlicer: ; estimated printing time (normal mode) = 1h 32m 30s
    m_time = re.search(r";\s*estimated printing time[^=]*=\s*(.+)", gcode_text, re.I)
    if m_time:
        raw = m_time.group(1).strip()
        days = sum(int(x) for x in re.findall(r"(\d+)\s*d", raw))
        hrs = sum(int(x) for x in re.findall(r"(\d+)\s*h", raw))
        mins = sum(int(x) for x in re.findall(r"(\d+)\s*m(?!s)", raw))
        secs = sum(int(x) for x in re.findall(r"(\d+)\s*s", raw))
        total_m = days * 1440.0 + hrs * 60.0 + mins + secs / 60.0
        if total_m > 0:
            time_min = round(total_m, 1)
    else:
        # CuraEngine: ;TIME:5550
        m_cura_t = re.search(r";\s*TIME\s*:\s*(\d+)", gcode_text)
        if m_cura_t:
            time_min = round(int(m_cura_t.group(1)) / 60.0, 1)

    m_g = re.search(r";\s*(?:total\s+)?filament used \[g\]\s*=\s*([\d.]+)", gcode_text, re.I)
    if m_g:
        grams = round(float(m_g.group(1)), 2)

    m_mm = re.search(r";\s*filament used \[mm\]\s*=\s*([\d.]+)", gcode_text, re.I)
    if m_mm:
        meters = round(float(m_mm.group(1)) / 1000.0, 2)
    else:
        # CuraEngine: ;Filament used: 14.25m
        m_cura_m = re.search(r";\s*Filament used\s*:\s*([\d.]+)\s*m", gcode_text, re.I)
        if m_cura_m:
            meters = round(float(m_cura_m.group(1)), 2)

    return {"time_min": time_min, "grams": grams, "meters": meters}


# Backward-compatible alias
parse_prusaslicer_gcode_metrics = parse_slicer_gcode_metrics


def estimate_fdm_metrics(
    mesh: trimesh.Trimesh,
    printer: PrinterProfile,
    filament: FilamentProfile,
    settings: PrintSettings,
) -> dict[str, float | int]:
    """Deterministic Tier 1 FDM volume, mass, filament length and print-time model."""
    stats = inspect_mesh_stats(mesh)
    dx, dy, dz = stats.bbox_mm
    vol_cm3 = max(stats.volume_cm3, 0.01)
    area_cm2 = max(stats.surface_area_cm2, 0.1)

    _, _, overhang_area_cm2, _ = _build_overhang_face_colors(mesh, filament.max_overhang_deg)

    wall_mm = max(settings.perimeters * settings.nozzle_mm * 1.05, settings.nozzle_mm)
    shell_vol_cm3 = min(vol_cm3, area_cm2 * (wall_mm / 10.0))
    interior_vol_cm3 = max(0.0, vol_cm3 - shell_vol_cm3)
    infill_frac = max(0.0, min(1.0, settings.infill_pct / 100.0))
    effective_part_vol_cm3 = shell_vol_cm3 + interior_vol_cm3 * (infill_frac * 1.08)

    support_vol_cm3 = 0.0
    if settings.supports != "none" and overhang_area_cm2 > 0.2:
        avg_support_h_cm = max(0.3, (dz / 10.0) * 0.45)
        support_density = 0.16 if settings.supports == "buildplate" else 0.22
        support_vol_cm3 = overhang_area_cm2 * avg_support_h_cm * support_density
    brim_vol_cm3 = 0.0
    if settings.brim_mm > 0:
        perim_cm = 2.0 * (dx + dy) / 10.0
        brim_vol_cm3 = perim_cm * (settings.brim_mm / 10.0) * (settings.layer_height_mm / 10.0)

    part_grams = round(effective_part_vol_cm3 * filament.density_g_cm3, 2)
    support_grams = round((support_vol_cm3 + brim_vol_cm3) * filament.density_g_cm3, 2)
    purge_grams = 1.2
    total_grams = round(part_grams + support_grams + purge_grams, 2)

    total_vol_cm3 = total_grams / max(filament.density_g_cm3, 0.5)
    filament_meters = round(total_vol_cm3 / 2.4053, 2)

    layer_factor = (settings.layer_height_mm / 0.2) ** 0.72
    nozzle_factor = (settings.nozzle_mm / 0.4) ** 0.85
    polymer_factor = 0.55 if filament.polymer.upper() == "TPU" else (0.85 if filament.polymer.upper() in ("PC", "PA-CF", "PA11-CF") else 1.0)
    eff_cm3_per_min = max(0.08, 0.48 * printer.speed_factor * layer_factor * nozzle_factor * polymer_factor)

    layer_count = max(1, int(math.ceil(dz / max(settings.layer_height_mm, 0.05))))
    warmup_min = 4.5
    extrude_min = total_vol_cm3 / eff_cm3_per_min
    layer_overhead_min = layer_count * 0.035
    est_time_min = round(warmup_min + extrude_min + layer_overhead_min, 1)

    return {
        "estimated_time_min": est_time_min,
        "part_grams": part_grams,
        "support_grams": support_grams,
        "total_grams": total_grams,
        "filament_meters": filament_meters,
        "layer_count": layer_count,
    }


def run_print_slice(
    s: Settings,
    job_id: str,
    job_dir: Path,
    part_name: str,
    base_mesh: trimesh.Trimesh,
    printer: PrinterProfile,
    filament: FilamentProfile,
    settings: PrintSettings,
    *,
    prefer_cli: bool = True,
) -> tuple[PrintSliceResult, dict[str, str]]:
    """Export oriented STL & 3MF and run the best installed free CLI slicer (OrcaSlicer / PrusaSlicer / Cura) or Tier 1 estimator."""
    oriented = orient_and_ground_mesh(base_mesh, settings.rotation_xyz_deg)
    print_dir = job_dir / "print"
    print_dir.mkdir(parents=True, exist_ok=True)

    stl_path = print_dir / "model_print.stl"
    threemf_path = print_dir / "model_print.3mf"
    export_binary_stl(oriented, stl_path)
    export_threemf(
        oriented,
        threemf_path,
        part_name=part_name,
        metadata={
            "Printer": printer.name,
            "Filament": filament.name,
            "LayerHeightMm": f"{settings.layer_height_mm:g}",
            "InfillPct": str(settings.infill_pct),
            "Supports": settings.supports,
        },
    )

    est = estimate_fdm_metrics(oriented, printer, filament, settings)
    output_files: dict[str, str] = {
        "stl": f"/api/jobs/{job_id}/artifacts/print/model_print.stl",
        "threemf": f"/api/jobs/{job_id}/artifacts/print/model_print.3mf",
    }
    warnings: list[str] = []
    tier: SlicerTier = "estimator"
    est_time_min = float(est["estimated_time_min"])
    part_grams = float(est["part_grams"])
    support_grams = float(est["support_grams"])
    total_grams = float(est["total_grams"])
    filament_meters = float(est["filament_meters"])
    layer_count = int(est["layer_count"])

    active_kind, exe, _ver = detect_active_slicer(s) if prefer_cli else (None, None, None)
    timeout_s = max(s.slicer_timeout_s, s.prusaslicer_timeout_s)

    if active_kind and exe:
        gcode_path = print_dir / "model_print.gcode"
        profile_dir = s.data_dir / "config" / "slicer_profiles"
        legacy_profile_dir = s.data_dir / "config" / "prusaslicer_profiles"

        cmd: list[str] | None = None
        if active_kind == "prusaslicer_cli":
            cmd = [
                exe,
                "--export-gcode",
                f"--layer-height={settings.layer_height_mm}",
                f"--perimeters={settings.perimeters}",
                f"--fill-density={settings.infill_pct}%",
                f"--nozzle-diameter={settings.nozzle_mm}",
                f"--brim-width={settings.brim_mm}",
                f"--temperature={filament.nozzle_temp_c}",
                f"--bed-temperature={filament.bed_temp_c}",
                f"--output={gcode_path}",
            ]
            if settings.supports != "none":
                cmd.append("--support-material")
                if settings.supports == "buildplate":
                    cmd.append("--support-material-buildplate-only")
            for pdir in (profile_dir, legacy_profile_dir):
                ini_path = pdir / f"{printer.id}.ini"
                if ini_path.is_file():
                    cmd.extend(["--load", str(ini_path)])
                    break
            cmd.append(str(threemf_path))
        elif active_kind == "orcaslicer_cli":
            # OrcaSlicer CLI: slices .3mf/.stl into --outputdir with optional JSON machine/process settings
            cmd = [exe, "--slice", "0", "--outputdir", str(print_dir)]
            json_cfg = profile_dir / f"{printer.id}.json"
            if json_cfg.is_file():
                cmd.extend(["--load-settings", str(json_cfg)])
            cmd.append(str(threemf_path))
        elif active_kind == "cura_cli":
            def_cfg = profile_dir / f"{printer.id}.def.json"
            if def_cfg.is_file():
                cmd = [
                    exe, "slice", "-j", str(def_cfg),
                    "-s", f"layer_height={settings.layer_height_mm}",
                    "-s", f"infill_sparse_density={settings.infill_pct}",
                    "-l", str(stl_path), "-o", str(gcode_path),
                ]
            else:
                warnings.append(
                    f"CuraEngine vereist een definitiebestand {def_cfg.name} in data/config/slicer_profiles/ — teruggevallen op Tier 1 schatter"
                )

        if cmd:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
                # OrcaSlicer may name output based on input filename (plate_1.gcode / model_print.gcode)
                if not gcode_path.is_file():
                    found_gcodes = sorted(print_dir.glob("*.gcode"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if found_gcodes:
                        found_gcodes[0].replace(gcode_path)
                if proc.returncode == 0 and gcode_path.is_file():
                    tier = active_kind
                    output_files["gcode"] = f"/api/jobs/{job_id}/artifacts/print/model_print.gcode"
                    parsed = parse_slicer_gcode_metrics(gcode_path.read_text(encoding="utf-8", errors="ignore"))
                    if parsed["time_min"] is not None:
                        est_time_min = parsed["time_min"]
                    if parsed["grams"] is not None:
                        total_grams = parsed["grams"]
                        part_grams = round(max(0.0, total_grams - support_grams), 2)
                    if parsed["meters"] is not None:
                        filament_meters = parsed["meters"]
                else:
                    err_tail = (proc.stderr or proc.stdout or "onbekende slicerfout").strip().splitlines()[-1:]
                    warnings.append(
                        f"CLI-slicer ({active_kind}) teruggevallen op Tier 1 schatter: {err_tail[0] if err_tail else proc.returncode}"
                    )
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"CLI-slicer fout ({exc}) — teruggevallen op Tier 1 schatter")

    mat_cost = (total_grams / 1000.0) * filament.cost_eur_kg
    mach_cost = (est_time_min / 60.0) * printer.hourly_rate_eur
    setup_cost = (printer.setup_minutes / 60.0) * 45.0
    est_cost = round((mat_cost + mach_cost + setup_cost) * 1.15, 2)

    result = PrintSliceResult(
        run_id="",
        job_id=job_id,
        printer_id=printer.id,
        filament_id=filament.id,
        tier=tier,
        status="COMPLETED",
        estimated_time_min=est_time_min,
        part_grams=part_grams,
        support_grams=support_grams,
        total_grams=total_grams,
        filament_meters=filament_meters,
        estimated_cost_eur=est_cost,
        layer_count=layer_count,
        output_files=output_files,
        warnings=warnings,
        settings=settings.model_dump(mode="json"),
    )
    return result, output_files


async def send_to_printer(
    printer: PrinterProfile,
    file_path: Path,
    *,
    remote_filename: str,
    start_print: bool = False,
    api_key_override: str | None = None,
) -> PrinterSendResponse:
    """Upload sliced G-code / 3MF to a local 3D printer via Moonraker, OctoPrint, PrusaLink, or Bambu LAN."""
    protocol = printer.network_protocol
    if protocol == "bambu_lan":
        from app.services.printing.fleet_manager import send_to_bambu_lan

        return await send_to_bambu_lan(
            printer,
            file_path,
            remote_filename=remote_filename,
            start_print=start_print,
            api_key_override=api_key_override,
        )
    base_url = (printer.network_url or printer.prusalink_url or "").strip().rstrip("/")
    if not base_url or protocol == "none":
        raise ValueError(
            f"Geen netwerkkoppeling (Moonraker / OctoPrint / PrusaLink / Bambu LAN) geconfigureerd voor {printer.name} (stel in via /settings/printers)"
        )
    api_key = (api_key_override or "").strip()
    env_var = printer.network_api_key_env or printer.prusalink_api_key_env
    if not api_key and env_var:
        api_key = os.environ.get(env_var, "").strip()

    if protocol in ("octoprint", "prusalink") and not api_key:
        raise ValueError(
            f"Geen API-sleutel gevonden voor {protocol} (stel env '{env_var or 'PRINTER_API_KEY'}' in of vul tijdelijk in)"
        )
    if not file_path.is_file():
        raise FileNotFoundError(f"Bestand niet gevonden voor printer-upload: {file_path.name}")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", remote_filename)
    data = file_path.read_bytes()

    async with httpx.AsyncClient(timeout=30.0) as client:
        if protocol == "moonraker":
            url = f"{base_url}/server/files/upload"
            headers = {"X-Api-Key": api_key} if api_key else {}
            form_data = {"root": "gcodes", "print": "true" if start_print else "false"}
            resp = await client.post(
                url,
                headers=headers,
                data=form_data,
                files={"file": (safe_name, data, "application/octet-stream")},
            )
        elif protocol == "octoprint":
            url = f"{base_url}/api/files/local"
            headers = {"X-Api-Key": api_key}
            form_data = {"select": "true", "print": "true" if start_print else "false"}
            resp = await client.post(
                url,
                headers=headers,
                data=form_data,
                files={"file": (safe_name, data, "application/octet-stream")},
            )
        else:  # prusalink
            url = f"{base_url}/api/v1/files/local/{safe_name}"
            headers = {
                "X-Api-Key": api_key,
                "Content-Type": "application/octet-stream",
                "Overwrite": "?1",
            }
            if start_print:
                headers["Print-After-Upload"] = "?1"
            resp = await client.put(url, content=data, headers=headers)

    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"{protocol} antwoordde HTTP {resp.status_code}: {resp.text[:240]}")

    return PrinterSendResponse(
        ok=True,
        protocol=protocol,
        printer_id=printer.id,
        printer_name=printer.name,
        remote_filename=safe_name,
        started_print=start_print,
        detail=f"{safe_name} ({len(data) / 1024:.1f} KB) via {protocol} geüpload naar {printer.name}"
        + (" en print gestart." if start_print else " (klaar op printer)."),
    )


# Backward-compatible alias
send_to_prusalink = send_to_printer
