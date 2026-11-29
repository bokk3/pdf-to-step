"""Synthetic CAD-style vector drawing for the v6.1 vector reader tests (no school PDFs in git).

Plan view 120 x 80 at 1:1 on A3 with: a hole Ø10, a countersunk stack Ø8.5/Ø6.8, a slot, a rounded pocket
30 x 20 R5 marked "z-5", a free "D" contour; a front view 120 x 15 below the plan (first angle). Visible edges use
the wide line (1.44 pt), dimensions the thin one (0.72 pt) - like a CAD export.
"""

from __future__ import annotations

import math
from pathlib import Path

import pymupdf

MM = 72 / 25.4
OX, OY = 60.0, 120.0  # plan origin on the sheet (mm from the left / from the bottom)
WIDE, THIN = 1.44, 0.72


def _p(page, x: float, y: float) -> pymupdf.Point:
    return pymupdf.Point((OX + x) * MM, page.rect.height - (OY + y) * MM)


def _arc(shape, page, c, r: float, a0: float, a1: float) -> None:
    """Arc as cubic beziers (<= 90 deg each), like a CAD PDF export."""
    n = max(1, math.ceil(abs(a1 - a0) / (math.pi / 2)))
    step = (a1 - a0) / n
    for i in range(n):
        s, e = a0 + i * step, a0 + (i + 1) * step
        k = 4 / 3 * math.tan((e - s) / 4)
        p0 = (c[0] + r * math.cos(s), c[1] + r * math.sin(s))
        p3 = (c[0] + r * math.cos(e), c[1] + r * math.sin(e))
        p1 = (p0[0] - k * r * math.sin(s), p0[1] + k * r * math.cos(s))
        p2 = (p3[0] + k * r * math.sin(e), p3[1] - k * r * math.cos(e))
        shape.draw_bezier(_p(page, *p0), _p(page, *p1), _p(page, *p2), _p(page, *p3))


def _line(shape, page, a, b) -> None:
    shape.draw_line(_p(page, *a), _p(page, *b))


def make_vector_drawing(path: Path, front_view: bool = True) -> Path:
    doc = pymupdf.open()
    page = doc.new_page(width=420 * MM, height=297 * MM)
    wide = page.new_shape()
    # outline
    for a, b in (((0, 0), (120, 0)), ((120, 0), (120, 80)), ((120, 80), (0, 80)), ((0, 80), (0, 0))):
        _line(wide, page, a, b)
    # hole Ø10 at (20, 60) and a stack Ø8.5 / Ø6.8 at (100, 60)
    _arc(wide, page, (20, 60), 5, 0, 2 * math.pi)
    _arc(wide, page, (100, 60), 4.25, 0, 2 * math.pi)
    _arc(wide, page, (100, 60), 3.4, 0, 2 * math.pi)
    # slot: arc centres (40, 20) - (60, 20), width 10
    _line(wide, page, (40, 15), (60, 15))
    _arc(wide, page, (60, 20), 5, -math.pi / 2, math.pi / 2)
    _line(wide, page, (60, 25), (40, 25))
    _arc(wide, page, (40, 20), 5, math.pi / 2, 3 * math.pi / 2)
    # rounded pocket 30 x 20 R5 centred (85, 25)
    x0, x1, y0, y1, r = 70, 100, 15, 35, 5
    _line(wide, page, (x0 + r, y0), (x1 - r, y0))
    _arc(wide, page, (x1 - r, y0 + r), r, -math.pi / 2, 0)
    _line(wide, page, (x1, y0 + r), (x1, y1 - r))
    _arc(wide, page, (x1 - r, y1 - r), r, 0, math.pi / 2)
    _line(wide, page, (x1 - r, y1), (x0 + r, y1))
    _arc(wide, page, (x0 + r, y1 - r), r, math.pi / 2, math.pi)
    _line(wide, page, (x0, y1 - r), (x0, y0 + r))
    _arc(wide, page, (x0 + r, y0 + r), r, math.pi, 3 * math.pi / 2)
    # free "D" contour: (40,45) -> (50,45), arc R10 about (50,55) to (50,65), -> (40,65) -> back
    _line(wide, page, (40, 45), (50, 45))
    _arc(wide, page, (50, 55), 10, -math.pi / 2, math.pi / 2)
    _line(wide, page, (50, 65), (40, 65))
    _line(wide, page, (40, 65), (40, 45))
    if front_view:  # 120 x 15, 20 mm below the plan
        for a, b in (((0, -35), (120, -35)), ((120, -35), (120, -20)), ((120, -20), (0, -20)), ((0, -20), (0, -35))):
            _line(wide, page, a, b)
    wide.finish(color=(0, 0, 0), width=WIDE)
    wide.commit()
    thin = page.new_shape()
    for i in range(80):  # dimension / extension lines (the most common line class)
        _line(thin, page, (-15 - (i % 3), -5 + i * 3), (-5, -5 + i * 3))
    _line(thin, page, (0, 95), (120, 95))
    _line(thin, page, (-10, 0), (-10, 80))
    thin.finish(color=(0, 0, 0), width=THIN)
    thin.commit()
    for text, (x, y) in (("120", (55, 97)), ("80", (-20, 40)), ("15", (-12, -28)), ("Ø10", (24, 64)),
                         ("z-5", (82, 24)), ("30", (80, 40))):
        page.insert_text(_p(page, x, y), text, fontsize=10)
    doc.save(path)
    doc.close()
    return path
