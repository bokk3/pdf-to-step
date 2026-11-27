"""PDF Vector Metrics & Strict Annotation Extractor (SPEC_V4_0 §4 & §7).

Non-negotiable rule: NEVER reconstruct 3D shapes or PartSpec geometry from the PDF
in Dual-Input mode. ``deepseek-flash`` extracts ONLY ``PdfAnnotationSet`` JSON
(callouts, tolerances, threads, roughness, GD&T, title block).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import pymupdf

from app.config import Settings
from app.schemas.dual_input import (
    PdfAnnotationSet,
    PdfCallout,
    PdfCalloutKind,
    PdfVectorMetrics,
)

log = logging.getLogger(__name__)

_SECTION_RE = re.compile(r"\b(?:SECTION|DOORSNEDE|SCHNITT|DETAIL)\s+([A-Z])(?:\s*[-–]\s*\1)?\b", re.I)

_THREAD_CALLOUT_RE = re.compile(
    r"(?:(\d+)\s*[xX×]\s*)?\b(M\s*\d+(?:[.,]\d+)?(?:\s*[xX×]\s*\d+(?:[.,]\d+)?)?)"
    r"(?:\s*(?:[-/]|6H|6g|THRU|THROUGH|↧\s*\d+(?:[.,]\d+)?)?)?"
    r"(?:.*?\bPCD\s*[:=]?\s*(\d+(?:[.,]\d+)?))?",
    re.I,
)
_FIT_CALLOUT_RE = re.compile(
    r"(?:(\d+)\s*[xX×]\s*)?[Ø⌀∅]\s*(\d+(?:[.,]\d+)?)\s*([A-HJ-NP-Za-hj-np-z]{1,2}\d{1,2})\b"
    r"(?:.*?\bPCD\s*[:=]?\s*(\d+(?:[.,]\d+)?))?"
)
_RA_RE = re.compile(r"\bRa\s*[:=]?\s*(\d+(?:[.,]\d+)?)\b", re.I)
_GDT_RE = re.compile(
    r"(↗|⊥|◎|⌖|∥|○|▱|\bRUNOUT\b|\bRONDLOOP\b|\bPERPENDICULARITY\b|\bFLATNESS\b|\bPOSITION\b)\s*"
    r"[Ø⌀]?\s*(\d+(?:[.,]\d+)?)\s*(?:\b([A-Z])\b)?",
    re.I,
)
_LINEAR_TOL_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*±\s*(\d+(?:[.,]\d+)?)")
_ISO2768_RE = re.compile(r"\bISO\s*2768\s*[-–]?\s*([fmcv][hkl]?)\b", re.I)
_MAT_RE = re.compile(
    r"\b(AlSi\w+|AlMg\w+|EN\s*AW[-\s]?\d{4}(?:-T\d+)?|(?:6061|6082|7075)(?:-T\d+)?|"
    r"S\d{3}(?:JR|J2)?|C45|42CrMo4|RVS\s*\d+|AISI\s*\d+L?|304L?|316L?|Ti6Al4V|POM(?:-C)?|PEEK)\b",
    re.I,
)


def _to_float(s: str) -> float:
    return float(s.replace(",", "."))


def extract_pdf_vector_metrics(pdf_path: Path) -> PdfVectorMetrics:
    """Inspect all pages of a PDF using PyMuPDF vector primitives for Complexity Gatekeeper."""
    from app.services.pdf_parser import _circles_in_path

    line_count = 0
    arc_circle_count = 0
    spline_bezier_count = 0
    texts: list[str] = []
    sections: set[str] = set()

    with pymupdf.open(pdf_path) as doc:
        page_count = len(doc)
        for page in doc:
            page_txt = page.get_text("text") or ""
            texts.append(page_txt)
            for m in _SECTION_RE.finditer(page_txt):
                sections.add(m.group(1).upper())

            for drawing in page.get_drawings():
                items = drawing.get("items", [])
                circles = _circles_in_path(items)
                arc_circle_count += len(circles)
                bez_in_drawing = 0
                for it in items:
                    kind = it[0]
                    if kind == "l":
                        line_count += 1
                    elif kind in ("re", "qu"):
                        line_count += 4
                    elif kind == "c":
                        bez_in_drawing += 1
                spline_bezier_count += max(0, bez_in_drawing - 4 * len(circles))

    full_text = "\n".join(texts).strip()
    return PdfVectorMetrics(
        page_count=max(1, page_count),
        line_count=line_count,
        arc_circle_count=arc_circle_count,
        spline_bezier_count=spline_bezier_count,
        section_view_count=len(sections),
        has_text_layer=bool(full_text),
        extracted_text=full_text,
    )


def extract_annotations_from_text(text: str, filename: str = "") -> PdfAnnotationSet:
    """Deterministic regex extractor for PDF callouts, ISO fits, threads, Ra, GD&T & title block."""
    callouts: list[PdfCallout] = []
    seen_keys: set[str] = set()
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]

    def _next_id() -> str:
        return f"c{len(callouts) + 1}"

    for ln in lines:
        # 1. ISO Hole / Shaft tolerances (e.g. Ø66.6 H7, 2x Ø8 H7)
        for m in _FIT_CALLOUT_RE.finditer(ln):
            cnt = int(m.group(1)) if m.group(1) else 1
            nom = _to_float(m.group(2))
            fit = m.group(3)
            pcd = _to_float(m.group(4)) if m.group(4) else None
            key = f"fit:{cnt}:{nom}:{fit}:{pcd}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            callouts.append(
                PdfCallout(
                    callout_id=_next_id(),
                    kind=PdfCalloutKind.HOLE_TOLERANCE,
                    raw_text=m.group(0).strip(),
                    count=cnt,
                    nominal_mm=nom,
                    iso_fit=fit,
                    pcd_mm=pcd,
                    confidence=0.92,
                )
            )

        # 2. Threads (e.g. 5x M14x1.5 PCD 112, 4x M8)
        for m in _THREAD_CALLOUT_RE.finditer(ln):
            cnt = int(m.group(1)) if m.group(1) else 1
            spec = re.sub(r"\s+", "", m.group(2).replace("×", "x").replace("X", "x").replace(",", "."))
            spec = "M" + spec[1:]
            pcd = _to_float(m.group(3)) if m.group(3) else None
            key = f"thr:{cnt}:{spec}:{pcd}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            callouts.append(
                PdfCallout(
                    callout_id=_next_id(),
                    kind=PdfCalloutKind.THREAD,
                    raw_text=m.group(0).strip(),
                    count=cnt,
                    thread_spec=spec,
                    pcd_mm=pcd,
                    confidence=0.92,
                )
            )

        # 3. Surface roughness (Ra 1.6)
        for m in _RA_RE.finditer(ln):
            ra = _to_float(m.group(1))
            key = f"ra:{ra}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            callouts.append(
                PdfCallout(
                    callout_id=_next_id(),
                    kind=PdfCalloutKind.SURFACE_ROUGHNESS,
                    raw_text=m.group(0).strip(),
                    roughness_ra=ra,
                    confidence=0.88,
                )
            )

        # 4. GD&T symbols / keywords
        for m in _GDT_RE.finditer(ln):
            sym_raw = m.group(1).upper()
            sym_map = {"↗": "runout", "⊥": "perpendicularity", "⌖": "position", "◎": "concentricity", "∥": "parallelism"}
            sym = sym_map.get(sym_raw, sym_raw.lower())
            val = _to_float(m.group(2))
            datum = m.group(3).upper() if m.group(3) else None
            key = f"gdt:{sym}:{val}:{datum}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            callouts.append(
                PdfCallout(
                    callout_id=_next_id(),
                    kind=PdfCalloutKind.GDT,
                    raw_text=m.group(0).strip(),
                    gdt_symbol=sym,
                    gdt_value_mm=val,
                    datum_ref=datum,
                    confidence=0.85,
                )
            )

        # 5. Linear +/- tolerances (e.g. 18.0 ±0.05)
        for m in _LINEAR_TOL_RE.finditer(ln):
            nom = _to_float(m.group(1))
            tol = _to_float(m.group(2))
            key = f"lin:{nom}:{tol}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            callouts.append(
                PdfCallout(
                    callout_id=_next_id(),
                    kind=PdfCalloutKind.LINEAR_TOLERANCE,
                    raw_text=m.group(0).strip(),
                    nominal_mm=nom,
                    plus_tol_mm=tol,
                    minus_tol_mm=tol,
                    confidence=0.85,
                )
            )

    mat_m = _MAT_RE.search(text or "")
    material = mat_m.group(1).strip() if mat_m else None
    gen_m = _ISO2768_RE.search(text or "")
    gen_tol = f"ISO 2768-{gen_m.group(1)}" if gen_m else "ISO 2768-mK"
    part_name = Path(filename).stem if filename else None

    return PdfAnnotationSet(
        part_name=part_name,
        material=material,
        general_tolerance=gen_tol,
        units="mm",
        callouts=callouts,
    )


_ANNOTATION_SYSTEM_PROMPT = """You read a manufacturing engineering drawing ONLY to extract tolerances, threads, roughness, GD&T and title-block metadata.
CRITICAL RULE: The 3D CAD geometry ALREADY comes from an uploaded .step file.
NEVER output 3D geometry, stock dimensions, feature coordinates, or build123d code.
Return valid JSON matching this schema:
{
  "schema_version": "1.0",
  "part_name": str|null,
  "part_number": str|null,
  "revision": str|null,
  "material": str|null,
  "general_tolerance": str,
  "units": "mm" | "inch",
  "callouts": [
    {
      "callout_id": "c1",
      "kind": "hole_tolerance" | "thread" | "surface_roughness" | "gdt" | "linear_tolerance" | "note",
      "raw_text": str,
      "count": int,
      "nominal_mm": float|null,
      "iso_fit": str|null,
      "plus_tol_mm": float|null,
      "minus_tol_mm": float|null,
      "thread_spec": str|null,
      "depth_mm": float|null,
      "through_all": bool,
      "pcd_mm": float|null,
      "roughness_ra": float|null,
      "gdt_symbol": str|null,
      "gdt_value_mm": float|null,
      "datum_ref": str|null,
      "target_hint": str|null,
      "confidence": float
    }
  ],
  "notes": [str]
}"""


async def extract_pdf_annotations(
    pdf_path: Path,
    job_dir: Path,
    settings: Settings,
    llm: Any = None,
    filename: str = "",
) -> PdfAnnotationSet:
    """Extract ``PdfAnnotationSet`` from a PDF (via ``deepseek-flash`` when enabled, else text parser)."""
    from app.services.deepseek_client import MockDeepSeekClient
    from app.services.pdf_parser import parse_pdf

    parsed = await _to_thread(parse_pdf, pdf_path, job_dir, settings.render_dpi, settings.llm_image_max_pixels)
    full_text = "\n".join(s.text for s in parsed.spans)
    fallback = extract_annotations_from_text(full_text, filename=filename or pdf_path.name)

    if llm is None or isinstance(llm, MockDeepSeekClient) or not settings.llm_enabled:
        return fallback

    # Real DeepSeek Vision annotation-only extraction (deepseek-flash)
    try:
        from app.services.deepseek_client import ExtractionImage, LLMTrace

        tiles = job_dir / "tiles"
        images = [ExtractionImage(p.stem.replace(".llm", ""), p) for p in sorted(tiles.glob("*.llm.png"))[:5]]
        trace = LLMTrace()
        digest = parsed.text_digest()

        async def build():
            img_parts = await llm._image_parts(images, trace=trace)
            return [
                {"role": "system", "content": _ANNOTATION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": f"Filename: {filename or pdf_path.name}\n\nPyMuPDF Text Digest:\n{digest}"},
                        *img_parts,
                    ],
                },
            ]

        def validate(obj):
            if not isinstance(obj, dict):
                raise ValueError("Expected JSON object for PdfAnnotationSet")
            return PdfAnnotationSet.model_validate(obj)

        ann = await llm._json(settings.deepseek_vision_model, build, "pdf_annotations", trace, validate)
        if not ann.callouts and fallback.callouts:
            ann.callouts = fallback.callouts
        return ann
    except Exception as exc:  # noqa: BLE001
        log.warning("DeepSeek annotation extraction failed, falling back to regex parser: %s", exc)
        return fallback


async def _to_thread(fn, *args, **kwargs):
    import asyncio

    return await asyncio.to_thread(fn, *args, **kwargs)
