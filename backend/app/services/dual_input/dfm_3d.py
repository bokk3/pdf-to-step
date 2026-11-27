"""3D-DFM Engine v3 on Real B-Rep / Mesh Geometry (SPEC_V4_0 §8).

Performs genuine geometric DFM analysis on any imported STEP (Dual-Input or direct
STEP upload) — never bounding-box heuristics alone:
1. Undercuts & setup-axis visibility via ``trimesh`` line-of-sight raycasting
   across ``(+Z, -Z, +X, -X, +Y, -Y)``.
2. Thin-wall & spoke-thickness check via inward-normal ``trimesh`` raycasting
   against material thresholds in ``data/dfm_3d_rules.json``.
3. Tool reach & internal concave radius check against ``data/tools.json``.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

from app.config import Settings
from app.schemas.dual_input import Dfm3DFinding, Dfm3DReport, StepGeometryInventory
from app.schemas.tooling import ENDMILLS, ToolLibrary
from app.services.dual_input.step_inspector import (
    inspect_step_geometry,
    iter_indexed_faces,
    load_step_shape,
)
from app.services.dual_input.xcaf_annotator import load_dfm_3d_rules
from app.services.tool_library import DIA_TOL, load_tools, material_group

AXIS_DIRECTIONS: dict[str, np.ndarray] = {
    "+Z": np.array([0.0, 0.0, 1.0]),
    "-Z": np.array([0.0, 0.0, -1.0]),
    "+X": np.array([1.0, 0.0, 0.0]),
    "-X": np.array([-1.0, 0.0, 0.0]),
    "+Y": np.array([0.0, 1.0, 0.0]),
    "-Y": np.array([0.0, -1.0, 0.0]),
}


def _tessellate_per_face_mesh(
    step_path: Path,
    linear_deflection: float = 0.05,
) -> tuple[trimesh.Trimesh, np.ndarray, np.ndarray, np.ndarray, dict[int, list[int]]]:
    """Tessellate B-Rep into a combined trimesh with exact per-triangle face_index mapping."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    shape = load_step_shape(step_path)
    ocp_shape = shape.wrapped
    diag = shape.bounding_box().diagonal
    tol = max(linear_deflection, diag / 2000.0)
    BRepMesh_IncrementalMesh(ocp_shape, tol, False, 0.25, True)

    ocp_faces = iter_indexed_faces(ocp_shape)
    all_verts: list[np.ndarray] = []
    all_tris: list[np.ndarray] = []
    tri_face_idx: list[int] = []
    face_samples: dict[int, list[int]] = {}
    vert_offset = 0
    tri_offset = 0

    for fi, face in enumerate(ocp_faces):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None or tri.NbTriangles() == 0:
            continue
        trsf = loc.Transformation()
        n_nodes = tri.NbNodes()
        verts = np.empty((n_nodes, 3), dtype=np.float64)
        for ni in range(1, n_nodes + 1):
            p = tri.Node(ni)
            if not loc.IsIdentity():
                p = p.Transformed(trsf)
            verts[ni - 1] = [p.X(), p.Y(), p.Z()]

        n_tris = tri.NbTriangles()
        tris = np.empty((n_tris, 3), dtype=np.int64)
        rev = face.Orientation() == TopAbs_REVERSED
        for ti in range(1, n_tris + 1):
            t = tri.Triangle(ti)
            n1, n2, n3 = t.Get()
            tris[ti - 1] = (
                (n1 - 1 + vert_offset, n3 - 1 + vert_offset, n2 - 1 + vert_offset)
                if rev
                else (n1 - 1 + vert_offset, n2 - 1 + vert_offset, n3 - 1 + vert_offset)
            )

        all_verts.append(verts)
        all_tris.append(tris)
        tri_face_idx.extend([fi] * n_tris)

        # Select up to 5 evenly-spaced non-degenerate sample triangles per face
        v_raw = verts
        t_local = tris - vert_offset
        cross = np.cross(v_raw[t_local[:, 1]] - v_raw[t_local[:, 0]], v_raw[t_local[:, 2]] - v_raw[t_local[:, 0]])
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        valid_local = [i for i, a in enumerate(areas) if a > 1e-6]
        if valid_local:
            step = max(1, len(valid_local) // 5)
            chosen = valid_local[::step][:5]
            face_samples[fi] = [tri_offset + i for i in chosen]

        vert_offset += n_nodes
        tri_offset += n_tris

    verts_arr = np.vstack(all_verts) if all_verts else np.zeros((0, 3), dtype=np.float64)
    tris_arr = np.vstack(all_tris) if all_tris else np.zeros((0, 3), dtype=np.int64)
    mesh = trimesh.Trimesh(vertices=verts_arr, faces=tris_arr, process=False)

    tri_arr = tris_arr
    if len(tri_arr):
        p0 = verts_arr[tri_arr[:, 0]]
        p1 = verts_arr[tri_arr[:, 1]]
        p2 = verts_arr[tri_arr[:, 2]]
        tri_centers = (p0 + p1 + p2) / 3.0
        raw_n = np.cross(p1 - p0, p2 - p0)
        norms = np.linalg.norm(raw_n, axis=1, keepdims=True)
        norms[norms < 1e-12] = 1.0
        tri_normals = raw_n / norms
    else:
        tri_centers = np.zeros((0, 3), dtype=np.float64)
        tri_normals = np.zeros((0, 3), dtype=np.float64)

    return mesh, np.array(tri_face_idx, dtype=np.int64), tri_centers, tri_normals, face_samples


def analyze_step_dfm_3d(
    step_path: Path,
    *,
    job_id: str,
    material: str | None,
    settings: Settings,
    inventory: StepGeometryInventory | None = None,
    tools: ToolLibrary | None = None,
) -> Dfm3DReport:
    """Run real B-Rep/mesh raycasting 3D-DFM checks against ``dfm_3d_rules.json`` & ``tools.json``."""
    inv = inventory or inspect_step_geometry(step_path)
    rules = load_dfm_3d_rules(settings)
    lib = tools or load_tools(settings)
    mat_grp = material_group(material)

    findings: list[Dfm3DFinding] = []

    def _next_fid(prefix: str) -> str:
        return f"{prefix}_{len(findings) + 1:02d}"

    mesh, tri_face_idx, tri_centers, tri_normals, face_samples = _tessellate_per_face_mesh(step_path)
    sample_tri_ids: list[int] = [tid for tids in face_samples.values() for tid in tids]

    recommended_axes: list[str] = ["+Z"]
    requires_5_axis = False

    if len(sample_tri_ids) > 0 and len(mesh.faces) > 0:
        intersector = trimesh.ray.ray_triangle.RayMeshIntersector(mesh)
        pts = tri_centers[sample_tri_ids]
        norms = tri_normals[sample_tri_ids]
        sample_fidx = tri_face_idx[sample_tri_ids]

        # ------------------------------------------------------------------ #
        # 1. Undercut & Machining Axis Accessibility (Line-of-sight raycast)
        # ------------------------------------------------------------------ #
        all_face_indices = sorted(face_samples.keys())
        axis_reachable_faces: dict[str, set[int]] = {}

        for ax_name, ax_vec in AXIS_DIRECTIONS.items():
            # A sample point is aligned if surface faces into or tangent to tool axis
            dot_nd = norms @ ax_vec
            cand_mask = dot_nd >= -0.02
            reachable_samples = np.zeros(len(sample_tri_ids), dtype=bool)

            if np.any(cand_mask):
                cand_idxs = np.where(cand_mask)[0]
                # Start ray just outside the surface (along normal + tiny step toward tool axis)
                ray_origins = pts[cand_idxs] + 0.04 * norms[cand_idxs] + 0.04 * ax_vec
                ray_dirs = np.tile(ax_vec, (len(cand_idxs), 1))
                locs, ray_ids, hit_tris = intersector.intersects_location(
                    ray_origins, ray_dirs, multiple_hits=True
                )
                blocked_local: set[int] = set()
                for loc, rid, h_tri in zip(locs, ray_ids, hit_tris):
                    glob_sample_idx = int(cand_idxs[int(rid)])
                    dist = float(np.linalg.norm(loc - ray_origins[int(rid)]))
                    # Ignore immediate self-face edge grazes < 0.08 mm unless clearly blocking
                    if dist > 0.08 and int(tri_face_idx[int(h_tri)]) != int(sample_fidx[glob_sample_idx]):
                        blocked_local.add(glob_sample_idx)
                for gi in cand_idxs:
                    if int(gi) not in blocked_local:
                        reachable_samples[int(gi)] = True

            # A face is reachable from ax_name if >= 1 sample point has clear line-of-sight
            face_ok: set[int] = set()
            for gi, ok in enumerate(reachable_samples):
                if ok:
                    face_ok.add(int(sample_fidx[gi]))
            axis_reachable_faces[ax_name] = face_ok

        # Check greedy minimal axis cover starting from +Z, -Z
        uncovered_z = set(all_face_indices) - axis_reachable_faces["+Z"]
        uncovered_z_both = uncovered_z - axis_reachable_faces["-Z"]

        # Greedy set cover preferring (+Z, -Z, +Y, -Y, +X, -X)
        chosen_axes: list[str] = ["+Z"]
        covered = set(axis_reachable_faces["+Z"])
        if len(covered) < len(all_face_indices):
            remaining_order = ["-Z", "+Y", "-Y", "+X", "-X"]
            while len(covered) < len(all_face_indices):
                best_ax = max(remaining_order, key=lambda a: len(axis_reachable_faces[a] - covered), default=None)
                if best_ax is None or len(axis_reachable_faces[best_ax] - covered) == 0:
                    break
                chosen_axes.append(best_ax)
                covered |= axis_reachable_faces[best_ax]
                remaining_order.remove(best_ax)

        recommended_axes = chosen_axes
        totally_unreachable = sorted(set(all_face_indices) - covered)

        if uncovered_z_both:
            uc_faces = sorted(uncovered_z_both)
            sample_xyz = tuple(round(float(x), 2) for x in tri_centers[face_samples[uc_faces[0]][0]])
            if totally_unreachable:
                requires_5_axis = True
                findings.append(
                    Dfm3DFinding(
                        finding_id=_next_fid("UC"),
                        category="undercut",
                        severity="WARNING",
                        message=(
                            f"Ondersnijding gedetecteerd ({len(totally_unreachable)} vlak(ken) niet "
                            f"rechtstreeks bereikbaar langs orthogonale assen): vereist T-gleuffrees of 5-assig."
                        ),
                        face_indices=sorted(totally_unreachable),
                        location_xyz=sample_xyz,  # type: ignore[arg-type]
                        suggestion="Controleer blinde ondersnijding / T-gleuf; gebruik T-frees of 5-assige aanvalshoek.",
                    )
                )
            else:
                requires_5_axis = len(chosen_axes) > 2
                findings.append(
                    Dfm3DFinding(
                        finding_id=_next_fid("UC"),
                        category="undercut",
                        severity="WARNING",
                        message=(
                            f"3-assig (+Z/-Z) niet volledig bereikbaar: {len(uc_faces)} ondersneden/zijvlak(ken) "
                            f"vereisen extra opspan-as ({', '.join(chosen_axes)})."
                        ),
                        face_indices=uc_faces,
                        location_xyz=sample_xyz,  # type: ignore[arg-type]
                        suggestion=f"Aanbevolen opspan-assen: {', '.join(chosen_axes)} (3+2 indexering of heropspanning).",
                    )
                )

        if len(chosen_axes) > 2 or requires_5_axis:
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("AX"),
                    category="setup_count",
                    severity="INFO",
                    message=f"Minimaal benodigde bewerkingsrichtingen: {', '.join(recommended_axes)}.",
                    face_indices=sorted(uncovered_z_both),
                )
            )

        # ------------------------------------------------------------------ #
        # 2. Thin-Wall Analysis (Inward-Normal Raycasting)
        # ------------------------------------------------------------------ #
        wall_rules = rules.get("min_wall_thickness_mm", {})
        mat_limits = wall_rules.get(mat_grp) or wall_rules.get("default") or {"warning": 2.0, "error": 1.0}
        warn_wall = float(mat_limits["warning"])
        err_wall = float(mat_limits["error"])

        in_origins = pts - 0.02 * norms
        in_dirs = -norms
        locs_w, rids_w, htris_w = intersector.intersects_location(in_origins, in_dirs, multiple_hits=True)

        # Track minimum wall thickness observed per face
        min_wall_per_face: dict[int, tuple[float, tuple[float, float, float]]] = {}
        for loc, rid, h_tri in zip(locs_w, rids_w, htris_w):
            si = int(rid)
            f_idx = int(sample_fidx[si])
            h_fidx = int(tri_face_idx[int(h_tri)])
            dist_raw = float(np.linalg.norm(loc - in_origins[si]))
            thickness = dist_raw + 0.02
            if h_fidx == f_idx and thickness < 0.08:
                continue
            # Opposite wall surface normal must roughly oppose our outward normal
            if float(np.dot(tri_normals[int(h_tri)], norms[si])) > -0.25:
                continue
            if thickness < warn_wall:
                prev = min_wall_per_face.get(f_idx)
                xyz = tuple(round(float(v), 2) for v in pts[si])
                if prev is None or thickness < prev[0]:
                    min_wall_per_face[f_idx] = (thickness, xyz)  # type: ignore[assignment]

        # Group thin-wall faces into ERROR (< err_wall) and WARNING (< warn_wall)
        err_faces = {fi: data for fi, data in min_wall_per_face.items() if data[0] < err_wall}
        warn_faces = {fi: data for fi, data in min_wall_per_face.items() if err_wall <= data[0] < warn_wall}

        if err_faces:
            worst_fi = min(err_faces, key=lambda k: err_faces[k][0])
            worst_val, worst_xyz = err_faces[worst_fi]
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("TW"),
                    category="thin_wall",
                    severity="ERROR",
                    message=(
                        f"Kritiek dunne wand: min. {worst_val:.2f} mm < {err_wall:g} mm ({mat_grp}) "
                        f"op {len(err_faces)} vlak(ken)."
                    ),
                    measured_value_mm=round(worst_val, 3),
                    limit_value_mm=err_wall,
                    face_indices=sorted(err_faces.keys()),
                    location_xyz=worst_xyz,
                    suggestion=f"Verhoog wanddikte naar minstens {warn_wall:g} mm of kies stijver materiaal.",
                )
            )
        if warn_faces:
            worst_fi = min(warn_faces, key=lambda k: warn_faces[k][0])
            worst_val, worst_xyz = warn_faces[worst_fi]
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("TW"),
                    category="thin_wall",
                    severity="WARNING",
                    message=(
                        f"Dunne wand gedetecteerd: {worst_val:.2f} mm < {warn_wall:g} mm ({mat_grp}) "
                        f"op {len(warn_faces)} vlak(ken) — kans op trilling/vervorming."
                    ),
                    measured_value_mm=round(worst_val, 3),
                    limit_value_mm=warn_wall,
                    face_indices=sorted(warn_faces.keys()),
                    location_xyz=worst_xyz,
                    suggestion="Beperk snedediepte en gebruik lichte nabewerking.",
                )
            )

    # ---------------------------------------------------------------------- #
    # 3. Tool Reach & Internal Corner Radius against data/tools.json
    # ---------------------------------------------------------------------- #
    reach_cfg = rules.get("tool_reach", {})
    max_ld_warn = float(reach_cfg.get("max_hole_depth_to_diameter_warning", 6.0))
    min_corner_r = float(reach_cfg.get("min_internal_corner_radius_mm", 1.5))

    avail_tools = [t for t in lib.tools if t.in_magazine and t.cuts(mat_grp)]
    drills = [t for t in avail_tools if t.tool_type == "drill"]
    endmills = [t for t in avail_tools if t.tool_type in ENDMILLS]

    for grp in inv.cylinder_groups:
        if not grp.is_internal:
            continue
        dia = grp.diameter_mm
        depth = grp.depth_mm or 0.0
        if depth <= 0.0:
            continue

        sample_xyz = grp.centers[0] if grp.centers else None
        # Check drills matching diameter, OR smaller endmills able to interpolate
        matching_drills = [t for t in drills if abs(t.diameter_mm - dia) <= max(DIA_TOL, 0.25)]
        capable_mills = [t for t in endmills if t.diameter_mm <= dia - 0.05]

        max_drill_reach = max((t.flute_length_mm for t in matching_drills), default=0.0)
        max_mill_reach = max((t.flute_length_mm for t in capable_mills), default=0.0)
        best_reach = max(max_drill_reach, max_mill_reach)

        # Too small radius fillet vs small hole
        if dia < 2.0 * min_corner_r - 1e-6 and not matching_drills:
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("IR"),
                    category="internal_radius",
                    severity="WARNING",
                    message=f"Kleine interne radius R{dia / 2:.2f} mm (< R{min_corner_r:g} mm) in vlakken {grp.face_indices}.",
                    measured_value_mm=round(dia / 2, 3),
                    limit_value_mm=min_corner_r,
                    face_indices=list(grp.face_indices),
                    location_xyz=sample_xyz,
                    suggestion=f"Vergroot binnenradius naar minstens R{min_corner_r:g} mm of voeg kleine frees/boor toe.",
                )
            )

        if depth > best_reach + 1e-6:
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("TR"),
                    category="tool_reach",
                    severity="ERROR",
                    message=(
                        f"Gereedschapsbereik ontoereikend voor {grp.count}x Ø{dia:g} mm (diepte {depth:.1f} mm, "
                        f"max. snijlengte in tools.json: {best_reach:.1f} mm)."
                    ),
                    measured_value_mm=round(depth, 3),
                    limit_value_mm=round(best_reach, 3),
                    face_indices=list(grp.face_indices),
                    location_xyz=sample_xyz,
                    suggestion=f"Voeg boor of frees <= Ø{dia:g} mm met snijlengte >= {depth:.1f} mm toe aan tools.json.",
                )
            )
        elif dia > 0 and (depth / dia) > max_ld_warn:
            findings.append(
                Dfm3DFinding(
                    finding_id=_next_fid("TR"),
                    category="tool_reach",
                    severity="WARNING",
                    message=(
                        f"Diepgatverhouding L/D = {depth / dia:.1f} (> {max_ld_warn:g}xD) bij {grp.count}x Ø{dia:g} mm "
                        f"(diepte {depth:.1f} mm)."
                    ),
                    measured_value_mm=round(depth, 3),
                    limit_value_mm=round(dia * max_ld_warn, 3),
                    face_indices=list(grp.face_indices),
                    location_xyz=sample_xyz,
                    suggestion="Gebruik spaanbrekend pikboren (CYCL DEF 205 / G83) en hogedrukkoeling.",
                )
            )

    err_count = sum(1 for f in findings if f.severity == "ERROR")
    warn_count = sum(1 for f in findings if f.severity == "WARNING")

    return Dfm3DReport(
        job_id=job_id,
        material=material or "Onbekend",
        recommended_axes=recommended_axes,
        requires_5_axis=requires_5_axis,
        rotational_hint=inv.rotational_hint,
        error_count=err_count,
        warning_count=warn_count,
        findings=findings,
    )
