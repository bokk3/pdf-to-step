"""Deterministic EN ISO 286 & ISO 2768 QC inspection planner (SPEC_V3_0 §3).

Uses ``app.services.iso286`` directly — never rewrites lookup tables.
"""

from __future__ import annotations

import re

from app.schemas.part_spec import (
    BossCircle,
    BossRect,
    Hole,
    PartSpec,
    PocketCircle,
    PocketRect,
    ProfileGroove,
    Slot,
)
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.iso286 import lookup_iso2768_linear, lookup_iso286

_ISO286_FIT_RE = re.compile(r"\b([A-Za-z]{1,2}\s*\d{1,2})\b")
_PLUS_MINUS_RE = re.compile(r"(?:±|\+/-)\s*(\d+(?:[.,]\d+)?)")
_ASYM_TOL_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*/\s*([+-]?\d+(?:[.,]\d+)?)")
_ISO2768_CLASS_RE = re.compile(r"2768\s*[-–]?\s*([fmcv])\b", re.I)


def parse_iso2768_class(general_tolerance: str | None) -> str:
    """Extract linear tolerance class ('f', 'm', 'c', 'v') from e.g. 'ISO 2768-mK'."""
    if not general_tolerance:
        return "m"
    m = _ISO2768_CLASS_RE.search(general_tolerance)
    if m:
        return m.group(1).lower()
    m2 = re.search(r"2768\s*[-–]?\s*([fmcv])[hkl]?", general_tolerance, re.I)
    return m2.group(1).lower() if m2 else "m"


def resolve_dimension_tolerance(
    nominal_mm: float,
    tolerance_str: str | None,
    iso2768_class: str = "m",
) -> tuple[str, float, float, float, float, bool]:
    """Resolve ``(tol_label, min_mm, max_mm, lower_um, upper_um, is_tight)``."""
    tol = (tolerance_str or "").strip()
    if tol:
        # 1. Try EN ISO 286 fit code (e.g. H7, g6, JS7, f7)
        m_fit = _ISO286_FIT_RE.search(tol)
        if m_fit:
            fit_code = m_fit.group(1).replace(" ", "")
            try:
                res = lookup_iso286(nominal_mm, fit_code)
                return (
                    res.iso_class,
                    res.min_mm,
                    res.max_mm,
                    res.lower_dev_um,
                    res.upper_dev_um,
                    True,
                )
            except ValueError:
                pass

        # 2. Try symmetric ±0.02 or +/-0.02
        m_pm = _PLUS_MINUS_RE.search(tol)
        if m_pm:
            v = float(m_pm.group(1).replace(",", "."))
            dev_um = round(v * 1000.0, 2)
            return (
                f"±{v:g}",
                round(nominal_mm - v, 4),
                round(nominal_mm + v, 4),
                -dev_um,
                dev_um,
                v <= 0.05,
            )

        # 3. Try asymmetric +0.015/0 or +0.02/-0.01
        m_asym = _ASYM_TOL_RE.search(tol)
        if m_asym:
            a = float(m_asym.group(1).replace(",", "."))
            b = float(m_asym.group(2).replace(",", "."))
            lo, hi = min(a, b), max(a, b)
            return (
                tol,
                round(nominal_mm + lo, 4),
                round(nominal_mm + hi, 4),
                round(lo * 1000.0, 2),
                round(hi * 1000.0, 2),
                (hi - lo) <= 0.08,
            )

    # 4. Fallback: ISO 2768-1 linear general tolerance
    gen = lookup_iso2768_linear(nominal_mm, iso2768_class)
    dev_um = round(gen.plus_minus_mm * 1000.0, 2)
    return (
        f"ISO 2768-{gen.tolerance_class}",
        gen.min_mm,
        gen.max_mm,
        -dev_um,
        dev_um,
        False,
    )


def suggest_instrument(
    *,
    kind: str,
    nominal_mm: float | None,
    tolerance_width_mm: float | None,
    thread: str | None = None,
) -> str:
    if thread:
        return f"Draadkaliber {thread} 6H (GO / NO-GO)"
    if kind == "visual":
        return "Visuele controle / ruwheidsmeter"
    if kind == "depth":
        return "Dieptemicrometer" if (tolerance_width_mm or 1.0) <= 0.05 else "Diepteschuifmaat"
    if kind == "hole":
        if (tolerance_width_mm or 1.0) <= 0.04:
            if (nominal_mm or 0.0) <= 12.0:
                return "Pasdoorn (GO / NO-GO) / binnentaster"
            return "3-punts binnenmicrometer / pasdoorn"
        return "Schuifmaat (binnenbekken)"
    if kind == "shaft":
        if (tolerance_width_mm or 1.0) <= 0.04:
            return "Buitenmicrometer (schroefmaat)"
        return "Schuifmaat"
    if (tolerance_width_mm or 1.0) <= 0.04:
        return "Buitenmicrometer / CMM"
    return "Schuifmaat"


def build_qc_plan(spec: PartSpec, *, job_id: str, version: int) -> QCInspectionPlan:
    """Extract deterministic, ballooned QC inspection plan (QC-01, QC-02, ...) from PartSpec v2.0."""
    iso2768_cls = parse_iso2768_class(spec.general_tolerance)
    gen_tol_label = spec.general_tolerance or f"ISO 2768-{iso2768_cls}K"
    items: list[QCSpecItem] = []

    def add_item(**kwargs) -> None:
        balloon = f"QC-{len(items) + 1:02d}"
        items.append(QCSpecItem(balloon_id=balloon, **kwargs))

    # 1. Critical fits & threads first (most important on the shopfloor)
    for feat in spec.features:
        if getattr(feat, "existing_in_blank", False):
            continue
        if isinstance(feat, Hole):
            qty = len(feat.positions())
            if feat.thread:
                depth_txt = (
                    f"↧{feat.thread_depth:g}"
                    if feat.thread_depth
                    else ("THRU" if feat.through_all else f"↧{feat.depth:g}")
                )
                add_item(
                    feature_id=feat.id,
                    label=f"Schroefdraad {qty}x {feat.thread} {depth_txt} ({feat.face})",
                    check_type="thread_gauge",
                    nominal_mm=feat.diameter,
                    tolerance_class="6H",
                    suggested_instrument=suggest_instrument(
                        kind="thread", nominal_mm=feat.diameter, tolerance_width_mm=None, thread=feat.thread
                    ),
                    quantity=qty,
                    face=feat.face,
                    critical=True,
                )
            else:
                tol_cls, lo, hi, lo_um, hi_um, is_tight = resolve_dimension_tolerance(
                    feat.diameter, feat.tolerance, iso2768_cls
                )
                width = hi - lo
                add_item(
                    feature_id=feat.id,
                    label=f"Boring {qty}x Ø{feat.diameter:g} {tol_cls} ({feat.face})",
                    check_type="dimension",
                    nominal_mm=feat.diameter,
                    tolerance_class=tol_cls,
                    lower_dev_um=lo_um,
                    upper_dev_um=hi_um,
                    min_mm=lo,
                    max_mm=hi,
                    suggested_instrument=suggest_instrument(
                        kind="hole", nominal_mm=feat.diameter, tolerance_width_mm=width
                    ),
                    quantity=qty,
                    face=feat.face,
                    critical=is_tight,
                )
            if feat.counterbore:
                cb = feat.counterbore
                tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(cb.diameter, None, iso2768_cls)
                add_item(
                    feature_id=feat.id,
                    label=f"Verzinking {qty}x Ø{cb.diameter:g} x ↧{cb.depth:g} ({feat.face})",
                    check_type="dimension",
                    nominal_mm=cb.diameter,
                    tolerance_class=tol_cls,
                    lower_dev_um=lo_um,
                    upper_dev_um=hi_um,
                    min_mm=lo,
                    max_mm=hi,
                    suggested_instrument="Schuifmaat / diepteschuifmaat",
                    quantity=qty,
                    face=feat.face,
                    critical=False,
                )

    # 2. Outer stock dimensions (L, W, T) under ISO 2768
    for dim_label, val in (
        ("Buitenmaat Lengte (X)", spec.stock.length_x),
        ("Buitenmaat Breedte (Y)", spec.stock.width_y),
        ("Buitenmaat Dikte (Z)", spec.stock.thickness_z),
    ):
        tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(val, None, iso2768_cls)
        add_item(
            feature_id="stock",
            label=dim_label,
            check_type="dimension",
            nominal_mm=val,
            tolerance_class=tol_cls,
            lower_dev_um=lo_um,
            upper_dev_um=hi_um,
            min_mm=lo,
            max_mm=hi,
            suggested_instrument="Schuifmaat / hoogtemeter",
            quantity=1,
            face="top",
            critical=False,
        )

    # 3. Pockets, slots & bosses (key widths / diameters / depths)
    for feat in spec.features:
        if getattr(feat, "existing_in_blank", False):
            continue
        if isinstance(feat, PocketRect):
            qty = len(feat.positions())
            for lbl, val, kind in (
                (f"Kamer {feat.id} lengte ({feat.face})", feat.length_x, "hole"),
                (f"Kamer {feat.id} breedte ({feat.face})", feat.width_y, "hole"),
            ):
                tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(val, None, iso2768_cls)
                add_item(
                    feature_id=feat.id,
                    label=lbl,
                    check_type="dimension",
                    nominal_mm=val,
                    tolerance_class=tol_cls,
                    lower_dev_um=lo_um,
                    upper_dev_um=hi_um,
                    min_mm=lo,
                    max_mm=hi,
                    suggested_instrument=suggest_instrument(kind=kind, nominal_mm=val, tolerance_width_mm=hi - lo),
                    quantity=qty,
                    face=feat.face,
                )
            if not feat.through_all and feat.depth:
                tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.depth, None, iso2768_cls)
                add_item(
                    feature_id=feat.id,
                    label=f"Kamer {feat.id} diepte ({feat.face})",
                    check_type="dimension",
                    nominal_mm=feat.depth,
                    tolerance_class=tol_cls,
                    lower_dev_um=lo_um,
                    upper_dev_um=hi_um,
                    min_mm=lo,
                    max_mm=hi,
                    suggested_instrument=suggest_instrument(kind="depth", nominal_mm=feat.depth, tolerance_width_mm=hi - lo),
                    quantity=qty,
                    face=feat.face,
                )
        elif isinstance(feat, PocketCircle):
            qty = len(feat.positions())
            tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.diameter, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Ronde kamer {feat.id} Ø{feat.diameter:g} ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.diameter,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument=suggest_instrument(kind="hole", nominal_mm=feat.diameter, tolerance_width_mm=hi - lo),
                quantity=qty,
                face=feat.face,
            )
            if not feat.through_all and feat.depth:
                tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.depth, None, iso2768_cls)
                add_item(
                    feature_id=feat.id,
                    label=f"Ronde kamer {feat.id} diepte ({feat.face})",
                    check_type="dimension",
                    nominal_mm=feat.depth,
                    tolerance_class=tol_cls,
                    lower_dev_um=lo_um,
                    upper_dev_um=hi_um,
                    min_mm=lo,
                    max_mm=hi,
                    suggested_instrument="Diepteschuifmaat",
                    quantity=qty,
                    face=feat.face,
                )
        elif isinstance(feat, Slot):
            tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.width, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Sleuf {feat.id} breedte ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.width,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument="Schuifmaat / eindmaten",
                quantity=1,
                face=feat.face,
            )
        elif isinstance(feat, ProfileGroove):
            preset_lbl = f" [{feat.standard_preset}]" if feat.standard_preset else ""
            tol_w, lo_w, hi_w, lo_w_um, hi_w_um, _ = resolve_dimension_tolerance(feat.width, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Groef {feat.id} ({feat.section_type}{preset_lbl}) breedte {feat.width:g} mm ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.width,
                tolerance_class=tol_w,
                lower_dev_um=lo_w_um,
                upper_dev_um=hi_w_um,
                min_mm=lo_w,
                max_mm=hi_w,
                suggested_instrument="Schuifmaat / eindmaten",
                quantity=1,
                face=feat.face,
                critical=feat.is_undercut or bool(feat.standard_preset),
            )
            tol_d, lo_d, hi_d, lo_d_um, hi_d_um, _ = resolve_dimension_tolerance(feat.depth, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Groef {feat.id} diepte {feat.depth:g} mm ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.depth,
                tolerance_class=tol_d,
                lower_dev_um=lo_d_um,
                upper_dev_um=hi_d_um,
                min_mm=lo_d,
                max_mm=hi_d,
                suggested_instrument="Diepteschuifmaat / dieptemicrometer",
                quantity=1,
                face=feat.face,
                critical=feat.is_undercut,
            )
        elif isinstance(feat, BossCircle):
            tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.diameter, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Nok {feat.id} Ø{feat.diameter:g} ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.diameter,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument=suggest_instrument(kind="shaft", nominal_mm=feat.diameter, tolerance_width_mm=hi - lo),
                quantity=len(feat.positions()),
                face=feat.face,
            )
        elif isinstance(feat, BossRect):
            tol_cls, lo, hi, lo_um, hi_um, _ = resolve_dimension_tolerance(feat.height, None, iso2768_cls)
            add_item(
                feature_id=feat.id,
                label=f"Nok {feat.id} hoogte ({feat.face})",
                check_type="dimension",
                nominal_mm=feat.height,
                tolerance_class=tol_cls,
                lower_dev_um=lo_um,
                upper_dev_um=hi_um,
                min_mm=lo,
                max_mm=hi,
                suggested_instrument="Hoogtemeter / diepteschuifmaat",
                quantity=len(feat.positions()),
                face=feat.face,
            )

    # 4. GD&T & Surface finish checks
    for gdt in spec.drawing_metadata.gdt:
        datums = "/".join(gdt.datums) if gdt.datums else "-"
        add_item(
            feature_id=gdt.feature_id,
            label=f"Vorm/plaatstoel. {gdt.characteristic} {gdt.tolerance_mm:g} mm [{datums}]",
            check_type="visual",
            nominal_mm=0.0,
            min_mm=0.0,
            max_mm=gdt.tolerance_mm,
            tolerance_class="ISO 1101",
            suggested_instrument="Meetklok / CMM / vlakplaat",
            critical=True,
            notes=gdt.note or None,
        )

    # 4b. v6.0a Layer-0 PMI / Process Attribute checks (grinding, heat treatment, EDM, anodizing, engraving)
    for pa in getattr(spec, "process_attributes", []) or []:
        fid = pa.target.split(":")[1] if pa.target.startswith("feature:") and len(pa.target.split(":")) == 3 else None
        if pa.process in ("surface_grinding", "cylindrical_grinding", "honing"):
            tol_val = pa.parallelism_mm or pa.flatness_mm
            proc_nl = {
                "surface_grinding": "Vlakslijpen",
                "cylindrical_grinding": "Rondslijpen",
                "honing": "Honen",
            }[pa.process]
            tol_parts = []
            if pa.parallelism_mm:
                tol_parts.append(f"// {pa.parallelism_mm:g} mm")
            if pa.flatness_mm:
                tol_parts.append(f"vlakheid {pa.flatness_mm:g} mm")
            if pa.ra_um:
                tol_parts.append(f"Ra {pa.ra_um:g} µm")
            add_item(
                feature_id=fid,
                label=f"{proc_nl} ({pa.target}) {' · '.join(tol_parts) if tol_parts else ''}".strip(),
                check_type="visual",
                nominal_mm=0.0 if tol_val else None,
                min_mm=0.0 if tol_val else None,
                max_mm=tol_val,
                tolerance_class=f"Ra {pa.ra_um:g}" if pa.ra_um else "Slijpcontrole",
                suggested_instrument="Meetklok / vlakplaat / ruwheidsmeter",
                critical=True,
                notes=pa.note or (f"Slijpovermaat +{pa.stock_allowance_mm:g} mm vóór nabewerking" if pa.stock_allowance_mm else None),
            )
        elif pa.process == "heat_treatment":
            add_item(
                feature_id=fid,
                label=f"Hardheidscontrole {pa.hardness_hrc or 'conform tekening'} ({pa.target})",
                check_type="visual",
                tolerance_class=pa.hardness_hrc or "Warmtebehandeling",
                suggested_instrument="Hardheidsmeter (HRC) / warmtebehandelingscertificaat",
                critical=True,
                notes=pa.note or "2-staps routing: zacht voorbewerken → harden → naslijpen",
            )
        elif pa.process == "wire_edm":
            add_item(
                feature_id=fid,
                label=f"Draadvonken (EDM) contour & scherpe hoeken ({pa.target})",
                check_type="visual",
                tolerance_class="EDM",
                suggested_instrument="Profielprojector / CMM",
                critical=True,
                notes=pa.note or None,
            )
        elif pa.process == "anodizing":
            laag = f"{pa.coating_thickness_um:g} µm" if pa.coating_thickness_um else "conform spec"
            add_item(
                feature_id=fid,
                label=f"Anodiseerlaag {laag} ({pa.target})",
                check_type="visual",
                tolerance_class=laag,
                suggested_instrument="Laagdiktemeter / visuele controle",
                critical=True,
                notes=pa.note or None,
            )
        elif pa.process == "engraving":
            add_item(
                feature_id=fid,
                label=f"Gravure '{pa.engraving_text or pa.id}' ({pa.target})",
                check_type="visual",
                tolerance_class="Markering",
                suggested_instrument="Visuele controle",
                critical=False,
                notes=pa.note or None,
            )

    # 5. Fixed workshop visual checks
    add_item(
        feature_id=None,
        label=f"Kanten gebroken & braamvrij ({spec.drawing_metadata.edge_break_note})",
        check_type="visual",
        tolerance_class="ISO 13715",
        suggested_instrument="Visuele controle",
        critical=False,
    )
    add_item(
        feature_id=None,
        label=f"Oppervlakteruwheid conform tekening ({spec.drawing_metadata.surface_finish})",
        check_type="visual",
        tolerance_class="ISO 21920-1",
        suggested_instrument="Ruwheidsmeter / vergelijkingsplaat",
        critical=False,
    )

    return QCInspectionPlan(
        job_id=job_id,
        version=version,
        part_name=spec.part_name or spec.part_number or job_id,
        part_number=spec.part_number or spec.drawing_metadata.drawing_number,
        revision=spec.revision or spec.drawing_metadata.revision,
        material=spec.material,
        general_tolerance=gen_tol_label,
        items=items,
    )


def evaluate_measurement(
    item: QCSpecItem,
    *,
    measured_mm: float | None,
    bool_result: bool | None,
    waived: bool = False,
) -> tuple[str, float | None]:
    """Compute ``(status, deviation_um)`` for a single measurement entry."""
    if waived:
        return "WAIVED", None

    if item.check_type == "dimension" and item.min_mm is not None and item.max_mm is not None:
        if measured_mm is None:
            return "PENDING", None
        tol_eps = 1e-6
        ok = (item.min_mm - tol_eps) <= measured_mm <= (item.max_mm + tol_eps)
        dev_um = round((measured_mm - item.nominal_mm) * 1000.0, 1) if item.nominal_mm is not None else None
        return ("PASS" if ok else "FAIL"), dev_um

    # thread_gauge / visual checks use boolean GO/NO-GO
    if bool_result is None:
        return "PENDING", None
    return ("PASS" if bool_result else "FAIL"), None
