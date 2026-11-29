"""v6.1: a posted program that silently lacks SOP operations is flagged, never shipped quietly."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from app.services.cam.tier3_fusion_adapter import nc_missing_sop_operations

NC = """0 BEGIN PGM cam_op1_fusion MM
48 * - 03_Omtrek_Na_0p01
49 TOOL CALL 2 Z S6963
137 * - 05A_Kamer_Ruw_P_L31
6182 * - 07_Chamfer_All_0p2x45_rand11
6420 END PGM cam_op1_fusion MM
"""


def test_missing_operations_are_named():
    ops = ["01_Vlakken_Z1_Z0_OneWay", "02_Omtrek_Ruw_0p2", "03_Omtrek_Na_0p0", "05A_Kamer_Ruw_P_L3",
           "07_Chamfer_All_0p2x45", "07_Chamfer_All_0p2x45_rand2"]
    warnings = ["07_Chamfer_All_0p2x45_rand21: waarschuwing Empty toolpath."]
    # rand2 was reported empty by the add-in, so its absence is expected; face and rough perimeter are not
    assert nc_missing_sop_operations(NC, ops, warnings) == ["01_Vlakken_Z1_Z0_OneWay", "02_Omtrek_Ruw_0p2"]


def test_complete_program_has_nothing_missing():
    assert nc_missing_sop_operations(NC, ["03_Omtrek_Na_0p0", "05A_Kamer_Ruw_P_L3"], []) == []


def test_addin_check_matches():
    addin = Path(__file__).resolve().parents[2] / "fusion_addin" / "PdfToStepCamBridge"
    sys.path.insert(0, str(addin))
    try:
        ce = importlib.import_module("cam_executor")
        assert ce.nc_missing_operations(NC, ["03_Omtrek_Na_0p01", "01_Vlakken_Z1_Z0_OneWay1"]) == [
            "01_Vlakken_Z1_Z0_OneWay1"]
    finally:
        sys.path.remove(str(addin))
