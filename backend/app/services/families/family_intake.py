"""AI-Assisted Parameter Intake for Parametric Product Families (SPEC_V5_0 §4).

HARD CONSTRAINT — ZERO-AI CAD CODE:
``deepseek-flash`` is ONLY permitted to extract strict Pydantic family parameters into
``FamilyIntakeResult`` (with explicit ``missing_params``, ``applied_defaults``, and ``confidence``).
All 3D CAD geometry is built 100% deterministically by the ``build123d`` family plugins.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.schemas.product_families import (
    FamilyId,
    FamilyIntakeResult,
    FlangeHubParams,
    InvoluteGearSplineParams,
    MonoblockWheelParams,
    OpenImpellerParams,
)
from app.services.families.invariants import DEFAULT_ETRTO_PATH, load_etrto_data
from app.services.shop_config import DEFAULTS_DIR

log = logging.getLogger(__name__)


DEFAULT_FAMILY_PRESETS: dict[FamilyId, dict[str, Any]] = {
    FamilyId.PRECISION_FLANGE_HUB: FlangeHubParams(
        part_name="PrecisionFlange_D180",
        material="AlMgSi1 (6082-T6)",
        outer_diameter_mm=180.0,
        flange_thickness_mm=18.0,
        hub_od_mm=95.0,
        total_height_mm=45.0,
        bore_diameter_mm=62.0,
        bore_iso_fit="H7",
        pilot_spigot_od_mm=78.0,
        pilot_spigot_height_mm=6.0,
        pilot_iso_fit="g6",
        bolt_count=6,
        pcd_mm=140.0,
        bolt_hole_diam_mm=10.5,
        bolt_thread_spec=None,
        hub_root_fillet_mm=3.0,
        axial_load_n=5000.0,
    ).model_dump(mode="json"),
    FamilyId.MONOBLOCK_WHEEL: MonoblockWheelParams(
        part_name="ForgedMonoblock_19x8_5J",
        material="AlSi1MgMn (6061-T6)",
        construction="monoblock",
        rim_diameter_inch=19,
        rim_width_j=8.5,
        offset_et_mm=42.0,
        lug_count=5,
        pcd_mm=112.0,
        lug_hole_diam_mm=15.0,
        lug_seat="cone_60",
        centerbore_mm=66.6,
        centerbore_iso_fit="H7",
        hub_od_mm=152.0,
        mounting_pad_thickness_mm=28.0,
        spoke_style="concave_tapered",
        spoke_count=10,
        spoke_width_root_mm=24.0,
        spoke_width_tip_mm=18.0,
        spoke_thickness_mm=20.0,
        barrel_wall_mm=5.5,
        brake_caliper_clearance_radius_mm=195.0,
        max_wheel_load_kg=750.0,
    ).model_dump(mode="json"),
    FamilyId.OPEN_IMPELLER: OpenImpellerParams(
        part_name="OpenImpeller_D160",
        material="AlMgSi1 (6082-T6)",
        outer_diameter_mm=160.0,
        hub_diameter_mm=52.0,
        bore_diameter_mm=25.0,
        bore_iso_fit="H7",
        backplate_thickness_mm=6.0,
        blade_height_mm=22.0,
        blade_count=7,
        blade_thickness_mm=3.5,
        blade_sweep_angle_deg=25.0,
        root_fillet_mm=2.0,
        keyway_width_mm=8.0,
        keyway_depth_mm=3.3,
        operating_rpm=8000.0,
    ).model_dump(mode="json"),
    FamilyId.INVOLUTE_GEAR_SPLINE: InvoluteGearSplineParams(
        part_name="SpurGear_m2_z24",
        material="42CrMo4",
        kind="spur_gear",
        module_mm=2.0,
        teeth_count=24,
        pressure_angle_deg=20.0,
        profile_shift_x=0.0,
        face_width_mm=20.0,
        bore_diameter_mm=16.0,
        bore_iso_fit="H7",
        hub_od_mm=32.0,
        hub_extension_mm=10.0,
        keyway_width_mm=5.0,
        keyway_depth_mm=2.3,
        torque_nm=80.0,
    ).model_dump(mode="json"),
}


def _etrto_cfg(settings: Settings | None = None) -> dict[str, Any]:
    if settings is not None:
        p = settings.data_dir / "etrto_rim_profiles.json"
        if p.is_file():
            return load_etrto_data(p)
    if DEFAULT_ETRTO_PATH.is_file():
        return load_etrto_data(DEFAULT_ETRTO_PATH)
    return load_etrto_data(DEFAULTS_DIR / "etrto_rim_profiles.json")


def _detect_material(text: str, default_material: str) -> tuple[str, bool]:
    low = text.lower()
    mapping = [
        (("6061", "alsi1mgmn"), "AlSi1MgMn (6061-T6)"),
        (("6082", "almgsi1"), "AlMgSi1 (6082-T6)"),
        (("7075", "alzn5"), "AlZn5.5MgCu (7075-T6)"),
        (("42crmo4", "4140"), "42CrMo4"),
        (("s355",), "S355J2"),
        (("304", "1.4301", "rvs"), "RVS 304 (1.4301)"),
        (("ti-6al-4v", "ti6al4v", "grade 5", "titanium", "titaan"), "Ti-6Al-4V (Grade 5)"),
    ]
    for tokens, canonical in mapping:
        if any(tok in low for tok in tokens):
            return canonical, True
    return default_material, False


def _to_float(s: str) -> float:
    return float(s.replace(",", "."))


def _extract_wheel_deterministic(text: str, etrto: dict[str, Any]) -> FamilyIntakeResult:
    extracted: dict[str, Any] = {}
    defaults = dict(DEFAULT_FAMILY_PRESETS[FamilyId.MONOBLOCK_WHEEL])
    notes: list[str] = []

    # Rim size: e.g. 19x8.5J or 20 x 10.5
    m_rim = re.search(r"\b(17|18|19|20|21|22)\s*[xX×]\s*(\d+(?:[.,]\d+)?)\s*[jJ]?\b", text)
    if m_rim:
        extracted["rim_diameter_inch"] = int(m_rim.group(1))
        w = _to_float(m_rim.group(2))
        if 7.0 <= w <= 12.0:
            extracted["rim_width_j"] = w

    # Offset ET: e.g. ET42, ET +35, ET-10
    m_et = re.search(r"\bET\s*[:=]?\s*([+-]?\d+(?:[.,]\d+)?)\b", text, re.I)
    if m_et:
        extracted["offset_et_mm"] = _to_float(m_et.group(1))

    # Bolt pattern: e.g. 5x112, 5x114.3, 5x120
    m_pcd = re.search(r"\b([4-8])\s*[xX×]\s*(\d{2,3}(?:[.,]\d+)?)\b", text)
    if m_pcd:
        lug_c = int(m_pcd.group(1))
        pcd_v = _to_float(m_pcd.group(2))
        if 95.0 <= pcd_v <= 165.1:
            extracted["lug_count"] = lug_c
            extracted["pcd_mm"] = pcd_v

    # Centerbore: e.g. CB 66.6, CB66.6, naaf 57.1, centerbore 72.6
    m_cb = re.search(r"\b(?:CB|naaf(?:gat)?|center\s*bore)\s*[:=Øø]?\s*(\d{2,3}(?:[.,]\d+)?)\b", text, re.I)
    if m_cb:
        cb = _to_float(m_cb.group(1))
        if 50.0 <= cb <= 115.0:
            extracted["centerbore_mm"] = cb

    # Spoke count: e.g. 10-spaaks, 7 spaken, 10 spoke
    m_sp = re.search(r"\b(\d{1,2})\s*[-]?\s*(?:spaaks?|spaken|spokes?)\b", text, re.I)
    if m_sp:
        sc = int(m_sp.group(1))
        if 5 <= sc <= 20:
            extracted["spoke_count"] = sc

    # Spoke style
    low = text.lower()
    if any(k in low for k in ("split-y", "split y", "y-spaak", "y-spoke", "mesh")):
        extracted["spoke_style"] = "split_y"
    elif any(k in low for k in ("concave", "hol", "deep concave", "tapered")):
        extracted["spoke_style"] = "concave_tapered"
    elif any(k in low for k in ("recht", "straight")):
        extracted["spoke_style"] = "straight"

    # Construction: monoblock vs center_only (2-/3-piece)
    if any(k in low for k in ("2-delig", "3-delig", "velghart", "center only", "center_only", "multi-piece")):
        extracted["construction"] = "center_only"
    elif "monoblock" in low or "gesmede" in low or "forged" in low:
        extracted["construction"] = "monoblock"

    # Lug seat: 60° cone vs R13/R14 ball
    if re.search(r"\b60\s*(?:°|deg|graden)?\s*(?:conisch|cone|taper)", text, re.I):
        extracted["lug_seat"] = "cone_60"
    elif re.search(r"\bR14\b", text, re.I):
        extracted["lug_seat"] = "ball_r14"
    elif re.search(r"\bR13\b|bolconisch|ball\s*seat", text, re.I):
        extracted["lug_seat"] = "ball_r13"

    # Spoke thickness & max wheel load if mentioned
    m_st = re.search(r"\b(?:spaakdikte|spoke[_\s]*thickness)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*mm?\b", text, re.I)
    if m_st:
        extracted["spoke_thickness_mm"] = _to_float(m_st.group(1))

    m_load = re.search(r"\b(\d{3,4})\s*kg\b", text, re.I)
    if m_load:
        ld = float(m_load.group(1))
        if 350.0 <= ld <= 1500.0:
            extracted["max_wheel_load_kg"] = ld

    mat, mat_found = _detect_material(text, defaults["material"])
    if mat_found:
        extracted["material"] = mat

    # Part name hint
    if "rim_diameter_inch" in extracted and "rim_width_j" in extracted:
        extracted["part_name"] = f"Wheel_{extracted['rim_diameter_inch']}x{str(extracted['rim_width_j']).replace('.', '_')}J"

    critical_keys = [
        "rim_diameter_inch",
        "rim_width_j",
        "offset_et_mm",
        "lug_count",
        "pcd_mm",
        "centerbore_mm",
        "spoke_count",
        "spoke_thickness_mm",
        "max_wheel_load_kg",
    ]
    missing = [k for k in critical_keys if k not in extracted]
    applied_defaults = {k: defaults[k] for k in missing if k in defaults}
    found_ratio = (len(critical_keys) - len(missing)) / len(critical_keys)
    conf = round(min(0.95, max(0.35, 0.35 + found_ratio * 0.60)), 2)

    if missing:
        notes.append(
            f"Niet expliciet genoemd in brontekst (veilige standaardwaarden ingevuld): {', '.join(missing)}."
        )

    return FamilyIntakeResult(
        family_id=FamilyId.MONOBLOCK_WHEEL,
        extracted_params=extracted,
        missing_params=missing,
        applied_defaults=applied_defaults,
        confidence=conf,
        notes=notes,
    )


def _extract_flange_deterministic(text: str) -> FamilyIntakeResult:
    extracted: dict[str, Any] = {}
    defaults = dict(DEFAULT_FAMILY_PRESETS[FamilyId.PRECISION_FLANGE_HUB])
    notes: list[str] = []

    # Outer diameter: Ø180 flens / OD 180 / buitendiameter 180
    m_od = re.search(r"(?:(?:flens|OD|buitendiameter)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)|[Øø]\s*(\d+(?:[.,]\d+)?)\s*flens)", text, re.I)
    if m_od:
        val = _to_float(m_od.group(1) or m_od.group(2))
        if 30.0 < val <= 600.0:
            extracted["outer_diameter_mm"] = val

    # Bearing / central bore with optional ISO fit: Ø62 H7 / lagerzitting 62 H7 / boring 62
    m_bore = re.search(
        r"(?:lagerzitting|pasboring|boring|bore)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)\s*([A-HJ-NP-Z]{1,2}\d{1,2})?|"
        r"[Øø]\s*(\d+(?:[.,]\d+)?)\s*(H[6-9]|J[S]?[6-8])\b",
        text,
        re.I,
    )
    if m_bore:
        val = _to_float(m_bore.group(1) or m_bore.group(3))
        fit = m_bore.group(2) or m_bore.group(4)
        if 4.0 < val <= 350.0:
            extracted["bore_diameter_mm"] = val
        if fit:
            extracted["bore_iso_fit"] = fit

    # Bolt pattern: 6x Ø10.5 PCD 140 OR 6x M10 PCD 140
    m_bolts = re.search(
        r"(\d{1,2})\s*[xX×]\s*(?:(M\d+(?:[.,]\d+)?)|[Øø]\s*(\d+(?:[.,]\d+)?))\s*(?:op\s*)?(?:PCD|steekcirkel)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)",
        text,
        re.I,
    )
    if m_bolts:
        extracted["bolt_count"] = int(m_bolts.group(1))
        if m_bolts.group(2):
            thr = m_bolts.group(2).upper()
            extracted["bolt_thread_spec"] = thr
            nom_m = re.match(r"M(\d+(?:\.\d+)?)", thr)
            if nom_m:
                extracted["bolt_hole_diam_mm"] = round(float(nom_m.group(1)) * 0.85, 2)
        elif m_bolts.group(3):
            extracted["bolt_hole_diam_mm"] = _to_float(m_bolts.group(3))
        extracted["pcd_mm"] = _to_float(m_bolts.group(4))
    else:
        m_pcd = re.search(r"\b(?:PCD|steekcirkel)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
        if m_pcd:
            extracted["pcd_mm"] = _to_float(m_pcd.group(1))

    # Flange thickness & total height & hub OD
    m_ft = re.search(r"\b(?:flensdikte|dikte|thickness)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*mm?\b", text, re.I)
    if m_ft:
        extracted["flange_thickness_mm"] = _to_float(m_ft.group(1))

    m_h = re.search(r"\b(?:totale\s*hoogte|hoogte|height|lengte)\s*[:=]?\s*(\d+(?:[.,]\d+)?)\s*mm?\b", text, re.I)
    if m_h:
        extracted["total_height_mm"] = _to_float(m_h.group(1))

    m_hub = re.search(r"\b(?:naaf(?:diameter|\s*OD)?|hub[_\s]*od)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    if m_hub:
        extracted["hub_od_mm"] = _to_float(m_hub.group(1))

    mat, mat_found = _detect_material(text, defaults["material"])
    if mat_found:
        extracted["material"] = mat

    critical_keys = [
        "outer_diameter_mm",
        "flange_thickness_mm",
        "hub_od_mm",
        "total_height_mm",
        "bore_diameter_mm",
        "bolt_count",
        "pcd_mm",
        "bolt_hole_diam_mm",
    ]
    missing = [k for k in critical_keys if k not in extracted]
    applied_defaults = {k: defaults[k] for k in missing if k in defaults}
    found_ratio = (len(critical_keys) - len(missing)) / len(critical_keys)
    conf = round(min(0.95, max(0.35, 0.35 + found_ratio * 0.60)), 2)

    if missing:
        notes.append(f"Niet expliciet genoemd (standaardwaarden voorgesteld): {', '.join(missing)}.")

    return FamilyIntakeResult(
        family_id=FamilyId.PRECISION_FLANGE_HUB,
        extracted_params=extracted,
        missing_params=missing,
        applied_defaults=applied_defaults,
        confidence=conf,
        notes=notes,
    )


def _extract_impeller_deterministic(text: str) -> FamilyIntakeResult:
    extracted: dict[str, Any] = {}
    defaults = dict(DEFAULT_FAMILY_PRESETS[FamilyId.OPEN_IMPELLER])
    notes: list[str] = []

    m_od = re.search(r"(?:waaier|impeller|OD|buitendiameter)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    if m_od:
        val = _to_float(m_od.group(1))
        if 40.0 < val <= 500.0:
            extracted["outer_diameter_mm"] = val

    m_bore = re.search(r"(?:asboring|boring|asgat|bore)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    if m_bore:
        val = _to_float(m_bore.group(1))
        if 6.0 < val <= 150.0:
            extracted["bore_diameter_mm"] = val

    m_bl = re.search(r"\b(\d{1,2})\s*(?:schoepen|bladen|blades|vanes)\b", text, re.I)
    if m_bl:
        cnt = int(m_bl.group(1))
        if 3 <= cnt <= 24:
            extracted["blade_count"] = cnt

    m_rpm = re.search(r"\b(\d{3,5})\s*(?:rpm|omw/min|toeren)\b", text, re.I)
    if m_rpm:
        rpm = float(m_rpm.group(1))
        if 100.0 <= rpm <= 60000.0:
            extracted["operating_rpm"] = rpm

    m_sw = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:°|deg|graden)\s*(?:sweep|gebogen|achterover)?", text, re.I)
    if m_sw:
        ang = _to_float(m_sw.group(1))
        if 0.0 <= ang <= 55.0:
            extracted["blade_sweep_angle_deg"] = ang

    mat, mat_found = _detect_material(text, defaults["material"])
    if mat_found:
        extracted["material"] = mat

    critical_keys = [
        "outer_diameter_mm",
        "hub_diameter_mm",
        "bore_diameter_mm",
        "blade_count",
        "blade_height_mm",
        "blade_thickness_mm",
        "operating_rpm",
    ]
    missing = [k for k in critical_keys if k not in extracted]
    applied_defaults = {k: defaults[k] for k in missing if k in defaults}
    found_ratio = (len(critical_keys) - len(missing)) / len(critical_keys)
    conf = round(min(0.95, max(0.35, 0.35 + found_ratio * 0.60)), 2)

    if missing:
        notes.append(f"Niet expliciet genoemd (standaardwaarden voorgesteld): {', '.join(missing)}.")

    return FamilyIntakeResult(
        family_id=FamilyId.OPEN_IMPELLER,
        extracted_params=extracted,
        missing_params=missing,
        applied_defaults=applied_defaults,
        confidence=conf,
        notes=notes,
    )


def _extract_gear_spline_deterministic(text: str) -> FamilyIntakeResult:
    extracted: dict[str, Any] = {}
    defaults = dict(DEFAULT_FAMILY_PRESETS[FamilyId.INVOLUTE_GEAR_SPLINE])
    notes: list[str] = []

    if re.search(r"\b(?:5480|spline|vertande\s*as|spie-?as)\b", text, re.I):
        extracted["kind"] = "din5480_external_spline"
        extracted["pressure_angle_deg"] = 30.0
    m_mod = re.search(r"\b(?:moduul|module|m)\s*[=:]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    if m_mod:
        val = _to_float(m_mod.group(1))
        if 0.5 <= val <= 12.0:
            extracted["module_mm"] = val
    m_z = re.search(r"\b(?:z\s*[=:]?\s*(\d{1,3})|(\d{1,3})\s*tanden)\b", text, re.I)
    if m_z:
        z = int(m_z.group(1) or m_z.group(2))
        if 8 <= z <= 120:
            extracted["teeth_count"] = z
    m_b = re.search(r"\b(?:breedte|tandbreedte|face\s*width|b)\s*[=:]?\s*(\d+(?:[.,]\d+)?)\s*mm?", text, re.I)
    if m_b:
        b = _to_float(m_b.group(1))
        if 3.0 <= b <= 200.0:
            extracted["face_width_mm"] = b
    m_bore = re.search(r"\b(?:boring|asgat|bore)\s*[Øø:=]?\s*(\d+(?:[.,]\d+)?)", text, re.I)
    if m_bore:
        extracted["bore_diameter_mm"] = _to_float(m_bore.group(1))
    mat, mat_found = _detect_material(text, defaults["material"])
    if mat_found:
        extracted["material"] = mat

    critical_keys = ["module_mm", "teeth_count", "face_width_mm", "bore_diameter_mm"]
    missing = [k for k in critical_keys if k not in extracted]
    applied_defaults = {k: defaults[k] for k in missing if k in defaults}
    conf = round(min(0.95, max(0.35, 0.35 + ((len(critical_keys) - len(missing)) / len(critical_keys)) * 0.6)), 2)
    if missing:
        notes.append(f"Niet expliciet genoemd (standaardwaarden voorgesteld): {', '.join(missing)}.")
    return FamilyIntakeResult(
        family_id=FamilyId.INVOLUTE_GEAR_SPLINE,
        extracted_params=extracted,
        missing_params=missing,
        applied_defaults=applied_defaults,
        confidence=conf,
        notes=notes,
    )


def extract_family_params_deterministic(
    family_id: FamilyId,
    text: str,
    settings: Settings | None = None,
) -> FamilyIntakeResult:
    """Offline/fallback deterministic NLP/regex parameter extractor (zero LLM calls)."""
    if family_id == FamilyId.MONOBLOCK_WHEEL:
        return _extract_wheel_deterministic(text, _etrto_cfg(settings))
    if family_id == FamilyId.PRECISION_FLANGE_HUB:
        return _extract_flange_deterministic(text)
    if family_id == FamilyId.OPEN_IMPELLER:
        return _extract_impeller_deterministic(text)
    if family_id == FamilyId.INVOLUTE_GEAR_SPLINE:
        return _extract_gear_spline_deterministic(text)
    raise ValueError(f"Unsupported family_id: {family_id}")


_INTAKE_SYSTEM_PROMPT = """You extract ONLY structured engineering parameters for a deterministic 3D product family from a customer RFQ email, specification text, or rough sketch.
CRITICAL RULES (ZERO-AI CAD CODE):
- NEVER generate Python code, build123d code, or freeform 3D geometry.
- Output ONLY valid JSON matching FamilyIntakeResult:
  {
    "family_id": "<family_id>",
    "extracted_params": { ... ONLY parameters clearly stated in the input ... },
    "missing_params": ["param_name_1", ...],
    "applied_defaults": { "param_name_1": <sensible default>, ... },
    "confidence": 0.0..1.0,
    "notes": ["..."]
  }
- Use exact field names from the provided JSON schema.
- For unmentioned critical parameters, list them in `missing_params` and propose safe workshop values in `applied_defaults`."""


async def run_family_parameter_intake(
    family_id: FamilyId,
    text: str,
    *,
    settings: Settings,
    llm: Any = None,
    sketch_image_path: Path | None = None,
) -> FamilyIntakeResult:
    """Extract `FamilyIntakeResult` using `deepseek-flash` when enabled, with deterministic fallback."""
    from app.services.deepseek_client import MockDeepSeekClient

    fallback = extract_family_params_deterministic(family_id, text or "", settings=settings)

    if llm is None or isinstance(llm, MockDeepSeekClient) or not settings.llm_enabled:
        return fallback

    schema_map = {
        FamilyId.PRECISION_FLANGE_HUB: FlangeHubParams.model_json_schema(),
        FamilyId.MONOBLOCK_WHEEL: MonoblockWheelParams.model_json_schema(),
        FamilyId.OPEN_IMPELLER: OpenImpellerParams.model_json_schema(),
        FamilyId.INVOLUTE_GEAR_SPLINE: InvoluteGearSplineParams.model_json_schema(),
    }
    etrto = _etrto_cfg(settings)
    preset_summary = json.dumps(
        {
            "common_bolt_presets": etrto.get("common_bolt_presets", {}),
            "supported_materials": list((etrto.get("fem_materials") or {}).keys()),
            "default_preset": DEFAULT_FAMILY_PRESETS[family_id],
        },
        indent=1,
    )

    try:
        from app.services.deepseek_client import ExtractionImage, LLMTrace

        trace = LLMTrace()
        images = [ExtractionImage("sketch", sketch_image_path)] if (sketch_image_path and sketch_image_path.is_file()) else []

        async def build():
            img_parts = await llm._image_parts(images, trace=trace) if images else []
            user_text = (
                f"Target family_id: {family_id.value}\n\n"
                f"Pydantic Parameter Schema:\n{json.dumps(schema_map[family_id], indent=1)}\n\n"
                f"Reference Presets & Materials:\n{preset_summary}\n\n"
                f"Customer Input Text:\n{(text or '').strip()}"
            )
            return [
                {"role": "system", "content": _INTAKE_SYSTEM_PROMPT},
                {"role": "user", "content": [{"type": "text", "text": user_text}, *img_parts]},
            ]

        def validate(obj: Any) -> FamilyIntakeResult:
            if not isinstance(obj, dict):
                raise ValueError("Expected JSON object for FamilyIntakeResult")
            obj["family_id"] = family_id.value
            return FamilyIntakeResult.model_validate(obj)

        res = await llm._json(settings.deepseek_vision_model, build, "family_intake", trace, validate)
        # Merge any deterministic high-confidence detections if LLM missed them
        if not res.extracted_params and fallback.extracted_params:
            return fallback
        return res
    except Exception as exc:  # noqa: BLE001
        log.warning("DeepSeek family intake failed, falling back to deterministic extractor: %s", exc)
        return fallback
