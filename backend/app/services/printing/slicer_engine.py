"""2-Tier FDM Slicing Engine (Tier 1 built-in estimator + Tier 2 headless PrusaSlicer CLI) & optional PrusaLink upload."""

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
    PrusaLinkSendResponse,
)
from app.services.printing.mesh_io import (
    export_binary_stl,
    export_threemf,
    inspect_mesh_stats,
    orient_and_ground_mesh,
)
from app.services.printing.print_dfm import _build_overhang_face_colors


def detect_prusaslicer(s: Settings) -> tuple[str | None, str | None]:
    """Locate PrusaSlicer / OrcaSlicer CLI executable and query its version."""
    candidates: list[str] = []
    if s.prusaslicer_cmd:
        candidates.append(s.prusaslicer_cmd)
    for name in ("prusa-slicer-console", "prusa-slicer", "prusaslicer"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    # Standard Windows / macOS PrusaSlicer install paths
    candidates.extend([
        r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe",
        r"C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer.exe",
        "/Applications/Original Prusa Drivers/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
        "/Applications/PrusaSlicer.app/Contents/MacOS/PrusaSlicer",
    ])
    for c in candidates:
        if not c or not Path(c).is_file():
            continue
        try:
            proc = subprocess.run([c, "--help-fff"], capture_output=True, text=True, timeout=8)
            first_line = (proc.stdout or proc.stderr or "").splitlines()[:2]
            ver = "PrusaSlicer"
            for ln in first_line:
                m = re.search(r"PrusaSlicer[- ]+([\d.]+[^\s]*)", ln, re.I)
                if m:
                    ver = m.group(1)
                    break
            return c, ver
        except Exception:  # noqa: BLE001
            continue
    return None, None


def get_print_health(s: Settings) -> dict[str, Any]:
    """Return live status of Tier 1 estimator and Tier 2 PrusaSlicer CLI (mirrors /api/cam/health)."""
    exe, ver = detect_prusaslicer(s)
    return {
        "estimator": {
            "backend": "estimator",
            "available": True,
            "version": "1.0.0",
            "detail": "Ingebouwde deterministische FDM-schatter + exacte STL/3MF export (altijd online)",
        },
        "prusaslicer_cli": {
            "backend": "prusaslicer_cli",
            "available": exe is not None,
            "version": ver,
            "detail": f"PrusaSlicer {ver} gereed ({exe})"
            if exe
            else "PrusaSlicer CLI niet gevonden — installeer PrusaSlicer of zet PRUSASLICER_CMD in .env (Tier 1 + 3MF werken zonder)",
            "executable": exe,
        },
    }


def parse_prusaslicer_gcode_metrics(gcode_text: str) -> dict[str, float | None]:
    """Extract estimated printing time (minutes) and filament usage (grams & meters) from PrusaSlicer G-code comments."""
    time_min: float | None = None
    grams: float | None = None
    meters: float | None = None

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

    m_g = re.search(r";\s*(?:total\s+)?filament used \[g\]\s*=\s*([\d.]+)", gcode_text, re.I)
    if m_g:
        grams = round(float(m_g.group(1)), 2)

    m_mm = re.search(r";\s*filament used \[mm\]\s*=\s*([\d.]+)", gcode_text, re.I)
    if m_mm:
        meters = round(float(m_mm.group(1)) / 1000.0, 2)

    return {"time_min": time_min, "grams": grams, "meters": meters}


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

    # Shell volume = surface area * wall thickness (capped at solid part volume)
    wall_mm = max(settings.perimeters * settings.nozzle_mm * 1.05, settings.nozzle_mm)
    shell_vol_cm3 = min(vol_cm3, area_cm2 * (wall_mm / 10.0))
    interior_vol_cm3 = max(0.0, vol_cm3 - shell_vol_cm3)
    infill_frac = max(0.0, min(1.0, settings.infill_pct / 100.0))
    effective_part_vol_cm3 = shell_vol_cm3 + interior_vol_cm3 * (infill_frac * 1.08)

    # Support + brim + purge volume estimate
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

    # 1.75 mm filament cross-section area = pi * (0.875)^2 = 2.4053 mm^2 -> 2.4053 cm^3 per meter
    total_vol_cm3 = total_grams / max(filament.density_g_cm3, 0.5)
    filament_meters = round(total_vol_cm3 / 2.4053, 2)

    # Volumetric flow model (cm^3/min): Prusa Input Shaper 0.4 nozzle @ 0.2 mm averages ~11-15 mm^3/s -> ~0.55 cm^3/min effective incl. travel
    layer_factor = (settings.layer_height_mm / 0.2) ** 0.72
    nozzle_factor = (settings.nozzle_mm / 0.4) ** 0.85
    # Flexible TPU prints ~55% slower
    polymer_factor = 0.55 if filament.polymer.upper() == "TPU" else (0.85 if filament.polymer.upper() in ("PC", "PA11-CF") else 1.0)
    eff_cm3_per_min = max(0.08, 0.48 * printer.speed_factor * layer_factor * nozzle_factor * polymer_factor)

    layer_count = max(1, int(math.ceil(dz / max(settings.layer_height_mm, 0.05))))
    # Warmup/homing + extrusion time + layer-change overhead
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
    """Export oriented STL & 3MF and run Tier 2 PrusaSlicer CLI (if installed & requested) or Tier 1 estimator."""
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
    tier: str = "estimator"
    est_time_min = float(est["estimated_time_min"])
    part_grams = float(est["part_grams"])
    support_grams = float(est["support_grams"])
    total_grams = float(est["total_grams"])
    filament_meters = float(est["filament_meters"])
    layer_count = int(est["layer_count"])

    exe, _ver = detect_prusaslicer(s) if prefer_cli else (None, None)
    if exe:
        gcode_ext = "gcode"  # ASCII gcode gives exact header metrics; Prusa printers accept both .gcode and .bgcode
        gcode_path = print_dir / f"model_print.{gcode_ext}"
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
        # Optional user-supplied PrusaSlicer .ini bundle under data/config/prusaslicer_profiles/<printer_id>.ini
        ini_path = s.data_dir / "config" / "prusaslicer_profiles" / f"{printer.id}.ini"
        if ini_path.is_file():
            cmd.extend(["--load", str(ini_path)])
        cmd.append(str(threemf_path))

        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=s.prusaslicer_timeout_s)
            if proc.returncode == 0 and gcode_path.is_file():
                tier = "prusaslicer_cli"
                output_files["gcode"] = f"/api/jobs/{job_id}/artifacts/print/model_print.{gcode_ext}"
                parsed = parse_prusaslicer_gcode_metrics(gcode_path.read_text(encoding="utf-8", errors="ignore"))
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
                    f"PrusaSlicer CLI teruggevallen op Tier 1 schatter: {err_tail[0] if err_tail else proc.returncode}"
                )
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"PrusaSlicer CLI fout ({exc}) — teruggevallen op Tier 1 schatter")

    mat_cost = (total_grams / 1000.0) * filament.cost_eur_kg
    mach_cost = (est_time_min / 60.0) * printer.hourly_rate_eur
    setup_cost = (printer.setup_minutes / 60.0) * 45.0
    est_cost = round((mat_cost + mach_cost + setup_cost) * 1.15, 2)

    result = PrintSliceResult(
        run_id="",
        job_id=job_id,
        printer_id=printer.id,
        filament_id=filament.id,
        tier=tier,  # type: ignore[arg-type]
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


async def send_to_prusalink(
    printer: PrinterProfile,
    file_path: Path,
    *,
    remote_filename: str,
    start_print: bool = False,
    api_key_override: str | None = None,
) -> PrusaLinkSendResponse:
    """Upload a sliced .gcode/.bgcode file directly to a local PrusaLink printer over HTTP."""
    base_url = (printer.prusalink_url or "").strip().rstrip("/")
    if not base_url:
        raise ValueError(f"Geen PrusaLink URL geconfigureerd voor {printer.name} (stel in via /settings/printers)")
    api_key = (api_key_override or "").strip()
    if not api_key and printer.prusalink_api_key_env:
        api_key = os.environ.get(printer.prusalink_api_key_env, "").strip()
    if not api_key:
        raise ValueError(
            f"Geen PrusaLink API-sleutel gevonden (stel env '{printer.prusalink_api_key_env or 'PRUSALINK_API_KEY'}' in of vul tijdelijk in)"
        )
    if not file_path.is_file():
        raise FileNotFoundError(f"Bestand niet gevonden voor PrusaLink-upload: {file_path.name}")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", remote_filename)
    url = f"{base_url}/api/v1/files/local/{safe_name}"
    headers = {
        "X-Api-Key": api_key,
        "Content-Type": "application/octet-stream",
        "Overwrite": "?1",
    }
    if start_print:
        headers["Print-After-Upload"] = "?1"

    data = file_path.read_bytes()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.put(url, content=data, headers=headers)
    if resp.status_code not in (200, 201, 204):
        raise RuntimeError(f"PrusaLink antwoordde HTTP {resp.status_code}: {resp.text[:240]}")

    return PrusaLinkSendResponse(
        ok=True,
        printer_id=printer.id,
        printer_name=printer.name,
        remote_filename=safe_name,
        started_print=start_print,
        detail=f"{safe_name} ({len(data) / 1024:.1f} KB) geüpload naar {printer.name}"
        + (" en print gestart." if start_print else " (klaar op printer)."),
    )
