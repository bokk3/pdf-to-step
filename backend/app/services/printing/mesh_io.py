"""Mesh I/O for 3D printing: B-Rep STEP tessellation, STL/3MF import, repair, orientation, and GLB/STL/3MF export."""

from __future__ import annotations

import io
import math
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import trimesh

from app.schemas.printing import MeshResolution, MeshStats

# Matches glb_scene.py: Z-up CAD/Print frame -> glTF Y-up frame
Y_UP = np.array([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]], dtype=float)

# (linear_deflection_mm, angular_deflection_rad)
RESOLUTION_PRESETS: dict[MeshResolution, tuple[float, float]] = {
    "draft": (0.05, math.radians(15.0)),
    "standard": (0.02, math.radians(10.0)),
    "fine": (0.005, math.radians(5.0)),
}

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>
"""

_RELS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>
"""


def euler_xyz_matrix(rx_deg: float, ry_deg: float, rz_deg: float) -> np.ndarray:
    """Intrinsic/extrinsic XYZ rotation matrix (degrees) for print bed orientation."""
    rx, ry, rz = math.radians(rx_deg), math.radians(ry_deg), math.radians(rz_deg)
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0, 0], [0, cx, -sx, 0], [0, sx, cx, 0], [0, 0, 0, 1]], dtype=float)
    Ry = np.array([[cy, 0, sy, 0], [0, 1, 0, 0], [-sy, 0, cy, 0], [0, 0, 0, 1]], dtype=float)
    Rz = np.array([[cz, -sz, 0, 0], [sz, cz, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], dtype=float)
    return Rz @ Ry @ Rx


def orient_and_ground_mesh(mesh: trimesh.Trimesh, rotation_xyz_deg: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> trimesh.Trimesh:
    """Return a rotated copy grounded on the print bed (z_min == 0, x_min == 0, y_min == 0)."""
    m = mesh.copy()
    rx, ry, rz = rotation_xyz_deg
    if abs(rx) > 1e-6 or abs(ry) > 1e-6 or abs(rz) > 1e-6:
        m.apply_transform(euler_xyz_matrix(rx, ry, rz))
    if len(m.vertices):
        bmin = m.bounds[0]
        m.apply_translation([-float(bmin[0]), -float(bmin[1]), -float(bmin[2])])
    return m


def _read_threemf_pure(data: bytes) -> trimesh.Trimesh:
    """Zero-dependency OPC 3MF reader (works even when trimesh optional lxml/networkx are absent)."""
    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        model_names = [n for n in zf.namelist() if n.lower().endswith(".model")]
        if not model_names:
            raise ValueError("3MF-archief bevat geen .model bestand")
        # Prefer 3D/3dmodel.model when present
        model_names.sort(key=lambda n: (0 if n.lower().endswith("3dmodel.model") else 1, len(n)))
        all_meshes: list[trimesh.Trimesh] = []
        unit_scale_map = {"micron": 0.001, "millimeter": 1.0, "centimeter": 10.0, "inch": 25.4, "foot": 304.8, "meter": 1000.0}
        for name in model_names:
            root = ET.fromstring(zf.read(name))
            unit = (root.attrib.get("unit") or "millimeter").lower()
            scale = unit_scale_map.get(unit, 1.0)
            obj_meshes: dict[str, trimesh.Trimesh] = {}
            for elem in root.iter():
                if elem.tag.endswith("}object") or elem.tag == "object":
                    oid = elem.attrib.get("id", "")
                    verts: list[list[float]] = []
                    faces: list[list[int]] = []
                    for sub in elem.iter():
                        tag = sub.tag.split("}")[-1]
                        if tag == "vertex":
                            verts.append([
                                float(sub.attrib["x"]) * scale,
                                float(sub.attrib["y"]) * scale,
                                float(sub.attrib["z"]) * scale,
                            ])
                        elif tag == "triangle":
                            faces.append([
                                int(sub.attrib["v1"]),
                                int(sub.attrib["v2"]),
                                int(sub.attrib["v3"]),
                            ])
                    if verts and faces:
                        obj_meshes[oid] = trimesh.Trimesh(
                            vertices=np.asarray(verts, dtype=np.float64),
                            faces=np.asarray(faces, dtype=np.int64),
                            process=True,
                        )
            # Apply <build><item objectid="..." transform="..."/> transforms if present
            built: list[trimesh.Trimesh] = []
            for elem in root.iter():
                if elem.tag.split("}")[-1] == "item":
                    oid = elem.attrib.get("objectid", "")
                    if oid in obj_meshes:
                        cm = obj_meshes[oid].copy()
                        tf = elem.attrib.get("transform")
                        if tf:
                            vals = [float(x) for x in tf.split()]
                            if len(vals) == 12:
                                # 3MF 3x4 affine row-vector matrix: m00 m01 m02 m10 m11 m12 m20 m21 m22 m30 m31 m32
                                mat = np.eye(4, dtype=float)
                                mat[0, :3] = [vals[0], vals[3], vals[6]]
                                mat[1, :3] = [vals[1], vals[4], vals[7]]
                                mat[2, :3] = [vals[2], vals[5], vals[8]]
                                mat[:3, 3] = [vals[9] * scale, vals[10] * scale, vals[11] * scale]
                                cm.apply_transform(mat)
                        built.append(cm)
            if built:
                all_meshes.extend(built)
            elif obj_meshes:
                all_meshes.extend(obj_meshes.values())
        if not all_meshes:
            raise ValueError("3MF bevat geen 3D-driehoeken")
        return all_meshes[0] if len(all_meshes) == 1 else trimesh.util.concatenate(all_meshes)


def load_mesh_bytes(data: bytes, filename: str) -> trimesh.Trimesh:
    """Load an uploaded .stl or .3mf into a single Trimesh."""
    ext = Path(filename).suffix.lower()
    if ext == ".3mf":
        try:
            loaded = trimesh.load(io.BytesIO(data), file_type="3mf", force="mesh")
            if isinstance(loaded, trimesh.Trimesh) and len(loaded.faces) > 0:
                return loaded
        except Exception:  # noqa: BLE001
            pass
        return _read_threemf_pure(data)

    if ext == ".stl":
        loaded = trimesh.load(io.BytesIO(data), file_type="stl", force="mesh")
        if isinstance(loaded, trimesh.Scene):
            meshes = [g for g in loaded.geometry.values() if isinstance(g, trimesh.Trimesh) and len(g.faces)]
            if not meshes:
                raise ValueError("STL bevat geen driehoeken")
            loaded = trimesh.util.concatenate(meshes)
        if not isinstance(loaded, trimesh.Trimesh) or len(loaded.faces) == 0:
            raise ValueError("STL bevat geen geldige mesh")
        return loaded

    raise ValueError(f"Niet-ondersteund meshformaat: {ext or filename} (verwacht .stl of .3mf)")


def tessellate_step_to_mesh(step_path: Path, resolution: MeshResolution = "standard") -> trimesh.Trimesh:
    """Tessellate an analytic B-Rep STEP into a clean watertight Trimesh (mm, Z-up)."""
    from build123d import import_step

    shape = import_step(str(step_path))
    lin_tol, ang_tol = RESOLUTION_PRESETS.get(resolution, RESOLUTION_PRESETS["standard"])
    bb = shape.bounding_box()
    diag = math.hypot(bb.size.X, bb.size.Y, bb.size.Z)
    tol = max(lin_tol, diag / 10000.0) if resolution != "fine" else lin_tol

    # Tessellate whole solid/compound at once so adjacent faces share exact seam vertices -> watertight STL!
    verts, tris = shape.tessellate(tol, ang_tol)
    if not tris:
        raise ValueError("STEP leverde geen driehoeken op bij tessellatie")
    mesh = trimesh.Trimesh(
        vertices=np.asarray([[p.X, p.Y, p.Z] for p in verts], dtype=np.float64),
        faces=np.asarray(tris, dtype=np.int64),
        process=True,
    )
    mesh.merge_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    if not mesh.is_winding_consistent:
        trimesh.repair.fix_winding(mesh)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()
    return mesh


def inspect_mesh_stats(mesh: trimesh.Trimesh) -> MeshStats:
    """Compute core mesh health and physical statistics."""
    extents = mesh.extents if len(mesh.vertices) else np.zeros(3)
    vol_cm3 = abs(float(mesh.volume)) / 1000.0 if (len(mesh.faces) and mesh.is_volume) else abs(float(mesh.volume)) / 1000.0
    area_cm2 = float(mesh.area) / 100.0 if len(mesh.faces) else 0.0
    # Count open boundary edges (edges belonging to only 1 face)
    open_edges = 0
    if len(mesh.faces):
        try:
            edges = mesh.edges_sorted
            _, counts = np.unique(edges, axis=0, return_counts=True)
            open_edges = int(np.sum(counts == 1))
        except Exception:  # noqa: BLE001
            open_edges = 0
    return MeshStats(
        triangles=int(len(mesh.faces)),
        vertices=int(len(mesh.vertices)),
        watertight=bool(mesh.is_watertight),
        is_volume=bool(mesh.is_volume),
        volume_cm3=round(vol_cm3, 3),
        surface_area_cm2=round(area_cm2, 2),
        bbox_mm=(round(float(extents[0]), 3), round(float(extents[1]), 3), round(float(extents[2]), 3)),
        open_boundary_edges=open_edges,
    )


def repair_mesh(
    mesh: trimesh.Trimesh,
    *,
    fill_holes: bool = True,
    fix_normals: bool = True,
    scale_factor: float = 1.0,
) -> tuple[trimesh.Trimesh, list[str]]:
    """Apply deterministic mesh cleanup (dedup, fill holes, winding/normals, optional rescale)."""
    m = mesh.copy()
    notes: list[str] = []
    if abs(scale_factor - 1.0) > 1e-6:
        m.apply_scale(scale_factor)
        notes.append(f"Geschaald met factor {scale_factor:g}")
    before_faces = len(m.faces)
    m.merge_vertices()
    m.update_faces(m.unique_faces())
    m.update_faces(m.nondegenerate_faces())
    m.remove_unreferenced_vertices()
    if len(m.faces) != before_faces:
        notes.append(f"{before_faces - len(m.faces)} dubbele/gedegenereerde driehoeken verwijderd")
    if fill_holes and not m.is_watertight:
        trimesh.repair.fill_holes(m)
        notes.append("Open gaatjes gevuld" if m.is_watertight else "Gedeeltelijk hersteld (nog open randen aanwezig)")
    if fix_normals:
        trimesh.repair.fix_winding(m)
        trimesh.repair.fix_normals(m)
        if m.is_watertight and m.volume < 0:
            m.invert()
            notes.append("Omgekeerde normalen gecorrigeerd")
    if not notes:
        notes.append("Mesh was al schoon en waterdicht")
    return m, notes


def export_binary_stl(mesh: trimesh.Trimesh, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = trimesh.exchange.stl.export_stl(mesh)
    path.write_bytes(raw)
    return len(raw)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def export_threemf(
    mesh: trimesh.Trimesh,
    path: Path,
    *,
    part_name: str = "chamfer_part",
    metadata: dict[str, str] | None = None,
) -> int:
    """Write a PrusaSlicer/OrcaSlicer-compliant 3MF Core 1.2.3 archive (unit=millimeter)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)

    meta_lines = ['  <metadata name="Application">Chamfer</metadata>']
    if metadata:
        for k, v in metadata.items():
            meta_lines.append(f'  <metadata name="{_xml_escape(str(k))}">{_xml_escape(str(v))}</metadata>')

    v_lines = [f'          <vertex x="{x:.5f}" y="{y:.5f}" z="{z:.5f}"/>' for x, y, z in verts]
    t_lines = [f'          <triangle v1="{int(a)}" v2="{int(b)}" v3="{int(c)}"/>' for a, b, c in faces]

    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" '
        'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">\n'
        + "\n".join(meta_lines)
        + "\n  <resources>\n"
        + f'    <object id="1" name="{_xml_escape(part_name)}" type="model">\n'
        + "      <mesh>\n        <vertices>\n"
        + "\n".join(v_lines)
        + "\n        </vertices>\n        <triangles>\n"
        + "\n".join(t_lines)
        + "\n        </triangles>\n      </mesh>\n    </object>\n  </resources>\n"
        + '  <build>\n    <item objectid="1"/>\n  </build>\n</model>\n'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("3D/3dmodel.model", model_xml.encode("utf-8"))
    raw = buf.getvalue()
    path.write_bytes(raw)
    return len(raw)


def export_mesh_glb(
    mesh: trimesh.Trimesh,
    path: Path,
    *,
    face_rgba: np.ndarray | None = None,
    base_rgb: tuple[int, int, int] = (203, 213, 225),
) -> Path:
    """Export a Trimesh to glTF-binary (Y-up) for Step3DViewer, optionally with per-face RGBA heatmap colors."""
    from trimesh.visual.material import PBRMaterial

    path.parent.mkdir(parents=True, exist_ok=True)
    if face_rgba is not None and len(face_rgba) == len(mesh.faces):
        # Unshare vertices so each face carries crisp flat heatmap color without bleeding across sharp edges
        unshared_verts = mesh.vertices[mesh.faces.reshape(-1)]
        unshared_faces = np.arange(len(unshared_verts), dtype=np.int64).reshape(-1, 3)
        vert_colors = np.repeat(face_rgba.astype(np.uint8), 3, axis=0)
        vis_mesh = trimesh.Trimesh(vertices=unshared_verts, faces=unshared_faces, process=False)
        vis_mesh.apply_transform(Y_UP)
        vis_mesh.visual = trimesh.visual.ColorVisuals(mesh=vis_mesh, vertex_colors=vert_colors)
        _ = vis_mesh.vertex_normals
        scene = trimesh.Scene()
        scene.add_geometry(vis_mesh, node_name="overhang_heatmap", geom_name="overhang_heatmap")
    else:
        vis_mesh = mesh.copy()
        vis_mesh.apply_transform(Y_UP)
        mat = PBRMaterial(
            name="part",
            baseColorFactor=[base_rgb[0] / 255.0, base_rgb[1] / 255.0, base_rgb[2] / 255.0, 1.0],
            metallicFactor=0.1,
            roughnessFactor=0.55,
            doubleSided=True,
        )
        vis_mesh.visual = trimesh.visual.TextureVisuals(material=mat)
        _ = vis_mesh.vertex_normals
        scene = trimesh.Scene()
        scene.add_geometry(vis_mesh, node_name="part", geom_name="part")

    path.write_bytes(trimesh.exchange.gltf.export_glb(scene, include_normals=True))
    return path


def resolve_job_mesh(job_dir: Path, version: int | None, resolution: MeshResolution = "standard") -> tuple[trimesh.Trimesh, str]:
    """Resolve the active 3D mesh for any job (B-Rep STEP or uploaded STL/3MF mesh)."""
    vdir = job_dir / "versions" / f"v{version}" if version else None

    # 1) B-Rep STEP takes precedence when present (exact analytic geometry -> fresh tessellation)
    step_candidates: list[Path] = []
    if vdir:
        step_candidates.append(vdir / "model.step")
    step_candidates.extend([
        job_dir / "dual_input" / "annotated_model.step",
        job_dir / "original.step",
    ])
    for sp in step_candidates:
        if sp.is_file():
            return tessellate_step_to_mesh(sp, resolution=resolution), f"step:{sp.name}"

    # 2) Mesh-native jobs (STL / 3MF upload or repaired mesh version)
    mesh_candidates: list[Path] = []
    if vdir:
        mesh_candidates.extend([vdir / "model.stl", vdir / "model.3mf"])
    mesh_candidates.extend([
        job_dir / "original.stl",
        job_dir / "original.3mf",
    ])
    for mp in mesh_candidates:
        if mp.is_file():
            return load_mesh_bytes(mp.read_bytes(), mp.name), f"mesh:{mp.name}"

    raise FileNotFoundError("Geen 3D-model (STEP, STL of 3MF) gevonden voor deze job")
