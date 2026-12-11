"""Auto-Orientation Advisor for FDM 3D printing: ranks flat-side-down orientations to minimize supports."""

from __future__ import annotations

import math

import numpy as np
import trimesh

from app.schemas.printing import OrientationCandidate, PrinterProfile
from app.services.printing.mesh_io import orient_and_ground_mesh

# 6 standard orthogonal orientations (rotation_xyz_deg, human Dutch label)
ORTHO_CANDIDATES: list[tuple[str, str, tuple[float, float, float]]] = [
    ("z_up", "Huidig (+Z omhoog)", (0.0, 0.0, 0.0)),
    ("z_down", "Ondersteboven (180° om X)", (180.0, 0.0, 0.0)),
    ("x_up", "Op +X-vlak (+90° om Y)", (0.0, 90.0, 0.0)),
    ("x_down", "Op −X-vlak (−90° om Y)", (0.0, -90.0, 0.0)),
    ("y_up", "Op +Y-vlak (−90° om X)", (-90.0, 0.0, 0.0)),
    ("y_down", "Op −Y-vlak (+90° om X)", (90.0, 0.0, 0.0)),
]


def _euler_to_align_down(normal: np.ndarray) -> tuple[float, float, float]:
    """Compute (rx_deg, ry_deg, 0) rotating unit `normal` to point straight down (0, 0, -1)."""
    n = normal / max(float(np.linalg.norm(normal)), 1e-12)
    # First rotate around X so n_y -> 0, then around Y so resulting vector points to (0, 0, -1)
    rx = math.atan2(n[1], -n[2])
    n1_z = -math.sin(rx) * n[1] + math.cos(rx) * n[2]
    ry = math.atan2(n[0], -n1_z)
    return (round(math.degrees(rx), 2), round(math.degrees(ry), 2), 0.0)


def _planar_face_candidates(mesh: trimesh.Trimesh, max_extra: int = 4) -> list[tuple[str, str, tuple[float, float, float]]]:
    """Find largest non-axis-aligned planar face normal clusters as extra flat-down candidates."""
    if len(mesh.faces) == 0:
        return []
    normals = np.asarray(mesh.face_normals, dtype=np.float64)
    areas = np.asarray(mesh.area_faces, dtype=np.float64)
    # Quantize normals to ~5 deg bins
    buckets: dict[tuple[int, int, int], tuple[float, np.ndarray]] = {}
    for n, a in zip(normals, areas):
        if a <= 1e-4:
            continue
        # Skip already-covered axis-aligned normals
        if np.max(np.abs(n)) > 0.985:
            continue
        key = (int(round(n[0] * 12)), int(round(n[1] * 12)), int(round(n[2] * 12)))
        prev_a, prev_v = buckets.get(key, (0.0, np.zeros(3)))
        buckets[key] = (prev_a + float(a), prev_v + n * float(a))
    ranked = sorted(buckets.values(), key=lambda x: x[0], reverse=True)
    out: list[tuple[str, str, tuple[float, float, float]]] = []
    for i, (area_mm2, weighted_n) in enumerate(ranked[:max_extra], start=1):
        if area_mm2 < 25.0:  # skip tiny chamfers (< 0.25 cm^2)
            continue
        rot = _euler_to_align_down(weighted_n)
        out.append((f"planar_{i}", f"Schuin vlak #{i} op bed ({rot[0]:+.0f}°, {rot[1]:+.0f}°)", rot))
    return out


def evaluate_orientation(
    mesh: trimesh.Trimesh,
    rotation_xyz_deg: tuple[float, float, float],
    printer: PrinterProfile,
    overhang_deg: float = 45.0,
    cand_id: str = "custom",
    label: str = "Aangepast",
) -> OrientationCandidate:
    """Evaluate bed contact, overhang area, Z-height, build-volume fit, and composite score."""
    m = orient_and_ground_mesh(mesh, rotation_xyz_deg)
    ext = m.extents if len(m.vertices) else np.zeros(3)
    dx, dy, dz = float(ext[0]), float(ext[1]), float(ext[2])

    # Check fit either as-is or rotated 90° around Z on the build plate
    fits_direct = dx <= printer.bed_x_mm + 0.05 and dy <= printer.bed_y_mm + 0.05 and dz <= printer.bed_z_mm + 0.05
    fits_z90 = dy <= printer.bed_x_mm + 0.05 and dx <= printer.bed_y_mm + 0.05 and dz <= printer.bed_z_mm + 0.05
    fits_bed = fits_direct or fits_z90

    normals = np.asarray(m.face_normals, dtype=np.float64)
    areas = np.asarray(m.area_faces, dtype=np.float64)
    total_area = max(float(np.sum(areas)), 1e-6)
    tri_z_max = m.vertices[m.faces][:, :, 2].max(axis=1) if len(m.faces) else np.array([])

    # Faces touching the print bed (z <= 0.25 mm and facing downward)
    on_bed_mask = (tri_z_max <= 0.25) & (normals[:, 2] < -0.95) if len(m.faces) else np.array([], dtype=bool)
    bed_contact_cm2 = float(np.sum(areas[on_bed_mask])) / 100.0 if len(m.faces) else 0.0

    # Downward-facing triangles steeper than overhang_deg from vertical (n_z < -sin(overhang_deg)?)
    # Careful: angle from horizontal = arcsin(-n_z). Vertical wall has n_z=0 (angle from vertical = 0°).
    # Overhang angle measured from vertical: 45° overhang -> n_z = -sin(45°) = -0.7071; 60° overhang -> n_z = -cos(30°) = -0.866;
    # Wait: flat ceiling (90° from vertical, 0° from horizontal) has n_z = -1.0 -> sin(90°) = 1.0!
    # So threshold on -n_z is sin(radians(overhang_deg))!
    # Check: vertical wall = 0° overhang -> -n_z = 0 < sin(45°)=0.707 (safe).
    # 45° overhang -> -n_z = 0.707 (boundary). 60° overhang -> -n_z = 0.866 > 0.707 (needs support). 90° flat ceiling -> -n_z = 1.0 (needs support).
    ov_thresh = math.sin(math.radians(overhang_deg))
    overhang_mask = (~on_bed_mask) & (normals[:, 2] < -ov_thresh) if len(m.faces) else np.array([], dtype=bool)
    overhang_area_cm2 = float(np.sum(areas[overhang_mask])) / 100.0 if len(m.faces) else 0.0
    overhang_pct = (overhang_area_cm2 * 100.0 / total_area) * 100.0

    # Composite score (higher is better, 0..100):
    # - Big bonus for fitting the bed
    # - Heavy penalty for overhang area percentage
    # - Stability bonus for strong bed contact (up to +25 pts)
    # - Mild bonus for compact Z-height (faster & stronger print)
    score = 60.0 if fits_bed else -100.0
    score -= overhang_pct * 1.4
    score += min(25.0, math.sqrt(max(bed_contact_cm2, 0.0)) * 5.0)
    max_dim = max(dx, dy, dz, 1.0)
    score += (1.0 - dz / max_dim) * 15.0

    return OrientationCandidate(
        id=cand_id,
        label=label,
        rotation_xyz_deg=rotation_xyz_deg,
        bbox_mm=(round(dx, 2), round(dy, 2), round(dz, 2)),
        bed_contact_cm2=round(bed_contact_cm2, 2),
        overhang_area_cm2=round(overhang_area_cm2, 2),
        overhang_pct=round(overhang_pct, 1),
        height_mm=round(dz, 2),
        fits_bed=fits_bed,
        score=round(score, 1),
    )


def recommend_orientations(
    mesh: trimesh.Trimesh,
    printer: PrinterProfile,
    overhang_deg: float = 45.0,
    top_k: int = 5,
) -> list[OrientationCandidate]:
    """Evaluate orthogonal + largest planar faces and return top ranked print orientations."""
    candidates = list(ORTHO_CANDIDATES) + _planar_face_candidates(mesh, max_extra=4)
    evaluated: list[OrientationCandidate] = []
    seen_rot: set[tuple[int, int, int]] = set()
    for cid, label, rot in candidates:
        key = (int(round(rot[0])), int(round(rot[1])), int(round(rot[2])))
        if key in seen_rot:
            continue
        seen_rot.add(key)
        evaluated.append(evaluate_orientation(mesh, rot, printer, overhang_deg=overhang_deg, cand_id=cid, label=label))
    evaluated.sort(key=lambda c: (c.fits_bed, c.score), reverse=True)
    return evaluated[:top_k]
