"""Rotational EN ISO 286 QC Plan Builder for PartSpec v3.0 (SPEC_V4_5 §6.2).

Extracts:
- External shaft fits (h6/g6/k6/m6) & internal bore fits (H7/H8) via `iso286.lookup_iso286`
- Automatic circular runout (`↗`) / concentricity (`◎`) checks on fitted journals & bores
- Surface roughness (Ra), external/internal thread ring/plug gauges, grooves,
  polar bolt circles (PCD), and wrench flats (SW).
"""

from __future__ import annotations

from app.schemas.part_spec_v3 import PartSpecV3
from app.schemas.qc_report import QCInspectionPlan, QCSpecItem
from app.services.iso286 import lookup_iso2768_linear, lookup_iso286
from app.services.turn_mill.profile_validator import validate_revolve_profile


def _iso2768_pm(nominal_mm: float, tol_class: str) -> float:
    try:
        return lookup_iso2768_linear(max(0.5, min(nominal_mm, 4000.0)), tol_class).plus_minus_mm
    except ValueError:
        return 0.1


def _instrument_for_fit(kind: str, diam_mm: float, width_um: float) -> str:
    if kind == "shaft":
        return "Buitenmicrometer 0,001 mm" if width_um <= 25.0 else "Buitenmicrometer 0,01 mm"
    if diam_mm <= 100.0 and width_um <= 40.0:
        return "3-punts binnenmicrometer / kaliberpen"
    return "Binnenmicrometer / CMM"


def build_rotational_qc_plan(
    spec: PartSpecV3,
    *,
    job_id: str,
    version: int = 1,
) -> QCInspectionPlan:
    """Build a ballooned v3.0 QCInspectionPlan directly from `PartSpecV3`."""
    items: list[QCSpecItem] = []
    counter = 0

    def next_balloon() -> str:
        nonlocal counter
        counter += 1
        return f"QC-{counter:02d}"

    gen_tol = spec.general_tolerance or "ISO 2768-mK"
    tol_class = "f" if "-f" in gen_tol.lower() else ("c" if "-c" in gen_tol.lower() else "m")

    if spec.revolve_profile is not None:
        val = validate_revolve_profile(spec.revolve_profile)
        datum = spec.revolve_profile.datum_axis_ref or "A"

        # 1. Overall envelope checks (Length & Max OD)
        len_tol = _iso2768_pm(val.total_length_mm, tol_class)
        items.append(
            QCSpecItem(
                balloon_id=next_balloon(),
                feature_id="envelope_length",
                label=f"Totale lengte L={val.total_length_mm:g} mm",
                check_type="dimension",
                nominal_mm=val.total_length_mm,
                tolerance_class=gen_tol,
                upper_dev_um=round(len_tol * 1000.0, 1),
                lower_dev_um=round(-len_tol * 1000.0, 1),
                min_mm=round(val.total_length_mm - len_tol, 4),
                max_mm=round(val.total_length_mm + len_tol, 4),
                suggested_instrument="Schuifmaat / hoogtemeter",
                face="axial",
                critical=False,
            )
        )
        od_tol = _iso2768_pm(val.max_od_mm, tol_class)
        items.append(
            QCSpecItem(
                balloon_id=next_balloon(),
                feature_id="envelope_max_od",
                label=f"Grootste buitendiameter Ø{val.max_od_mm:g} mm",
                check_type="dimension",
                nominal_mm=val.max_od_mm,
                tolerance_class=gen_tol,
                upper_dev_um=round(od_tol * 1000.0, 1),
                lower_dev_um=round(-od_tol * 1000.0, 1),
                min_mm=round(val.max_od_mm - od_tol, 4),
                max_mm=round(val.max_od_mm + od_tol, 4),
                suggested_instrument="Schuifmaat / buitenmicrometer",
                face="od",
                critical=False,
            )
        )

        # 2. ISO 286 Shaft & Bore fits + Runout (↗) + Roughness (Ra)
        seen_fits: set[tuple[str, float, str]] = set()
        seen_runout: set[tuple[str, float]] = set()

        for side, chain in (("od", spec.revolve_profile.od_vertices), ("id", spec.revolve_profile.id_vertices)):
            for idx, v in enumerate(chain):
                diam = round(2.0 * v.r_mm, 4)
                if diam <= 0.0:
                    continue

                if v.iso_fit:
                    key = (side, diam, v.iso_fit)
                    if key not in seen_fits:
                        seen_fits.add(key)
                        try:
                            fit = lookup_iso286(diam, v.iso_fit)
                            items.append(
                                QCSpecItem(
                                    balloon_id=next_balloon(),
                                    feature_id=f"{side}_fit_{idx}",
                                    label=(
                                        f"{'Aspassing' if side == 'od' else 'Boringpassing'} Ø{diam:g} {v.iso_fit} "
                                        f"(Z={v.z_mm:g})"
                                    ),
                                    check_type="dimension",
                                    nominal_mm=diam,
                                    tolerance_class=v.iso_fit,
                                    upper_dev_um=fit.upper_dev_um,
                                    lower_dev_um=fit.lower_dev_um,
                                    min_mm=fit.min_mm,
                                    max_mm=fit.max_mm,
                                    suggested_instrument=_instrument_for_fit(
                                        fit.feature_kind, diam, fit.tolerance_band_um
                                    ),
                                    face=side,
                                    critical=True,
                                    notes=f"EN ISO 286 ({fit.feature_kind}): {fit.min_mm:.4f} – {fit.max_mm:.4f} mm",
                                )
                            )
                        except ValueError:
                            items.append(
                                QCSpecItem(
                                    balloon_id=next_balloon(),
                                    feature_id=f"{side}_fit_{idx}",
                                    label=f"{'Aspassing' if side == 'od' else 'Boringpassing'} Ø{diam:g} {v.iso_fit}",
                                    check_type="dimension",
                                    nominal_mm=diam,
                                    tolerance_class=v.iso_fit,
                                    suggested_instrument="Micrometer / CMM",
                                    face=side,
                                    critical=True,
                                )
                            )

                # Automatic circular runout (↗) on every fitted diameter or explicit runout_tol_mm
                if v.iso_fit or v.runout_tol_mm is not None:
                    rkey = (side, diam)
                    if rkey not in seen_runout:
                        seen_runout.add(rkey)
                        rtol = float(v.runout_tol_mm) if v.runout_tol_mm is not None else 0.02
                        instr = (
                            "Tussen centers op meetbank + meetklok 0,001 mm"
                            if side == "od" and not spec.revolve_profile.id_vertices
                            else "Prisma-blok + meetklok 0,001 mm"
                        )
                        items.append(
                            QCSpecItem(
                                balloon_id=next_balloon(),
                                feature_id=f"{side}_runout_{idx}",
                                label=f"Rondloop / slingering ↗ {rtol:g} | {datum} op Ø{diam:g}",
                                check_type="dimension",
                                nominal_mm=0.0,
                                tolerance_class=f"↗ {rtol:g} {datum}",
                                upper_dev_um=round(rtol * 1000.0, 1),
                                lower_dev_um=0.0,
                                min_mm=0.0,
                                max_mm=round(rtol, 4),
                                suggested_instrument=instr,
                                face=side,
                                critical=True,
                                notes=f"Totale uitlezing (TIR) <= {rtol:g} mm t.o.v. spilas-datum {datum}.",
                            )
                        )

                if v.roughness_ra is not None and v.roughness_ra <= 1.6:
                    items.append(
                        QCSpecItem(
                            balloon_id=next_balloon(),
                            feature_id=f"{side}_ra_{idx}",
                            label=f"Oppervlakteruwheid Ra ≤ {v.roughness_ra:g} µm op Ø{diam:g}",
                            check_type="visual",
                            tolerance_class=f"Ra {v.roughness_ra:g}",
                            suggested_instrument="Ruwheidsmeter (Ra)",
                            face=side,
                            critical=v.roughness_ra <= 0.8,
                        )
                    )

    # 3. Turned threads (GO / NO-GO ring or plug gauge)
    for thr in spec.turn_threads:
        gauge = f"GO / NO-GO draadring {thr.thread_spec} {thr.thread_class}" if thr.location == "od" else f"GO / NO-GO draadpen {thr.thread_spec} {thr.thread_class}"
        items.append(
            QCSpecItem(
                balloon_id=next_balloon(),
                feature_id=thr.id,
                label=f"{'Uitwendige' if thr.location == 'od' else 'Inwendige'} schroefdraad {thr.thread_spec} {thr.thread_class}",
                check_type="thread_gauge",
                nominal_mm=thr.nominal_diameter_mm,
                tolerance_class=thr.thread_class,
                suggested_instrument=gauge,
                face=thr.location,
                critical=True,
                notes=f"Spoed P={thr.pitch_mm:g} mm, Z={thr.z_start_mm:g}..{thr.z_end_mm:g} mm",
            )
        )

    # 4. Turned grooves
    for grv in spec.turn_grooves:
        wtol = _iso2768_pm(grv.width_mm, tol_class)
        items.append(
            QCSpecItem(
                balloon_id=next_balloon(),
                feature_id=grv.id,
                label=f"Steekgroef {grv.id}: breedte {grv.width_mm:g} mm (diepte {grv.depth_mm:g} mm)",
                check_type="dimension",
                nominal_mm=grv.width_mm,
                tolerance_class=gen_tol,
                upper_dev_um=round(wtol * 1000.0, 1),
                lower_dev_um=round(-wtol * 1000.0, 1),
                min_mm=round(grv.width_mm - wtol, 4),
                max_mm=round(grv.width_mm + wtol, 4),
                suggested_instrument="Groefschuifmaat / eindmaat",
                face=grv.location,
                critical=False,
            )
        )

    # 5. Polar patterns (bolt circle PCD + holes/threads)
    for pat in spec.polar_patterns:
        feat = pat.feature
        if pat.orientation == "axial" and pat.pcd_mm:
            pcd_tol = _iso2768_pm(pat.pcd_mm, tol_class)
            items.append(
                QCSpecItem(
                    balloon_id=next_balloon(),
                    feature_id=f"{pat.id}_pcd",
                    label=f"Steekcirkel {pat.id}: {pat.count}× op PCD Ø{pat.pcd_mm:g} mm",
                    check_type="dimension",
                    nominal_mm=pat.pcd_mm,
                    tolerance_class=gen_tol,
                    upper_dev_um=round(pcd_tol * 1000.0, 1),
                    lower_dev_um=round(-pcd_tol * 1000.0, 1),
                    min_mm=round(pat.pcd_mm - pcd_tol, 4),
                    max_mm=round(pat.pcd_mm + pcd_tol, 4),
                    suggested_instrument="CMM / steekcirkel-meetkaliber",
                    quantity=pat.count,
                    face=pat.face,
                    critical=True,
                )
            )
        if feat.thread_spec:
            items.append(
                QCSpecItem(
                    balloon_id=next_balloon(),
                    feature_id=pat.id,
                    label=f"{pat.count}× {feat.thread_spec} ({pat.orientation})",
                    check_type="thread_gauge",
                    nominal_mm=feat.diameter_mm,
                    suggested_instrument=f"GO / NO-GO draadpen {feat.thread_spec}",
                    quantity=pat.count,
                    face=pat.face,
                    critical=True,
                )
            )
        elif feat.iso_fit:
            try:
                fit = lookup_iso286(feat.diameter_mm, feat.iso_fit)
                items.append(
                    QCSpecItem(
                        balloon_id=next_balloon(),
                        feature_id=pat.id,
                        label=f"{pat.count}× Ø{feat.diameter_mm:g} {feat.iso_fit} ({pat.orientation})",
                        check_type="dimension",
                        nominal_mm=feat.diameter_mm,
                        tolerance_class=feat.iso_fit,
                        upper_dev_um=fit.upper_dev_um,
                        lower_dev_um=fit.lower_dev_um,
                        min_mm=fit.min_mm,
                        max_mm=fit.max_mm,
                        suggested_instrument="Penkaliber / 3-punts binnenmicrometer",
                        quantity=pat.count,
                        face=pat.face,
                        critical=True,
                    )
                )
            except ValueError:
                pass
        else:
            htol = _iso2768_pm(feat.diameter_mm, tol_class)
            items.append(
                QCSpecItem(
                    balloon_id=next_balloon(),
                    feature_id=pat.id,
                    label=f"{pat.count}× Ø{feat.diameter_mm:g} mm ({pat.orientation})",
                    check_type="dimension",
                    nominal_mm=feat.diameter_mm,
                    tolerance_class=gen_tol,
                    upper_dev_um=round(htol * 1000.0, 1),
                    lower_dev_um=round(-htol * 1000.0, 1),
                    min_mm=round(feat.diameter_mm - htol, 4),
                    max_mm=round(feat.diameter_mm + htol, 4),
                    suggested_instrument="Schuifmaat / penkaliber",
                    quantity=pat.count,
                    face=pat.face,
                    critical=False,
                )
            )

    # 6. Wrench flats / hex (SW)
    for wf in spec.wrench_flats:
        sw_tol = _iso2768_pm(wf.across_flats_mm, tol_class)
        items.append(
            QCSpecItem(
                balloon_id=next_balloon(),
                feature_id=wf.id,
                label=f"{'Zeskant' if wf.kind == 'hex' else 'Sleutelvlakken'} SW{wf.across_flats_mm:g} mm",
                check_type="dimension",
                nominal_mm=wf.across_flats_mm,
                tolerance_class=gen_tol,
                upper_dev_um=round(sw_tol * 1000.0, 1),
                lower_dev_um=round(-sw_tol * 1000.0, 1),
                min_mm=round(wf.across_flats_mm - sw_tol, 4),
                max_mm=round(wf.across_flats_mm + sw_tol, 4),
                suggested_instrument="Buitenmicrometer / schuifmaat",
                face="od",
                critical=False,
            )
        )

    return QCInspectionPlan(
        job_id=job_id,
        version=version,
        part_name=spec.part_name,
        part_number=spec.part_number,
        revision=spec.revision,
        material=spec.material,
        general_tolerance=gen_tol,
        items=items,
    )
