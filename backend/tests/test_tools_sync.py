"""v3.5 Agent 21: Single-source-of-truth tools.json -> FreeCAD ToolBits & Fusion JSON tests."""

from __future__ import annotations

import json

from app.services.cam.tools_sync import export_fusion_tool_library, sync_to_freecad_toolbits
from app.services.tool_library import import_tools, load_tools


def test_sync_to_freecad_toolbits(settings):
    lib = load_tools(settings)
    res = sync_to_freecad_toolbits(settings, lib)
    assert res["tool_count"] == len(lib.tools)
    tb_dir = settings.data_dir / "freecad_toolbits"
    fctl = json.loads((tb_dir / "shop_library.fctl").read_text(encoding="utf-8"))
    assert fctl["version"] == 1
    assert len(fctl["tools"]) == len(lib.tools)
    # Check T01 endmill & T10 facemill & T24 drill ToolBits
    t01 = json.loads((tb_dir / "T01.fctb").read_text(encoding="utf-8"))
    assert t01["shape"] == "endmill.fcstd"
    assert t01["parameter"]["Diameter"] == "8 mm"
    t24 = json.loads((tb_dir / "T24.fctb").read_text(encoding="utf-8"))
    assert t24["shape"] == "drill.fcstd"
    assert t24["parameter"]["Diameter"] == "6.8 mm"


def test_export_fusion_tool_library_roundtrip(settings):
    lib = load_tools(settings)
    payload = export_fusion_tool_library(settings, lib)
    assert "data" in payload and len(payload["data"]) == len(lib.tools)
    first = payload["data"][0]
    assert first["geometry"]["DC"] > 0
    assert first["geometry"]["LCF"] > 0
    assert first["post-process"]["number"] >= 1
    assert first["start-values"]["presets"][0]["n"] > 0

    # Roundtrip through our own Fusion 360 importer from v1.5!
    reimported = import_tools(json.dumps(payload).encode("utf-8"), "fusion_tools.json")
    assert reimported.source == "fusion360"
    assert len(reimported.tools) == len(lib.tools)


def test_tools_sync_endpoints(client_factory):
    with client_factory() as c:
        r_fc = c.post("/api/tools/sync-freecad")
        assert r_fc.status_code == 200 and r_fc.json()["tool_count"] > 0

        r_fus = c.get("/api/tools/export/fusion.json")
        assert r_fus.status_code == 200
        doc = r_fus.json()
        assert "data" in doc and len(doc["data"]) == r_fc.json()["tool_count"]
