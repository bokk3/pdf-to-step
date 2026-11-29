"""FreeCAD 1.1 & Fusion 360 7-Step SOP Executor verification tests (SPEC_V5_5 §6 Agents 42 & 43)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.cam.tier2_freecad_adapter import (
    WORKERS_DIR,
    _resolve_freecad_exec,
    build_freecad_command,
    detect_freecad_cmd,
)
from app.services.cam_sop.freecad_sop_translator import translate_sop_to_freecad
from app.services.cam_sop.fusion_sop_translator import translate_sop_to_fusion
from app.services.cam_sop.sop_compiler import compile_sop_execution_plan, load_sop_recipe
from tests.test_v5_5_starter import SAMPLE_PART_SPEC, SAMPLE_TOOLS, SOPS_DIR


def test_fusion_execute_sop_operations_main_thread_and_no_messagebox():
    """Verify `execute_sop_operations` in Fusion Add-In creates all 7 named operations without UI dialogs."""
    addin_dir = Path(__file__).resolve().parents[2] / "fusion_addin" / "PdfToStepCamBridge"
    exec_src = (addin_dir / "cam_executor.py").read_text(encoding="utf-8")
    assert "messageBox" not in exec_src
    assert "execute_sop_operations" in exec_src

    recipe = load_sop_recipe("standard_milling_alu_v1", sops_dir=SOPS_DIR)
    plan = compile_sop_execution_plan("job_f360_sop", SAMPLE_PART_SPEC, recipe, SAMPLE_TOOLS)
    payload = translate_sop_to_fusion(plan)

    class _FakeParam:
        def __init__(self) -> None:
            self.expression = ""

    class _FakeParams:
        def __init__(self) -> None:
            self.store: dict[str, _FakeParam] = {}

        def itemByName(self, name: str):
            return self.store.setdefault(name, _FakeParam())

    created_inputs: list[tuple[str, str, dict[str, str]]] = []

    class _FakeOps:
        def createInput(self, strategy: str):
            return SimpleNamespace(strategy=strategy, displayName="", parameters=_FakeParams())

        def add(self, op_input):
            created_inputs.append(
                (
                    op_input.strategy,
                    op_input.displayName,
                    {k: v.expression for k, v in op_input.parameters.store.items()},
                )
            )
            return SimpleNamespace(name=op_input.displayName)

    sys.path.insert(0, str(addin_dir))
    try:
        import cam_executor  # type: ignore

        fake_setup = SimpleNamespace(operations=_FakeOps())
        warnings: list[str] = []
        names = cam_executor.execute_sop_operations(fake_setup, payload["fusion_sop_operations"], warnings)
        assert not warnings
        assert len(names) == len(payload["fusion_sop_operations"])
        assert created_inputs[0][0] == "face"
        assert created_inputs[0][2]["direction"] == "'climb'"  # Fusion 2706 has no 'passDirection' on facing
        assert created_inputs[-1][0] == "chamfer2d"
        assert created_inputs[-1][2]["chamferTipOffset"] == "1.500 mm"

        # Confirm perimeter finish gets wear compensation and lower cutting feed than perimeter rough
        perim_r = next(p for s, n, p in created_inputs if n == "02_Omtrek_Ruw_0p2")
        perim_f = next(p for s, n, p in created_inputs if n == "03_Omtrek_Na_0p0")
        assert perim_r["stockToLeave"] == "0.200 mm" and perim_r["useStockToLeave"] == "true"
        assert perim_f["useStockToLeave"] == "false"  # finish to size: no stock-to-leave at all
        assert perim_f["compensationType"] == "'wear'"
        assert float(perim_f["tool_feedCutting"].split()[0]) < float(perim_r["tool_feedCutting"].split()[0])
    finally:
        if str(addin_dir) in sys.path:
            sys.path.remove(str(addin_dir))


@pytest.mark.freecad
def test_freecad_live_7step_sop_builds_fcstd_and_custom_tap_nc(tmp_path: Path):
    """LIVE FreeCAD 1.1 test (auto-skipped if FreeCADCmd is absent): builds 7-step SOP .FCStd + Heidenhain .h."""
    freecad_cmd = detect_freecad_cmd()
    if not freecad_cmd:
        pytest.skip("FreeCADCmd niet geïnstalleerd op dit systeem")

    from build123d import Box, Cylinder, Location, export_step

    # Build a real 200x100x20 mm plate matching SAMPLE_PART_SPEC (datum top face Z=0, bottom Z=-20)
    plate = Location((100, 50, -10)) * Box(200, 100, 20)
    pocket = Location((100, 50, -4)) * Box(100, 50, 8.2)
    h1 = Location((15, 15, -9)) * Cylinder(4.0, 18.2)
    h2 = Location((185, 15, -9)) * Cylinder(4.0, 18.2)
    h3 = Location((100, 85, -10)) * Cylinder(5.0, 22.0)
    part = plate - pocket - h1 - h2 - h3
    step_path = tmp_path / "model.step"
    export_step(part, str(step_path))

    recipe = load_sop_recipe("standard_milling_alu_v1", sops_dir=SOPS_DIR)
    plan = compile_sop_execution_plan("live_sop_job", SAMPLE_PART_SPEC, recipe, SAMPLE_TOOLS, clamp_bite_mm=4.0)
    fc_sop = translate_sop_to_freecad(plan, dialect="heidenhain_klartext")

    out_fcstd = tmp_path / "sop_live.FCStd"
    out_nc = tmp_path / "sop_live.h"
    out_manifest = tmp_path / "manifest_out.json"
    in_manifest = tmp_path / "manifest_in.json"

    manifest = {
        **fc_sop,
        "task_id": "live_sop_1",
        "job_id": "live_sop_job",
        "step_path": str(step_path),
        "part_spec": SAMPLE_PART_SPEC,
        "setup_plan": {"stock_allowance_mm": {"x_each_side": 1.0, "y_each_side": 1.0, "z_top": 1.0, "z_bottom": 2.0}},
        "tools": SAMPLE_TOOLS,
        "toolbits_dir": str(tmp_path / "toolbits"),
        "post_processor": "heidenhain",
        "out_fcstd_path": str(out_fcstd),
        "out_nc_path": str(out_nc),
        "out_manifest_path": str(out_manifest),
    }
    in_manifest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    env = os.environ.copy()
    env["FC_CAM_JOB_JSON"] = str(in_manifest)
    cmd = build_freecad_command(freecad_cmd, WORKERS_DIR)
    exec_cmd, stdin_text = _resolve_freecad_exec(freecad_cmd, cmd[2])
    run_kw = {"env": env, "capture_output": True, "text": True, "timeout": 90}
    if stdin_text is not None:
        run_kw["input"] = stdin_text
    proc = subprocess.run(exec_cmd, **run_kw)
    assert proc.returncode == 0, f"stderr={proc.stderr}\nmanifest={out_manifest.read_text() if out_manifest.exists() else 'missing'}"
    assert out_manifest.is_file()
    out_data = json.loads(out_manifest.read_text(encoding="utf-8"))
    assert out_data["status"] == "ok", out_data
    assert out_fcstd.is_file() and out_fcstd.stat().st_size > 10_000
    assert out_nc.is_file()
    nc_text = out_nc.read_text(encoding="utf-8")
    assert "BEGIN PGM" in nc_text
    assert "CYCL DEF 207" in nc_text  # Step 6D custom rigid tap preserved verbatim!
    # Verify distinct rough & finish tool controllers were registered
    tc_keys = {t.get("tc_key") for t in out_data["tools_used"]}
    assert len(tc_keys) >= 5
