"""STEP B-Rep Inspector & Face-Indexed GLB Exporter (SPEC_V4_0 §3).

Assigns a stable ``face_index: 0..N-1`` in the exact traversal order of
``TopExp_Explorer(shape, TopAbs_FACE)`` (first encounter for each unique TShape),
extracts cylindrical features (supporting both tap-drill and nominal diameters),
detects bolt circles (PCD), computes rotational symmetry hints, and exports a
per-face selectable ``preview_faces.glb`` + ``face_map.json``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from app.schemas.dual_input import (
    StepCylinderGroup,
    StepFaceSummary,
    StepGeometryInventory,
)


def _canonical_axis(vec: np.ndarray) -> tuple[float, float, float]:
    n = np.linalg.norm(vec)
    if n < 1e-9:
        return (0.0, 0.0, 1.0)
    u = vec / n
    for comp in u:
        if abs(comp) > 1e-5:
            if comp < 0:
                u = -u
            break
    return (round(float(u[0]), 6), round(float(u[1]), 6), round(float(u[2]), 6))


def _line_point_distance(p: np.ndarray, line_origin: np.ndarray, line_dir: np.ndarray) -> float:
    diff = p - line_origin
    perp = diff - float(np.dot(diff, line_dir)) * line_dir
    return float(np.linalg.norm(perp))


def _orthonormal_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    a = axis / max(float(np.linalg.norm(axis)), 1e-12)
    ref = np.array([1.0, 0.0, 0.0]) if abs(a[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(a, ref)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(a, u)
    v /= max(float(np.linalg.norm(v)), 1e-12)
    return u, v


def _fit_bolt_circle(
    centers: list[tuple[float, float, float]],
    axis: tuple[float, float, float],
    max_radial_err_mm: float = 0.10,
) -> tuple[bool, float | None, tuple[float, float, float] | None]:
    """Fit a circle perpendicular to ``axis`` across >= 3 hole centers."""
    if len(centers) < 3:
        return False, None, None

    ax = np.array(axis, dtype=float)
    ax /= max(float(np.linalg.norm(ax)), 1e-12)
    u, v = _orthonormal_basis(ax)
    pts3 = np.array(centers, dtype=float)
    mean_pt = pts3.mean(axis=0)

    rel = pts3 - mean_pt
    x = rel @ u
    y = rel @ v
    b = x * x + y * y
    A = np.column_stack([2.0 * x, 2.0 * y, np.ones_like(x)])

    try:
        sol, _, rank, _ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return False, None, None
    if rank < 3:
        return False, None, None

    cx, cy, c_val = float(sol[0]), float(sol[1]), float(sol[2])
    r2 = cx * cx + cy * cy + c_val
    if r2 <= 1.0:
        return False, None, None
    r = math.sqrt(r2)
    radii = np.hypot(x - cx, y - cy)
    max_err = float(np.max(np.abs(radii - r)))
    if max_err > max_radial_err_mm:
        return False, None, None

    center3 = mean_pt + cx * u + cy * v
    return (
        True,
        round(2.0 * r, 3),
        (round(float(center3[0]), 3), round(float(center3[1]), 3), round(float(center3[2]), 3)),
    )


def load_step_shape(step_path: Path):
    """Load a STEP file as a build123d Shape."""
    from build123d import import_step

    return import_step(str(step_path))


def iter_indexed_faces(ocp_shape) -> list[Any]:
    """Return unique ``TopoDS_Face`` list in exact ``TopExp_Explorer`` order."""
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    faces: list[Any] = []
    ex = TopExp_Explorer(ocp_shape, TopAbs_FACE)
    while ex.More():
        f = TopoDS.Face(ex.Current())
        # Avoid duplicate entries on shared compound edges while preserving first-seen order
        if not any(existing.IsSame(f) for existing in faces):
            faces.append(f)
        ex.Next()
    return faces


@dataclass
class _CylFaceMeta:
    face_index: int
    diameter_mm: float
    is_internal: bool
    axis: tuple[float, float, float]
    axis_origin: np.ndarray
    center: np.ndarray
    t_min: float
    t_max: float
    area_mm2: float


@dataclass
class _LogicalHole:
    diameter_mm: float
    is_internal: bool
    axis: tuple[float, float, float]
    axis_origin: np.ndarray
    face_indices: list[int] = field(default_factory=list)
    t_min: float = 0.0
    t_max: float = 0.0
    center: tuple[float, float, float] = (0.0, 0.0, 0.0)


def inspect_step_geometry(step_path: Path) -> StepGeometryInventory:
    """Inspect a B-Rep STEP file into ``StepGeometryInventory``."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepLProp import BRepLProp_SLProps
    from OCP.GeomAbs import (
        GeomAbs_BezierSurface,
        GeomAbs_BSplineSurface,
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Plane,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    shape = load_step_shape(step_path)
    ocp_shape = shape.wrapped

    is_valid = bool(BRepCheck_Analyzer(ocp_shape).IsValid())
    solids_count = 0
    ex_s = TopExp_Explorer(ocp_shape, TopAbs_SOLID)
    while ex_s.More():
        solids_count += 1
        ex_s.Next()

    vprops = GProp_GProps()
    BRepGProp.VolumeProperties_s(ocp_shape, vprops)
    volume_mm3 = max(0.0, float(vprops.Mass()))

    sprops = GProp_GProps()
    BRepGProp.SurfaceProperties_s(ocp_shape, sprops)
    total_area = max(0.0, float(sprops.Mass()))

    bbox = Bnd_Box()
    BRepBndLib.Add_s(ocp_shape, bbox)
    cmin, cmax = bbox.CornerMin(), bbox.CornerMax()
    xmin, ymin, zmin = cmin.X(), cmin.Y(), cmin.Z()
    xmax, ymax, zmax = cmax.X(), cmax.Y(), cmax.Z()

    ocp_faces = iter_indexed_faces(ocp_shape)
    face_summaries: list[StepFaceSummary] = []
    cyl_metas: list[_CylFaceMeta] = []

    # Track surface area per canonical axis for rotational symmetry detection
    rot_axis_areas: dict[tuple[float, float, float], float] = {}

    for idx, face in enumerate(ocp_faces):
        fprops = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, fprops)
        area = max(0.0, float(fprops.Mass()))
        cog = fprops.CentreOfMass()
        centroid = (round(float(cog.X()), 4), round(float(cog.Y()), 4), round(float(cog.Z()), 4))

        fbox = Bnd_Box()
        BRepBndLib.Add_s(face, fbox)
        fcmin, fcmax = fbox.CornerMin(), fbox.CornerMax()
        fx0, fy0, fz0 = fcmin.X(), fcmin.Y(), fcmin.Z()
        fx1, fy1, fz1 = fcmax.X(), fcmax.Y(), fcmax.Z()

        ad = BRepAdaptor_Surface(face)
        stype = ad.GetType()

        surf_name = "other"
        normal_tup: tuple[float, float, float] | None = None
        axis_tup: tuple[float, float, float] | None = None
        diameter_mm: float | None = None
        is_internal: bool | None = None

        u_mid = 0.5 * (ad.FirstUParameter() + ad.LastUParameter())
        v_mid = 0.5 * (ad.FirstVParameter() + ad.LastVParameter())
        slp = BRepLProp_SLProps(ad, u_mid, v_mid, 1, 1e-6)
        outward_vec: np.ndarray | None = None
        surf_pt: np.ndarray | None = None
        if slp.IsNormalDefined():
            n_dir = slp.Normal()
            nv = np.array([n_dir.X(), n_dir.Y(), n_dir.Z()], dtype=float)
            if face.Orientation() == TopAbs_REVERSED:
                nv = -nv
            n_len = float(np.linalg.norm(nv))
            if n_len > 1e-9:
                outward_vec = nv / n_len
                normal_tup = (round(float(outward_vec[0]), 6), round(float(outward_vec[1]), 6), round(float(outward_vec[2]), 6))
            p_val = slp.Value()
            surf_pt = np.array([p_val.X(), p_val.Y(), p_val.Z()], dtype=float)

        if stype == GeomAbs_Plane:
            surf_name = "plane"
            if outward_vec is None:
                p_ax = ad.Plane().Axis().Direction()
                pv = np.array([p_ax.X(), p_ax.Y(), p_ax.Z()], dtype=float)
                if face.Orientation() == TopAbs_REVERSED:
                    pv = -pv
                normal_tup = (round(float(pv[0]), 6), round(float(pv[1]), 6), round(float(pv[2]), 6))

        elif stype == GeomAbs_Cylinder:
            surf_name = "cylinder"
            cyl = ad.Cylinder()
            ax = cyl.Axis()
            loc = np.array([ax.Location().X(), ax.Location().Y(), ax.Location().Z()], dtype=float)
            ax_dir = np.array([ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z()], dtype=float)
            ax_dir /= max(float(np.linalg.norm(ax_dir)), 1e-12)
            axis_tup = _canonical_axis(ax_dir)
            can_ax = np.array(axis_tup, dtype=float)
            diameter_mm = round(2.0 * float(cyl.Radius()), 4)

            if outward_vec is not None and surf_pt is not None:
                diff = surf_pt - loc
                radial = diff - float(np.dot(diff, ax_dir)) * ax_dir
                is_internal = bool(np.dot(outward_vec, radial) < 0.0)
            else:
                is_internal = bool(face.Orientation() == TopAbs_REVERSED)

            # Axial span along canonical axis (using bounding-box corners)
            corners = np.array([
                [cx, cy, cz]
                for cx in (fx0, fx1)
                for cy in (fy0, fy1)
                for cz in (fz0, fz1)
            ], dtype=float)
            proj = corners @ can_ax
            # Refine using cog projection when box corners inflate slightly on non-axis-aligned faces
            t_min, t_max = float(np.min(proj)), float(np.max(proj))

            cyl_metas.append(
                _CylFaceMeta(
                    face_index=idx,
                    diameter_mm=diameter_mm,
                    is_internal=is_internal,
                    axis=axis_tup,
                    axis_origin=loc,
                    center=np.array(centroid, dtype=float),
                    t_min=t_min,
                    t_max=t_max,
                    area_mm2=area,
                )
            )
            rot_axis_areas[axis_tup] = rot_axis_areas.get(axis_tup, 0.0) + area

        elif stype == GeomAbs_Cone:
            surf_name = "cone"
            ax = ad.Cone().Axis().Direction()
            ca = _canonical_axis(np.array([ax.X(), ax.Y(), ax.Z()], dtype=float))
            axis_tup = ca
            rot_axis_areas[ca] = rot_axis_areas.get(ca, 0.0) + area

        elif stype == GeomAbs_Torus:
            surf_name = "torus"
            ax = ad.Torus().Axis().Direction()
            ca = _canonical_axis(np.array([ax.X(), ax.Y(), ax.Z()], dtype=float))
            axis_tup = ca
            rot_axis_areas[ca] = rot_axis_areas.get(ca, 0.0) + area

        elif stype == GeomAbs_Sphere:
            surf_name = "sphere"
        elif stype in (GeomAbs_BSplineSurface, GeomAbs_BezierSurface):
            surf_name = "bspline"

        face_summaries.append(
            StepFaceSummary(
                face_index=idx,
                surface_type=surf_name,  # type: ignore[arg-type]
                area_mm2=round(area, 4),
                centroid=centroid,
                normal=normal_tup,
                axis=axis_tup,
                diameter_mm=diameter_mm,
                is_internal=is_internal,
                z_min=round(float(fz0), 4),
                z_max=round(float(fz1), 4),
            )
        )

    # 1. Merge split faces belonging to the exact same physical cylinder
    logical_holes: list[_LogicalHole] = []
    for cm in cyl_metas:
        can_ax = np.array(cm.axis, dtype=float)
        merged = False
        for lh in logical_holes:
            if lh.is_internal != cm.is_internal:
                continue
            if abs(lh.diameter_mm - cm.diameter_mm) > 0.05:
                continue
            if abs(float(np.dot(np.array(lh.axis), can_ax))) < 0.998:
                continue
            if _line_point_distance(cm.axis_origin, lh.axis_origin, can_ax) > 0.08:
                continue
            # Overlapping or touching along axis
            if cm.t_max >= lh.t_min - 0.15 and cm.t_min <= lh.t_max + 0.15:
                lh.face_indices.append(cm.face_index)
                lh.t_min = min(lh.t_min, cm.t_min)
                lh.t_max = max(lh.t_max, cm.t_max)
                # Update center on axis
                t_mid = 0.5 * (lh.t_min + lh.t_max)
                perp = lh.axis_origin - float(np.dot(lh.axis_origin, can_ax)) * can_ax
                pt_mid = perp + t_mid * can_ax
                lh.center = (round(float(pt_mid[0]), 4), round(float(pt_mid[1]), 4), round(float(pt_mid[2]), 4))
                merged = True
                break
        if not merged:
            t_mid = 0.5 * (cm.t_min + cm.t_max)
            perp = cm.axis_origin - float(np.dot(cm.axis_origin, can_ax)) * can_ax
            pt_mid = perp + t_mid * can_ax
            logical_holes.append(
                _LogicalHole(
                    diameter_mm=cm.diameter_mm,
                    is_internal=cm.is_internal,
                    axis=cm.axis,
                    axis_origin=cm.axis_origin,
                    face_indices=[cm.face_index],
                    t_min=cm.t_min,
                    t_max=cm.t_max,
                    center=(round(float(pt_mid[0]), 4), round(float(pt_mid[1]), 4), round(float(pt_mid[2]), 4)),
                )
            )

    # 2. Group logical cylinders by (is_internal, diameter ±0.05mm, axis ±1°, axial span ±0.15mm)
    grouped: list[list[_LogicalHole]] = []
    for lh in logical_holes:
        can_ax = np.array(lh.axis, dtype=float)
        placed = False
        for grp in grouped:
            rep = grp[0]
            if rep.is_internal != lh.is_internal:
                continue
            if abs(rep.diameter_mm - lh.diameter_mm) > 0.05:
                continue
            if abs(float(np.dot(np.array(rep.axis), can_ax))) < math.cos(math.radians(1.0)):
                continue
            if abs(rep.t_min - lh.t_min) > 0.15 or abs(rep.t_max - lh.t_max) > 0.15:
                continue
            grp.append(lh)
            placed = True
            break
        if not placed:
            grouped.append([lh])

    cylinder_groups: list[StepCylinderGroup] = []
    for g_idx, grp in enumerate(grouped, 1):
        rep = grp[0]
        avg_dia = round(sum(h.diameter_mm for h in grp) / len(grp), 4)
        all_faces = sorted({fi for h in grp for fi in h.face_indices})
        centers = [h.center for h in grp]
        depth_mm = round(max(0.0, rep.t_max - rep.t_min), 3)
        is_pcd, pcd_mm, pcd_center = _fit_bolt_circle(centers, rep.axis)
        cylinder_groups.append(
            StepCylinderGroup(
                group_id=f"cyl_{g_idx}_{'hole' if rep.is_internal else 'shaft'}_{avg_dia:g}",
                diameter_mm=avg_dia,
                is_internal=rep.is_internal,
                axis=rep.axis,
                count=len(grp),
                face_indices=all_faces,
                centers=centers,
                depth_mm=depth_mm if depth_mm > 0 else None,
                is_bolt_circle=is_pcd,
                pcd_mm=pcd_mm,
                pcd_center=pcd_center,
            )
        )

    dominant_rot_area = max(rot_axis_areas.values(), default=0.0)
    rot_ratio = round(min(1.0, dominant_rot_area / total_area), 4) if total_area > 1e-6 else 0.0

    return StepGeometryInventory(
        is_valid_solid=is_valid,
        solid_count=solids_count,
        bbox_min=(round(float(xmin), 4), round(float(ymin), 4), round(float(zmin), 4)),
        bbox_max=(round(float(xmax), 4), round(float(ymax), 4), round(float(zmax), 4)),
        volume_mm3=round(volume_mm3, 3),
        surface_area_mm2=round(total_area, 3),
        rotational_surface_ratio=rot_ratio,
        rotational_hint=rot_ratio > 0.45,
        faces=face_summaries,
        cylinder_groups=cylinder_groups,
    )


def export_face_indexed_glb(
    step_path: Path,
    out_glb: Path,
    out_face_map: Path,
    inventory: StepGeometryInventory | None = None,
    linear_deflection: float = 0.04,
) -> tuple[Path, Path]:
    """Tessellate each B-Rep face into a named glTF sub-mesh ``face_<idx>`` + ``face_map.json``.

    Applies the same Z-up -> Y-up transform as ``verifier.export_glb`` so
    ``StepFaceBinder.tsx`` & ``Step3DViewer.tsx`` render identically.
    """
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_REVERSED
    from OCP.TopLoc import TopLoc_Location

    shape = load_step_shape(step_path)
    ocp_shape = shape.wrapped
    diag = shape.bounding_box().diagonal
    tol = max(linear_deflection, diag / 2500.0)
    BRepMesh_IncrementalMesh(ocp_shape, tol, False, 0.25, True)

    ocp_faces = iter_indexed_faces(ocp_shape)
    scene = trimesh.Scene()
    y_up_mat = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)

    inv_faces = {f.face_index: f.model_dump(mode="json") for f in inventory.faces} if inventory else {}
    face_map: dict[str, Any] = {}

    for idx, face in enumerate(ocp_faces):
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
            tris[ti - 1] = (n1 - 1, n3 - 1, n2 - 1) if rev else (n1 - 1, n2 - 1, n3 - 1)

        m = trimesh.Trimesh(vertices=verts, faces=tris, process=False)
        m.merge_vertices()
        m.apply_transform(y_up_mat)
        _ = m.vertex_normals
        node_name = f"face_{idx}"
        scene.add_geometry(m, node_name=node_name, geom_name=node_name)
        meta = inv_faces.get(idx, {"face_index": idx})
        face_map[node_name] = {**meta, "triangle_count": int(n_tris)}

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    glb_bytes = trimesh.exchange.gltf.export_glb(scene, include_normals=True)
    tmp_glb = out_glb.with_suffix(".glb.tmp")
    tmp_glb.write_bytes(glb_bytes)
    tmp_glb.replace(out_glb)

    out_face_map.parent.mkdir(parents=True, exist_ok=True)
    tmp_map = out_face_map.with_suffix(".json.tmp")
    tmp_map.write_text(
        json.dumps({"face_count": len(ocp_faces), "faces": face_map}, indent=1),
        encoding="utf-8",
    )
    tmp_map.replace(out_face_map)
    return out_glb, out_face_map
