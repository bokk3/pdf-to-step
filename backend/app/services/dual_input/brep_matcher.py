"""Deterministic B-Rep Feature Matcher (v4.0).

Maps `PdfAnnotationSet` callouts onto `StepGeometryInventory` faces without
silent guessing:
- Exact 1:1 match -> `AUTO_MATCHED`
- Multiple plausible groups/faces -> `AMBIGUOUS` (exposing candidate face_indices)
- No geometric match -> `UNMATCHED`

Crucial real-world CNC detail:
Customer STEPs model threaded holes EITHER at tap-drill core diameter
(e.g. Ø12.5 mm for M14x1.5, Ø6.8 mm for M8) OR at nominal major diameter
(Ø14.0 mm / Ø8.0 mm). Both are matched deterministically.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from app.schemas.dual_input import (
    DualInputBindingResult,
    FaceAnnotationBinding,
    FaceBindingStatus,
    PdfAnnotationSet,
    PdfCallout,
    PdfCalloutKind,
    StepCylinderGroup,
    StepGeometryInventory,
)

# Standard ISO 261 metric coarse thread pitches (mm)
ISO_METRIC_COARSE_PITCH: dict[float, float] = {
    2.0: 0.4,
    2.5: 0.45,
    3.0: 0.5,
    4.0: 0.7,
    5.0: 0.8,
    6.0: 1.0,
    8.0: 1.25,
    10.0: 1.5,
    12.0: 1.75,
    14.0: 2.0,
    16.0: 2.0,
    18.0: 2.5,
    20.0: 2.5,
    22.0: 2.5,
    24.0: 3.0,
    27.0: 3.0,
    30.0: 3.5,
}

_THREAD_RE = re.compile(r"M\s*(\d+(?:\.\d+)?)\s*(?:[xX×]\s*(\d+(?:\.\d+)?))?", re.IGNORECASE)


def parse_metric_thread(spec: str) -> Optional[tuple[float, float, float]]:
    """Parse 'M8' or 'M14x1.5' into (major_mm, pitch_mm, tap_drill_mm)."""
    m = _THREAD_RE.search(spec or "")
    if not m:
        return None
    major = float(m.group(1))
    if m.group(2):
        pitch = float(m.group(2))
    else:
        pitch = ISO_METRIC_COARSE_PITCH.get(major)
        if pitch is None:
            return None
    tap_drill = round(major - pitch, 3)
    return major, pitch, tap_drill


def _try_iso286_lookup(
    nominal_mm: Optional[float],
    iso_fit: Optional[str],
    iso286_fn: Optional[Callable[[float, str], dict]] = None,
) -> Optional[dict]:
    if nominal_mm is None or not iso_fit:
        return None
    if iso286_fn is not None:
        try:
            return iso286_fn(nominal_mm, iso_fit)
        except Exception:
            return None
    try:
        from app.services.iso286 import lookup_iso286

        return lookup_iso286(nominal_mm, iso_fit).to_dict()
    except Exception:
        return None


def _filter_by_pcd(
    groups: list[StepCylinderGroup],
    pcd_mm: Optional[float],
    pcd_tol_mm: float = 0.25,
) -> list[StepCylinderGroup]:
    if pcd_mm is None:
        return groups
    return [
        g
        for g in groups
        if g.is_bolt_circle and g.pcd_mm is not None and abs(g.pcd_mm - pcd_mm) <= pcd_tol_mm
    ]


def _match_thread_callout(
    callout: PdfCallout,
    inventory: StepGeometryInventory,
    diam_tol_mm: float = 0.2,
) -> FaceAnnotationBinding:
    parsed = parse_metric_thread(callout.thread_spec or callout.raw_text)
    if parsed is None:
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.UNMATCHED,
            confidence=0.0,
            match_reason=f"Kon metrische schroefdraad '{callout.thread_spec or callout.raw_text}' niet parsen.",
        )

    major, pitch, tap_drill = parsed
    internal_groups = [g for g in inventory.cylinder_groups if g.is_internal]
    internal_groups = _filter_by_pcd(internal_groups, callout.pcd_mm)

    tap_matches = [
        g for g in internal_groups if abs(g.diameter_mm - tap_drill) <= diam_tol_mm and g.count == callout.count
    ]
    major_matches = [
        g for g in internal_groups if abs(g.diameter_mm - major) <= diam_tol_mm and g.count == callout.count
    ]

    # Prefer exact tap-drill core match; fall back to nominal major diameter match
    candidates = tap_matches if tap_matches else major_matches
    matched_mode = "kerndiameter" if tap_matches else "nominale diameter"

    # Relaxed fallback: diameter matches, count differs (e.g. grouped differently across faces)
    if not candidates:
        relaxed = [
            g
            for g in internal_groups
            if abs(g.diameter_mm - tap_drill) <= diam_tol_mm or abs(g.diameter_mm - major) <= diam_tol_mm
        ]
        if relaxed:
            cand_faces = sorted({fi for g in relaxed for fi in g.face_indices})
            return FaceAnnotationBinding(
                callout=callout,
                status=FaceBindingStatus.AMBIGUOUS,
                confidence=0.60,
                candidate_face_indices=cand_faces,
                match_reason=(
                    f"Diameter voor M{major:g}x{pitch:g} gevonden (kern Ø{tap_drill:g} / nominaal Ø{major:g}), "
                    f"maar aantal komt niet exact overeen met {callout.count}x — selecteer vlakken in 3D."
                ),
            )
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.UNMATCHED,
            confidence=0.0,
            match_reason=(
                f"Geen interne cilinders gevonden op kern Ø{tap_drill:g} mm of nominaal Ø{major:g} mm"
                + (f" met PCD {callout.pcd_mm:g} mm." if callout.pcd_mm else ".")
            ),
        )

    if len(candidates) == 1:
        grp = candidates[0]
        pcd_note = f" op PCD {grp.pcd_mm:g} mm" if grp.is_bolt_circle and grp.pcd_mm else ""
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.AUTO_MATCHED,
            confidence=0.95 if tap_matches else 0.90,
            bound_face_indices=list(grp.face_indices),
            candidate_face_indices=list(grp.face_indices),
            match_reason=(
                f"Exacte match op {grp.count}x Ø{grp.diameter_mm:g} mm ({matched_mode} voor "
                f"M{major:g}x{pitch:g}){pcd_note}."
            ),
        )

    cand_faces = sorted({fi for g in candidates for fi in g.face_indices})
    return FaceAnnotationBinding(
        callout=callout,
        status=FaceBindingStatus.AMBIGUOUS,
        confidence=0.65,
        candidate_face_indices=cand_faces,
        match_reason=(
            f"{len(candidates)} gelijke groepen van {callout.count}x M{major:g}x{pitch:g} gevonden — "
            "bevestig juiste groep in 3D."
        ),
    )


def _match_hole_or_shaft_tolerance(
    callout: PdfCallout,
    inventory: StepGeometryInventory,
    iso286_fn: Optional[Callable[[float, str], dict]] = None,
    diam_tol_mm: float = 0.08,
) -> FaceAnnotationBinding:
    iso_info = _try_iso286_lookup(callout.nominal_mm, callout.iso_fit, iso286_fn=iso286_fn)
    if callout.nominal_mm is None:
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.UNMATCHED,
            confidence=0.0,
            match_reason="Nominale diameter ontbreekt in tolerantie-callout.",
            iso286=iso_info,
        )

    # ISO 286 convention: uppercase letter (H7) = internal bore; lowercase (g6) = external shaft
    expected_internal: Optional[bool] = None
    if callout.iso_fit:
        letters = "".join(ch for ch in callout.iso_fit if ch.isalpha())
        if letters.isupper():
            expected_internal = True
        elif letters.islower():
            expected_internal = False

    groups = list(inventory.cylinder_groups)
    if expected_internal is not None:
        groups = [g for g in groups if g.is_internal is expected_internal]
    groups = _filter_by_pcd(groups, callout.pcd_mm)

    exact = [
        g for g in groups if abs(g.diameter_mm - callout.nominal_mm) <= diam_tol_mm and g.count == callout.count
    ]

    if len(exact) == 1:
        grp = exact[0]
        kind_label = "boring" if grp.is_internal else "as/buitencilinder"
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.AUTO_MATCHED,
            confidence=0.96,
            bound_face_indices=list(grp.face_indices),
            candidate_face_indices=list(grp.face_indices),
            match_reason=(
                f"Unieke match op {grp.count}x {kind_label} Ø{grp.diameter_mm:g} mm"
                + (f" ({callout.iso_fit})" if callout.iso_fit else "")
                + "."
            ),
            iso286=iso_info,
        )

    if len(exact) > 1:
        cand_faces = sorted({fi for g in exact for fi in g.face_indices})
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.AMBIGUOUS,
            confidence=0.65,
            candidate_face_indices=cand_faces,
            match_reason=(
                f"{len(exact)} cilinder-groepen met Ø{callout.nominal_mm:g} mm ({callout.count}x) gevonden — "
                "selecteer juiste vlak(ken) in 3D."
            ),
            iso286=iso_info,
        )

    # Relaxed diameter match without count constraint
    relaxed = [g for g in groups if abs(g.diameter_mm - callout.nominal_mm) <= diam_tol_mm]
    if relaxed:
        cand_faces = sorted({fi for g in relaxed for fi in g.face_indices})
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.AMBIGUOUS,
            confidence=0.55,
            candidate_face_indices=cand_faces,
            match_reason=(
                f"Cilinder(s) op Ø{callout.nominal_mm:g} mm gevonden maar aantal wijkt af van {callout.count}x."
            ),
            iso286=iso_info,
        )

    return FaceAnnotationBinding(
        callout=callout,
        status=FaceBindingStatus.UNMATCHED,
        confidence=0.0,
        match_reason=f"Geen cilinder met Ø{callout.nominal_mm:g} mm gevonden in STEP-model.",
        iso286=iso_info,
    )


def _match_surface_or_gdt(
    callout: PdfCallout,
    inventory: StepGeometryInventory,
) -> FaceAnnotationBinding:
    # If a nominal diameter is attached (e.g. runout on Ø66.6 bore), match that cylinder first
    if callout.nominal_mm is not None:
        cyl_matches = [
            g for g in inventory.cylinder_groups if abs(g.diameter_mm - callout.nominal_mm) <= 0.1
        ]
        if len(cyl_matches) == 1:
            grp = cyl_matches[0]
            return FaceAnnotationBinding(
                callout=callout,
                status=FaceBindingStatus.AUTO_MATCHED,
                confidence=0.90,
                bound_face_indices=list(grp.face_indices),
                candidate_face_indices=list(grp.face_indices),
                match_reason=f"Gekoppeld aan unieke cilinder Ø{grp.diameter_mm:g} mm.",
            )

    # Otherwise propose top-3 largest planar faces as candidates for 1-click confirmation
    planes = sorted(
        [f for f in inventory.faces if f.surface_type == "plane"],
        key=lambda f: f.area_mm2,
        reverse=True,
    )
    if planes:
        top_faces = [f.face_index for f in planes[:3]]
        return FaceAnnotationBinding(
            callout=callout,
            status=FaceBindingStatus.AMBIGUOUS,
            confidence=0.50,
            candidate_face_indices=top_faces,
            match_reason=(
                f"{callout.kind.value} vereist visuele vlakkeuze — top {len(top_faces)} grootste pasvlakken voorgesteld."
            ),
        )

    return FaceAnnotationBinding(
        callout=callout,
        status=FaceBindingStatus.UNMATCHED,
        confidence=0.0,
        match_reason="Geen geschikt vlak gevonden voor deze callout; koppel handmatig in 3D.",
    )


def match_annotations_to_step(
    job_id: str,
    inventory: StepGeometryInventory,
    annotations: PdfAnnotationSet,
    iso286_fn: Optional[Callable[[float, str], dict]] = None,
) -> DualInputBindingResult:
    """Deterministically bind every PDF callout to STEP faces."""
    bindings: list[FaceAnnotationBinding] = []

    for callout in annotations.callouts:
        if callout.kind == PdfCalloutKind.THREAD:
            binding = _match_thread_callout(callout, inventory)
        elif callout.kind == PdfCalloutKind.HOLE_TOLERANCE:
            binding = _match_hole_or_shaft_tolerance(callout, inventory, iso286_fn=iso286_fn)
        elif callout.kind in (PdfCalloutKind.SURFACE_ROUGHNESS, PdfCalloutKind.GDT):
            binding = _match_surface_or_gdt(callout, inventory)
        else:
            # Linear tolerances & general notes don't auto-bind to a single face without user confirmation
            binding = FaceAnnotationBinding(
                callout=callout,
                status=FaceBindingStatus.AMBIGUOUS if callout.nominal_mm else FaceBindingStatus.UNMATCHED,
                confidence=0.40 if callout.nominal_mm else 0.0,
                match_reason="Lineaire maat of opmerking — bevestig referentievlakken of neem over in QC.",
            )
        bindings.append(binding)

    auto_cnt = sum(1 for b in bindings if b.status == FaceBindingStatus.AUTO_MATCHED)
    amb_cnt = sum(1 for b in bindings if b.status == FaceBindingStatus.AMBIGUOUS)
    unm_cnt = sum(1 for b in bindings if b.status == FaceBindingStatus.UNMATCHED)

    return DualInputBindingResult(
        job_id=job_id,
        auto_matched_count=auto_cnt,
        ambiguous_count=amb_cnt,
        unmatched_count=unm_cnt,
        bindings=bindings,
    )
