# SPEC v3.5 — 3-Laags Hybride CAM-Engine (Cyclus-Templates + FreeCAD Headless + Fusion Bridge)

> **Versie:** 3.5.0  
> **Bouwt voort op:** `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` (v3.0)  
> **Doel:** Alle drie de CAM-strategieën verenigen achter **één gestandaardiseerde `CAMBackend`-architectuur en CAM-Router**, zodat elk onderdeel automatisch (of op keuze van de programmeur) door de beste engine gaat:
> - **Tier 1 (`cycle_template`):** Deterministische Heidenhain/ISO-cyclusprogramma's uit v3.0 (snelst, schoonst voor standaard 2.5D & 3+2-assig freeswerk).
> - **Tier 2 (`freecad_headless`):** 100% open-source, volledig lokale headless CAM via FreeCAD 1.1 (`FreeCADCmd`) voor vrije contouren, *Adaptive Clearing* en 3D-oppervlakken (OpenCAMLib).
> - **Tier 3 (`fusion_bridge`):** Lokale resident Fusion Python Add-In bridge die via een pull-wachtrij de XCAF-gekleurde STEP inlaadt, vaste `.f3dhsm-template` CAM-sjablonen toepast, een bewerkbare `.f3d` opslaat en post-processt naar `.h`/`.nc`.

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra v3.0 groen staat:

```text
Lees SPEC_V3_0_CNC_BRIDGE_QC_ERP.md en SPEC_V3_5_HYBRID_CAM_ENGINE.md volledig door voordat je code schrijft.

Implementeer v3.5 strikt volgens SPEC_V3_5_HYBRID_CAM_ENGINE.md met de volgende harde randvoorwaarden:
1. UNIFIED CAM INTERFACE: Alle drie de engines (Tier 1 cycle_template, Tier 2 freecad_headless, Tier 3 fusion_bridge) implementeren één abstracte interface `CAMBackend` in `backend/app/services/cam/base.py`. Frontend, QC en ERP zien uitsluitend het uniforme `CAMResult`-contract.
2. ZERO-LLM CAM/NC: Geen enkele toolpath, FreeCAD-macro, Fusion-script of NC-regel wordt runtime door een LLM gegenereerd. Alle 3 tiers zijn 100% deterministisch en draaien op `PartSpec v2.0`, `SetupPlan`, `model.step`, `tools.json` en `machine_profiles.json`.
3. KRITIEKE FREECAD 1.1 VALKUIL (VERPLICHT): `FreeCADCmd script.py` IMPORTEERT scripts in plaats van ze als `__main__` uit te voeren (`if __name__ == "__main__"` doet stilzwijgend niets met exit code 0). Roep de FreeCAD worker daarom ALTIJD aan via:
   `FreeCADCmd -c "import sys; sys.path.insert(0, '<workers_dir>'); import freecad_cam_worker; freecad_cam_worker.run_from_env()"`
   met pad naar de job-JSON in omgevingsvariabele `FC_CAM_JOB_JSON`, én valideer expliciet dat het output-manifest echt is aangemaakt.
4. KRITIEKE FUSION 360 THREADING-REGEL (VERPLICHT): De Fusion Python API (`adsk.core`, `adsk.fusion`, `adsk.cam`) is NIET thread-safe en mag UITSLUITEND op Fusion's main UI-thread worden aangeroepen. De Fusion Add-In draait een `daemon=True` polling-thread die FastAPI pollt en taken via `app.fireCustomEvent(...)` overdraagt aan een `adsk.core.CustomEventHandler` op de main thread.
5. SINGLE SOURCE OF TRUTH VOOR TOOLS: `data/tools.json` blijft leidend; schrijf deterministische exporteurs naar zowel FreeCAD ToolBits (`.fctl`/`.fctb`) als Fusion Tool Library (`.json`).
6. VEILIGHEIDSHEADER OP ALLE TIERS: Zowel Tier 1, Tier 2 als Tier 3 NC-output krijgt de verplichte simulator-waarschuwingsheader vóór opslag/download.

Start met Fase 1 (base interface, cam_router, db-migratie `cam_tasks` en tools_sync), en bouw daarna parallel Tier 2 (FreeCAD worker), Tier 3 (Fusion Add-In + queue API) en de frontend `CamOrchestratorPanel.tsx`.
```

---

## 1. De 3-Laags Hybride CAM-Router (`cam_router.py`)

Elke job met een gevalideerde `PartSpec v2.0` + `model.step` krijgt automatisch een aanbeveling van `cam_router.py`, maar de engineer kan in de UI altijd handmatig elke beschikbare tier aanklikken (of meerdere tiers naast elkaar draaien ter vergelijking).

### Automatische Routingsmatrix

| Situatie / Feature-profiel | Aanbevolen Tier | Fallback als niet beschikbaar | Reden |
|---|---|---|---|
| Zuiver prismatisch 2.5D (vlak, rechth./ronde kamer, sleuf, gaten, tap, ruim) of simpele 3+2 boor/kamer-vlakken | **Tier 1 (`cycle_template`)** | — (altijd beschikbaar) | Klaar in <0,5 s; compacte, aan de machine leesbare `CYCL DEF` + `LBL` + `Q`-parameters |
| Vrije 2D-contouren (`pocket_polygon`), open schouders (`step_cut`), *Adaptive Clearing* ruwfrezen, of 3D-oppervlak (`requires_complex_3d_fallback=true`) op 3-asser | **Tier 2 (`freecad_headless`)** | Tier 3 (`fusion_bridge`) | 100% lokaal & headless, echte B-Rep freesbanen (Adaptive + OpenCAMLib), nul licentiekosten |
| Complexe 3+2 / 5-assige geometrie, Softjaw Op 2 + houder-botsingscontrole, of programmeur wil een bewerkbare `.f3d` voor fijnafstelling | **Tier 3 (`fusion_bridge`)** | Tier 2 (`freecad_headless`) | Industriële Adaptive Clearing, collision checking, `.f3dhsm-template` en volwassen `.cps` post-processors |

### Unified `CAMBackend` Contract (`backend/app/services/cam/base.py`)

```python
from abc import ABC, abstractmethod
from enum import Enum
from pydantic import BaseModel

class CAMBackendId(str, Enum):
    CYCLE_TEMPLATE = "cycle_template"       # Tier 1 (v3.0 Jinja2)
    FREECAD_HEADLESS = "freecad_headless"   # Tier 2 (FreeCAD 1.1 CAM CLI)
    FUSION_BRIDGE = "fusion_bridge"         # Tier 3 (Local Fusion Add-In)

class CAMHealthStatus(BaseModel):
    backend: CAMBackendId
    available: bool
    version: str | None = None
    detail: str
    last_heartbeat_at: str | None = None

class CAMRequest(BaseModel):
    job_id: str
    setup_index: int = 1
    backend: CAMBackendId
    machine_profile_id: str
    strategy_preset: str = "standard"       # "standard" | "adaptive_rough_finish" | "surface_3d"
    fusion_template_name: str | None = None # Alleen Tier 3 (bijv. "alu_3ax_default.f3dhsm-template")
    allow_placeholder_tools: bool = False

class CAMResult(BaseModel):
    task_id: str
    job_id: str
    setup_index: int
    backend: CAMBackendId
    status: str                             # QUEUED | RUNNING | COMPLETED | FAILED
    nc_filename: str | None = None          # .h of .nc (met veiligheidsheader)
    project_filename: str | None = None     # .FCStd (Tier 2) of .f3d (Tier 3)
    estimated_cycle_sec: float | None = None
    tools_used: list[dict] = []
    warnings: list[str] = []
    error_message: str | None = None
```

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v3.0)

```text
pdf-to-step/
├── data/
│   ├── cam_config.json                       # NIEUW: Paden (FREECAD_CMD, post-processors, templates)
│   ├── fusion_templates/                     # NIEUW: .f3dhsm-template bestanden (door gebruiker geplaatst)
│   └── freecad_toolbits/                     # NIEUW: Automatisch gegenereerd uit tools.json (.fctl/.fctb)
├── fusion_addin/                             # NIEUW: Standalone lokale Fusion 360 Python Add-In
│   └── PdfToStepCamBridge/
│       ├── PdfToStepCamBridge.manifest       # Fusion Add-In manifest (autostart ondersteund)
│       ├── PdfToStepCamBridge.py             # Entry point (run/stop + daemon poller + CustomEvent)
│       ├── cam_executor.py                   # Main-thread adsk.cam STEP->Template->F3D->Post logica
│       ├── config.json                       # FastAPI URL (http://127.0.0.1:8000), poll interval, post path
│       └── README.md                         # 3-staps installatie-instructie in Fusion
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── cam.py                        # NIEUW: Unified CAM router + Fusion bridge queue/heartbeat
│   │   ├── services/
│   │   │   └── cam/
│   │   │       ├── __init__.py
│   │   │       ├── base.py                   # NIEUW: CAMBackend ABC, CAMRequest, CAMResult, CAMHealthStatus
│   │   │       ├── cam_router.py             # NIEUW: Auto-aanbeveling + backend dispatcher
│   │   │       ├── tools_sync.py             # NIEUW: tools.json -> FreeCAD ToolBits + Fusion Tool JSON
│   │   │       ├── safety_header.py          # NIEUW: Injecteert verplichte simulator-header op elke .h/.nc
│   │   │       ├── tier1_cycle_adapter.py    # NIEUW: Wrapt v3.0 nc_planner + nc_generator
│   │   │       ├── tier2_freecad_adapter.py  # NIEUW: Subprocess runner + timeout + manifest verificatie
│   │   │       ├── tier3_fusion_adapter.py   # NIEUW: SQLite task queue + heartbeat monitor voor Fusion Add-In
│   │   │       └── workers/
│   │   │           └── freecad_cam_worker.py # NIEUW: Draait IN FreeCADCmd (B-Rep -> Path.Main.Job -> NC/.FCStd)
│   └── tests/
│       ├── test_cam_router.py                # NIEUW: Routing beslissingen + fallback logica
│       ├── test_tools_sync.py                # NIEUW: FreeCAD ToolBit & Fusion JSON export validatie
│       ├── test_freecad_worker.py            # NIEUW: Mocked + optionele live FreeCADCmd integratietest
│       └── test_fusion_bridge_api.py         # NIEUW: Queue lifecycle, heartbeat, artifact upload, offline handling
└── frontend/
    └── src/
        └── components/
            └── CamOrchestratorPanel.tsx      # NIEUW: Unified 3-Tier CAM Studio (vervangt/breidt NcSkeletonPanel uit)
```

---

## 3. Tier 1 — Cycle Template Adapter (`tier1_cycle_adapter.py`)

Wrapt de bestaande v3.0 `nc_planner.py` en `nc_generator.py` zonder breekpunten:
* Alle v3.0 endpoints (`/api/jobs/{job_id}/nc/generate`) blijven achterwaarts compatibel en delegeren intern naar `Tier1CycleAdapter`.
* `healthcheck()` retourneert altijd `available=True` ("Built-in deterministic Jinja2 engine").
* Als een onderdeel `requires_complex_3d_fallback=True` of `pocket_polygon` bevat, voegt Tier 1 een expliciete waarschuwing toe met de tip: *"Bevat vrije contouren/3D-vlakken — overweeg Tier 2 (FreeCAD Headless) of Tier 3 (Fusion Bridge)."*

---

## 4. Tier 2 — Headless FreeCAD 1.1 CAM Worker

### 4.1 Subprocess Aanroep (Immuun voor de `FreeCADCmd` Import-Valkuil)
In FreeCAD 1.1 wordt `FreeCADCmd script.py` uitgevoerd als Python `import` (waardoor `if __name__ == "__main__":` stilzwijgend niets doet en met exit code `0` afsluit). `tier2_freecad_adapter.py` roept FreeCAD daarom uitsluitend zo aan:

```python
env = os.environ.copy()
env["FC_CAM_JOB_JSON"] = str(job_manifest_in_path)

cmd = [
    freecad_cmd_path,
    "-c",
    (
        f"import sys; sys.path.insert(0, {str(workers_dir)!r}); "
        "import freecad_cam_worker; freecad_cam_worker.run_from_env()"
    ),
]
proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
```

**Verplichte post-run validatie:** Zelfs bij `proc.returncode == 0` controleert de adapter dat `job_manifest_out.json` op schijf staat en `"status": "ok"` bevat; anders wordt de taak gemarkeerd als `FAILED` met volledige `stdout`/`stderr`.

### 4.2 Deterministische Feature-naar-Vlak Mapping (`freecad_cam_worker.py`)
In plaats van FreeCAD blind te laten raden op een "domme" STEP, stuurt `PartSpec v2.0` de FreeCAD CAM-operaties exact aan:

1. **Import & Setup:**
   * Laadt `model.step` via `Part.insert(step_path, doc.Name)`.
   * Maakt een CAM-job aan via `Path.Main.Job.Create("CamJob", [model_obj], None)`.
   * Stelt `Stock` in op exact de berekende ruwmaat uit `SetupPlan` (`CreateBox` met X/Y/Z overmaat) en verplaatst de job-origin naar `datum_origin`.
   * Laadt de gesynchroniseerde ToolControllers uit `data/freecad_toolbits/` (gekoppeld op `tool_number` uit `tools.json`, incl. `SpindleSpeed`, `HorizFeed`, `VertFeed`).
2. **Operatie-opbouw vanuit `PartSpec`:**
   * **Vlakfrezen:** `Path.Op.MillFace` op het bovenste horizontale vlak (`normal.z > 0.99`, hoogste Z) wanneer Z-overmaat > 0.
   * **Ruwfrezen kamers (`pocket_rect`, `pocket_circle`, `pocket_polygon`):** Matcht elk bodemvlak van het STEP-model op `abs(face.BoundBox.ZMax - expected_z) < 0.05` en centroid binnen de feature-bounding-box. Past **`Path.Op.Adaptive`** toe bij `strategy_preset == "adaptive_rough_finish"` (of `Path.Op.PocketShape` bij `"standard"`), gevolgd door een `Profile`/`PocketShape` naloop (0,2 mm wandtoegift).
   * **Buitencontour:** `Path.Op.Profile` rondom de buitenrand (`HandleMultipleFeatures="Collectively"`, met optionele *Holding Tags* indien geconfigureerd).
   * **Gaten (`hole`):** Matcht cilindrische vlakken (`isinstance(face.Surface, Part.Cylinder)`) op `(center_x, center_y, radius)` binnen ±0,05 mm → voegt `Path.Op.Drilling` toe (met peck-depth indien `depth > 3 * diameter`).
   * **3D-oppervlakken (`requires_complex_3d_fallback=True` of `strategy_preset == "surface_3d"`):** Schakelt FreeCAD's `Path.Op.Surface` (OpenCAMLib DropCutter/Waterline) in indien `ocl` beschikbaar is in de FreeCAD-installatie; logt anders een duidelijke waarschuwing.
3. **Post-Processing & Opslag:**
   * Kiest post-processor op basis van `machine_profile.dialect`:
     * `heidenhain_klartext` → FreeCAD `heidenhain` / eigen `heidenhain_tnc_post` (of post-processing wrapper die veiligheidsheader + regelnummers controleert).
     * `iso_gcode` → FreeCAD `fanuc` / `linuxcnc` / `grbl` post-processor uit `cam_config.json`.
   * Slaat **altijd** het bewerkbare FreeCAD-project op als `data/jobs/<job_id>/cam_op<n>_freecad.FCStd` zodat een engineer het eventueel in FreeCAD GUI kan openen en bijsturen.
   * Schrijft `job_manifest_out.json` met NC-pad, `.FCStd`-pad, geschatte looptijd (`job.CycleTime`), gebruikte tools en warnings.

### 4.3 Healthcheck (`tier2_freecad_adapter.py`)
Test bij opstarten en op `/api/cam/health`:
1. Bestaat `FREECAD_CMD` (geconfigureerd in `.env` of auto-detected op standaard Windows/Linux paden zoals `C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe` of `/usr/bin/freecadcmd`)?
2. Retourneert een snelle probe (`FreeCAD.Version()` + `import Path.Main.Job` + optioneel `import ocl`) versie + OpenCAMLib-status binnen 5 seconden?

---

## 5. Tier 3 — Lokale Fusion 360 Resident Add-In Bridge

### 5.1 Waarom een Pull-Model (Queue) i.p.v. een Server in Fusion?
De Fusion desktop-applicatie kan niet echt headless starten en haar Python API crasht zodra calls vanaf een achtergrondthread komen. Daarom communiceert de lokale Add-In via een **pull-wachtrij** met FastAPI:
* Geen open poorten op Fusion, geen firewall-popups, geen CORS.
* FastAPI weet via een **10-seconden heartbeat** altijd exact of Fusion op het werkstation draait (`Online` / `Busy` / `Offline`).
* Taken die worden ingestuurd terwijl Fusion dicht staat, blijven netjes in `QUEUED` staan en worden automatisch opgepakt zodra de gebruiker Fusion opent.

### 5.2 Add-In Architectuur (`fusion_addin/PdfToStepCamBridge/`)

```text
[FastAPI Server :8000]  ◄──── GET /api/cam/fusion/queue/next (elke 2s, daemon thread) ────  [Fusion Add-In]
        │                                                                                          │
        │  JSON task + download URLs (model.step, PartSpec, tools, template)                       │
        └──────────────────────────────────────────────────────────────────────────────►  app.fireCustomEvent()
                                                                                                   │
                                                                                         [Main UI Thread Handler]
                                                                                         1. STEP import (XCAF colors)
                                                                                         2. CAM Setup (stock + WCS)
                                                                                         3. Apply .f3dhsm-template
                                                                                         4. Generate Toolpaths
                                                                                         5. Post-process (.h / .nc)
                                                                                         6. Save .f3d + POST upload
```

**Strikte implementatieregels voor `PdfToStepCamBridge.py` en `cam_executor.py`:**
1. **Thread-veiligheid:** De `PollingThread(threading.Thread)` heeft `daemon = True`, gebruikt uitsluitend `urllib.request` (zero externe pip-dependencies nodig binnen Fusion's eigen Python!), en raakt **nooit** enig `adsk.*` object aan behalve `app.fireCustomEvent(EVENT_ID, payload_json)`.
2. **Clean Shutdown:** `stop(context)` zet een `threading.Event` stop-flag, wacht kort op de thread, en roept verplicht `app.unregisterCustomEvent(EVENT_ID)` aan zodat Fusion schoon afsluit zonder vast te lopen.
3. **CAM-uitvoering op de Main Thread (`cam_executor.py`):**
   * Opent een nieuw tijdelijk document en importeert `model.step` via `app.importManager.createSTEPImportOptions(local_step_path)` (inclusief de XCAF-vlakkleuren uit v1.5).
   * Schakelt naar het CAM-product (`adsk.cam.CAM.cast(doc.products.itemByProductType('CAMProductType'))`).
   * Maakt een nieuwe `Setup` aan met exacte stock-afmetingen (uit `SetupPlan`) en WCS-oorsprong overeenkomend met `datum_origin` (en bij Op 2 optioneel met het meegeleverde `softjaws.step` als fixture-body!).
   * Past de geconfigureerde `.f3dhsm-template` toe via `setup.createFromTemplate(template_path)` (of bouwt basis-operaties indien geen template is meegegeven).
   * Berekent alle toolpaths synchroon (`future = cam.generateAllToolpaths(False)` en wacht op `future.isGenerationCompleted`).
   * Voert post-processing uit via `cam.postProcess(setup, postInput)` met de `.cps` post-processor gekoppeld aan `machine_profile_id` (bijv. `heidenhain.cps` of `haas.cps`).
   * Exporteert het volledige bewerkbare Fusion-project via `exportManager.createFusionArchiveExportOptions(out_f3d_path)` (`cam_op<n>.f3d`).
   * Sluit het tijdelijke document zonder save-prompt (`doc.close(False)`), uploadt `.f3d` + `.h`/`.nc` + looptijden terug via `POST /api/cam/fusion/queue/{task_id}/complete`, en meldt eventuele fouten netjes via `.../fail` (nooit een blokkerende `ui.messageBox` tijdens batch-runs!).

---

## 6. Tool Library Synchronisatie (`tools_sync.py`)

`data/tools.json` blijft de enige bron van waarheid voor alle drie de tiers:

* **Naar FreeCAD (`sync_to_freecad_toolbits()`):** Genereert voor elk gereedschap in `tools.json` een valide FreeCAD ToolBit `.fctb`-bestand (mapping `endmill` → `endmill.fcstd`, `drill` → `drill.fcstd`, `chamfer` → `chamfer.fcstd`, `ballend` → `ballend.fcstd`, `facemill` → `endmill.fcstd`) plus één bibliotheekbestand `data/freecad_toolbits/shop_library.fctl`.
* **Naar Fusion 360 (`export_fusion_tool_library()`):** Genereert een geldig Fusion 360 `.json` Tool Library-bestand (`GET /api/tools/export/fusion.json`) met `geometry.DC` (diameter), `geometry.LCF` (snijlengte), `geometry.OAL` (totale lengte), `geometry.NOF` (aantal snijkanten), `post-process.number` (`tool_number`) en snijsnelheden uit `cutting_data.py`, direct importeerbaar in Fusion's Tool Library.

---

## 7. Database-Migratie & REST API-Endpoints (v3.5)

### SQLite Migratie (`backend/app/db.py`)

```sql
CREATE TABLE IF NOT EXISTS cam_tasks (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    setup_index INTEGER NOT NULL DEFAULT 1,
    backend TEXT NOT NULL,                 -- cycle_template | freecad_headless | fusion_bridge
    machine_profile_id TEXT NOT NULL,
    strategy_preset TEXT NOT NULL DEFAULT 'standard',
    fusion_template_name TEXT,
    status TEXT NOT NULL,                  -- QUEUED | RUNNING | COMPLETED | FAILED
    nc_filename TEXT,
    project_filename TEXT,                 -- .FCStd of .f3d
    estimated_cycle_sec REAL,
    tools_used_json TEXT NOT NULL DEFAULT '[]',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS worker_heartbeats (
    worker_id TEXT PRIMARY KEY,            -- bijv. 'fusion_bridge_default'
    backend TEXT NOT NULL,
    status TEXT NOT NULL,                  -- IDLE | BUSY
    version TEXT,
    hostname TEXT,
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    last_seen_at TEXT NOT NULL
);
```

### Nieuwe REST API-Endpoints (`backend/app/api/cam.py`)

| Method | Endpoint | Beschrijving |
|---|---|---|
| `GET` | `/api/cam/health` | Live status van alle 3 tiers (`cycle_template`, `freecad_headless`, `fusion_bridge` incl. heartbeat-leeftijd). |
| `GET` | `/api/jobs/{job_id}/cam/recommend` | Retourneert de aanbevolen CAM-tier + motivatie per setup op basis van `PartSpec v2.0` en actieve backends. |
| `POST` | `/api/jobs/{job_id}/cam/run` | Start een CAM-taak (`CAMRequest`) op Tier 1, Tier 2 of Tier 3. Retourneert `CAMResult` (synchroon voor Tier 1, async/queued met SSE-updates voor Tier 2 & 3). |
| `GET` | `/api/jobs/{job_id}/cam/tasks` | Lijst van alle uitgevoerde en lopende CAM-taken voor deze job (vergelijk tijden & downloads naast elkaar). |
| `GET` | `/api/cam/fusion/templates` | Lijst beschikbare `.f3dhsm-template` bestanden in `data/fusion_templates/`. |
| `POST` | `/api/cam/fusion/heartbeat` | Aangeroepen door de lokale Fusion Add-In elke 10 s (`{worker_id, status, version, hostname}`). |
| `GET` | `/api/cam/fusion/queue/next` | Long-poll / claim van de eerstvolgende `QUEUED` Tier-3 taak (atomisch overgezet naar `RUNNING`). |
| `POST` | `/api/cam/fusion/queue/{task_id}/complete` | Multipart upload vanuit Fusion Add-In: ontvangt `.f3d`, optionele `.h`/`.nc`, `estimated_cycle_sec` en `warnings`, past `safety_header.py` toe en zet status op `COMPLETED`. |
| `POST` | `/api/cam/fusion/queue/{task_id}/fail` | Meldt fout vanuit Fusion Add-In met traceback/foutmelding zonder Fusion te blokkeren. |
| `GET` | `/api/tools/export/fusion.json` | Download `tools.json` als direct importeerbare Fusion 360 Tool Library. |
| `POST` | `/api/tools/sync-freecad` | Synchroniseert `tools.json` direct naar `data/freecad_toolbits/`. |

---

## 8. Frontend — Unified 3-Tier CAM Studio (`CamOrchestratorPanel.tsx`)

Breidt het v3.0 `NcSkeletonPanel.tsx` uit tot een strakke CAM-regiekamer binnen elke job:

1. **Engine Status Balk (bovenaan):** 3 compacte status-pills:
   * `Tier 1 · Cyclus-Templates` (Groen — Altijd klaar)
   * `Tier 2 · FreeCAD 1.1 Headless` (Groen met versie + OCL badge, of Grijs met installatiehint)
   * `Tier 3 · Fusion Bridge` (Groen `Online` bij heartbeat < 15 s, Oranje `Bezig`, of Grijs `Offline — taken komen in wachtrij`)
2. **Aanbevolen Strategie Kaart:** Toont de automatische keuze van `cam_router.py` (bijv. *"Aanbevolen: Tier 2 FreeCAD Adaptive (bevat vrije pocket-contour)"*) met één grote startknop, plus 3 tab-kaarten om bewust een andere tier of machineprofiel te kiezen.
3. **Resultaten & Vergelijkingstabel:** Toont per uitgevoerde CAM-taak: engine, machineprofiel, geschatte looptijd, aantal warnings, en knoppen voor:
   * **Bekijk & Download NC (`.h` / `.nc`)** (met de rode simulator-waarschuwingsbalk en syntax highlighting)
   * **Download Bewerkbaar Project (`.FCStd` of `.f3d`)**
   * **Open in Kiosk / QC**

---

## 9. Parallelle Taakverdeling voor Coding Agents (Agents 21 t/m 24)

### Agent 21 — Unified CAM Core, Router, Safety Header & Tool Sync
- **Scope:** `services/cam/base.py`, `cam_router.py`, `safety_header.py`, `tools_sync.py`, `tier1_cycle_adapter.py`, `db.py` migratie (`cam_tasks`, `worker_heartbeats`), `data/cam_config.json`, `tests/test_cam_router.py`, `tests/test_tools_sync.py`.
- **Definition of Done:** Alle 3 routing-scenario's zijn unit-tested; `tools_sync.py` genereert valide `.fctl`/`.fctb` en Fusion `.json` uit `tools.json`; Tier 1 draait foutloos via het nieuwe `CAMBackend` contract.

### Agent 22 — Tier 2 Headless FreeCAD 1.1 CAM Worker
- **Scope:** `services/cam/tier2_freecad_adapter.py`, `services/cam/workers/freecad_cam_worker.py`, `tests/test_freecad_worker.py`.
- **Definition of Done:**
  - Gebruikt uitsluitend de `-c "import freecad_cam_worker; ..."` aanroep (nooit `if __name__ == "__main__"`).
  - Map `PartSpec` features deterministisch op STEP-vlakken en genereert voor een plaat met pocket + gaten een echte `.FCStd` + gepost-processte `.h`/`.nc` met veiligheidsheader.
  - Draait met mocked subprocess in CI en bevat een `@pytest.mark.freecad` integratietest die automatisch draait wanneer `FreeCADCmd` lokaal geïnstalleerd is.

### Agent 23 — Tier 3 Fusion Bridge API & Lokale Fusion Python Add-In
- **Scope:** `services/cam/tier3_fusion_adapter.py`, `api/cam.py`, `fusion_addin/PdfToStepCamBridge/*`, `tests/test_fusion_bridge_api.py`.
- **Definition of Done:**
  - FastAPI queue endpoints claimen taken atomisch (geen dubbele verwerking), houden heartbeat bij en valideren multipart uploads (`.f3d` + `.h`/`.nc`).
  - `PdfToStepCamBridge.py` gebruikt strikt `daemon=True` polling-thread + `app.fireCustomEvent` + `CustomEventHandler` + nette `stop()` cleanup, zonder externe pip-packages.
  - `fusion_addin/PdfToStepCamBridge/README.md` legt in 3 stappen uit hoe de map in `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\` geplaatst en op *Run on Startup* gezet wordt.

### Agent 24 — Frontend Unified 3-Tier CAM Studio
- **Scope:** `frontend/src/components/CamOrchestratorPanel.tsx`, integratie in job-detailpagina en `IntegrationsSettings.tsx` (paden & tool-library exportknoppen).
- **Definition of Done:** Toont live status van alle 3 engines, laat per job een tier starten met live statusupdates, toont `.FCStd`/`.f3d`/`.h`/`.nc` downloads, en slaagt op `npm run build` zonder TypeScript-fouten.

---

## 10. Acceptatiecriteria (Release Gate v3.5)

1. **Tier 1:** Standaard 2.5D-plaat krijgt aanbeveling `cycle_template` en levert binnen 1 seconde een geldig Heidenhain `.h`-skelet.
2. **Tier 2:** Plaat met vrije `pocket_polygon` krijgt aanbeveling `freecad_headless`; `FreeCADCmd` draait volledig zonder GUI, exporteert `cam_op1_freecad.FCStd` + NC-file met veiligheidsheader, en sluit schoon af.
3. **Tier 3:** Met de Fusion Add-In actief verschijnt `Fusion Bridge: Online` in de UI; klikken op **"Stuur naar Fusion"** importeert de XCAF-gekleurde STEP in Fusion op de main thread, past een `.f3dhsm-template` toe, slaat `cam_op1.f3d` op en uploadt de resultaten automatisch terug naar de job.
4. **Offline veerkracht:** Met Fusion gesloten blijft de rest van de app 100% werkend; een Tier-3 taak blijft netjes in `QUEUED` totdat Fusion wordt geopend of de gebruiker met één klik naar Tier 2 overschakelt.
