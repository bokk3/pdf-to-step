"""ArUco A4 sketch template: tilted photo -> rectified sheet + exact view crops (DRAWING_SPEC.md §7 phase 3)."""

from __future__ import annotations

import cv2
import numpy as np
import pymupdf
import pytest

from app.schemas.part_spec import PartSpec
from app.services.sketch_ingestor import PX_PER_MM, SketchError, cap_confidence, rectify
from app.services.sketch_template import LAYOUT, MARKERS, template_pdf
from tests.conftest import load_fixture
from tests.sketch_photo import RECT_MM, photo


def test_template_pdf_is_a4_landscape_with_markers_and_boxes():
    doc = pymupdf.open(stream=template_pdf(), filetype="pdf")
    page = doc[0]
    assert doc.page_count == 1 and (round(page.rect.width / 72 * 25.4), round(page.rect.height / 72 * 25.4)) == (297, 210)
    text = page.get_text()
    for s in ("VOORAANZICHT", "BOVENAANZICHT", "ZIJAANZICHT", "(0,0)", "Dikte Z", "ISO 2768-mK"):
        assert s in text, s
    pix = page.get_pixmap(dpi=150, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    d = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))
    _, ids, _ = d.detectMarkers(cv2.cvtColor(img, cv2.COLOR_RGB2GRAY))
    assert sorted(ids.flatten().tolist()) == sorted(MARKERS)


def test_tilted_photo_rectifies_and_crops_exactly(tmp_path):
    res = rectify(photo(tilt=True), tmp_path)
    assert res.markers_found == [0, 1, 2, 3]
    assert res.reprojection_error_px < 1.5
    assert res.size_px == (int(297 * PX_PER_MM), int(210 * PX_PER_MM))
    scan = cv2.imread(str(res.scan), cv2.IMREAD_GRAYSCALE)

    # the pencil rectangle lands where it was drawn on the template (±1.5 mm)
    x0, y0, x1, y1 = RECT_MM
    win = scan[int((y0 - 10) * PX_PER_MM):int((y1 + 10) * PX_PER_MM), int((x0 - 10) * PX_PER_MM):int((x1 + 10) * PX_PER_MM)]
    ys, xs = np.nonzero(win < 128)
    bx0 = xs.min() / PX_PER_MM + x0 - 10
    by0 = ys.min() / PX_PER_MM + y0 - 10
    bx1 = xs.max() / PX_PER_MM + x0 - 10
    assert abs(bx0 - x0) < 1.5 and abs(by0 - y0) < 1.5 and abs(bx1 - x1) < 1.5

    # the light-cyan grid is gone in the scan: an empty part of the side view is (almost) white
    sx0, sy0, sx1, sy1 = LAYOUT["side"]
    empty = scan[int((sy0 + 8) * PX_PER_MM):int((sy1 - 8) * PX_PER_MM), int((sx0 + 8) * PX_PER_MM):int((sx1 - 8) * PX_PER_MM)]
    assert (empty < 128).mean() < 0.01

    for key in ("front", "side", "top", "title"):
        crop = cv2.imread(str(res.crops[key]), cv2.IMREAD_GRAYSCALE)
        bx = LAYOUT[key]
        assert abs(crop.shape[1] - ((bx[2] - bx[0]) + 4) * PX_PER_MM) <= 2  # box + 2 mm margin on both sides


def test_one_covered_marker_still_rectifies(tmp_path):
    """A thumb over one corner: 3 markers (12 points) are enough for the homography."""
    res = rectify(photo(drop_marker=2), tmp_path)
    assert res.markers_found == [0, 1, 3] and res.reprojection_error_px < 1.5


def test_two_missing_markers_are_reported(tmp_path):
    with pytest.raises(SketchError, match=r"\[1, 2\]"):
        rectify(photo(drop_marker=[1, 2]), tmp_path)


@pytest.mark.parametrize("kw", [{"upscale": 2.0}, {"gain": 0.45}, {"tilt": False, "upscale": 0.55}])
def test_multiscale_detection_on_real_world_photos(kw):
    """Big 12+ MP photos, dim light and small / far-away sheets all find the 4 markers."""
    from app.services.sketch_ingestor import decode_image, detect_markers

    assert sorted(detect_markers(decode_image(photo(**kw)))) == [0, 1, 2, 3]


def test_sketch_upload_falls_back_to_drawing_without_markers(client_factory):
    """No template markers on the photo: no hard 422, the image goes through the normal drawing pipeline."""
    with client_factory() as client:
        r = client.post("/api/jobs/from-sketch", files={"file": ("foto.jpg", photo(drop_marker=[0, 1, 2]), "image/jpeg")})
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["resolved_mode"] == "pdf" and body["fallback"] == "image_as_pdf" and body["markers_found"] == [3]
        events = client.get(f"/api/jobs/{body['job_id']}/events/history").json()
        assert any("niet gevonden" in e["message"] and e["level"] == "warning" for e in events)
        ok = client.post("/api/jobs/from-sketch", files={"file": ("schets.jpg", photo(drop_marker=2), "image/jpeg")})
        assert ok.status_code == 202 and ok.json().get("resolved_mode") == "sketch"


def test_sketch_values_are_capped_for_review():
    spec = cap_confidence(load_fixture("bracket_plate"))
    assert spec.input_source == "paper_sketch"
    confs = [spec.stock.confidence, spec.outer_profile.confidence] + [f.confidence for f in spec.features]
    assert max(confs) <= 0.75
    assert len(spec.review_items()) >= len(spec.features)  # everything shows up amber in the Spec tab
    assert isinstance(spec, PartSpec)


def test_sketch_ocr_layer_uses_recognition_purpose(settings, tmp_path):
    """Files API text layer (DRAWING_SPEC §3 route A experiment): uploads with the OCR purpose, cached per job."""
    import asyncio

    from app.services.deepseek_client import DeepSeekClient, ExtractionImage

    tiles = tmp_path / "job" / "tiles"
    tiles.mkdir(parents=True)
    imgs = []
    for name in ("tile_top.llm.png", "title_block.llm.png"):
        p = tiles / name
        p.write_bytes(name.encode())
        imgs.append(ExtractionImage(name.replace(".llm.png", ""), p))
    calls = []

    class Files:
        async def create(self, file, purpose):
            calls.append(purpose)
            return type("F", (), {"id": f"file-{len(calls)}"})()

    s = settings.model_copy(update={"deepseek_api_key": "test", "sketch_ocr": "text_recognition", "sketch_ocr_wait_s": 0})
    client = DeepSeekClient(s)
    client.client = type("C", (), {"files": Files()})()
    parts = asyncio.run(client._ocr_parts(imgs, "text_recognition"))
    assert calls == ["text_recognition", "text_recognition"]
    assert [p["type"] for p in parts] == ["text", "file", "text", "file"] and parts[1]["file_id"] == "file-1"
    assert "the image wins" in parts[0]["text"]
    asyncio.run(client._ocr_parts(imgs, "text_recognition"))  # cached: no new uploads
    assert len(calls) == 2
    assert (tmp_path / "job" / "llm" / "file_ids_text_recognition.json").exists()