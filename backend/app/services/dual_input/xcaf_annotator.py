"""XCAF AP214/AP242 Color Annotator for External Client STEPs (SPEC_V4_0 §6.1).

Loads the uploaded client STEP as B-Rep without re-modeling, attaches semantic
workshop colors from ``data/dfm_3d_rules.json`` directly to confirmed/matched
``TopoDS_Face`` sub-shape labels via ``XCAFDoc_ColorTool``, and writes
``annotated_model.step``.

Supports both tap-drill core diameters and nominal major diameters seamlessly
because colors are attached by the verified ``bound_face_indices``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from app.config import Settings
from app.schemas.dual_input import FaceAnnotationBinding, FaceBindingStatus, PdfCalloutKind
from app.services.dual_input.step_inspector import iter_indexed_faces, load_step_shape
from app.services.shop_config import DEFAULTS_DIR

RULES_FILE = "dfm_3d_rules.json"

# Color assignment precedence when multiple bindings touch the same face
CATEGORY_PRIORITY: tuple[str, ...] = (
    "thread",
    "hole_tolerance",
    "linear_tolerance",
    "gdt",
    "surface_roughness",
    "datum",
)


def load_dfm_3d_rules(settings: Settings) -> dict[str, Any]:
    """Load ``data/dfm_3d_rules.json``, seeding from ``app/defaults/`` if absent."""
    candidates = [
        settings.data_dir / RULES_FILE,
        settings.data_dir / "config" / RULES_FILE,
    ]
    for path in candidates:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))

    target = settings.data_dir / RULES_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    default_src = DEFAULTS_DIR / RULES_FILE
    if default_src.is_file():
        shutil.copyfile(default_src, target)
        return json.loads(target.read_text(encoding="utf-8"))
    return {}


def _binding_category(binding: FaceAnnotationBinding) -> str:
    kind = binding.callout.kind
    if kind == PdfCalloutKind.THREAD:
        return "thread"
    if kind == PdfCalloutKind.HOLE_TOLERANCE:
        return "hole_tolerance"
    if kind == PdfCalloutKind.LINEAR_TOLERANCE:
        return "linear_tolerance"
    if kind == PdfCalloutKind.SURFACE_ROUGHNESS:
        return "surface_roughness"
    if kind == PdfCalloutKind.GDT:
        return "gdt"
    return "datum"


def export_annotated_step(
    step_path: Path,
    bindings: list[FaceAnnotationBinding],
    out_step: Path,
    *,
    settings: Settings | None = None,
    rules: dict[str, Any] | None = None,
    schema: str = "AP214",
    part_name: str = "annotated_part",
) -> dict[str, int]:
    """Write ``annotated_model.step`` preserving client B-Rep and adding XCAF face colors."""
    from OCP.IFSelect import IFSelect_ReturnStatus
    from OCP.Interface import Interface_Static
    from OCP.Message import Message, Message_Gravity
    from OCP.Quantity import Quantity_Color, Quantity_TypeOfColor
    from OCP.STEPCAFControl import STEPCAFControl_Controller, STEPCAFControl_Writer
    from OCP.STEPControl import STEPControl_Controller, STEPControl_StepModelType
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDocStd import TDocStd_Document
    from OCP.XCAFApp import XCAFApp_Application
    from OCP.XCAFDoc import XCAFDoc_ColorType, XCAFDoc_DocumentTool
    from OCP.XSControl import XSControl_WorkSession

    if rules is None:
        if settings is not None:
            rules = load_dfm_3d_rules(settings)
        else:
            default_src = DEFAULTS_DIR / RULES_FILE
            rules = json.loads(default_src.read_text(encoding="utf-8")) if default_src.is_file() else {}

    color_map = rules.get("xcaf_color_map_rgb") or {
        "thread": [0.10, 0.45, 0.95],
        "hole_tolerance": [0.90, 0.15, 0.15],
        "linear_tolerance": [0.90, 0.15, 0.15],
        "surface_roughness": [0.95, 0.80, 0.10],
        "gdt": [0.65, 0.25, 0.85],
        "datum": [0.15, 0.72, 0.35],
    }

    shape = load_step_shape(step_path)
    ocp_shape = shape.wrapped
    faces = iter_indexed_faces(ocp_shape)

    # Resolve highest-priority category per face_index
    prio_rank = {cat: idx for idx, cat in enumerate(CATEGORY_PRIORITY)}
    face_cat: dict[int, str] = {}
    for b in bindings:
        if b.status not in (FaceBindingStatus.AUTO_MATCHED, FaceBindingStatus.USER_CONFIRMED):
            continue
        if not b.bound_face_indices:
            continue
        cat = _binding_category(b)
        rank = prio_rank.get(cat, 99)
        for fi in b.bound_face_indices:
            if 0 <= fi < len(faces):
                prev = face_cat.get(fi)
                if prev is None or rank < prio_rank.get(prev, 99):
                    face_cat[fi] = cat

    out_step.parent.mkdir(parents=True, exist_ok=True)
    Interface_Static.SetCVal_s("write.step.schema", schema)
    Interface_Static.SetIVal_s("write.step.unit", 0)  # preserve mm

    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app = XCAFApp_Application.GetApplication_s()
    app.NewDocument(TCollection_ExtendedString("MDTV-XCAF"), doc)
    app.InitDocument(doc)
    XCAFDoc_DocumentTool.SetLengthUnit_s(doc, 0.001)  # millimetres

    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    color_tool = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())

    root_label = shape_tool.AddShape(ocp_shape, False)
    TDataStd_Name.Set_s(root_label, TCollection_ExtendedString(part_name[:64] or "part"))

    counts: dict[str, int] = {}
    for fi, cat in sorted(face_cat.items()):
        rgb_vals = color_map.get(cat, [0.5, 0.5, 0.5])
        qcol = Quantity_Color(
            float(rgb_vals[0]),
            float(rgb_vals[1]),
            float(rgb_vals[2]),
            Quantity_TypeOfColor.Quantity_TOC_sRGB,
        )
        sub_label = shape_tool.AddSubShape(root_label, faces[fi])
        if not sub_label.IsNull():
            color_tool.SetColor(sub_label, qcol, XCAFDoc_ColorType.XCAFDoc_ColorSurf)
            counts[cat] = counts.get(cat, 0) + 1

    shape_tool.UpdateAssemblies()
    for printer in Message.DefaultMessenger_s().Printers():
        printer.SetTraceLevel(Message_Gravity.Message_Fail)

    STEPCAFControl_Controller.Init_s()
    STEPControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.schema", schema)
    Interface_Static.SetIVal_s("write.surfacecurve.mode", 1)

    writer = STEPCAFControl_Writer(XSControl_WorkSession(), False)
    writer.SetColorMode(True)
    writer.SetNameMode(True)
    writer.Transfer(doc, STEPControl_StepModelType.STEPControl_AsIs)

    tmp_step = out_step.with_suffix(".step.tmp")
    if writer.Write(str(tmp_step)) != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise RuntimeError(f"XCAF STEP export mislukt: {out_step}")
    tmp_step.replace(out_step)
    return counts
