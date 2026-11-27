"""Deterministic RevolveProfile geometric validator & bar/tube stock advisor (v4.5).

Runs BEFORE `build123d.revolve()` and BEFORE turning NC generation to guarantee:
1. All radial coordinates satisfy `r_mm >= 0` and ID strictly stays inside OD.
2. Segments form a clean, non-degenerate closed (R, Z) half-section loop.
3. Exact revolved volume via Pappus's Centroid Theorem (for quoting & sanity checks).
4. Detection of OD/ID undercuts requiring Op 1B flip or left-hand/back-turning tools.
5. Standard bar-stock / thick-wall tube recommendation including facing, chuck
   grip length, and parting-off blade width.
"""

from __future__ import annotations

import math
from typing import Optional

from app.schemas.part_spec_v3 import ProfileValidationResult, RevolveProfile

# Standard EU round bar / tube OD stock sizes (mm)
STANDARD_BAR_OD_MM: tuple[float, ...] = (
    12.0, 15.0, 16.0, 18.0, 20.0, 22.0, 25.0, 28.0, 30.0, 32.0, 35.0, 40.0,
    45.0, 50.0, 55.0, 60.0, 65.0, 70.0, 75.0, 80.0, 85.0, 90.0, 95.0, 100.0,
    110.0, 120.0, 130.0, 140.0, 150.0, 160.0, 170.0, 180.0, 200.0, 220.0,
    250.0, 280.0, 300.0, 350.0, 400.0, 450.0, 500.0,
)


def _pick_standard_bar_od(required_od_mm: float) -> float:
    for d in STANDARD_BAR_OD_MM:
        if d >= required_od_mm - 1e-6:
            return d
    return math.ceil(required_od_mm / 10.0) * 10.0


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    p4: tuple[float, float],
    eps: float = 1e-7,
) -> bool:
    """Proper intersection test for non-adjacent polygon edges."""
    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    d1 = cross(p3, p4, p1)
    d2 = cross(p3, p4, p2)
    d3 = cross(p1, p2, p3)
    d4 = cross(p1, p2, p4)
    return ((d1 > eps and d2 < -eps) or (d1 < -eps and d2 > eps)) and (
        (d3 > eps and d4 < -eps) or (d3 < -eps and d4 > eps)
    )


def _polygon_area_and_revolved_volume(loop: list[tuple[float, float]]) -> tuple[float, float]:
    """Compute 2D cross-section area and exact revolved volume around Z-axis (R=0).

    Uses shoelace formula + Pappus's 2nd theorem: V = 2 * pi * r_centroid * Area.
    """
    n = len(loop)
    if n < 3:
        return 0.0, 0.0

    area2 = 0.0
    r_moment = 0.0
    for i in range(n):
        r0, z0 = loop[i]
        r1, z1 = loop[(i + 1) % n]
        cross = r0 * z1 - r1 * z0
        area2 += cross
        r_moment += (r0 + r1) * cross

    if abs(area2) < 1e-9:
        return 0.0, 0.0

    area = abs(area2) * 0.5
    r_centroid = abs(r_moment / (3.0 * area2))
    volume = 2.0 * math.pi * r_centroid * area
    return area, volume


def _dedup_consecutive(points: list[tuple[float, float]], tol: float = 1e-6) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    for pt in points:
        if not cleaned or math.hypot(pt[0] - cleaned[-1][0], pt[1] - cleaned[-1][1]) > tol:
            cleaned.append(pt)
    if len(cleaned) > 1 and math.hypot(cleaned[0][0] - cleaned[-1][0], cleaned[0][1] - cleaned[-1][1]) <= tol:
        cleaned.pop()
    return cleaned


def validate_revolve_profile(
    profile: RevolveProfile,
    chuck_grip_mm: float = 25.0,
    face_allowance_mm: float = 1.0,
    parting_blade_mm: float = 3.0,
    radial_stock_allowance_mm: float = 2.0,
) -> ProfileValidationResult:
    """Validate a `RevolveProfile` and compute closed CAD loop + bar stock sizing."""
    errors: list[str] = []
    warnings: list[str] = []

    od = profile.od_vertices
    id_v = profile.id_vertices

    if len(od) < 2:
        errors.append("od_vertices moet minstens 2 punten bevatten.")
        return ProfileValidationResult(is_valid=False, errors=errors)

    # 1. Check Z bounds and radial sanity
    od_z = [v.z_mm for v in od]
    z_max = max(od_z)
    z_min = min(od_z)
    total_length = round(z_max - z_min, 4)
    if total_length <= 0.05:
        errors.append(f"Totale lengte van profiel is te klein ({total_length} mm).")

    if abs(z_max) > 0.05:
        warnings.append(
            f"Voorvlak van profiel ligt op Z={z_max:+.3f} mm i.p.v. Z=0.0 mm; "
            "turning_planner zal coördinaten normaliseren naar Z0 op voorvlak."
        )

    max_od_r = max(v.r_mm for v in od)
    if max_od_r <= 0.0:
        errors.append("Maximale buitenradius moet groter zijn dan 0 mm.")

    # Check OD Z monotonicity & radial undercuts
    requires_op1b_flip = False
    for i in range(1, len(od)):
        dz = od[i].z_mm - od[i - 1].z_mm
        dr = od[i].r_mm - od[i - 1].r_mm
        if dz > 1e-4:
            errors.append(
                f"OD-profiel keert terug in +Z tussen punt {i-1} (Z={od[i-1].z_mm}) en punt {i} (Z={od[i].z_mm})."
            )
        if dr < -0.5 and i < len(od) - 1:
            requires_op1b_flip = True
            warnings.append(
                f"OD-diameter neemt af bij punt {i} (R={od[i-1].r_mm} -> R={od[i].r_mm} mm op Z={od[i].z_mm}): "
                "achterwaartse schouder/ondersnijding vereist steekbeitel of Op 1B omspannen."
            )

    # 2. Validate ID profile if present
    min_id_r = 0.0
    if id_v:
        if len(id_v) < 2:
            errors.append("id_vertices moet leeg zijn of minstens 2 punten bevatten.")
        else:
            min_id_r = min(v.r_mm for v in id_v)
            max_id_r = max(v.r_mm for v in id_v)
            if max_id_r >= max_od_r:
                errors.append(
                    f"Maximale boringradius ({max_id_r} mm) is >= maximale buitenradius ({max_od_r} mm)."
                )
            for i in range(1, len(id_v)):
                if id_v[i].z_mm - id_v[i - 1].z_mm > 1e-4:
                    errors.append(
                        f"ID-profiel keert terug in +Z tussen punt {i-1} en punt {i}."
                    )
                if id_v[i].r_mm - id_v[i - 1].r_mm > 0.5:
                    requires_op1b_flip = True
                    warnings.append(
                        f"Binnendiameter wordt groter naar achteren bij punt {i} (Z={id_v[i].z_mm}): "
                        "inwendige ondersnijding vereist achterwaarts uitdraaien of Op 1B."
                    )

    # 3. Assemble closed (R, Z) half-section loop
    od_pts = [(v.r_mm, v.z_mm) for v in od]
    if id_v:
        id_pts_reversed = [(v.r_mm, v.z_mm) for v in reversed(id_v)]
        raw_loop = od_pts + id_pts_reversed
    else:
        # Solid part: close along centerline R=0 from back face to front face
        raw_loop = od_pts + [(0.0, od_pts[-1][1]), (0.0, od_pts[0][1])]

    closed_loop = _dedup_consecutive(raw_loop)
    if len(closed_loop) < 3:
        errors.append("Gesloten profiel-lus bevat minder dan 3 unieke hoekpunten.")
        return ProfileValidationResult(is_valid=False, errors=errors, warnings=warnings)

    # 4. Self-intersection check on non-adjacent edges
    n = len(closed_loop)
    for i in range(n):
        a1, a2 = closed_loop[i], closed_loop[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1, b2 = closed_loop[j], closed_loop[(j + 1) % n]
            if _segments_intersect(a1, a2, b1, b2):
                errors.append(
                    f"Zelf-kruisende profielcontour gedetecteerd tussen segment {i} en segment {j} "
                    "(controleer OD vs. ID wanddikte)."
                )
                break

    area, volume = _polygon_area_and_revolved_volume(closed_loop)
    if area <= 1e-4:
        errors.append("2D-doorsnede heeft oppervlakte 0 mm² — ongeldig omwentelingsprofiel.")

    # 5. Raw bar-stock / tube sizing recommendation
    max_od_mm = round(2.0 * max_od_r, 3)
    min_id_mm = round(2.0 * min_id_r, 3)
    raw_od = _pick_standard_bar_od(max_od_mm + 2.0 * radial_stock_allowance_mm)

    # Recommend thick-walled tube when through-bore >= 35 mm and >= 45% of OD (saves drilling/material)
    rec_stock_type: str = "cylinder"
    rec_raw_id = 0.0
    if id_v and min_id_mm >= 35.0 and (min_id_mm / max_od_mm) >= 0.45:
        rec_stock_type = "tube"
        rec_raw_id = max(0.0, math.floor((min_id_mm - 4.0) / 5.0) * 5.0)

    saw_len = round(total_length + face_allowance_mm + chuck_grip_mm + parting_blade_mm, 2)

    return ProfileValidationResult(
        is_valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        max_od_mm=max_od_mm,
        min_id_mm=min_id_mm,
        total_length_mm=total_length,
        revolved_volume_mm3=round(volume, 2),
        closed_rz_loop=closed_loop,
        requires_op1b_flip=requires_op1b_flip,
        recommended_raw_stock_type=rec_stock_type,
        recommended_raw_od_mm=raw_od,
        recommended_raw_id_mm=rec_raw_id,
        recommended_saw_length_mm=saw_len,
    )
