"""Deterministic vector A4 QC inspection sheet & filled customer report PDF (SPEC_V3_0 §3).

Rendered with PyMuPDF (``pymupdf``) + ``qrcode`` vector squares so it works cleanly on
Windows with zero GTK/Pango dependencies while producing crisp selectable-text A4 PDFs.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pymupdf

from app.schemas.qc_report import QCInspectionPlan, QCMeasurementRecord, QCSessionSummary

PAGE_W = 595.28  # A4 portrait pt
PAGE_H = 841.89
MARGIN = 32.0

BLACK = (0.10, 0.12, 0.16)
MUTED = (0.42, 0.46, 0.52)
BORDER = (0.78, 0.81, 0.86)
HEADER_BG = (0.94, 0.96, 0.98)
ROW_ALT = (0.98, 0.985, 0.995)
GREEN = (0.07, 0.50, 0.24)
GREEN_BG = (0.87, 0.97, 0.90)
RED = (0.75, 0.11, 0.14)
RED_BG = (0.99, 0.89, 0.89)
AMBER = (0.70, 0.42, 0.04)
AMBER_BG = (0.99, 0.95, 0.84)


def _draw_qr_pymupdf(page: pymupdf.Page, url: str | None, x: float, y: float, size: float) -> None:
    if not url:
        return
    try:
        import qrcode
    except Exception:  # noqa: BLE001
        return
    qr = qrcode.QRCode(border=1, box_size=1)
    qr.add_data(url)
    qr.make(fit=True)
    mat = qr.get_matrix()
    n = len(mat)
    if not n:
        return
    cell = size / n
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(x, y, x + size, y + size))
    shape.finish(color=BORDER, fill=(1, 1, 1), width=0.5)
    for r, row in enumerate(mat):
        for c, on in enumerate(row):
            if on:
                shape.draw_rect(pymupdf.Rect(x + c * cell, y + r * cell, x + (c + 1) * cell, y + (r + 1) * cell))
    shape.finish(color=None, fill=BLACK)
    shape.commit()


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)] + "…"


def generate_qc_pdf(
    plan: QCInspectionPlan,
    out_pdf: Path,
    *,
    session: QCSessionSummary | None = None,
    measurements: list[QCMeasurementRecord] | None = None,
    qr_url: str | None = None,
) -> Path:
    """Render either a blank printable QC sheet or a filled/signed customer QC report."""
    meas_by_balloon = {m.balloon_id: m for m in (measurements or [])}
    is_filled = session is not None

    doc = pymupdf.open()

    def _new_page(page_num: int) -> tuple[pymupdf.Page, float]:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        y = MARGIN

        # Header frame
        qr_size = 64.0 if (qr_url and page_num == 1) else 0.0
        header_h = 84.0 if page_num == 1 else 36.0
        page.draw_rect(
            pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + header_h),
            color=BORDER,
            fill=HEADER_BG,
            width=0.8,
        )
        title = "EINDCONTROLE-RAPPORT / QC REPORT" if is_filled else "MEETRAPPORT / QC INSPECTION PLAN (BLANCO)"
        page.insert_text((MARGIN + 10, y + 18), title, fontsize=12 if page_num == 1 else 10, fontname="hebo", color=BLACK)

        if page_num == 1:
            part_line = f"{plan.part_name}"
            if plan.part_number:
                part_line += f"  ·  Tek.nr: {plan.part_number}"
            if plan.revision:
                part_line += f"  ·  Rev: {plan.revision}"
            page.insert_text((MARGIN + 10, y + 34), _truncate(part_line, 72), fontsize=9.5, fontname="hebo", color=BLACK)

            meta1 = (
                f"Job: {plan.job_id} (v{plan.version})  |  Materiaal: {plan.material or '-'}  |  "
                f"Alg. tolerantie: {plan.general_tolerance}"
            )
            page.insert_text((MARGIN + 10, y + 49), _truncate(meta1, 84), fontsize=8.2, fontname="helv", color=MUTED)

            if session:
                meta2 = (
                    f"Batch: {session.batch_id or '-'}  |  Serienr: {session.serial_number}  |  "
                    f"Controleur: {session.inspector}  |  Datum: {session.created_at[:19].replace('T', ' ')}"
                )
                page.insert_text((MARGIN + 10, y + 63), _truncate(meta2, 84), fontsize=8.2, fontname="helv", color=BLACK)

                # Status badge
                st = session.overall_status
                bg, fg = (GREEN_BG, GREEN) if st == "PASSED" else ((RED_BG, RED) if st == "FAILED" else (AMBER_BG, AMBER))
                bx1 = PAGE_W - MARGIN - (qr_size + 14 if qr_size else 10)
                bx0 = bx1 - 92
                badge_rect = pymupdf.Rect(bx0, y + 10, bx1, y + 30)
                page.draw_rect(badge_rect, color=fg, fill=bg, width=0.8)
                page.insert_text((bx0 + 12, y + 23), st, fontsize=9.5, fontname="hebo", color=fg)
            else:
                meta2 = f"Datum: {dt.date.today().isoformat()}  |  Batch: ____________  |  Serienr: ____________  |  Controleur: ____________"
                page.insert_text((MARGIN + 10, y + 63), meta2, fontsize=8.2, fontname="helv", color=BLACK)

            if qr_url:
                _draw_qr_pymupdf(page, qr_url, PAGE_W - MARGIN - qr_size - 8, y + 10, qr_size)
        else:
            page.insert_text(
                (PAGE_W - MARGIN - 90, y + 22),
                f"Pagina {page_num} · {plan.part_name[:20]}",
                fontsize=8,
                fontname="helv",
                color=MUTED,
            )

        y += header_h + 12

        # Table header
        cols = [
            (MARGIN + 4, "Ballon"),
            (MARGIN + 44, "Kenmerk / Omschrijving"),
            (MARGIN + 206, "Nominaal"),
            (MARGIN + 250, "Klasse"),
            (MARGIN + 300, "Min / Max (mm)"),
            (MARGIN + 388, "Meetmiddel"),
            (MARGIN + 464, "Gemeten"),
            (MARGIN + 506, "Status"),
        ]
        page.draw_rect(pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + 18), color=BORDER, fill=HEADER_BG, width=0.6)
        for cx, label in cols:
            page.insert_text((cx, y + 12.5), label, fontsize=7.6, fontname="hebo", color=BLACK)
        return page, y + 18

    page_num = 1
    page, y = _new_page(page_num)
    row_h = 22.0
    bottom_limit = PAGE_H - MARGIN - 74.0

    for idx, item in enumerate(plan.items):
        if y + row_h > bottom_limit:
            page_num += 1
            page, y = _new_page(page_num)

        bg = ROW_ALT if idx % 2 == 1 else (1, 1, 1)
        page.draw_rect(pymupdf.Rect(MARGIN, y, PAGE_W - MARGIN, y + row_h), color=BORDER, fill=bg, width=0.4)

        # Balloon pill
        page.insert_text((MARGIN + 4, y + 13.5), item.balloon_id, fontsize=7.8, fontname="hebo", color=BLACK)

        # Label
        page.insert_text((MARGIN + 44, y + 13.5), _truncate(item.label, 34), fontsize=7.5, fontname="helv", color=BLACK)

        # Nominal
        nom_txt = f"{item.nominal_mm:.3f}" if item.nominal_mm is not None else "-"
        page.insert_text((MARGIN + 206, y + 13.5), nom_txt, fontsize=7.5, fontname="helv", color=BLACK)

        # Class
        page.insert_text((MARGIN + 250, y + 13.5), _truncate(item.tolerance_class or "-", 11), fontsize=7.3, fontname="helv", color=MUTED)

        # Min / Max
        if item.min_mm is not None and item.max_mm is not None:
            mm_txt = f"{item.min_mm:.3f} .. {item.max_mm:.3f}"
        elif item.check_type == "thread_gauge":
            mm_txt = "GO / NO-GO"
        else:
            mm_txt = "OK / NOK"
        page.insert_text((MARGIN + 300, y + 13.5), mm_txt, fontsize=7.3, fontname="helv", color=BLACK)

        # Instrument
        mrec = meas_by_balloon.get(item.balloon_id)
        inst = (mrec.instrument if (mrec and mrec.instrument) else item.suggested_instrument) or "-"
        page.insert_text((MARGIN + 388, y + 13.5), _truncate(inst, 16), fontsize=7.0, fontname="helv", color=MUTED)

        # Measured + Status
        if mrec:
            if mrec.measured_mm is not None:
                val_txt = f"{mrec.measured_mm:.3f}"
            elif mrec.bool_result is not None:
                val_txt = "GO / OK" if mrec.bool_result else "NO-GO"
            else:
                val_txt = "-"
            page.insert_text((MARGIN + 464, y + 13.5), val_txt, fontsize=7.6, fontname="hebo", color=BLACK)

            st = mrec.status
            st_col = GREEN if st == "PASS" else (RED if st == "FAIL" else AMBER)
            page.insert_text((MARGIN + 506, y + 13.5), st, fontsize=7.8, fontname="hebo", color=st_col)
        else:
            page.insert_text((MARGIN + 464, y + 13.5), "________", fontsize=7.3, fontname="helv", color=MUTED)
            page.insert_text((MARGIN + 506, y + 13.5), "[  ]", fontsize=7.3, fontname="helv", color=MUTED)

        y += row_h

    # Footer / signature block on last page
    fy = max(y + 14, PAGE_H - MARGIN - 62)
    if fy + 56 > PAGE_H - MARGIN:
        page_num += 1
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        fy = MARGIN + 10

    page.draw_rect(pymupdf.Rect(MARGIN, fy, PAGE_W - MARGIN, fy + 54), color=BORDER, fill=HEADER_BG, width=0.6)
    if session:
        summary_line = (
            f"Eindoordeel: {session.overall_status}  ({session.passed_count}/{session.total_items} PASS, "
            f"{session.failed_count} FAIL)  |  Ondertekend door: {session.inspector}"
        )
        page.insert_text((MARGIN + 10, fy + 18), summary_line, fontsize=8.5, fontname="hebo", color=BLACK)
        if session.notes:
            page.insert_text((MARGIN + 10, fy + 33), f"Opmerkingen: {_truncate(session.notes, 90)}", fontsize=7.8, fontname="helv", color=BLACK)
        page.insert_text(
            (MARGIN + 10, fy + 46),
            f"Sessie-ID: {session.id}  ·  Voltooid: {session.completed_at or 'in behandeling'}  ·  EN ISO 286-2 / ISO 2768-1",
            fontsize=7.2,
            fontname="helv",
            color=MUTED,
        )
    else:
        page.insert_text((MARGIN + 10, fy + 18), "Vrijgave / Handtekening controleur: ____________________________   Datum: ______________", fontsize=8.5, fontname="helv", color=BLACK)
        page.insert_text((MARGIN + 10, fy + 36), "Opmerkingen: ____________________________________________________________________________", fontsize=8.0, fontname="helv", color=MUTED)
        page.insert_text((MARGIN + 10, fy + 48), "Deterministisch berekend volgens EN ISO 286-2 en ISO 2768-1 (PDF-to-STEP v3.0).", fontsize=7.0, fontname="helv", color=MUTED)

    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_pdf.with_suffix(".pdf.tmp")
    doc.save(tmp)
    doc.close()
    tmp.replace(out_pdf)
    return out_pdf
