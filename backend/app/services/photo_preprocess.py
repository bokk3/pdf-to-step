"""Automatic shopfloor photo preprocessing for handheld technical drawing sheets (v7.0).

Handles real-world workshop photographs (skewed A4 sheets pinned to CNC cabinets, uneven lighting,
shadows, magnets on corners) BEFORE feeding into the PDF Vision pipeline:
1. EXIF orientation normalization (so portrait smartphone photos stay upright).
2. Automatic paper-sheet quadrilateral detection (LAB lightness segmentation + convex-hull quad
   approximation) and high-quality perspective de-warp (`cv2.warpPerspective`, `INTER_CUBIC`).
3. Gentle color-preserving illumination normalization (CLAHE on LAB lightness channel) ONLY for
   camera photos — clean digital CAD screenshots pass through completely untouched.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps


@dataclass
class PhotoPreprocessResult:
    image_bytes: bytes
    ext: str
    width: int
    height: int
    is_camera_photo: bool
    perspective_warped: bool
    lighting_normalized: bool
    sheet_area_ratio: float | None = None

    def summary_nl(self) -> str | None:
        actions: list[str] = []
        if self.perspective_warped:
            actions.append("blad rechtgezet (perspectiefcorrectie)")
        if self.lighting_normalized:
            actions.append("belichting/contrast geëgaliseerd")
        if not actions:
            return None
        return "Foto automatisch voorbewerkt: " + " + ".join(actions)


def _order_quad(pts: np.ndarray) -> np.ndarray:
    """Order 4 corner points as (top-left, top-right, bottom-right, bottom-left)."""
    pts = pts.reshape(4, 2).astype(np.float32)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    return np.array(
        [
            pts[np.argmin(s)],  # TL
            pts[np.argmin(d)],  # TR
            pts[np.argmax(s)],  # BR
            pts[np.argmax(d)],  # BL
        ],
        dtype=np.float32,
    )


def _quad_angles_valid(quad: np.ndarray, min_deg: float = 55.0, max_deg: float = 125.0) -> bool:
    for i in range(4):
        p_prev = quad[(i - 1) % 4]
        p_cur = quad[i]
        p_next = quad[(i + 1) % 4]
        v1 = p_prev - p_cur
        v2 = p_next - p_cur
        n1 = float(np.linalg.norm(v1))
        n2 = float(np.linalg.norm(v2))
        if n1 < 1e-3 or n2 < 1e-3:
            return False
        cos_a = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
        deg = float(np.degrees(np.arccos(cos_a)))
        if not (min_deg <= deg <= max_deg):
            return False
    return True


def _looks_like_camera_photo(bgr: np.ndarray) -> bool:
    """Distinguish a smartphone/camera photo from a clean digital CAD screenshot.

    Digital screenshots have flat pure-white/solid backgrounds (>= 60% of pixels sitting at the
    single most common grayscale level or near-255 with ultra-low local noise). Camera photos have
    sensor grain, gradients, and darker borders/shadows.
    """
    h, w = bgr.shape[:2]
    scale = min(1.0, 600.0 / max(h, w, 1))
    small = cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    hist = cv2.calcHist([gray], [0], None, [256], [0, 256]).ravel()
    top3_ratio = float(np.sort(hist)[-3:].sum()) / max(float(gray.size), 1.0)
    if top3_ratio >= 0.55:
        return False
    # Check smooth Laplacian high-frequency variance: pure vector renders have huge flat regions
    lap = np.abs(cv2.Laplacian(gray, cv2.CV_16S))
    flat_ratio = float((lap <= 1).sum()) / max(float(gray.size), 1.0)
    return flat_ratio < 0.80


def _detect_sheet_quad(bgr: np.ndarray) -> tuple[np.ndarray | None, float]:
    """Find the largest paper-sheet quadrilateral in a workshop photo."""
    h, w = bgr.shape[:2]
    scale = min(1.0, 900.0 / max(h, w, 1))
    sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    small = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
    img_area = float(sw * sh)

    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB)
    l_ch = lab[:, :, 0]
    blur = cv2.GaussianBlur(l_ch, (7, 7), 0)

    # Combine Otsu bright-paper threshold with Canny edges for robust detection even against light wood/steel
    _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    closed = cv2.morphologyEx(thresh, cv2.MORPH_CLOSE, kernel, iterations=2)
    closed = cv2.morphologyEx(closed, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)), iterations=1)

    edges = cv2.Canny(blur, 40, 140)
    edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)), iterations=1)

    best_quad: np.ndarray | None = None
    best_ratio = 0.0

    for mask in (closed, edges):
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
            hull = cv2.convexHull(cnt)
            area = float(cv2.contourArea(hull))
            ratio = area / img_area
            if not (0.28 <= ratio <= 0.96):
                continue
            peri = float(cv2.arcLength(hull, True))
            if peri <= 0:
                continue
            for eps in (0.02, 0.03, 0.04, 0.055):
                approx = cv2.approxPolyDP(hull, eps * peri, True)
                if len(approx) == 4:
                    q = _order_quad(approx)
                    if _quad_angles_valid(q) and ratio > best_ratio:
                        best_quad = q / scale
                        best_ratio = ratio
                    break

    return best_quad, best_ratio


def _warp_sheet(bgr: np.ndarray, quad: np.ndarray, pad_ratio: float = 0.025) -> np.ndarray:
    h_img, w_img = bgr.shape[:2]
    center = quad.mean(axis=0, keepdims=True)
    padded = center + (quad - center) * (1.0 + pad_ratio)
    padded[:, 0] = np.clip(padded[:, 0], 0.0, float(w_img - 1))
    padded[:, 1] = np.clip(padded[:, 1], 0.0, float(h_img - 1))
    tl, tr, br, bl = padded
    w_top = float(np.linalg.norm(tr - tl))
    w_bot = float(np.linalg.norm(br - bl))
    h_left = float(np.linalg.norm(bl - tl))
    h_right = float(np.linalg.norm(br - tr))
    dst_w = max(200, int(round(max(w_top, w_bot))))
    dst_h = max(200, int(round(max(h_left, h_right))))
    dst = np.array(
        [[0, 0], [dst_w - 1, 0], [dst_w - 1, dst_h - 1], [0, dst_h - 1]],
        dtype=np.float32,
    )
    M = cv2.getPerspectiveTransform(padded.astype(np.float32), dst)
    return cv2.warpPerspective(bgr, M, (dst_w, dst_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _normalize_lighting(bgr: np.ndarray) -> np.ndarray:
    """Gentle color-preserving illumination normalization (reduces shadows without losing thin lines/color)."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)

    # Estimate slow illumination background via large morphological closing, divide out shadows softly
    h, w = l_ch.shape
    k = max(21, (min(h, w) // 18) | 1)
    bg = cv2.GaussianBlur(cv2.morphologyEx(l_ch, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))), (k, k), 0)
    bg_f = np.maximum(bg.astype(np.float32), 20.0)
    l_norm = np.clip((l_ch.astype(np.float32) / bg_f) * 238.0, 0, 255).astype(np.uint8)

    # Blend 65% normalized + 35% CLAHE original so crisp text darkens cleanly without halos
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8)).apply(l_ch)
    l_out = cv2.addWeighted(l_norm, 0.65, clahe, 0.35, 0)
    merged = cv2.merge([l_out, a_ch, b_ch])
    return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)


def preprocess_drawing_photo(
    data: bytes,
    *,
    ext: str = ".jpg",
    enable_dewarp: bool = True,
    enable_lighting: bool = True,
) -> PhotoPreprocessResult:
    """Preprocess an uploaded drawing image (auto-EXIF, optional A4 perspective de-warp + lighting cleanup)."""
    with Image.open(io.BytesIO(data)) as pil_im:
        pil_im = ImageOps.exif_transpose(pil_im)
        rgb = np.array(pil_im.convert("RGB"))
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    is_photo = _looks_like_camera_photo(bgr)

    warped = False
    area_ratio: float | None = None
    if is_photo and enable_dewarp:
        quad, ratio = _detect_sheet_quad(bgr)
        if quad is not None:
            bgr = _warp_sheet(bgr, quad)
            warped = True
            area_ratio = round(ratio, 3)

    lit = False
    if is_photo and enable_lighting:
        bgr = _normalize_lighting(bgr)
        lit = True

    out_h, out_w = bgr.shape[:2]
    if not warped and not lit:
        return PhotoPreprocessResult(
            image_bytes=data,
            ext=ext,
            width=out_w,
            height=out_h,
            is_camera_photo=is_photo,
            perspective_warped=False,
            lighting_normalized=False,
            sheet_area_ratio=None,
        )

    out_rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    buf = io.BytesIO()
    Image.fromarray(out_rgb).save(buf, format="JPEG", quality=93, optimize=True)
    return PhotoPreprocessResult(
        image_bytes=buf.getvalue(),
        ext=".jpg",
        width=out_w,
        height=out_h,
        is_camera_photo=is_photo,
        perspective_warped=warped,
        lighting_normalized=lit,
        sheet_area_ratio=area_ratio,
    )
