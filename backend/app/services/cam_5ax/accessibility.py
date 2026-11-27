"""Deterministic 3+2 / 5-Axis Accessibility & Kinematics Analyzer (v4.8).

Given a v4.0 `StepGeometryInventory` (and optional undercut face IDs from
`Dfm3DReport`), computes:
1. Exact trunnion (A, C) and Heidenhain `PLANE SPATIAL` (SPA, SPB, SPC) angles
   for any tool-approach vector.
2. Minimal 3+2 indexed orientation set via deterministic greedy set-cover
   (preferring +Z and cardinal directions before tilted planes).
3. Explicit flagging of faces requiring 5-axis simultaneous machining
   (sculpted b-splines or faces undercut from all fixed 3+2 angles).
4. Setup counts for both 3-axis and 5-axis machines respecting real tilt limits.
"""

from __future__ import annotations

import math
from typing import Iterable, Optional

from app.schemas.dual_input import StepFaceSummary, StepGeometryInventory
from app.schemas.multi_setup_5ax import (
    AccessibilityReport,
    IndexedOrientation,
    KinematicConfig,
    RecommendedMachineRoute,
)

CARDINAL_DIRECTIONS: list[tuple[str, tuple[float, float, float]]] = [
    ("TOP (+Z)", (0.0, 0.0, 1.0)),
    ("FRONT (-Y)", (0.0, -1.0, 0.0)),
    ("BACK (+Y)", (0.0, 1.0, 0.0)),
    ("RIGHT (+X)", (1.0, 0.0, 0.0)),
    ("LEFT (-X)", (-1.0, 0.0, 0.0)),
    ("BOTTOM (-Z)", (0.0, 0.0, -1.0)),
]


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float]:
    mag = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if mag < 1e-9:
        return (0.0, 0.0, 1.0)
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _angle_deg(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    d = max(-1.0, min(1.0, _dot(_normalize(a), _normalize(b))))
    return math.degrees(math.acos(d))


def vector_to_trunnion_ac(
    approach_vec: tuple[float, float, float],
    kinematics: Optional[KinematicConfig] = None,
) -> tuple[float, float, float, float, float, bool]:
    """Convert unit tool-approach vector (outward surface normal) into:
    (a_deg, c_deg, spa_deg, spb_deg, spc_deg, within_machine_limits).

    Convention (standard A/C trunnion table):
    - +Z = (0, 0, 1) -> A=0, C=0
    - A = arccos(vz) in [0, 180] deg (tilt away from vertical spindle)
    - C = atan2(vx, -vy) normalized to (-180, 180] deg
    - Heidenhain PLANE SPATIAL equivalent uses SPA=A, SPB=0, SPC=C (table rot).
    """
    kin = kinematics or KinematicConfig()
    vx, vy, vz = _normalize(approach_vec)
    vz_clamped = max(-1.0, min(1.0, vz))
    a_deg = round(math.degrees(math.acos(vz_clamped)), 3)

    if a_deg < 1e-3 or abs(a_deg - 180.0) < 1e-3:
        c_deg = 0.0
    else:
        c_deg = round(math.degrees(math.atan2(vx, -vy)), 3)
        if abs(c_deg) < 1e-3:
            c_deg = 0.0

    # Check if either +A or equivalent (-A, C+180) sits inside machine tilt limits
    within_pos = kin.a_min_deg - 1e-3 <= a_deg <= kin.a_max_deg + 1e-3
    within_neg = kin.a_min_deg - 1e-3 <= -a_deg <= kin.a_max_deg + 1e-3
    within_limits = within_pos or within_neg

    # Map cleanly to Heidenhain PLANE SPATIAL (SPA, SPB, SPC)
    spa_deg = a_deg if within_pos else (-a_deg if within_neg else a_deg)
    spb_deg = 0.0
    spc_deg = c_deg if within_pos else (round(((c_deg + 180.0 + 180.0) % 360.0) - 180.0, 3) if within_neg else c_deg)

    return a_deg, c_deg, spa_deg, spb_deg, spc_deg, within_limits


def _face_preferred_vectors(face: StepFaceSummary) -> list[tuple[float, float, float]]:
    """Return candidate tool-approach vectors for machining a single B-Rep face."""
    if face.surface_type == "plane" and face.normal is not None:
        return [_normalize(face.normal)]
    if face.surface_type == "cylinder" and face.axis is not None:
        ax = _normalize(face.axis)
        # Internal holes can be drilled along +axis or -axis; external bosses milled along +axis/-axis
        return [ax, (-ax[0], -ax[1], -ax[2])]
    if face.normal is not None:
        return [_normalize(face.normal)]
    return []


def _cluster_candidate_vectors(
    faces: list[StepFaceSummary],
    cluster_deg: float,
) -> list[tuple[str, tuple[float, float, float]]]:
    """Seed with cardinal directions, then add clustered non-cardinal face directions."""
    candidates: list[tuple[str, tuple[float, float, float]]] = list(CARDINAL_DIRECTIONS)
    tilted_idx = 1

    # Prioritize larger faces first for deterministic cluster centroids
    sorted_faces = sorted(faces, key=lambda f: f.area_mm2, reverse=True)
    for face in sorted_faces:
        if face.surface_type == "bspline":
            continue
        for vec in _face_preferred_vectors(face):
            if any(_angle_deg(vec, existing) <= cluster_deg for _, existing in candidates):
                continue
            a_deg, c_deg, _, _, _, _ = vector_to_trunnion_ac(vec)
            candidates.append((f"TILT_{tilted_idx} (A{a_deg:g} C{c_deg:g})", vec))
            tilted_idx += 1

    return candidates


def analyze_5ax_accessibility(
    job_id: str,
    inventory: StepGeometryInventory,
    kinematics: Optional[KinematicConfig] = None,
    dfm_undercut_face_indices: Optional[Iterable[int]] = None,
    bspline_simultaneous_area_threshold_mm2: float = 150.0,
) -> AccessibilityReport:
    """Compute minimal 3+2 orientations, 5-axis simultaneous flags, and setup counts."""
    kin = kinematics or KinematicConfig()
    undercut_set = set(dfm_undercut_face_indices or ())
    notes: list[str] = []

    simultaneous_faces: list[int] = []
    indexable_faces: list[StepFaceSummary] = []

    for face in inventory.faces:
        # Large freeform B-Spline faces (e.g. sculpted wheel spokes, impeller blades) require 5-ax / 3D surfacing
        if face.surface_type == "bspline" and (
            face.area_mm2 >= bspline_simultaneous_area_threshold_mm2
            or face.face_index in undercut_set
        ):
            simultaneous_faces.append(face.face_index)
            continue
        indexable_faces.append(face)

    candidates = _cluster_candidate_vectors(indexable_faces, cluster_deg=kin.angle_cluster_deg)

    # Precompute which faces each candidate orientation can machine
    face_by_id = {f.face_index: f for f in indexable_faces}
    coverage_by_cand: dict[int, set[int]] = {}
    for c_idx, (_, c_vec) in enumerate(candidates):
        covered: set[int] = set()
        for face in indexable_faces:
            # Skip faces explicitly flagged as undercut if only approaching from +Z
            if face.face_index in undercut_set and _angle_deg(c_vec, (0.0, 0.0, 1.0)) < 1.0:
                continue
            vecs = _face_preferred_vectors(face)
            if not vecs:
                continue
            # Internal holes require coaxial alignment (within cluster tolerance)
            if face.surface_type == "cylinder" and face.is_internal:
                if any(_angle_deg(v, c_vec) <= kin.angle_cluster_deg for v in vecs):
                    covered.add(face.face_index)
            else:
                # Planar / conical / external surfaces reachable within cluster_deg of outward normal
                if any(_angle_deg(v, c_vec) <= kin.angle_cluster_deg for v in vecs):
                    covered.add(face.face_index)
        if covered:
            coverage_by_cand[c_idx] = covered

    # Deterministic greedy set-cover (slight tie-break preference for TOP +Z and cardinal directions)
    uncovered = set(face_by_id.keys())
    selected_orientations: list[IndexedOrientation] = []
    used_cands: set[int] = set()

    while uncovered:
        best_idx: Optional[int] = None
        best_score: tuple[int, float, int] = (0, 0.0, -999)
        for c_idx, cov in coverage_by_cand.items():
            if c_idx in used_cands:
                continue
            gain_faces = cov & uncovered
            if not gain_faces:
                continue
            gain_area = sum(face_by_id[fi].area_mm2 for fi in gain_faces)
            # Prefer cardinal orientations (indices 0..5) on ties, especially TOP (+Z = 0)
            cardinal_bonus = (10 - c_idx) if c_idx < len(CARDINAL_DIRECTIONS) else 0
            score = (len(gain_faces), round(gain_area, 2), cardinal_bonus)
            if score > best_score:
                best_score = score
                best_idx = c_idx

        if best_idx is None:
            break

        used_cands.add(best_idx)
        label, c_vec = candidates[best_idx]
        gain_faces = sorted(coverage_by_cand[best_idx] & uncovered)
        uncovered -= set(gain_faces)

        a_deg, c_deg, spa_deg, spb_deg, spc_deg, within_limits = vector_to_trunnion_ac(c_vec, kin)
        selected_orientations.append(
            IndexedOrientation(
                orientation_id=f"ori_{len(selected_orientations) + 1}",
                label=label,
                approach_vector=(round(c_vec[0], 5), round(c_vec[1], 5), round(c_vec[2], 5)),
                a_deg=a_deg,
                c_deg=c_deg,
                spa_deg=spa_deg,
                spb_deg=spb_deg,
                spc_deg=spc_deg,
                within_machine_limits=within_limits,
                requires_reclamp_setup=not within_limits,
                covered_face_indices=gain_faces,
                covered_area_mm2=round(sum(face_by_id[fi].area_mm2 for fi in gain_faces), 2),
            )
        )

    # Remaining uncovered faces that were also undercut escalate to simultaneous 5-axis; others unreachable
    unreachable_faces: list[int] = []
    for fi in sorted(uncovered):
        if fi in undercut_set:
            simultaneous_faces.append(fi)
        else:
            unreachable_faces.append(fi)

    simultaneous_faces = sorted(set(simultaneous_faces))
    requires_5ax_sim = len(simultaneous_faces) > 0

    # Setup count calculation
    # 3-axis needs one setup per distinct approach orientation (minimum 1)
    setup_count_3ax = max(1, len(selected_orientations))
    # 5-axis covers all within-limit orientations in 1 setup; any out-of-limit (e.g. -Z bottom) adds Op 2 reclamp
    has_reclamp = any(o.requires_reclamp_setup for o in selected_orientations)
    setup_count_5ax = 2 if has_reclamp else 1

    has_tilted_or_multiside = len(selected_orientations) > 1 or any(
        o.a_deg > 1.0 for o in selected_orientations
    )

    if inventory.rotational_hint and (requires_5ax_sim or has_tilted_or_multiside):
        route = RecommendedMachineRoute.LATHE_PLUS_5AX
        notes.append("Rotatie-onderdeel met meerzijdige/5-assige freesfeatures: Op 1 Draaien -> Op 2 5-Assig Frezen.")
    elif inventory.rotational_hint:
        route = RecommendedMachineRoute.LATHE_PLUS_3AX
        notes.append("Rotatie-onderdeel met axiale freesfeatures: Op 1 Draaien -> Op 2 3-Assig Frezen.")
    elif requires_5ax_sim:
        route = RecommendedMachineRoute.FIVE_AXIS_SIMULTANEOUS
        notes.append(
            f"{len(simultaneous_faces)} vrijgevormde/ondersneden vlak(ken) vereisen 5-assig simultaan "
            "of gespecialiseerde 3D Fusion-simulatie."
        )
    elif has_tilted_or_multiside:
        route = RecommendedMachineRoute.THREE_PLUS_TWO
        notes.append(
            f"{len(selected_orientations)} oriëntaties gedetecteerd: {setup_count_5ax} opspanning(en) "
            f"op 5-asser (3+2) vs. {setup_count_3ax} opspanningen op 3-asser."
        )
    else:
        route = RecommendedMachineRoute.THREE_AXIS
        notes.append("Volledig bereikbaar vanuit één hoofdrichting (+Z): 3-assig freeswerk.")

    if has_reclamp:
        notes.append("Onderzijde (-Z) of hoek buiten machine-kantellimiet vereist Op 2 omspannen (Softjaws).")

    return AccessibilityReport(
        job_id=job_id,
        kinematic_profile_id=kin.profile_id,
        recommended_route=route,
        setup_count_3ax=setup_count_3ax,
        setup_count_5ax=setup_count_5ax,
        requires_5ax_simultaneous=requires_5ax_sim,
        rotational_hint=inventory.rotational_hint,
        orientations=selected_orientations,
        simultaneous_5ax_face_indices=simultaneous_faces,
        unreachable_face_indices=unreachable_faces,
        notes=notes,
    )
