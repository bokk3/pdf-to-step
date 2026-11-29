"""Shared deterministic B-Rep validation, XCAF AP214 coloring & GLB export helpers for v5.0 families."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from app.schemas.dual_input import StepGeometryInventory
from app.services.dual_input.step_inspector import (
    export_face_indexed_glb,
    inspect_step_geometry,
    iter_indexed_faces,
)

# Workshop RGB palette (0..1 sRGB floats matching v2.5/v4.0/v4.5)
FAMILY_XCAF_RGB: dict[str, tuple[float, float, float]] = {
    "body": (0.74, 0.78, 0.82),
    "tight_fit": (0.90, 0.15, 0.15),   # Red: H7 bore, centerbore, g6/h6 pilot spigot
    "thread": (0.05, 0.42, 0.96),      # Blue: tapped bolt circles
    "fine_finish": (0.96, 0.72, 0.10), # Amber: sealing / seating surfaces
}


@dataclass
class SolidGateMetrics:
    solid: Any
    is_valid: bool
    solid_count: int
    volume_mm3: float
    bbox_mm: tuple[float, float, float]
    bbox_min_mm: tuple[float, float, float]
    bbox_max_mm: tuple[float, float, float]


def validate_watertight_solid(shape: Any) -> SolidGateMetrics:
    """Enforce SPEC_V5_0 Watertight B-Rep Gate: `part.is_valid == True` and `len(part.solids()) == 1`."""
    solids = list(shape.solids()) if hasattr(shape, "solids") else []
    solid_count = len(solids)
    if solid_count != 1:
        raise ValueError(
            f"Watertight B-Rep gate mislukt: verwacht exact 1 solid, maar kreeg {solid_count} solid(s)."
        )
    solid = solids[0]
    is_valid = bool(getattr(solid, "is_valid", False))
    vol = float(getattr(solid, "volume", 0.0))
    if not is_valid or vol <= 0.0:
        raise ValueError(
            f"Watertight B-Rep gate mislukt: solid is_valid={is_valid}, volume={vol:.3f} mm^3."
        )
    bb = solid.bounding_box()
    bmin = (round(float(bb.min.X), 3), round(float(bb.min.Y), 3), round(float(bb.min.Z), 3))
    bmax = (round(float(bb.max.X), 3), round(float(bb.max.Y), 3), round(float(bb.max.Z), 3))
    dims = (
        round(bmax[0] - bmin[0], 3),
        round(bmax[1] - bmin[1], 3),
        round(bmax[2] - bmin[2], 3),
    )
    return SolidGateMetrics(
        solid=solid,
        is_valid=True,
        solid_count=1,
        volume_mm3=round(vol, 2),
        bbox_mm=dims,
        bbox_min_mm=bmin,
        bbox_max_mm=bmax,
    )


def export_solid_with_xcaf_colors(
    solid: Any,
    out_step: Path,
    *,
    part_name: str,
    face_classifier: Callable[[Any], str | None],
    schema: str = "AP214",
) -> dict[str, int]:
    """Export a single watertight `build123d` solid to AP214/AP242 STEP with semantic XCAF face colors.

    ``face_classifier(ocp_face)`` returns a key from ``FAMILY_XCAF_RGB`` (e.g. ``"tight_fit"`` or ``"thread"``)
    or ``None`` for default body shading.
    """
    from OCP.IFSelect import IFSelect_ReturnStatus
    from OCP.Interface import Interface_Static
    from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
    from OCP.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_Controller, STEPControl_StepModelType
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool
    from OCP.XSControl import XSControl_WorkSession

    out_step.parent.mkdir(parents=True, exist_ok=True)
    ocp_shape = solid.wrapped

    STEPControl_Controller.Init_s()
    STEPCAFControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.schema", schema)
    Interface_Static.SetIVal_s("write.step.unit", 0)  # millimetres

    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app = XCAFApp_Application.GetApplication_s()
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
    app.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    root_label = shape_tool.AddShape(ocp_shape, False)
    TDataStd_Name.Set_s(root_label, TCollection_ExtendedString((part_name or "family_part")[:64]))

    body_rgb = FAMILY_XCAF_RGB["body"]
    color_tool.SetColor(
        root_label,
        Quantity_Color(body_rgb[0], body_rgb[1], body_rgb[2], Quantity_TypeOfColor.Quantity_TOC_sRGB),
        XCAFDoc_ColorType.XCAFDoc_ColorGen,
    )

    counts: dict[str, int] = {}
    for ocp_face in iter_indexed_faces(ocp_shape):
        cat = face_classifier(ocp_face)
        if not cat or cat not in FAMILY_XCAF_RGB:
            continue
        rgb = FAMILY_XCAF_RGB[cat]
        sub = shape_tool.AddSubShape(root_label, ocp_face)
        if not sub.IsNull():
            color_tool.SetColor(
                sub,
                Quantity_Color(rgb[0], rgb[1], rgb[2], Quantity_TypeOfColor.Quantity_TOC_sRGB),
                XCAFDoc_ColorType.XCAFDoc_ColorSurf,
            )
            counts[cat] = counts.get(cat, 0) + 1

    ws = XSControl_WorkSession()
    writer = STEPCAFControl_Writer(ws, False)
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs)
    status = writer.Write(str(out_step))
    if status != IFSelect_ReturnStatus.IFSelect_RetDone or not out_step.is_file():
        # Clean fallback via build123d native exporter
        from build123d import export_step

        export_step(solid, str(out_step))

    return counts


def face_cylinder_info(ocp_face: Any) -> tuple[float, tuple[float, float, float], tuple[float, float, float]] | None:
    """Return `(radius_mm, axis_origin, axis_dir)` if `ocp_face` is a cylindrical surface, else `None`."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder

    surf = BRepAdaptor_Surface(ocp_face, True)
    if surf.GetType() != GeomAbs_Cylinder:
        return None
    cyl = surf.Cylinder()
    ax = cyl.Axis()
    loc = ax.Location()
    d = ax.Direction()
    return (
        float(cyl.Radius()),
        (float(loc.X()), float(loc.Y()), float(loc.Z())),
        (float(d.X()), float(d.Y()), float(d.Z())),
    )


def export_family_artifacts(
    solid: Any,
    output_dir: Path,
    *,
    part_name: str,
    face_classifier: Callable[[Any], str | None],
    linear_deflection: float = 0.25,
) -> tuple[Path, Path, dict[str, int], StepGeometryInventory | None]:
    """Export `model.step` (with XCAF colors), `preview.glb` (face-indexed), and `StepGeometryInventory`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    step_path = output_dir / "model.step"
    glb_path = output_dir / "preview.glb"
    face_map_path = output_dir / "face_map.json"

    colored_counts = export_solid_with_xcaf_colors(
        solid,
        step_path,
        part_name=part_name,
        face_classifier=face_classifier,
    )

    inv: StepGeometryInventory | None = None
    try:
        inv = inspect_step_geometry(step_path)
    except Exception:  # noqa: BLE001
        inv = None

    # Export face-indexed GLB so StepFaceBinder & v4.8 5-axis overlays work out-of-the-box
    export_face_indexed_glb(
        step_path,
        glb_path,
        face_map_path,
        inventory=inv,
        linear_deflection=linear_deflection,
    )

    return step_path, glb_path, colored_counts, inv


def is_z_coaxial(origin: tuple[float, float, float], axis_dir: tuple[float, float, float], tol_mm: float = 0.2) -> bool:
    return abs(axis_dir[2]) > 0.99 and math.hypot(origin[0], origin[1]) <= tol_mm
