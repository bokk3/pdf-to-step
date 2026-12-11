"""Deterministic Printability DFM engine for FDM / Prusa 3D printing."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from app.schemas.printing import (
    FilamentProfile,
    PrintAnalysisReport,
    PrintDfmIssue,
    PrintSettings,
    PrinterProfile,
    SupportMode,
)
from app.services.printing.mesh_io import (
    export_mesh_glb,
    inspect_mesh_stats,
    orient_and_ground_mesh,
)
from app.services.printing.orientation_advisor import recommend_orientations

# Recommended heat-set brass insert hole diameters (Ruthex / CNC Kitchen standard)
HEAT_SET_INSERT_HOLES: dict[str, tuple[float, float]] = {
    "M2": (3.2, 4.0),
    "M2.5": (4.0, 5.0),
    "M3": (4.0, 5.7),
    "M4": (5.6, 8.1),
    "M5": (6.4, 9.5),
    "M6": (8.0, 12.7),
    "M8": (9.6, 12.7),
}


def _estimate_min_wall_mm(mesh: trimesh.Trimesh, max_samples: int = 800) -> float | None:
    """Fast inward raycast wall-thickness estimate (reuses trimesh ray intersector, capped for speed)."""
    if len(mesh.faces) < 4 or not mesh.is_watertight:
        return None
    try:
        n_faces = len(mesh.faces)
        step = max(1, n_faces // max_samples)
        idx = np.arange(0, n_faces, step)[:max_samples]
        centers = mesh.triangles_center[idx]
        normals = mesh.face_normals[idx]
        # Shoot ray slightly inside the solid along -normal
        origins = centers - normals * 0.02
        dirs = -normals
        locs, ray_idx, _ = mesh.ray.intersects_location(
            ray_origins=origins, ray_directions=dirs, multiple_hits=False
        )
        if len(locs) == 0:
            return None
        dists = np.linalg.norm(locs - origins[ray_idx], axis=1) + 0.02
        # Ignore numerical self-hits (< 0.08 mm)
        valid = dists[dists >= 0.08]
        if len(valid) == 0:
            return None
        # Use 2nd percentile so isolated sharp chamfer tips don't skew wall thickness
        return round(float(np.percentile(valid, 2)), 2)
    except Exception:  # noqa: BLE001
        return None


def _build_overhang_face_colors(
    mesh: trimesh.Trimesh,
    overhang_deg: float,
) -> tuple[np.ndarray, float, float, float]:
    """Compute per-face RGBA heatmap + (bed_contact_cm2, overhang_area_cm2, overhang_pct)."""
    n_faces = len(mesh.faces)
    colors = np.zeros((n_faces, 4), dtype=np.uint8)
    colors[:] = [208, 215, 224, 255]  # neutral cool grey = safe printable surface
    if n_faces == 0:
        return colors, 0.0, 0.0, 0.0

    normals = np.asarray(mesh.face_normals, dtype=np.float64)
    areas = np.asarray(mesh.area_faces, dtype=np.float64)
    total_area = max(float(np.sum(areas)), 1e-6)
    tri_z_max = mesh.vertices[mesh.faces][:, :, 2].max(axis=1)

    on_bed = (tri_z_max <= 0.25) & (normals[:, 2] < -0.95)
    bed_contact_cm2 = float(np.sum(areas[on_bed])) / 100.0
    colors[on_bed] = [52, 211, 153, 255]  # emerald = flat on build plate

    warn_sin = math.sin(math.radians(overhang_deg))
    severe_sin = math.sin(math.radians(min(overhang_deg + 15.0, 75.0)))

    caution = (~on_bed) & (normals[:, 2] < -warn_sin) & (normals[:, 2] >= -severe_sin)
    severe = (~on_bed) & (normals[:, 2] < -severe_sin)

    colors[caution] = [245, 158, 11, 255]  # amber = moderate overhang (45°-60°)
    colors[severe] = [239, 68, 68, 255]  # coral/red = steep overhang (>60°, needs support)

    overhang_area_cm2 = float(np.sum(areas[caution | severe])) / 100.0
    overhang_pct = (overhang_area_cm2 * 100.0 / total_area) * 100.0
    return colors, round(bed_contact_cm2, 2), round(overhang_area_cm2, 2), round(overhang_pct, 1)


def analyze_printability(
    job_id: str,
    base_mesh: trimesh.Trimesh,
    printer: PrinterProfile,
    filament: FilamentProfile,
    settings: PrintSettings,
    *,
    part_spec: dict[str, Any] | None = None,
    overhang_glb_path: Path | None = None,
    overhang_glb_url: str | None = None,
) -> PrintAnalysisReport:
    """Run full deterministic FDM printability DFM + overhang heatmap + auto-orientation ranking."""
    mesh = orient_and_ground_mesh(base_mesh, settings.rotation_xyz_deg)
    stats = inspect_mesh_stats(mesh)
    dx, dy, dz = stats.bbox_mm
    max_dim = max(dx, dy, dz, 0.0)
    issues: list[PrintDfmIssue] = []

    # 1. Mesh integrity
    if not stats.watertight:
        issues.append(
            PrintDfmIssue(
                severity="error",
                code="MESH_NOT_WATERTIGHT",
                title="Mesh is niet waterdicht (open randen)",
                detail=f"{stats.open_boundary_edges} open randen gevonden. Slicers kunnen lagen overslaan of hol vullen.",
                metric_value=float(stats.open_boundary_edges),
                recommendation="Gebruik 'Herstel mesh' om gaten te dichten en normalen te corrigeren.",
            )
        )
    if stats.triangles == 0 or stats.volume_cm3 <= 1e-4:
        issues.append(
            PrintDfmIssue(
                severity="error",
                code="MESH_EMPTY_OR_ZERO_VOLUME",
                title="Geen geldig printvolume",
                detail="Het model bevat geen gesloten volume (> 0 cm³).",
                recommendation="Controleer of het bestand een gesloten solid is.",
            )
        )

    # 2. Unit scale sanity (STL files are unitless: meters/inches bugs are super common)
    if 0 < max_dim < 2.0:
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="UNIT_SCALE_TOO_SMALL",
                title="Model is extreem klein (mogelijk meters i.p.v. mm)",
                detail=f"Grootste afmeting is {max_dim:.3f} mm. STL-bestanden bevatten geen eenheid.",
                metric_value=max_dim,
                recommendation="Gebruik 'Schaal ×1000 (m → mm)' of '×25,4 (inch → mm)' bij Mesh herstellen.",
            )
        )
    elif max_dim > 1000.0:
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="UNIT_SCALE_TOO_LARGE",
                title="Model is groter dan 1000 mm",
                detail=f"Grootste afmeting is {max_dim:.1f} mm — mogelijk verkeerde exportschaal.",
                metric_value=max_dim,
                recommendation="Controleer de schaal of splits het onderdeel in PrusaSlicer (Cut-tool).",
            )
        )

    # 3. Build-volume fit
    fits_direct = dx <= printer.bed_x_mm + 0.05 and dy <= printer.bed_y_mm + 0.05 and dz <= printer.bed_z_mm + 0.05
    fits_z90 = dy <= printer.bed_x_mm + 0.05 and dx <= printer.bed_y_mm + 0.05 and dz <= printer.bed_z_mm + 0.05
    fits_bed = fits_direct or fits_z90
    if not fits_bed:
        issues.append(
            PrintDfmIssue(
                severity="error",
                code="EXCEEDS_BUILD_VOLUME",
                title=f"Past niet op bouwplaat van {printer.name}",
                detail=f"Onderdeel is {dx:.1f} × {dy:.1f} × {dz:.1f} mm; bouwvolume is {printer.bed_x_mm:.0f} × {printer.bed_y_mm:.0f} × {printer.bed_z_mm:.0f} mm.",
                metric_value=max_dim,
                recommendation="Kies een grotere printer (bijv. Prusa XL), roteer het model of splits het onderdeel.",
            )
        )
    elif not fits_direct and fits_z90:
        issues.append(
            PrintDfmIssue(
                severity="info",
                code="NEEDS_Z90_ROTATION",
                title="Past op bed na 90° Z-rotatie",
                detail=f"In huidige stand steekt X/Y uit, maar 90° gedraaid op het bed past het binnen {printer.bed_x_mm:.0f} × {printer.bed_y_mm:.0f} mm.",
                recommendation="Draai het model 90° om Z op de bouwplaat.",
            )
        )

    # 4. Overhang analysis & heatmap GLB
    ov_thresh = float(filament.max_overhang_deg)
    face_rgba, bed_contact_cm2, overhang_area_cm2, overhang_pct = _build_overhang_face_colors(mesh, ov_thresh)
    if overhang_glb_path is not None and len(mesh.faces) > 0:
        export_mesh_glb(mesh, overhang_glb_path, face_rgba=face_rgba)

    recommended_supports: SupportMode = "none"
    if overhang_pct >= 12.0 or overhang_area_cm2 >= 8.0:
        recommended_supports = "buildplate"
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="OVERHANGS_NEED_SUPPORTS",
                title=f"Overhangen > {ov_thresh:.0f}° gedetecteerd ({overhang_pct:.1f}%)",
                detail=f"{overhang_area_cm2:.1f} cm² oppervlak hangt steiler dan {ov_thresh:.0f}° over zonder ondergrond.",
                metric_value=overhang_pct,
                recommendation="Kies een betere printoriëntatie hieronder of schakel Organic Supports (Alleen bouwplaat) in.",
            )
        )
    elif overhang_pct >= 3.0 or overhang_area_cm2 >= 1.5:
        recommended_supports = "buildplate"
        issues.append(
            PrintDfmIssue(
                severity="info",
                code="MINOR_OVERHANGS",
                title=f"Beperkte overhangen ({overhang_area_cm2:.1f} cm²)",
                detail=f"Kleine overhangzones > {ov_thresh:.0f}°; vaak te printen met goede koeling of lichte bouwplaat-supports.",
                metric_value=overhang_pct,
                recommendation="Controleer de rode/oranje zones in de Overhang-heatmap.",
            )
        )

    # 5. Bed adhesion & brim recommendation
    min_xy = max(min(dx, dy), 0.1)
    slenderness = dz / min_xy
    recommended_brim_mm = 0.0
    if bed_contact_cm2 < 2.0 or slenderness > 3.5:
        recommended_brim_mm = 5.0
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="LOW_BED_ADHESION",
                title="Klein hechtvlak of slank/hoog onderdeel",
                detail=f"Contactvlak op bouwplaat is {bed_contact_cm2:.2f} cm² (hoogte/breedte-verhouding {slenderness:.1f}).",
                metric_value=bed_contact_cm2,
                recommendation="Voeg minimaal 5 mm Brim toe of kantel het model op een breder vlak.",
            )
        )
    elif filament.requires_enclosure and bed_contact_cm2 > 25.0:
        recommended_brim_mm = 5.0
        issues.append(
            PrintDfmIssue(
                severity="info",
                code="WARP_RISK_BRIM",
                title=f"Kromtrek-risico bij {filament.polymer} op groot vlak",
                detail=f"Groot grondvlak ({bed_contact_cm2:.1f} cm²) in {filament.name} kan op de hoeken loskomen.",
                metric_value=bed_contact_cm2,
                recommendation="Gebruik 5 mm Brim en laat de kamer voorverwarmen.",
            )
        )

    # 6. Thin wall vs nozzle diameter
    min_wall = _estimate_min_wall_mm(mesh)
    min_safe_wall = round(settings.nozzle_mm * 2.0, 2)
    if min_wall is not None and min_wall < min_safe_wall:
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="THIN_WALL_FOR_NOZZLE",
                title=f"Dunne wand (~{min_wall:.2f} mm) voor Ø{settings.nozzle_mm:g} mm nozzle",
                detail=f"Minimale geschatte wanddikte is {min_wall:.2f} mm; aanbevolen minimum voor 2 perimeters is {min_safe_wall:.2f} mm.",
                metric_value=min_wall,
                recommendation="Gebruik een Ø0,25 mm nozzle, schakel Arachne-perimeters in, of verdik de wand.",
            )
        )

    # 7. Filament vs printer capability
    if filament.requires_enclosure and not printer.enclosed:
        issues.append(
            PrintDfmIssue(
                severity="warning",
                code="ENCLOSURE_RECOMMENDED",
                title=f"{filament.name} vereist bij voorkeur een behuizing",
                detail=f"{printer.name} is geconfigureerd als open printer, terwijl {filament.polymer} gevoelig is voor tocht en warping.",
                recommendation="Schakel over naar Prusa CORE One / XL (met behuizing) of kies PETG / PLA.",
            )
        )
    if filament.nozzle_temp_c > printer.max_nozzle_c or filament.bed_temp_c > printer.max_bed_c:
        issues.append(
            PrintDfmIssue(
                severity="error",
                code="TEMP_EXCEEDS_PRINTER",
                title="Filamenttemperatuur overschrijdt printerlimiet",
                detail=f"{filament.name} vraagt {filament.nozzle_temp_c}°C nozzle / {filament.bed_temp_c}°C bed; {printer.name} gaat tot {printer.max_nozzle_c}°C / {printer.max_bed_c}°C.",
                recommendation="Kies een geschikte printer of ander filament.",
            )
        )

    # 8. PartSpec FDM hole-shrinkage & heat-set insert guidance
    if part_spec and isinstance(part_spec.get("features"), list):
        threads_found: list[str] = []
        tight_holes: list[str] = []
        small_holes = 0
        for feat in part_spec["features"]:
            if not isinstance(feat, dict) or feat.get("type") != "hole":
                continue
            d = float(feat.get("diameter") or 0)
            th = (feat.get("thread") or "").strip().upper()
            tol = (feat.get("tolerance") or "").strip()
            if th:
                base_m = th.split("X")[0].split("×")[0].strip()
                if base_m in HEAT_SET_INSERT_HOLES:
                    ih_d, ih_depth = HEAT_SET_INSERT_HOLES[base_m]
                    threads_found.append(f"{th} (insmeltmoer Ø{ih_d:g} × {ih_depth:g} mm)")
                else:
                    threads_found.append(th)
            if tol:
                tight_holes.append(f"{feat.get('id', 'gat')} Ø{d:g} {tol}")
            elif 0 < d <= 10.0:
                small_holes += 1

        if threads_found:
            issues.append(
                PrintDfmIssue(
                    severity="info",
                    code="FDM_THREADS_HEATSET_INSERTS",
                    title="Schroefdraad in 3D-print: overweeg insmeltmoeren",
                    detail="Gevonden schroefdraad: " + ", ".join(threads_found[:6]) + ".",
                    recommendation="Voor M3–M6 in FDM geven messing insmeltmoeren (Ruthex / CNC Kitchen) veel hogere treksterkte dan geprinte draad.",
                )
            )
        if tight_holes:
            issues.append(
                PrintDfmIssue(
                    severity="warning",
                    code="FDM_TIGHT_TOLERANCE_FIT",
                    title="Nauwkeurige passing in FDM-print",
                    detail="Passingen op tekening: " + ", ".join(tight_holes[:6]) + ". FDM heeft typisch ±0,15–0,25 mm maatspreiding.",
                    recommendation="Print met 4+ perimeters, ruimer/boor het gat na op maat of gebruik XY-gatcompensatie in PrusaSlicer.",
                )
            )
        elif small_holes > 0:
            issues.append(
                PrintDfmIssue(
                    severity="info",
                    code="FDM_HOLE_SHRINKAGE",
                    title=f"{small_holes} kleine boring(en) ≤ Ø10 mm: krimpcompensatie",
                    detail="Verticale FDM-gaten vallen door filamentkrimp vaak 0,15–0,25 mm kleiner uit.",
                    recommendation="Stel in PrusaSlicer 'XY Size Compensation' of +0,2 mm speling in, of boor na.",
                )
            )

    orientations = recommend_orientations(base_mesh, printer, overhang_deg=ov_thresh, top_k=5)
    errors = sum(1 for i in issues if i.severity == "error")
    warnings = sum(1 for i in issues if i.severity == "warning")

    return PrintAnalysisReport(
        job_id=job_id,
        printer_id=printer.id,
        filament_id=filament.id,
        rotation_xyz_deg=settings.rotation_xyz_deg,
        mesh=stats,
        fits_bed=fits_bed,
        bed_contact_cm2=bed_contact_cm2,
        overhang_area_cm2=overhang_area_cm2,
        overhang_pct=overhang_pct,
        overhang_threshold_deg=ov_thresh,
        min_wall_mm_est=min_wall,
        recommended_supports=recommended_supports,
        recommended_brim_mm=recommended_brim_mm,
        passed=errors == 0,
        errors=errors,
        warnings=warnings,
        issues=issues,
        orientations=orientations,
        overhang_glb_url=overhang_glb_url if (overhang_glb_path and overhang_glb_path.exists()) else None,
    )
