"""Starter verification tests for v4.0 Dual-Input B-Rep matcher & Complexity Gatekeeper."""

import json
from pathlib import Path

from app.schemas.dual_input import (
    ComplexityVerdict,
    FaceBindingStatus,
    PdfAnnotationSet,
    PdfCallout,
    PdfCalloutKind,
    PdfVectorMetrics,
    StepCylinderGroup,
    StepFaceSummary,
    StepGeometryInventory,
)
from app.services.dual_input.brep_matcher import match_annotations_to_step, parse_metric_thread
from app.services.dual_input.complexity_gatekeeper import evaluate_pdf_complexity


def _wheel_hub_inventory() -> StepGeometryInventory:
    """Simulated automotive wheel hub STEP inventory:
    - Centerbore Ø66.6 mm (face 10)
    - 5x M14x1.5 bolt holes modeled at tap-drill Ø12.5 mm on PCD 112 mm (faces 20..24)
    - 2x identical Ø8.0 mm dowel holes at two separate Z levels (ambiguous test: faces 30..31 & 40..41)
    - Mounting flange plane (face 5, largest plane)
    """
    return StepGeometryInventory(
        bbox_min=(-240.0, -240.0, 0.0),
        bbox_max=(240.0, 240.0, 215.0),
        volume_mm3=4_200_000.0,
        surface_area_mm2=650_000.0,
        rotational_surface_ratio=0.62,
        rotational_hint=True,
        faces=[
            StepFaceSummary(
                face_index=5,
                surface_type="plane",
                area_mm2=14500.0,
                centroid=(0.0, 0.0, 0.0),
                normal=(0.0, 0.0, -1.0),
            ),
            StepFaceSummary(
                face_index=10,
                surface_type="cylinder",
                area_mm2=5200.0,
                centroid=(0.0, 0.0, 12.5),
                axis=(0.0, 0.0, 1.0),
                diameter_mm=66.6,
                is_internal=True,
            ),
        ],
        cylinder_groups=[
            StepCylinderGroup(
                group_id="cyl_centerbore",
                diameter_mm=66.6,
                is_internal=True,
                axis=(0.0, 0.0, 1.0),
                count=1,
                face_indices=[10],
                depth_mm=25.0,
            ),
            StepCylinderGroup(
                group_id="cyl_lug_5x112",
                diameter_mm=12.5,  # M14x1.5 tap drill diameter
                is_internal=True,
                axis=(0.0, 0.0, 1.0),
                count=5,
                face_indices=[20, 21, 22, 23, 24],
                depth_mm=22.0,
                is_bolt_circle=True,
                pcd_mm=112.0,
                pcd_center=(0.0, 0.0, 0.0),
            ),
            StepCylinderGroup(
                group_id="cyl_dowel_a",
                diameter_mm=8.0,
                is_internal=True,
                axis=(0.0, 0.0, 1.0),
                count=2,
                face_indices=[30, 31],
                depth_mm=12.0,
            ),
            StepCylinderGroup(
                group_id="cyl_dowel_b",
                diameter_mm=8.0,
                is_internal=True,
                axis=(0.0, 0.0, 1.0),
                count=2,
                face_indices=[40, 41],
                depth_mm=12.0,
            ),
        ],
    )


def test_parse_metric_thread_coarse_and_fine():
    assert parse_metric_thread("M8") == (8.0, 1.25, 6.75)
    assert parse_metric_thread("M14x1.5") == (14.0, 1.5, 12.5)
    assert parse_metric_thread("M10×1.25") == (10.0, 1.25, 8.75)


def test_dual_input_matcher_wheel_hub_exact_ambiguous_and_unmatched():
    inv = _wheel_hub_inventory()
    ann = PdfAnnotationSet(
        part_name="ForgedWheel_19x8.5J",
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
            PdfCallout(
                callout_id="c3",
                kind=PdfCalloutKind.HOLE_TOLERANCE,
                raw_text="2x Ø8 H7",
                count=2,
                nominal_mm=8.0,
                iso_fit="H7",
            ),
            PdfCallout(
                callout_id="c4",
                kind=PdfCalloutKind.THREAD,
                raw_text="4x M6",
                count=4,
                thread_spec="M6",
            ),
            PdfCallout(
                callout_id="c5",
                kind=PdfCalloutKind.SURFACE_ROUGHNESS,
                raw_text="Ra 1.6",
                roughness_ra=1.6,
            ),
        ],
    )

    result = match_annotations_to_step("job_wheel_1", inv, ann)
    by_id = {b.callout.callout_id: b for b in result.bindings}

    # c1: Centerbore Ø66.6 H7 auto-matched
    assert by_id["c1"].status == FaceBindingStatus.AUTO_MATCHED
    assert by_id["c1"].bound_face_indices == [10]

    # c2: 5x M14x1.5 on PCD 112 auto-matched via tap drill Ø12.5
    assert by_id["c2"].status == FaceBindingStatus.AUTO_MATCHED
    assert by_id["c2"].bound_face_indices == [20, 21, 22, 23, 24]

    # c3: 2x Ø8 H7 has TWO distinct groups -> MUST be AMBIGUOUS (never silently guess)
    assert by_id["c3"].status == FaceBindingStatus.AMBIGUOUS
    assert by_id["c3"].candidate_face_indices == [30, 31, 40, 41]

    # c4: 4x M6 does not exist in STEP -> UNMATCHED
    assert by_id["c4"].status == FaceBindingStatus.UNMATCHED

    # c5: Ra 1.6 proposes largest planar face (face 5) as AMBIGUOUS for 1-click confirmation
    assert by_id["c5"].status == FaceBindingStatus.AMBIGUOUS
    assert 5 in by_id["c5"].candidate_face_indices

    assert result.auto_matched_count == 2
    assert result.ambiguous_count == 2
    assert result.unmatched_count == 1


def test_complexity_gatekeeper_prismatic_vs_freeform_wheel():
    # Simple 2.5D mounting plate
    plate = PdfVectorMetrics(
        page_count=1,
        line_count=140,
        arc_circle_count=24,
        spline_bezier_count=2,
        section_view_count=1,
        extracted_text="MONTAGEPLAAT AL 6082-T6 ISO 2768-mK 4x M8",
    )
    rep_plate = evaluate_pdf_complexity(plate)
    assert rep_plate.verdict == ComplexityVerdict.PRISMATIC_OK

    # Organic forged car wheel drawing
    wheel = PdfVectorMetrics(
        page_count=2,
        line_count=120,
        arc_circle_count=40,
        spline_bezier_count=190,
        section_view_count=5,
        extracted_text="FORGED WHEEL 19x8.5J ETRTO PROFILE — 3D MODEL IS MASTER — 5x112 ET35",
    )
    rep_wheel = evaluate_pdf_complexity(wheel)
    assert rep_wheel.verdict == ComplexityVerdict.BLOCK_REQUIRES_STEP
    assert rep_wheel.spline_ratio > 0.5
