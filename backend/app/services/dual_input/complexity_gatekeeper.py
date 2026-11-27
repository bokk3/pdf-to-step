"""2D-PDF Complexity Gatekeeper (v4.0).

Runs deterministically before Vision 3D-reconstruction on single-PDF uploads to
prevent doomed reconstruction attempts on organic/freeform 3D parts (e.g. car
wheels, cast housings, impellers, manifolds).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from app.schemas.dual_input import (
    ComplexityReport,
    ComplexityVerdict,
    PdfVectorMetrics,
)

DEFAULT_RULES: dict[str, Any] = {
    "block_spline_ratio": 0.35,
    "warn_spline_ratio": 0.18,
    "block_min_spline_count": 40,
    "warn_min_spline_count": 15,
    "max_section_views_prismatic": 3,
    "block_keywords": [
        "3d model is master",
        "cad model is master",
        "refer to 3d",
        "refer to step",
        "refer to cad",
        "surface profile",
        "freeform",
        "sculpted",
        "forging blank",
        "die casting",
        "investment casting",
        "etrto",
        "impeller",
        "turbine blade",
    ],
    "warn_keywords": [
        "casting",
        "forging",
        "variable radius",
        "r-var",
        "blend smoothly",
        "loft",
        "pcd",
        "et ",
    ],
}


def load_gatekeeper_rules(rules_path: Optional[Path] = None) -> dict[str, Any]:
    if rules_path and rules_path.exists():
        data = json.loads(rules_path.read_text(encoding="utf-8"))
        if "complexity_gatekeeper" in data:
            return {**DEFAULT_RULES, **data["complexity_gatekeeper"]}
    return dict(DEFAULT_RULES)


def evaluate_pdf_complexity(
    metrics: PdfVectorMetrics,
    rules: Optional[dict[str, Any]] = None,
) -> ComplexityReport:
    """Classify a single-PDF drawing as PRISMATIC_OK, WARN_COMPLEX, or BLOCK_REQUIRES_STEP."""
    cfg = rules or DEFAULT_RULES
    total_primitives = metrics.line_count + metrics.arc_circle_count + metrics.spline_bezier_count
    spline_ratio = (
        round(metrics.spline_bezier_count / total_primitives, 4) if total_primitives > 0 else 0.0
    )

    text_lower = (metrics.extracted_text or "").lower()
    reasons: list[str] = []
    score = 0.0
    hard_block = False

    # 1. Explicit "CAD/3D master" or freeform/cast keywords
    hit_block_kw = [kw for kw in cfg["block_keywords"] if kw in text_lower]
    if hit_block_kw:
        hard_block = True
        score += 0.65
        reasons.append(
            f"Tekening bevat complexe 3D-/master-termen: {', '.join(repr(k) for k in hit_block_kw[:4])}."
        )

    hit_warn_kw = [kw for kw in cfg["warn_keywords"] if kw in text_lower]
    if hit_warn_kw:
        score += 0.25
        reasons.append(
            f"Waarschuwingstermen gedetecteerd ({', '.join(repr(k) for k in hit_warn_kw[:4])})."
        )

    # 2. Spline / Bézier curve density
    if (
        metrics.spline_bezier_count >= int(cfg["block_min_spline_count"])
        and spline_ratio >= float(cfg["block_spline_ratio"])
    ):
        hard_block = True
        score += 0.55
        reasons.append(
            f"Hoge dichtheid vrije curves/splines ({metrics.spline_bezier_count} splines = {spline_ratio*100:.1f}%)."
        )
    elif (
        metrics.spline_bezier_count >= int(cfg["warn_min_spline_count"])
        and spline_ratio >= float(cfg["warn_spline_ratio"])
    ):
        score += 0.30
        reasons.append(
            f"Verhoogd aantal splines ({metrics.spline_bezier_count} splines = {spline_ratio*100:.1f}%)."
        )

    # 3. Excessive section views indicate complex internal/sculpted geometry
    if metrics.section_view_count > int(cfg["max_section_views_prismatic"]):
        score += 0.25
        reasons.append(
            f"Meer dan {cfg['max_section_views_prismatic']} doorsneden ({metrics.section_view_count}) gedetecteerd."
        )

    score = round(min(1.0, score), 3)

    if hard_block or score >= 0.70:
        return ComplexityReport(
            verdict=ComplexityVerdict.BLOCK_REQUIRES_STEP,
            score=score,
            spline_ratio=spline_ratio,
            reasons=reasons,
            recommended_action=(
                "Complex vrijgevormd 3D-onderdeel gedetecteerd — upload het bijbehorende .step-bestand "
                "via Dual-Input (STEP + PDF) of kies een parametrische productfamilie."
            ),
        )

    if score >= 0.30:
        return ComplexityReport(
            verdict=ComplexityVerdict.WARN_COMPLEX,
            score=score,
            spline_ratio=spline_ratio,
            reasons=reasons,
            recommended_action=(
                "Tekening bevat complexe elementen. Doorgaan is mogelijk, maar upload bij voorkeur "
                "het .step-bestand via Dual-Input voor 100% nauwkeurige geometrie."
            ),
        )

    return ComplexityReport(
        verdict=ComplexityVerdict.PRISMATIC_OK,
        score=score,
        spline_ratio=spline_ratio,
        reasons=reasons or ["Standaard prismatische 2.5D-tekening gedetecteerd."],
        recommended_action="Geschikt voor standaard PDF-naar-STEP pipeline.",
    )
