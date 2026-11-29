"""Tests for smart image intake (/api/jobs/from-image): Auto ArUco vs Screenshot-as-PDF."""

from __future__ import annotations

import io
from pathlib import Path

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.api.drawings import _image_bytes_to_pdf
from app.config import Settings
from app.main import create_app
from app.services.deepseek_client import MockDeepSeekClient
from app.services.pdf_parser import parse_pdf
from app.services.sketch_template import template_pdf


def _make_client(tmp_path: Path) -> TestClient:
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        deepseek_api_key=None,
        critic_enabled=False,
        watchfolder_enabled=False,
        webhook_worker_enabled=False,
    )
    app = create_app(s, llm=MockDeepSeekClient([]), use_process_pool=False)
    return TestClient(app)


def _screenshot_png_bytes(size: tuple[int, int] = (1280, 720), rgba: bool = True) -> bytes:
    mode = "RGBA" if rgba else "RGB"
    bg = (255, 255, 255, 0) if rgba else (255, 255, 255)
    im = Image.new(mode, size, bg)
    draw = ImageDraw.Draw(im)
    draw.rectangle([120, 120, size[0] - 120, size[1] - 120], outline=(0, 0, 0, 255) if rgba else (0, 0, 0), width=4)
    draw.ellipse([300, 260, 420, 380], outline=(0, 0, 0, 255) if rgba else (0, 0, 0), width=3)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _aruco_template_png_bytes() -> bytes:
    doc = pymupdf.open(stream=template_pdf(), filetype="pdf")
    try:
        pix = doc[0].get_pixmap(dpi=150, alpha=False)
        return pix.tobytes("png")
    finally:
        doc.close()


def test_image_bytes_to_pdf_flattens_rgba_and_parses_tiles(tmp_path: Path):
    png = _screenshot_png_bytes((1200, 800), rgba=True)
    pdf_bytes, w, h = _image_bytes_to_pdf(png)
    assert (w, h) == (1200, 800)
    assert pdf_bytes.startswith(b"%PDF-")

    pdf_path = tmp_path / "original.pdf"
    pdf_path.write_bytes(pdf_bytes)
    parsed = parse_pdf(pdf_path, tmp_path / "job", dpi=150)
    assert parsed.page_count == 1
    tile_names = {t.name for t in parsed.tiles}
    assert {"sheet", "tile_r0c0", "tile_r0c1", "tile_r1c0", "tile_r1c1", "title_block"} <= tile_names
    # Verify background stayed white (alpha flattened to white, never black)
    sheet_im = Image.open(tmp_path / "job" / "tiles" / "sheet.png")
    r, g, b = sheet_im.getpixel((5, 5))[:3]
    assert (r, g, b) == (255, 255, 255)


def test_from_image_auto_treats_screenshot_as_pdf(tmp_path: Path):
    with _make_client(tmp_path) as client:
        png = _screenshot_png_bytes((1000, 700), rgba=True)
        resp = client.post(
            "/api/jobs/from-image?mode=auto",
            files={"file": ("snip_drawing.png", png, "image/png")},
        )
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["resolved_mode"] == "pdf"
        job_dir = tmp_path / "data" / "jobs" / body["job_id"]
        assert (job_dir / "original.pdf").is_file()
        assert (job_dir / "original_image.png").is_file()
        assert (job_dir / "original.pdf").read_bytes().startswith(b"%PDF-")


def test_from_image_auto_detects_aruco_sketch_template(tmp_path: Path):
    with _make_client(tmp_path) as client:
        png = _aruco_template_png_bytes()
        resp = client.post(
            "/api/jobs/from-image?mode=auto",
            files={"file": ("a4_photo.png", png, "image/png")},
        )
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["resolved_mode"] == "sketch"


def test_from_image_explicit_pdf_skips_aruco_even_on_template(tmp_path: Path):
    with _make_client(tmp_path) as client:
        png = _aruco_template_png_bytes()
        resp = client.post(
            "/api/jobs/from-image?mode=pdf",
            files={"file": ("forced_pdf.png", png, "image/png")},
        )
        assert resp.status_code == 202, resp.text
        assert resp.json()["resolved_mode"] == "pdf"


def test_from_image_explicit_sketch_falls_back_for_plain_screenshot(tmp_path: Path):
    """v5.6: no hard 422 without markers; the image runs as a normal drawing and the job log says why."""
    with _make_client(tmp_path) as client:
        png = _screenshot_png_bytes((800, 600), rgba=False)
        resp = client.post(
            "/api/jobs/from-image?mode=sketch",
            files={"file": ("not_a_sketch.png", png, "image/png")},
        )
        assert resp.status_code == 202
        body = resp.json()
        assert body["resolved_mode"] == "pdf" and body["fallback"] == "image_as_pdf"
        events = client.get(f"/api/jobs/{body['job_id']}/events/history").json()
        assert any("ArUco" in e["message"] for e in events)


def test_from_image_rejects_non_image(tmp_path: Path):
    with _make_client(tmp_path) as client:
        resp = client.post(
            "/api/jobs/from-image?mode=auto",
            files={"file": ("readme.txt", b"hello world", "text/plain")},
        )
        assert resp.status_code == 415
