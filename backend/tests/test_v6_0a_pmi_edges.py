"""v6.0a tests: Layer-0 PMI process attributes, per-feature best-effort edges, and ui_dimension_mode round-trip."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.schemas.multi_setup_5ax import MachineClass, MultiMachineQuoteRequest, SetupQuoteInput
from app.schemas.part_spec import (
    FeatureEdgeBreak,
    Hole,
    PartSpec,
    PocketRect,
    ProcessAttribute,
    Severity,
    Slot,
    Stock,
)
from app.services.cad_compiler import compile_part
from app.services.cam_5ax.quoting_v2 import calculate_multi_machine_quote
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan, load_sop_recipe
from app.services.drawing_engine import callout_lines
from app.services.iso_template import DrawingFont
from app.services.qc_planner import build_qc_plan
from app.services.step_xcaf_exporter import classify_faces, load_palette
from app.services.verifier import dfm_rules


def _steel_plate_spec(*, with_oversized_edge: bool = False, with_edm: bool = True) -> PartSpec:
    attrs = [
        ProcessAttribute(
            id="PM1",
            process="surface_grinding",
            target="top_face",
            ra_um=0.2,
            parallelism_mm=0.005,
        ),
        ProcessAttribute(
            id="PM2",
            process="surface_grinding",
            target="feature:P1:floor",
            stock_allowance_mm=0.2,
            ra_um=0.4,
        ),
        ProcessAttribute(
            id="PM3",
            process="heat_treatment",
            target="whole_part",
            hardness_hrc="58-62 HRC",
        ),
        ProcessAttribute(
            id="PM4",
            process="engraving",
            target="top_face",
            engraving_text="CHF-ST-01",
        ),
    ]
    if with_edm:
        attrs.append(
            ProcessAttribute(
                id="PM5",
                process="wire_edm",
                target="feature:P2_SHARP:wall",
            )
        )
    return PartSpec(
        part_name="Staalplaat_v60a",
        material="1.2312 (40CrMnMoS8-6)",
        stock=Stock(length_x=120, width_y=80, thickness_z=25),
        features=[
            PocketRect(
                id="P1",
                face="top",
                center_x=40,
                center_y=40,
                length_x=40,
                width_y=30,
                corner_radius=5,
                depth=8,
                top_edge=FeatureEdgeBreak(type="chamfer", size=0.8),
            ),
            PocketRect(
                id="P2_SHARP",
                face="top",
                center_x=90,
                center_y=25,
                length_x=18,
                width_y=14,
                corner_radius=0,
                depth=6,
            ),
            Hole(
                id="H1",
                face="top",
                center_x=90,
                center_y=60,
                diameter=10,
                through_all=True,
                top_edge=FeatureEdgeBreak(type="chamfer", size=50.0 if with_oversized_edge else 0.5),
            ),
            Slot(
                id="S1",
                face="top",
                start_x=15,
                start_y=65,
                end_x=45,
                end_y=65,
                width=10,
                depth=5,
                ui_dimension_mode="center",
                top_edge=FeatureEdgeBreak(type="chamfer", size=0.5),
            ),
        ],
        process_attributes=attrs,
    )


def test_process_attribute_defaults_and_face_binding_validation():
    pa = ProcessAttribute(id="PM1", process="surface_grinding", target="top_face")
    assert pa.stock_allowance_mm == 0.25

    pa_hone = ProcessAttribute(id="PM2", process="honing", target="feature:H1:wall")
    assert pa_hone.stock_allowance_mm == 0.05

    with pytest.raises(ValidationError):
        PartSpec(
            stock=Stock(length_x=80, width_y=60, thickness_z=20),
            process_attributes=[ProcessAttribute(id="PM_BAD", process="surface_grinding", target="feature:UNKNOWN:floor")],
        )


def test_per_feature_best_effort_top_edge_and_xcaf_coloring(tmp_path: Path):
    # 1) Valid per-feature chamfers produce a watertight single solid with smaller volume
    spec_plain = _steel_plate_spec(with_oversized_edge=False)
    for f in spec_plain.features:
        f.top_edge = None
    res_plain = compile_part(spec_plain)
    assert len(res_plain.shape.solids()) == 1 and res_plain.shape.solids()[0].is_valid

    spec_chamf = _steel_plate_spec(with_oversized_edge=False)
    res_chamf = compile_part(spec_chamf)
    assert len(res_chamf.shape.solids()) == 1 and res_chamf.shape.solids()[0].is_valid
    assert res_chamf.shape.volume < res_plain.shape.volume

    # 2) Oversized per-feature chamfer on H1 is skipped gracefully (never breaks STEP export!)
    spec_bad = _steel_plate_spec(with_oversized_edge=True)
    res_bad = compile_part(spec_bad)
    assert len(res_bad.shape.solids()) == 1 and res_bad.shape.solids()[0].is_valid
    assert any("H1" in w and "overgeslagen" in w for w in res_bad.warnings)

    # 3) XCAF Layer-0 face coloring marks grinding (top_face + P1 floor) and EDM (P2_SHARP walls)
    s = Settings(data_dir=tmp_path / "data")
    palette = load_palette(s)
    coloring = classify_faces(res_chamf.shape, spec_chamf, palette)
    assert coloring.counts.get("grinding", 0) >= 2
    assert coloring.counts.get("edm", 0) >= 4


def test_layer0_drives_7step_sop_quote_v2_qc_dfm_and_drawing():
    spec = _steel_plate_spec(with_oversized_edge=False, with_edm=True)

    # 1) 7-Step CAM SOP preserves grinding allowance & emits 2-step heat-treatment routing
    recipe = load_sop_recipe("standard_milling_steel")
    tools = [
        {"tool_number": 10, "id": "FACE_50", "type": "facemill", "diameter_mm": 50.0, "default_rpm": 3000, "default_feed_mm_min": 600, "default_plunge_mm_min": 150},
        {"tool_number": 20, "id": "EM_12", "type": "endmill", "diameter_mm": 12.0, "default_rpm": 4000, "default_feed_mm_min": 500, "default_plunge_mm_min": 150},
        {"tool_number": 21, "id": "EM_6", "type": "endmill", "diameter_mm": 6.0, "default_rpm": 6000, "default_feed_mm_min": 450, "default_plunge_mm_min": 120},
        {"tool_number": 30, "id": "DRILL_10", "type": "drill", "diameter_mm": 10.0, "default_rpm": 2500, "default_feed_mm_min": 200, "default_plunge_mm_min": 200},
    ]
    plan = compile_sop_execution_plan("job_v60a", spec.model_dump(mode="json"), recipe, tools)
    face_op = next(op for op in plan.operations if op.sop_step == 1)
    assert face_op.z_bottom_mm == pytest.approx(0.25, abs=1e-3)
    assert face_op.axial_stock_mm == pytest.approx(0.25, abs=1e-3)

    p1_fin = next(op for op in plan.operations if op.sub_phase == "pocket_finish" and "P1" in op.feature_ids)
    # P1 has 0.20 floor grinding + 0.25 whole_part heat_treatment -> max allowance 0.25 preserved
    assert p1_fin.axial_stock_mm == pytest.approx(0.25, abs=1e-3)
    assert any("2-Staps Warmtebehandeling" in w and "58-62 HRC" in w for w in plan.warnings)

    # 2) Quote v2 prices Layer-0 secondary processes transparently
    base_req = MultiMachineQuoteRequest(
        job_id="job_v60a",
        material=spec.material or "1.2312",
        raw_stock_volume_cm3=240.0,
        finished_part_volume_cm3=190.0,
        critical_qc_features=3,
        setups=[
            SetupQuoteInput(
                setup_index=1,
                name="Op 1 Frezen",
                machine_class=MachineClass.MILL_3AX,
                removed_volume_cm3=50.0,
                finished_surface_cm2=120.0,
            )
        ],
    )
    q_plain = calculate_multi_machine_quote(base_req)
    q_pmi = calculate_multi_machine_quote(
        base_req.model_copy(update={"process_attributes": [p.model_dump(mode="json") for p in spec.process_attributes]})
    )
    assert len(q_pmi.secondary_processes) == 5
    assert q_pmi.secondary_process_cost_per_part_eur > 0
    assert q_pmi.quantity_breaks[0].unit_price_eur > q_plain.quantity_breaks[0].unit_price_eur
    assert q_pmi.quantity_breaks[0].lead_hours_total >= q_plain.quantity_breaks[0].lead_hours_total + 24.0

    # 3) EN ISO 286 QC planner adds critical grinding, hardness, EDM, and engraving checks
    qc = build_qc_plan(spec, job_id="job_v60a", version=1)
    qc_labels = " | ".join(it.label for it in qc.items)
    assert "Vlakslijpen (top_face)" in qc_labels
    assert "58-62 HRC" in qc_labels
    assert "Draadvonken (EDM)" in qc_labels
    assert "CHF-ST-01" in qc_labels

    # 4) DFM recognizes R0 covered by EDM vs. uncovered R0
    s = Settings()
    issues_edm = dfm_rules(spec, s)
    assert any(i.code == "SHARP_INTERNAL_CORNER_EDM" and i.severity == Severity.info for i in issues_edm)
    spec_no_edm = _steel_plate_spec(with_edm=False)
    issues_no_edm = dfm_rules(spec_no_edm, s)
    assert any(i.code == "SHARP_INTERNAL_CORNER" and i.severity == Severity.warning for i in issues_no_edm)

    # 5) EN ISO 2D drawing callout respects Slot ui_dimension_mode & top_edge
    slot = next(f for f in spec.features if isinstance(f, Slot))
    lines = callout_lines(slot, DrawingFont(), ".")
    assert any("CTC 30" in ln and "SLOT 10x40" in ln for ln in lines)
    assert any("CENTER (30,65)" in ln and "ANG 0°" in ln for ln in lines)
    assert any("TOP 0.5x45°" in ln for ln in lines)
