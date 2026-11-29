"""Deterministic build123d Turn-Mill Compiler & AP214/XCAF STEP Exporter (SPEC_V4_5 §4).

CRITICAL CONVENTIONS:
- Always calls `validate_revolve_profile()` FIRST before any OCCT / build123d operation.
- All `RevolveProfile` points are strictly in RADIUS `(r_mm, z_mm)` mapped 1:1 onto
  the XZ half-plane (`x_dir=(1,0,0), y_dir=(0,0,1)`) and revolved 360° around `Axis.Z`.
- Never invokes an LLM. 100% deterministic native B-Rep via build123d / OCCT.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.schemas.part_spec_v3 import (
    PartSpecV3,
    PolarPattern,
    ProfileValidationResult,
    ProfileVertex,
    StockType,
    TurnGroove,
    TurnThread,
    WrenchFlat,
)
from app.services.turn_mill.profile_validator import validate_revolve_profile

# Default RGB colors matching data/config/cam_colors.json palette (0..1 floats)
_FALLBACK_RGB: dict[str, tuple[float, float, float]] = {
    "body": (0.72, 0.76, 0.80),
    "tight_fit": (0.90, 0.15, 0.15),   # Red (ISO fit h6/g6/H7)
    "thread": (0.00, 0.40, 1.00),      # Blue (TurnThread & tapped polar holes)
    "fine_finish": (1.00, 0.65, 0.00), # Amber (Ra <= 1.6)
}


@dataclass
class TurnMillCompileResult:
    solid: Any  # build123d Solid / Part
    validation: ProfileValidationResult
    is_valid: bool
    solid_count: int
    volume_mm3: float
    bbox_min_mm: tuple[float, float, float]
    bbox_max_mm: tuple[float, float, float]
    measured_od_mm: float
    measured_length_mm: float
    warnings: list[str] = field(default_factory=list)
    colored_faces: dict[str, int] = field(default_factory=dict)


def _local_radius_at_z(vertices: list[ProfileVertex], z_mm: float) -> float:
    """Interpolate radial coordinate at axial position `z_mm` along an ordered vertex chain."""
    if not vertices:
        return 0.0
    for i in range(1, len(vertices)):
        z0, r0 = vertices[i - 1].z_mm, vertices[i - 1].r_mm
        z1, r1 = vertices[i].z_mm, vertices[i].r_mm
        lo, hi = min(z0, z1), max(z0, z1)
        if lo - 1e-4 <= z_mm <= hi + 1e-4:
            if abs(z1 - z0) < 1e-6:
                return min(r0, r1)
            t = (z_mm - z0) / (z1 - z0)
            return r0 + t * (r1 - r0)
    # Nearest vertex fallback
    best = min(vertices, key=lambda v: abs(v.z_mm - z_mm))
    return best.r_mm


def _build_rz_profile_face(spec: PartSpecV3, val: ProfileValidationResult, warnings: list[str]) -> Any:
    """Construct the closed 2D (R, Z) Face on the XZ plane (`X = r_mm`, `Y_2d = z_mm`)."""
    from build123d import BuildLine, BuildSketch, Line, Plane, RadiusArc, make_face

    profile = spec.revolve_profile
    assert profile is not None

    # Plane with x_dir=(1,0,0), y_dir=(0,0,1), normal=(0,-1,0) -> (r, z) maps 1:1 to (r, 0, z)
    rz_plane = Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, -1, 0))

    def _add_segment(p0: tuple[float, float], p1: tuple[float, float], v_end: ProfileVertex | None = None) -> None:
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 1e-6:
            return
        if (
            v_end is not None
            and v_end.segment_type in ("arc_cw", "arc_ccw")
            and v_end.arc_radius_mm is not None
        ):
            chord = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            rad = float(v_end.arc_radius_mm)
            if rad >= chord * 0.5 + 1e-4:
                signed_r = rad if v_end.segment_type == "arc_ccw" else -rad
                try:
                    RadiusArc(p0, p1, signed_r, short_sagitta=True)
                    return
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"RadiusArc fallback naar rechte lijn ({p0}->{p1}, R={rad}): {exc}")
        Line(p0, p1)

    od = profile.od_vertices
    id_v = profile.id_vertices

    with BuildSketch(rz_plane) as sk:
        with BuildLine():
            # 1. OD contour front -> back
            for i in range(1, len(od)):
                _add_segment((od[i - 1].r_mm, od[i - 1].z_mm), (od[i].r_mm, od[i].z_mm), od[i])

            if id_v:
                # 2. Back face OD[-1] -> ID[-1]
                _add_segment((od[-1].r_mm, od[-1].z_mm), (id_v[-1].r_mm, id_v[-1].z_mm))
                # 3. ID contour back -> front (reverse arc sense when traversing backward)
                for i in range(len(id_v) - 1, 0, -1):
                    v_orig = id_v[i]
                    rev_v = ProfileVertex(
                        r_mm=id_v[i - 1].r_mm,
                        z_mm=id_v[i - 1].z_mm,
                        segment_type=(
                            "arc_ccw"
                            if v_orig.segment_type == "arc_cw"
                            else "arc_cw"
                            if v_orig.segment_type == "arc_ccw"
                            else "line"
                        ),
                        arc_radius_mm=v_orig.arc_radius_mm,
                    )
                    _add_segment((id_v[i].r_mm, id_v[i].z_mm), (id_v[i - 1].r_mm, id_v[i - 1].z_mm), rev_v)
                # 4. Front face ID[0] -> OD[0]
                _add_segment((id_v[0].r_mm, id_v[0].z_mm), (od[0].r_mm, od[0].z_mm))
            else:
                # Solid part: close along Z-axis centerline R=0
                _add_segment((od[-1].r_mm, od[-1].z_mm), (0.0, od[-1].z_mm))
                _add_segment((0.0, od[-1].z_mm), (0.0, od[0].z_mm))
                _add_segment((0.0, od[0].z_mm), (od[0].r_mm, od[0].z_mm))
        make_face()

    return sk.sketch


def _apply_profile_edge_breaks(part: Any, vertices: list[ProfileVertex], warnings: list[str]) -> Any:
    """Apply vertex-annotated chamfers & fillets to revolved circular edges."""
    from build123d import GeomType, chamfer, fillet

    for v in vertices:
        if v.edge_break_kind == "none" or v.edge_break_mm <= 0.0:
            continue
        matching_edges = []
        for edge in part.edges():
            if edge.geom_type != GeomType.CIRCLE:
                continue
            c = edge.center()
            if abs(c.Z - v.z_mm) <= 0.08 and abs(edge.radius - v.r_mm) <= 0.08:
                matching_edges.append(edge)
        if not matching_edges:
            continue
        try:
            if v.edge_break_kind == "chamfer":
                part = chamfer(matching_edges, length=v.edge_break_mm)
            elif v.edge_break_kind == "fillet":
                part = fillet(matching_edges, radius=v.edge_break_mm)
        except Exception as exc:  # noqa: BLE001
            warnings.append(
                f"Edge break ({v.edge_break_kind} {v.edge_break_mm} mm bij R={v.r_mm}, Z={v.z_mm}) overgeslagen: {exc}"
            )
    return part


def _subtract_groove(part: Any, grv: TurnGroove, spec: PartSpecV3, val: ProfileValidationResult, warnings: list[str]) -> Any:
    from build123d import Axis, BuildLine, BuildSketch, Plane, Polyline, make_face, revolve

    profile = spec.revolve_profile
    assert profile is not None
    rz_plane = Plane(origin=(0, 0, 0), x_dir=(1, 0, 0), z_dir=(0, -1, 0))
    od_z_max = max(v.z_mm for v in profile.od_vertices)
    od_z_min = min(v.z_mm for v in profile.od_vertices)

    if grv.location == "od":
        r_surf = _local_radius_at_z(profile.od_vertices, grv.z_start_mm)
        r_in = max(0.5, r_surf - grv.depth_mm)
        r_out = r_surf + 0.05
        z_hi = grv.z_start_mm
        z_lo = grv.z_start_mm - grv.width_mm
        pts = [(r_in, z_lo), (r_out, z_lo), (r_out, z_hi), (r_in, z_hi)]
    elif grv.location == "id":
        if not profile.id_vertices:
            warnings.append(f"ID-groef '{grv.id}' overgeslagen: geen boring (id_vertices) gedefinieerd.")
            return part
        r_surf = _local_radius_at_z(profile.id_vertices, grv.z_start_mm)
        r_in = max(0.0, r_surf - 0.05)
        r_out = r_surf + grv.depth_mm
        z_hi = grv.z_start_mm
        z_lo = grv.z_start_mm - grv.width_mm
        pts = [(r_in, z_lo), (r_out, z_lo), (r_out, z_hi), (r_in, z_hi)]
    elif grv.location == "front_face":
        r_in = max(0.5, abs(grv.z_start_mm))
        r_out = r_in + grv.width_mm
        pts = [(r_in, od_z_max - grv.depth_mm), (r_out, od_z_max - grv.depth_mm), (r_out, od_z_max + 0.5), (r_in, od_z_max + 0.5)]
    else:  # back_face
        r_in = max(0.5, abs(grv.z_start_mm))
        r_out = r_in + grv.width_mm
        pts = [(r_in, od_z_min - 0.5), (r_out, od_z_min - 0.5), (r_out, od_z_min + grv.depth_mm), (r_in, od_z_min + grv.depth_mm)]

    with BuildSketch(rz_plane) as gsk:
        with BuildLine():
            Polyline(pts, close=True)
        make_face()
    cutter = revolve(gsk.sketch, axis=Axis.Z, revolution_arc=360)
    return part - cutter


def _subtract_polar_pattern(
    part: Any,
    pat: PolarPattern,
    spec: PartSpecV3,
    val: ProfileValidationResult,
    warnings: list[str],
) -> Any:
    from build123d import Align, BuildSketch, Cone, Cylinder, Location, Plane, SlotOverall, extrude

    bb = part.bounding_box()
    z_min, z_max = float(bb.min.Z), float(bb.max.Z)
    max_r = val.max_od_mm / 2.0
    feat = pat.feature

    if pat.span_angle_deg >= 359.99:
        angles = [pat.start_angle_deg + i * (360.0 / pat.count) for i in range(pat.count)]
    elif pat.count == 1:
        angles = [pat.start_angle_deg]
    else:
        angles = [pat.start_angle_deg + i * (pat.span_angle_deg / (pat.count - 1)) for i in range(pat.count)]

    if pat.orientation == "axial":
        assert pat.pcd_mm is not None
        r_pcd = pat.pcd_mm / 2.0
        for ang in angles:
            rad = math.radians(ang)
            cx = r_pcd * math.cos(rad)
            cy = r_pcd * math.sin(rad)

            if feat.through_all or feat.depth_mm is None:
                z_lo = z_min - 5.0
                z_hi = z_max + 5.0
                cut_h = z_hi - z_lo
                z_mid = (z_lo + z_hi) * 0.5
            elif pat.face == "back":
                z_lo = pat.z_mm - 0.5
                z_hi = pat.z_mm + float(feat.depth_mm)
                cut_h = z_hi - z_lo
                z_mid = (z_lo + z_hi) * 0.5
            else:  # front
                z_hi = pat.z_mm + 0.5
                z_lo = pat.z_mm - float(feat.depth_mm)
                cut_h = z_hi - z_lo
                z_mid = (z_lo + z_hi) * 0.5

            if feat.feature_type == "slot":
                slot_len = float(feat.slot_length_mm or feat.diameter_mm * 2.0)
                pl = Plane(origin=(cx, cy, z_lo), x_dir=(math.cos(rad), math.sin(rad), 0), z_dir=(0, 0, 1))
                with BuildSketch(pl) as ssk:
                    SlotOverall(slot_len, feat.diameter_mm)
                cutter = extrude(ssk.sketch, amount=cut_h)
                part = part - cutter
            else:
                cyl = Location((cx, cy, z_mid)) * Cylinder(
                    radius=feat.diameter_mm / 2.0,
                    height=cut_h,
                    align=(Align.CENTER, Align.CENTER, Align.CENTER),
                )
                part = part - cyl

                if feat.counterbore_diameter_mm and feat.counterbore_depth_mm:
                    cb_h = feat.counterbore_depth_mm + 0.5
                    cb_z = (pat.z_mm + 0.5 - cb_h / 2.0) if pat.face != "back" else (pat.z_mm - 0.5 + cb_h / 2.0)
                    cb = Location((cx, cy, cb_z)) * Cylinder(
                        radius=feat.counterbore_diameter_mm / 2.0,
                        height=cb_h,
                        align=(Align.CENTER, Align.CENTER, Align.CENTER),
                    )
                    part = part - cb

                if feat.countersink_angle_deg and feat.countersink_angle_deg < 179.0:
                    half_ang = math.radians(feat.countersink_angle_deg / 2.0)
                    r_bot = feat.diameter_mm / 2.0
                    r_top = r_bot * 1.45
                    cs_h = (r_top - r_bot) / max(math.tan(half_ang), 0.1)
                    if pat.face != "back":
                        csk = Location((cx, cy, pat.z_mm - cs_h / 2.0)) * Cone(
                            bottom_radius=r_bot, top_radius=r_top, height=cs_h, align=(Align.CENTER, Align.CENTER, Align.CENTER)
                        )
                    else:
                        csk = Location((cx, cy, pat.z_mm + cs_h / 2.0)) * Cone(
                            bottom_radius=r_top, top_radius=r_bot, height=cs_h, align=(Align.CENTER, Align.CENTER, Align.CENTER)
                        )
                    part = part - csk
    else:
        # Radial cross-holes drilled inward from OD at Z = pat.z_mm
        profile = spec.revolve_profile
        r_surf = _local_radius_at_z(profile.od_vertices, pat.z_mm) if profile else max_r
        for ang in angles:
            rad = math.radians(ang)
            nx, ny = math.cos(rad), math.sin(rad)
            if feat.through_all or feat.depth_mm is None:
                r_start = max_r + 5.0
                r_end = -(max_r + 5.0)
            else:
                r_start = r_surf + 2.0
                r_end = max(0.0, r_surf - float(feat.depth_mm))
            cut_len = r_start - r_end
            r_mid = (r_start + r_end) * 0.5
            # Plane normal points radially outward along (nx, ny, 0)
            pl = Plane(origin=(nx * r_mid, ny * r_mid, pat.z_mm), x_dir=(0, 0, 1), z_dir=(nx, ny, 0))
            with BuildSketch(pl) as rsk:
                from build123d import Circle

                Circle(feat.diameter_mm / 2.0)
            cutter = extrude(rsk.sketch, amount=cut_len / 2.0, both=True)
            part = part - cutter

    return part


def _subtract_wrench_flat(part: Any, wf: WrenchFlat, val: ProfileValidationResult) -> Any:
    """Cut 2 parallel flats (`two_flats`) or 6 hexagonal flats (`hex`) at `across_flats_mm / 2`."""
    from build123d import Align, Box, Location

    sw_half = wf.across_flats_mm / 2.0
    max_r = val.max_od_mm / 2.0
    if sw_half >= max_r + 1e-4:
        return part

    z_lo = min(wf.z_start_mm, wf.z_end_mm)
    z_hi = max(wf.z_start_mm, wf.z_end_mm)
    h = z_hi - z_lo
    if h <= 1e-4:
        return part
    z_mid = (z_lo + z_hi) * 0.5

    cut_thick = max_r + 20.0
    cut_wide = 2.0 * max_r + 40.0
    angles = (
        [wf.angle_offset_deg, wf.angle_offset_deg + 180.0]
        if wf.kind == "two_flats"
        else [wf.angle_offset_deg + k * 60.0 for k in range(6)]
    )

    for deg in angles:
        rad = math.radians(deg)
        dist = sw_half + cut_thick * 0.5
        loc = Location((dist * math.cos(rad), dist * math.sin(rad), z_mid), (0, 0, deg))
        box = loc * Box(cut_thick, cut_wide, h, align=(Align.CENTER, Align.CENTER, Align.CENTER))
        part = part - box
    return part


def _classify_turn_mill_faces(
    solid: Any,
    spec: PartSpecV3,
) -> dict[int, str]:
    """Deterministically tag B-Rep face indices (TopExp_Explorer order) with CAM color categories."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.GeomAbs import GeomAbs_Cylinder
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    profile = spec.revolve_profile
    fit_radii: list[tuple[float, float | None, float | None]] = []
    fine_radii: list[float] = []
    if profile:
        for chain in (profile.od_vertices, profile.id_vertices):
            for idx, v in enumerate(chain):
                z_lo = min(v.z_mm, chain[idx - 1].z_mm) if idx > 0 else v.z_mm
                z_hi = max(v.z_mm, chain[idx - 1].z_mm) if idx > 0 else v.z_mm
                if v.iso_fit:
                    fit_radii.append((v.r_mm, z_lo if idx > 0 else None, z_hi if idx > 0 else None))
                if v.roughness_ra is not None and v.roughness_ra <= 1.6:
                    fine_radii.append(v.r_mm)

    thread_zones = [
        (t.nominal_diameter_mm / 2.0, min(t.z_start_mm, t.z_end_mm), max(t.z_start_mm, t.z_end_mm), t.pitch_mm)
        for t in spec.turn_threads
    ]
    polar_threads = [
        (pat.pcd_mm / 2.0, pat.feature.diameter_mm / 2.0)
        for pat in spec.polar_patterns
        if pat.orientation == "axial" and pat.pcd_mm and pat.feature.thread_spec
    ]
    polar_fits = [
        (pat.pcd_mm / 2.0, pat.feature.diameter_mm / 2.0)
        for pat in spec.polar_patterns
        if pat.orientation == "axial" and pat.pcd_mm and pat.feature.iso_fit
    ]

    tags: dict[int, str] = {}
    ex = TopExp_Explorer(solid.wrapped, TopAbs_FACE)
    idx = 0
    while ex.More():
        face = TopoDS.Face(ex.Current())
        ad = BRepAdaptor_Surface(face, True)
        if ad.GetType() == GeomAbs_Cylinder:
            cyl = ad.Cylinder()
            r = float(cyl.Radius())
            loc = cyl.Axis().Location()
            ax = cyl.Axis().Direction()
            radial_dist_from_z = math.hypot(float(loc.X()), float(loc.Y()))
            on_spindle = abs(float(ax.Z())) > 0.99 and radial_dist_from_z < 0.2

            bbox = Bnd_Box()
            BRepBndLib.Add_s(face, bbox)
            bmin, bmax = bbox.CornerMin(), bbox.CornerMax()
            fz0, fz1 = float(bmin.Z()), float(bmax.Z())

            cat: str | None = None
            if on_spindle:
                # 1. TurnThread (Blue)
                for tr_r, tz0, tz1, pitch in thread_zones:
                    if abs(r - tr_r) <= max(0.5, pitch * 0.8) and fz1 >= tz0 - 0.5 and fz0 <= tz1 + 0.5:
                        cat = "thread"
                        break
                # 2. ISO fit journal/bore (Red)
                if cat is None:
                    for fr, fz_lo, fz_hi in fit_radii:
                        if abs(r - fr) <= 0.15:
                            if fz_lo is None or (fz1 >= fz_lo - 0.5 and fz0 <= fz_hi + 0.5):
                                cat = "tight_fit"
                                break
                # 3. Fine roughness (Amber)
                if cat is None and any(abs(r - fr) <= 0.15 for fr in fine_radii):
                    cat = "fine_finish"
            else:
                # Polar pattern threaded or tight-fit holes
                for pcd_r, hole_r in polar_threads:
                    if abs(r - hole_r) <= 0.15 and abs(radial_dist_from_z - pcd_r) <= 0.25:
                        cat = "thread"
                        break
                if cat is None:
                    for pcd_r, hole_r in polar_fits:
                        if abs(r - hole_r) <= 0.15 and abs(radial_dist_from_z - pcd_r) <= 0.25:
                            cat = "tight_fit"
                            break

            if cat:
                tags[idx] = cat

        idx += 1
        ex.Next()

    return tags


def export_turn_mill_step(
    solid: Any,
    spec: PartSpecV3,
    out_step: Path,
    *,
    settings: Settings | None = None,
    schema: str = "AP214",
) -> dict[str, int]:
    """Export compiled Turn-Mill solid to AP214/AP242 STEP with XCAF face colors."""
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.Interface import Interface_Static
    from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
    from OCP.STEPCAFControl import STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_AsIs
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

    s = settings or get_settings()
    rgb_map = dict(_FALLBACK_RGB)
    try:
        from app.services.step_xcaf_exporter import load_palette

        pal = load_palette(s)
        for k, col in pal.colors.items():
            rgb_map[k] = col.unit
    except Exception:  # noqa: BLE001
        pass

    face_tags = _classify_turn_mill_faces(solid, spec)

    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    top_label = shape_tool.AddShape(solid.wrapped, False)
    TDataStd_Name.Set_s(top_label, TCollection_ExtendedString(spec.part_name or "TurnMillPart"))
    body_rgb = rgb_map["body"]
    color_tool.SetColor(top_label, Quantity_Color(*body_rgb, Quantity_TOC_RGB), XCAFDoc_ColorGen)

    counts: dict[str, int] = {}
    ex = TopExp_Explorer(solid.wrapped, TopAbs_FACE)
    idx = 0
    while ex.More():
        cat = face_tags.get(idx)
        if cat:
            rgb = rgb_map.get(cat, _FALLBACK_RGB["tight_fit"])
            sub_lbl = shape_tool.AddSubShape(top_label, ex.Current())
            color_tool.SetColor(sub_lbl, Quantity_Color(*rgb, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
            counts[cat] = counts.get(cat, 0) + 1
        idx += 1
        ex.Next()

    out_step.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_step.with_suffix(".step.tmp")
    Interface_Static.SetCVal_s("write.step.schema", schema)
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    writer = STEPCAFControl_Writer()
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    writer.Transfer(doc, STEPControl_AsIs)
    status = writer.Write(str(tmp))
    if status != IFSelect_RetDone:
        raise RuntimeError(f"STEPCAFControl_Writer failed with status {status}")
    tmp.replace(out_step)
    return counts


def compile_turn_mill(
    spec: PartSpecV3,
    *,
    out_step: Path | None = None,
    out_glb: Path | None = None,
    settings: Settings | None = None,
) -> TurnMillCompileResult:
    """Compile a rotational `PartSpecV3` into a watertight B-Rep solid (+ optional STEP & GLB)."""
    from build123d import Axis, revolve

    if spec.stock.stock_type == StockType.BLOCK and spec.revolve_profile is None:
        raise ValueError("compile_turn_mill vereist een rotatie-onderdeel (stock_type != 'block' of revolve_profile).")
    if spec.revolve_profile is None:
        raise ValueError("revolve_profile ontbreekt in PartSpecV3.")

    # HARD CONSTRAINT #5: Profile Validator ALWAYS runs first!
    val = validate_revolve_profile(spec.revolve_profile)
    if not val.is_valid:
        raise ValueError("Ongeldig RevolveProfile: " + "; ".join(val.errors))

    warnings = list(val.warnings)

    # 1. Base revolve around Axis.Z
    profile_face = _build_rz_profile_face(spec, val, warnings)
    part = revolve(profile_face, axis=Axis.Z, revolution_arc=360)

    # 1b. Apply local chamfers/fillets on OD & ID vertices
    part = _apply_profile_edge_breaks(part, spec.revolve_profile.od_vertices, warnings)
    if spec.revolve_profile.id_vertices:
        part = _apply_profile_edge_breaks(part, spec.revolve_profile.id_vertices, warnings)

    # 2. Turn grooves
    for grv in spec.turn_grooves:
        part = _subtract_groove(part, grv, spec, val, warnings)

    # 3. Polar patterns (axial & radial)
    for pat in spec.polar_patterns:
        part = _subtract_polar_pattern(part, pat, spec, val, warnings)

    # 4. Wrench flats & hex
    for wf in spec.wrench_flats:
        part = _subtract_wrench_flat(part, wf, val)

    solids = part.solids()
    solid = solids[0] if len(solids) == 1 else part
    bb = part.bounding_box()
    dx = float(bb.max.X - bb.min.X)
    dy = float(bb.max.Y - bb.min.Y)
    dz = float(bb.max.Z - bb.min.Z)
    measured_od = round(max(dx, dy), 4)
    measured_len = round(dz, 4)

    colored_faces: dict[str, int] = {}
    if out_step is not None:
        s = settings or get_settings()
        colored_faces = export_turn_mill_step(
            solid,
            spec,
            out_step,
            settings=s,
            schema=s.step_schema,
        )

    if out_glb is not None:
        from app.services.verifier import export_glb

        out_glb.parent.mkdir(parents=True, exist_ok=True)
        export_glb(solid, out_glb)

    return TurnMillCompileResult(
        solid=solid,
        validation=val,
        is_valid=bool(part.is_valid),
        solid_count=len(solids),
        volume_mm3=round(float(part.volume), 3),
        bbox_min_mm=(round(float(bb.min.X), 4), round(float(bb.min.Y), 4), round(float(bb.min.Z), 4)),
        bbox_max_mm=(round(float(bb.max.X), 4), round(float(bb.max.Y), 4), round(float(bb.max.Z), 4)),
        measured_od_mm=measured_od,
        measured_length_mm=measured_len,
        warnings=warnings,
        colored_faces=colored_faces,
    )
