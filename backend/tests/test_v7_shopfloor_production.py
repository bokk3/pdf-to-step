"""v7.0 Shopfloor Production Upgrades tests:
1. CamScanner-style drawing photo preprocessing (deskew + lighting normalization, digital screenshot passthrough).
2. Existing pre-cut blank / rework mode (PartSpec.rework_blank_mode + Feature.existing_in_blank).
3. 24° Trapezoid seal groove (ProfileGroove section_type="trapezoid"), heavy metric tooling (M14/M16/M20 + Ø16 steel),
   and DIN / EN 1092-1 flat flange parametric template (din_flange_en1092).
"""

from __future__ import annotations

import io
import math

import cv2
import numpy as np
import pytest
from PIL import Image

from app.schemas.part_spec import PartSpec, ProfileGroove
from app.services import template_engine as te
from app.services.cad_compiler import compile_part
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan, load_sop_recipe
from app.services.drawing_engine import generate_drawing
from app.services.photo_preprocess import preprocess_drawing_photo
from app.services.qc_planner import build_qc_plan
from app.services.tool_library import load_tools, tool_checks
from app.services.cam.tools_sync import export_fusion_tool_library, sync_to_freecad_toolbits, tools_for_freecad_worker
from app.services.nc_planner import load_machine_profiles
from app.services.verifier import build_report


# --------------------------------------------------------------------------- #
# Pillar 1 — Automatic Drawing Photo Preprocessing
# --------------------------------------------------------------------------- #


def _encode_png(bgr: np.ndarray) -> bytes:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG")
    return buf.getvalue()


def _encode_jpg(bgr: np.ndarray, quality: int = 90) -> bytes:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def test_clean_digital_cad_screenshot_passes_through_untouched():
    """Pure white digital CAD screenshots must NOT be warped or CLAHE-processed."""
    img = np.full((900, 1280, 3), 255, dtype=np.uint8)
    cv2.rectangle(img, (40, 40), (1240, 860), (0, 0, 0), 2)
    cv2.circle(img, (450, 420), 140, (0, 0, 0), 2)
    cv2.putText(img, "STUKNR: 1621 0593 00", (700, 110), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2)

    raw = _encode_png(img)
    res = preprocess_drawing_photo(raw, ext=".png")
    assert not res.is_camera_photo
    assert not res.perspective_warped
    assert not res.lighting_normalized
    assert res.image_bytes == raw


def test_skewed_camera_photo_deskewed_and_normalized():
    """Handheld workshop photo of a tilted drawing sheet on a dark bench gets deskewed and shadow-cleaned."""
    rng = np.random.default_rng(42)
    # Dark textured workbench background
    bg = rng.integers(32, 68, size=(1200, 950, 3), dtype=np.uint8)
    # Crisp A4 drawing sheet before perspective tilt
    sheet = np.full((900, 640, 3), 215, dtype=np.uint8)
    # Simulate uneven lamp lighting gradient across the paper
    gx = np.linspace(-35, 25, 640, dtype=np.float32)[None, :, None]
    gy = np.linspace(-20, 20, 900, dtype=np.float32)[:, None, None]
    sheet = np.clip(sheet.astype(np.float32) + gx + gy, 0, 255).astype(np.uint8)
    # Add realistic camera sensor noise
    noise = rng.normal(0, 4.5, sheet.shape).astype(np.float32)
    sheet = np.clip(sheet.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    # Draw frame, geometry, and a green highlighter mark
    cv2.rectangle(sheet, (30, 30), (610, 870), (20, 20, 20), 3)
    cv2.circle(sheet, (320, 420), 140, (15, 15, 15), 3)
    cv2.rectangle(sheet, (360, 120), (520, 155), (140, 220, 140), -1)  # green highlighter
    cv2.putText(sheet, "DN150 PN10", (120, 145), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (15, 15, 15), 3)

    src_quad = np.array([[0, 0], [639, 0], [639, 899], [0, 899]], dtype=np.float32)
    dst_quad = np.array([[110, 95], [820, 140], [875, 1085], [70, 1045]], dtype=np.float32)
    H = cv2.getPerspectiveTransform(src_quad, dst_quad)
    warped_sheet = cv2.warpPerspective(sheet, H, (950, 1200))
    mask = cv2.warpPerspective(np.full((900, 640), 255, dtype=np.uint8), H, (950, 1200))
    photo = np.where(mask[:, :, None] > 127, warped_sheet, bg)

    raw = _encode_jpg(photo, quality=88)
    res = preprocess_drawing_photo(raw, ext=".jpg")
    assert res.is_camera_photo
    assert res.perspective_warped
    assert res.lighting_normalized
    assert res.width > 400 and res.height > 400
    assert res.summary_nl()

    # Decoded output should be brighter and cleaner than the dark-bench raw photo
    out_img = np.array(Image.open(io.BytesIO(res.image_bytes)).convert("RGB"))
    assert float(out_img.mean()) > float(photo.mean()) + 30.0


def test_from_image_endpoint_runs_preprocessing(client_factory, settings):
    """POST /api/jobs/from-image saves raw photo and runs preprocessing before PDF conversion."""
    from app.services.deepseek_client import MockDeepSeekClient

    rng = np.random.default_rng(7)
    bg = rng.integers(30, 60, size=(800, 640, 3), dtype=np.uint8)
    sheet = np.full((600, 440, 3), 220, dtype=np.uint8)
    sheet = np.clip(sheet.astype(np.float32) + rng.normal(0, 5, sheet.shape), 0, 255).astype(np.uint8)
    cv2.rectangle(sheet, (20, 20), (420, 580), (20, 20, 20), 2)
    src = np.array([[0, 0], [439, 0], [439, 599], [0, 599]], dtype=np.float32)
    dst = np.array([[70, 60], [560, 90], [585, 720], [50, 700]], dtype=np.float32)
    H = cv2.getPerspectiveTransform(src, dst)
    photo = np.where(
        cv2.warpPerspective(np.full((600, 440), 255, dtype=np.uint8), H, (640, 800))[:, :, None] > 127,
        cv2.warpPerspective(sheet, H, (640, 800)),
        bg,
    )
    raw_jpg = _encode_jpg(photo)

    with client_factory(MockDeepSeekClient([])) as client:
        r = client.post(
            "/api/jobs/from-image",
            files={"file": ("werkbon_foto.jpg", raw_jpg, "image/jpeg")},
        )
        assert r.status_code == 202, r.text
        job_id = r.json()["job_id"]
        job_dir = settings.jobs_dir / job_id
        assert (job_dir / "original_image_raw.jpg").exists()
        assert (job_dir / "original.pdf").exists()


# --------------------------------------------------------------------------- #
# Pillar 2 — Existing Pre-Cut Blank / Rework Mode
# --------------------------------------------------------------------------- #


def _dn150_rework_spec() -> PartSpec:
    """Photo 2 real shopfloor job: Vlakke Flens DN150 PN10 (existing blank) + 2x M16 rework taps."""
    cx = cy = 142.5
    r_stc = 120.0
    features: list[dict] = [
        {
            "id": "center_bore",
            "type": "hole",
            "face": "top",
            "center_x": cx,
            "center_y": cy,
            "diameter": 168.3,
            "through_all": True,
            "existing_in_blank": True,
            "confidence": 1.0,
        }
    ]
    for i in range(8):
        ang = math.radians(i * 45.0)
        features.append(
            {
                "id": f"din_bolt_{i + 1}",
                "type": "hole",
                "face": "top",
                "center_x": round(cx + r_stc * math.cos(ang), 4),
                "center_y": round(cy + r_stc * math.sin(ang), 4),
                "diameter": 22.0,
                "through_all": True,
                "existing_in_blank": True,
                "confidence": 1.0,
            }
        )
    for idx, deg in enumerate((67.5, 247.5), start=1):
        ang = math.radians(deg)
        features.append(
            {
                "id": f"rework_m16_{idx}",
                "type": "hole",
                "face": "top",
                "center_x": round(cx + r_stc * math.cos(ang), 4),
                "center_y": round(cy + r_stc * math.sin(ang), 4),
                "diameter": 16.0,
                "thread": "M16",
                "through_all": True,
                "existing_in_blank": False,
                "confidence": 1.0,
            }
        )
    return PartSpec.model_validate(
        {
            "schema_version": "2.0",
            "part_name": "Vlakke_Flens_DN150_PN10_Rework",
            "material": "S235JR",
            "rework_blank_mode": True,
            "stock": {"length_x": 285.0, "width_y": 285.0, "thickness_z": 22.0, "confidence": 1.0},
            "outer_profile": {"type": "rounded_rectangle", "corner_radius": 142.49, "confidence": 1.0},
            "features": features,
            "edge_treatments": [],
        }
    )


def test_rework_blank_mode_full_cad_minimal_cam_dfm_qc(settings):
    """Existing blank keeps full 3D CAD geometry while CAM SOP, DFM and QC only target NEW rework features."""
    spec = _dn150_rework_spec()

    # 1. CAD builds full 3D solid with ALL 11 holes (bore + 8x Ø22 + 2x M16 core Ø14)
    res = compile_part(spec, strict=True)
    assert len(res.shape.solids()) == 1 and res.shape.is_valid and not res.failed
    expected_ring_vol = (
        math.pi * (142.5**2 - (168.3 / 2) ** 2)
        - 8 * math.pi * (11.0**2)
        - 2 * math.pi * (7.0**2)
    ) * 22.0
    assert res.shape.volume == pytest.approx(expected_ring_vol, rel=0.015)

    # 2. 7-step CAM SOP skips Steps 1/2/3/7 and all existing_in_blank holes; ONLY drills & taps 2x M16 with real tools
    recipe = load_sop_recipe("standard_milling_alu_v1")
    profile = load_machine_profiles(settings).profiles[0]
    tools_raw = tools_for_freecad_worker(settings, "steel", profile)
    plan = compile_sop_execution_plan("job_dn150", spec.model_dump(mode="json"), recipe, tools_raw)

    op_names = [op.op_name for op in plan.operations]
    assert op_names == ["06A_Centreren_Alle_Gaten", "06B_Boren_D14p0", "06D_Tappen_M16x2"]
    assert all(not op.is_placeholder_tool for op in plan.operations)
    assert any("halffabricaat" in s.lower() for s in plan.skipped_steps)
    # Check that only the 2 M16 features are targeted
    for op in plan.operations:
        assert set(op.feature_ids) == {"rework_m16_1", "rework_m16_2"}

    # 3. DFM tool checks skip stock/outer_profile and existing_in_blank holes -> zero warnings, real M16 + Ø14 tools
    checks, assigns, issues = tool_checks(spec, load_tools(settings))
    assert not [c for c in checks if c.status == "warning"], checks
    assert not [i for i in issues if i.severity in ("warning", "error")], issues
    checked_ids = {c.feature_id for c in checks}
    assert checked_ids == {"rework_m16_1", "rework_m16_2"}
    assign_ids = {a.tool_id for a in assigns}
    assert {"T19", "T45"} <= assign_ids  # M16 tap + Ø14.0 core drill

    # 4. QC plan skips all 9 existing_in_blank holes and focuses on the 2x M16 rework threads
    qc = build_qc_plan(spec, job_id="job_dn150", version=1)
    qc_feat_ids = {item.feature_id for item in qc.items}
    assert "center_bore" not in qc_feat_ids
    assert "din_bolt_1" not in qc_feat_ids
    assert {"rework_m16_1", "rework_m16_2"} <= qc_feat_ids


# --------------------------------------------------------------------------- #
# Pillar 3 — 24° Trapezoid Seal Groove, Heavy Metric Tooling & DIN Flange
# --------------------------------------------------------------------------- #


def test_trapezoid_seal_groove_compiles_cleanly_without_undercut(settings, tmp_path):
    """Photo 1 Detail B: circular 24° trapezoid O-ring seal groove compiles via revolve() with zero undercut."""
    groove = ProfileGroove(
        id="G_SEAL_24",
        face="top",
        section_type="trapezoid",
        path_type="circle",
        standard_preset="SEAL_TRAP_24",
        width=4.25,
        depth=2.8,
        wall_angle_deg=24.0,
        center_x=50.0,
        center_y=40.0,
        radius=27.875,
        confidence=1.0,
    )
    assert not groove.is_undercut

    spec = PartSpec.model_validate(
        {
            "schema_version": "2.0",
            "part_name": "Oval_Flange_Seal_Trap24",
            "material": "RVS 304",
            "stock": {"length_x": 100.0, "width_y": 80.0, "thickness_z": 12.0, "confidence": 1.0},
            "outer_profile": {"type": "rounded_rectangle", "corner_radius": 20.0, "confidence": 1.0},
            "features": [
                {
                    "id": "H_BORE",
                    "type": "hole",
                    "face": "top",
                    "center_x": 50.0,
                    "center_y": 40.0,
                    "diameter": 34.5,
                    "through_all": True,
                    "confidence": 1.0,
                },
                groove.model_dump(mode="json"),
            ],
            "edge_treatments": [],
        }
    )

    res = compile_part(spec, strict=True)
    assert len(res.shape.solids()) == 1 and res.shape.is_valid and not res.failed

    # Compare solid volume against the same part without the trapezoid groove
    spec_no_groove = spec.model_copy(update={"features": [spec.features[0]]})
    base_res = compile_part(spec_no_groove, strict=True)
    removed_vol = base_res.shape.volume - res.shape.volume
    bottom_w = max(0.30, 4.25 - 2.0 * 2.8 * math.tan(math.radians(24.0)))
    area_sec = 0.5 * (4.25 + bottom_w) * 2.8
    expected_removed = 2.0 * math.pi * 27.875 * area_sec
    assert removed_vol == pytest.approx(expected_removed, rel=0.02)

    # DFM report must pass with zero UNDERCUT_NO_ENTRY errors
    rep = build_report(spec, 1, res.shape, res.feature_status, settings)
    assert rep.passed, [i.message for i in rep.errors]
    assert not any(i.code == "UNDERCUT_NO_ENTRY" for i in rep.issues)

    # 2D ISO drawing generates cleanly
    generate_drawing(spec, res.shape, tmp_path)
    assert (tmp_path / "drawing.pdf").read_bytes()[:5] == b"%PDF-"


def test_trapezoid_linear_groove_compiles_cleanly():
    """Linear trapezoid groove builds cleanly without self-intersection."""
    spec = PartSpec.model_validate(
        {
            "schema_version": "2.0",
            "part_name": "Linear_Trap_Groove",
            "material": "S235JR",
            "stock": {"length_x": 100.0, "width_y": 60.0, "thickness_z": 15.0, "confidence": 1.0},
            "outer_profile": {"type": "rectangle", "corner_radius": 0.0, "confidence": 1.0},
            "features": [
                {
                    "id": "G1",
                    "type": "profile_groove",
                    "face": "top",
                    "section_type": "trapezoid",
                    "path_type": "line",
                    "width": 6.0,
                    "depth": 3.0,
                    "wall_angle_deg": 24.0,
                    "start_x": 0.0,
                    "start_y": 30.0,
                    "end_x": 100.0,
                    "end_y": 30.0,
                    "confidence": 1.0,
                }
            ],
            "edge_treatments": [],
        }
    )
    res = compile_part(spec, strict=True)
    assert len(res.shape.solids()) == 1 and res.shape.is_valid and not res.failed


def test_heavy_metric_tooling_loaded_and_synced(settings):
    """M14/M16/M20 taps & core drills + Ø16 steel endmill load cleanly and sync to Fusion/FreeCAD."""
    lib = load_tools(settings)
    by_id = {t.id: t for t in lib.tools}
    for tid in ("T18", "T19", "T38", "T44", "T45", "T46", "T47"):
        assert tid in by_id, f"Missing heavy metric tool {tid}"

    assert by_id["T18"].thread_spec == "M14" and by_id["T44"].diameter_mm == 12.0
    assert by_id["T19"].thread_spec == "M16" and by_id["T45"].diameter_mm == 14.0
    assert by_id["T38"].thread_spec == "M20" and by_id["T46"].diameter_mm == 17.5
    assert by_id["T47"].diameter_mm == 16.0 and "steel" in by_id["T47"].materials

    # Verify zero-warning DFM on a steel plate with M14, M16 and M20 tapped holes
    spec = PartSpec.model_validate(
        {
            "schema_version": "2.0",
            "part_name": "Heavy_Metric_Steel_Plate",
            "material": "S235JR",
            "stock": {"length_x": 180.0, "width_y": 100.0, "thickness_z": 25.0, "confidence": 1.0},
            "outer_profile": {"type": "rectangle", "corner_radius": 0.0, "confidence": 1.0},
            "features": [
                {"id": "H14", "type": "hole", "face": "top", "center_x": 40, "center_y": 50, "diameter": 14, "thread": "M14", "through_all": True, "confidence": 1.0},
                {"id": "H16", "type": "hole", "face": "top", "center_x": 90, "center_y": 50, "diameter": 16, "thread": "M16", "through_all": True, "confidence": 1.0},
                {"id": "H20", "type": "hole", "face": "top", "center_x": 140, "center_y": 50, "diameter": 20, "thread": "M20", "through_all": True, "confidence": 1.0},
            ],
            "edge_treatments": [],
        }
    )
    checks, assigns, issues = tool_checks(spec, lib)
    assert not [c for c in checks if c.status == "warning"], checks
    assert not [i for i in issues if i.severity == "warning"], issues
    assigned_tids = {a.tool_id for a in assigns}
    assert {"T18", "T19", "T38", "T44", "T45", "T46"} <= assigned_tids

    # Verify Fusion + FreeCAD sync handles all new tools without error
    fusion_payload = export_fusion_tool_library(settings, lib)
    assert len(fusion_payload["data"]) == len(lib.tools)
    fc_res = sync_to_freecad_toolbits(settings, lib)
    assert fc_res["tool_count"] == len(lib.tools)


def test_din_flange_en1092_template_presets_and_rework(settings):
    """EN 1092-1 flat flange template supports DN50..DN200, PN10/PN16 bolt counts, and rework mode."""
    t = te.get_template(settings, "din_flange_en1092")

    # Default: DN150 PN10 rework blank with 2x M16 taps at 67.5° / 247.5°
    dn150 = te.instantiate(t, {})
    assert dn150.rework_blank_mode is True
    assert (dn150.stock.length_x, dn150.stock.width_y, dn150.stock.thickness_z) == (285.0, 285.0, 22.0)
    bolts = [f for f in dn150.features if f.id.startswith("din_bolt_")]
    rework = [f for f in dn150.features if f.id.startswith("rework_tap_")]
    assert len(bolts) == 8 and all(b.existing_in_blank for b in bolts)
    assert len(rework) == 2 and all((not r.existing_in_blank) and r.thread == "M16" for r in rework)

    # DN200 PN16 -> 12 bolts, no extra rework holes, full-machining mode
    dn200 = te.instantiate(t, {"dn": "DN200", "pn": "PN16", "rework_blank_mode": False, "rework_tap_count": 0})
    assert dn200.rework_blank_mode is False
    assert dn200.stock.length_x == 340.0 and dn200.stock.thickness_z == 24.0
    assert len([f for f in dn200.features if f.id.startswith("din_bolt_")]) == 12
    assert len([f for f in dn200.features if f.id.startswith("rework_tap_")]) == 0
    assert all(not f.existing_in_blank for f in dn200.features)

    # DN50 PN10 -> 4 bolts Ø18 on STC Ø125, OD 165, thickness 18
    dn50 = te.instantiate(t, {"dn": "DN50", "rework_tap_count": 0})
    assert dn50.stock.length_x == 165.0 and dn50.stock.thickness_z == 18.0
    assert len([f for f in dn50.features if f.id.startswith("din_bolt_")]) == 4
    res = compile_part(dn50, strict=True)
    assert len(res.shape.solids()) == 1 and res.shape.is_valid
