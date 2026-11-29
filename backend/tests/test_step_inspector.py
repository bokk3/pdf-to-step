"""v4.0 Agent 25: STEP B-Rep Inspector, PCD detection, face-indexed GLB & XCAF annotator tests."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from build123d import Align, Cylinder, Locations, Pos, export_step

from app.schemas.dual_input import PdfAnnotationSet, PdfCallout, PdfCalloutKind
from app.services.dual_input.brep_matcher import match_annotations_to_step
from app.services.dual_input.step_inspector import export_face_indexed_glb, inspect_step_geometry
from app.services.dual_input.xcaf_annotator import export_annotated_step
from app.services.step_xcaf_exporter import read_step_colors


def build_wheel_hub_step(out_step: Path) -> Path:
    """Build a synthetic wheel-hub STEP: Ø160 flange + Ø84 spigot barrel, Ø66.6 centerbore, 5x Ø12.5 on PCD 112."""
    part = Cylinder(radius=80.0, height=22.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part += Pos(0.0, 0.0, 22.0) * Cylinder(radius=42.0, height=45.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    part -= Cylinder(radius=33.3, height=67.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    pts = [
        (56.0 * math.cos(2 * math.pi * k / 5), 56.0 * math.sin(2 * math.pi * k / 5))
        for k in range(5)
    ]
    with Locations(pts):
        part -= Cylinder(radius=6.25, height=22.0, align=(Align.CENTER, Align.CENTER, Align.MIN))
    out_step.parent.mkdir(parents=True, exist_ok=True)
    export_step(part, str(out_step))
    return out_step


def test_step_inspector_detects_centerbore_pcd_and_rotational_hint(tmp_path: Path):
    step_path = build_wheel_hub_step(tmp_path / "wheel_hub.step")
    inv = inspect_step_geometry(step_path)

    assert inv.is_valid_solid is True
    assert inv.solid_count == 1
    assert inv.rotational_hint is True
    assert inv.rotational_surface_ratio > 0.45
    assert len(inv.faces) >= 8

    # Must detect Ø66.6 centerbore & 5x Ø12.5 PCD 112 bolt circle
    bore = next(g for g in inv.cylinder_groups if g.is_internal and abs(g.diameter_mm - 66.6) <= 0.1)
    assert bore.count == 1

    lugs = next(g for g in inv.cylinder_groups if g.is_internal and abs(g.diameter_mm - 12.5) <= 0.1)
    assert lugs.count == 5
    assert lugs.is_bolt_circle is True
    assert lugs.pcd_mm == pytest.approx(112.0, abs=0.15)


def test_export_face_indexed_glb_and_xcaf_annotator(tmp_path: Path, settings):
    step_path = build_wheel_hub_step(tmp_path / "wheel_hub.step")
    inv = inspect_step_geometry(step_path)

    glb_path = tmp_path / "preview_faces.glb"
    fmap_path = tmp_path / "face_map.json"
    export_face_indexed_glb(step_path, glb_path, fmap_path, inv)

    assert glb_path.is_file() and glb_path.stat().st_size > 100
    fmap = json.loads(fmap_path.read_text(encoding="utf-8"))
    assert fmap["face_count"] == len(inv.faces)
    assert "face_0" in fmap["faces"]

    # Match annotations and export AP214 XCAF colored STEP
    ann = PdfAnnotationSet(
        part_name="WheelHub",
        material="AlSi1MgMn (6061-T6)",
        callouts=[
            PdfCallout(
                callout_id="c1",
                kind=PdfCalloutKind.HOLE_TOLERANCE,
                raw_text="Ø66.6 H7",
                count=1,
                nominal_mm=66.6,
                iso_fit="H7",
            ),
            PdfCallout(
                callout_id="c2",
                kind=PdfCalloutKind.THREAD,
                raw_text="5x M14x1.5 PCD 112",
                count=5,
                thread_spec="M14x1.5",
                pcd_mm=112.0,
            ),
        ],
    )
    res = match_annotations_to_step("j_hub", inv, ann)
    assert res.auto_matched_count == 2

    out_xcaf = tmp_path / "annotated_model.step"
    counts = export_annotated_step(step_path, res.bindings, out_xcaf, settings=settings)
    assert counts.get("hole_tolerance", 0) >= 1
    assert counts.get("thread", 0) >= 5

    # Read back XCAF surface colors with STEPCAFControl_Reader
    solids, colors = read_step_colors(out_xcaf)
    assert solids == 1
    # Must contain both red (hole_tolerance) and blue (thread)
    assert any(r > 200 and g < 60 for r, g, b in colors)
    assert any(b > 200 and r < 60 for r, g, b in colors)
