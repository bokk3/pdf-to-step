# CNC, 3-Tier Hybrid CAM & 7-Staps CAM SOP Gids (v3.0 · v3.5 · v5.5)

Deze gids beschrijft de volledige CNC- en CAM-keten van het platform: van snelle deterministische NC-skeletten (**v3.0**), via de **3-Tier Hybrid CAM Engine (v3.5)** met live **FreeCAD 1.1.4** en **Autodesk Fusion 360 Bridge**, tot de **Gestandaardiseerde 7-Staps CAM SOP Engine (v5.5)**.

---

## 1. Overzicht van de 3 CAM-Tiers

| Tier | Engine ID | Wanneer gebruiken? | Benodigde software | Output |
|---|---|---|---|---|
| **Tier 1** | `cycle_template` | Eenvoudige 2.5D platen, gatenpatronen, schroefdraad, directe prijsschatting / basis-NC | Geen (ingebouwd) | `.h` (Heidenhain Klartext) of `.nc` (ISO G-code) |
| **Tier 2** | `freecad_headless` | Volautomatische 2.5D/3D gereedschapspaden & 7-staps SOP zonder handmatige CAM-actie | Lokale **FreeCAD 1.1+** (`FreeCADCmd.exe`) | `model_cam.FCStd`, `.h`/`.nc`, gereedschapspad-preview |
| **Tier 3** | `fusion_bridge` | Complexe multi-setup, 3+2/5-assen, eigen `.f3dhsm-template` sjablonen en bewerkbare `.f3d` handoff | Lokale **Autodesk Fusion 360** + `ChamferCamBridge` Add-In | `.f3d` project, `.h`/`.nc`, Fusion simulatie-/setup-metadata |

De backend bepaalt via `GET /api/jobs/{job_id}/cam/recommend` automatisch de beste beschikbare Tier op basis van de geometrie en welke engines op dat moment online zijn (`GET /api/cam/health`).

---

## 2. v3.0 — Deterministische NC-Skeletten & Machineprofielen

De NC-generator (`backend/app/services/nc_generator.py`) vertaalt een `PartSpec` samen met `data/config/tools.json` en `data/config/machines.json` deterministisch (zonder AI) naar shopfloor-leesbare NC-code:

- **Heidenhain TNC 640 / 620 Klartext (`.h`):**
  - `BEGIN PGM <naam> MM`, `BLK FORM 0.1 Z ...` / `BLK FORM 0.2 ...`
  - `TOOL CALL <T> Z S<rpm> F<feed>`
  - Gekoppelde standaardcycli: `CYCL DEF 200` (boren), `CYCL DEF 203` (universeel boren), `CYCL DEF 207` (synchroon tappen), `CYCL DEF 251` (rechthoekige kamer), `CYCL DEF 252` (ronde kamer)
  - Veilige terugtrekhoogte en afsluiting met `M30` / `END PGM`.
- **ISO / Fanuc / Haas / Siemens G-code (`.nc`):**
  - `G21 G17 G40 G49 G80 G90`, `G54`, `T<n> M6`, `S<rpm> M3`, `M8`
  - Boor-/tapcycli (`G81`, `G83`, `G84`), `M9`, `M5`, `M30`.
- **Verplichte veiligheidsheader (`safety_header.py`):** Elk gegenereerd NC-bestand opent met een waarschuwingsblok (`PROGRAMMA NIET GEVOLGD IN SIMULATIE — CONTROLEER NULPUNT, OPSPANNING EN GEREEDSCHAPSLENGTE VOOR VRIJGAVE`) inclusief job-ID, revisie, machineprofiel en timestamp.

### Machineprofielen beheren (`/settings/machines`)
- Machineprofielen staan in `data/config/machines.json` en zijn direct in de web-UI te bekijken, aan te maken, te bewerken en te verwijderen onder **Instellingen → Machineprofielen** (`/settings/machines`).
- API: `GET /api/machines` en `PUT /api/machines`.
- Draaibanken/Turn-Mill profielen staan in `data/config/lathes.json` (`GET /api/lathes`) en worden in hetzelfde scherm als overzicht getoond.

---

## 3. v5.5 — Gestandaardiseerde 7-Staps CAM SOP Engine

Met **v5.5** wordt elke freesopdracht volgens een vaste, herhaalbare werkplaatsstandaard (Standard Operating Procedure) opgebouwd in plaats van losse losstaande operaties.

### De vaste 7-staps bewerkingsvolgorde
De SOP-definities staan in `data/cam_sops/` en kunnen per materiaal worden aangepast (`GET /api/cam/sops`, `PUT /api/cam/sops/{sop_id}`):
- `data/cam_sops/standard_milling_alu.json` (`standard_milling_alu_v1` — Aluminium 6082 / 7075)
- `data/cam_sops/standard_milling_steel.json` (`standard_milling_steel_v1` — Staal S235 / S355 / C45 / 42CrMo4)

| Stap | Operatie (`operation_type`) | Doel in de werkplaats |
|---|---|---|
| **1** | `face_mill` | Vlakfrezen van bovenzijde op nulpunt `Z0` |
| **2** | `rough_adaptive` | Ruwen van contour en kamers met radiale/axiale snedediepte en **overmaat** (`stock_to_leave`) |
| **3** | `finish_contour` | Nafrezen van wanden en bodems op nominale eindmaat met aparte finish-voeding |
| **4** | `spot_drill` | Centerboren / aanzetten van alle boor- en tapgaten (voorkomt weglopen van boren) |
| **5** | `peck_drill` | Boren met spaanbreken (`peck_depth_mm`) — gebruikt exacte kernboor voor tapgaten |
| **6** | `rigid_tap` | Synchroon tappen (`CYCL DEF 207` op Heidenhain, `M29` + `G84` op ISO) |
| **7** | `chamfer_deburr` | Afbramen / schuine kant frezen van bovenranden en gaten |

> Stappen zonder relevante features (bijvoorbeeld geen schroefdraad in het onderdeel → geen `rigid_tap`) worden automatisch overgeslagen met duidelijke statusreden in de preview.

### De 4 Harde CNC-Veiligheidsregels (Server-Side Gate)
Vóór elke uitvoering (en in `POST /api/jobs/{id}/cam/sop/preview`) controleert `backend/app/services/cam_sop/safety_rules.py` vier niet-onderhandelbare regels:

1. **Synchroon tappen voeding vergrendeld (`F = S × spoed`):** De voedingssnelheid van elke `rigid_tap`-operatie wordt deterministisch berekend als `spindle_rpm × pitch_mm` (bijv. `S400 × 1.25 mm = F500 mm/min`). Handmatige of sjabloon-afwijkingen worden automatisch overschreven met waarschuwing/blokkade.
2. **Kernboor-verificatie tegen ISO Metrische Taptabel:** Voor elke `M3` t/m `M20` tap wordt geverifieerd dat stap 5 (`peck_drill`) de juiste kernboordiameter gebruikt (bijv. `Ø6.8 mm` voor `M8 × 1.25`, `Ø5.0 mm` voor `M6 × 1.0`, `Ø8.5 mm` voor `M10 × 1.5`).
3. **Positieve overmaat bij ruwen (`stock_to_leave > 0`):** Zodra stap 3 (`finish_contour`) actief is, moet stap 2 (`rough_adaptive`) verplicht positieve radiale (`≥ 0.20 mm`) en axiale (`≥ 0.10 mm`) overmaat achterlaten zodat de nafrees niet "lucht" of ondermaat freest.
4. **Veilige centerboor- & afbraamdiepte:** Centerboordiepte en afbraam-`Z`-offset worden begrensd op basis van gereedschapsdiameter en tophoek om houder- of kopbotsingen te voorkomen.

### Gebruik in de UI & API
- Open een job → ga naar het **CAM Orchestrator**-paneel → kies de tab **"7-Staps CAM SOP (v5.5)"** (`CamSopPanel.tsx`).
- Kies SOP (Aluminium / Staal), machineprofiel en Tier (`freecad_headless` of `fusion_bridge`).
- Klik op **Preview 7-Staps Plan** (`POST /api/jobs/{id}/cam/sop/preview`) om alle 7 stappen, gereedschappen, snijsnelheden en de 4 veiligheidsregels te inspecteren.
- Klik op **Voer 7-Staps SOP uit** (`POST /api/jobs/{id}/cam/sop/run`). Eerdere runs blijven bewaard in de SQLite-tabel `cam_sop_runs` (`GET /api/jobs/{id}/cam/sop/runs`).

---

## 4. FreeCAD 1.1.4 Live Setup (Tier 2)

Het platform is live getest en geverifieerd met **FreeCAD 1.1.4** op Windows (`C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe`).

### Installatie & Detectie
1. Installeer FreeCAD 1.1+ op de machine waarop de backend draait.
2. De backend detecteert `FreeCADCmd.exe` (Windows) of `freecadcmd` (Linux/macOS) automatisch. Wil je een afwijkend pad forceren, zet dan in `.env`:
   ```env
   FREECAD_CMD=C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe
   FREECAD_TIMEOUT_S=180
   ```
3. Controleer via `GET /api/cam/health` of in de web-UI dat **Tier 2 · FreeCAD Headless** op **Online (v1.1.4)** staat.
4. Synchroniseer optioneel je gereedschappen naar FreeCAD ToolBits via `POST /api/tools/sync-freecad` (of via `/tools`).

### FreeCAD 1.1.4-specifieke aanpassingen (automatisch afgehandeld)
De worker (`backend/app/services/cam/freecad_cam_worker.py` en `freecad_runner.py`) vangt vier bekende FreeCAD 1.1.4-gedragingen automatisch op:
- **Subprocess-aanroep zonder REPL-hang:** FreeCAD 1.1's `FreeCADCmd.exe -c` blijft op Windows in een interactieve REPL hangen. De runner start daarom automatisch het bijbehorende `bin\python.exe -c` in dezelfde FreeCAD-map (met `bin` in `sys.path`), wat schoon en snel afsluit.
- **ToolBit API (FreeCAD 1.1):** Gebruikt `ToolBit.from_file(...)` / `ToolBit.from_shape_id(...)` + `attach_to_doc(...)` in plaats van de verwijderde `ToolBit.Factory`.
- **Aparte ruw- en nafrees-voedingen & `PathUtils` headless patch:** In `mode="sop_7step"` maakt de worker aparte `ToolController`-instanties voor ruwen en nafrezen, injecteert `Path.Op.Custom` voor synchroon tappen (`CYCL DEF 207` / `M29 + G84`), gebruikt `Path.Op.Deburr` voor afbramen en patcht een FreeCAD 1.1.4 headless `UnboundLocalError` in `PathUtils.findToolController` wanneer een job meerdere gereedschappen bevat.
- **Heidenhain Post-Processor:** Gebruikt `PostProcessorFactory.get_post_processor` met `--no-show-editor --no-warns` en vangt upstream bugs in FreeCAD's `heidenhain_post.py` op met een deterministische Heidenhain Klartext-exporter zodat `.h`-uitvoer altijd syntactisch geldig en voorzien van veiligheidsheader is.

---

## 5. Autodesk Fusion 360 Bridge Setup (Tier 3)

De lokale Fusion Add-In (`fusion_addin/ChamferCamBridge/`) werkt via een **pull-wachtrij**: Fusion pollt de lokale FastAPI-backend (nooit andersom, dus geen inkomende poorten nodig in Fusion).

### Stappenplan
1. **Installeer de Add-In:** Draai op Windows `.\fusion_addin\install_addin.ps1`, of kopieer `fusion_addin/ChamferCamBridge/` handmatig naar:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\ChamferCamBridge\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ChamferCamBridge/`
2. **Configureer `config.json`:** Controleer dat `api_base_url` overeenkomt met de poort waarop je lokale backend draait (standaard `http://127.0.0.1:8620` wanneer gestart via `scripts/service.ps1`, of `http://127.0.0.1:8000` bij directe `uvicorn` defaults):
   ```json
   {
     "api_base_url": "http://127.0.0.1:8620",
     "poll_interval_s": 2.0,
     "heartbeat_interval_s": 5.0,
     "custom_post_dir": ""
   }
   ```
3. **Activeer in Fusion:**
   - Open Autodesk Fusion → druk op `Shift + S` (**Scripts and Add-Ins**).
   - Tab **Add-Ins** → selecteer `ChamferCamBridge` → vink **Run on Startup** aan → klik **Run**.
4. **Verifieer:** Binnen 10 seconden springt **Tier 3 · Fusion Bridge** op **Online** (incl. Fusion-versienummer) in de web-UI en in `GET /api/cam/health`.

### Ondersteunde Fusion-workflows
- **Standaard Tier 3 CAM (v3.5):** Laadt de XCAF-gekleurde STEP in, past `.f3dhsm-template` sjablonen uit `data/cam_templates/` toe, slaat `.f3d` op en post-processt naar `.h`/`.nc`.
- **Turn-Mill (v4.5):** Maakt een Fusion `TurningOperation`-setup aan op basis van `PartSpec v3.0`.
- **Multi-Setup 85%-Handoff (v4.8):** Bouwt gekoppelde Op 1..N setups met `From Preceding Setup` en Op 2 `softjaws.step`, inclusief veiligheidsgate bij 5-as simultaan of houderbotsing.
- **7-Staps CAM SOP (v5.5):** Voert op Fusion's main thread `execute_sop_operations(...)` uit met de gevalideerde 7-staps parameters en veilige tapvoedingen.
- **3+2 voor vrije-vormdelen (v6.1):** `POST /api/jobs/{id}/multi-setup/send-to-fusion` op een STEP-job bouwt per
  opspanning (Op 1 bankschroef op 10 mm klemmateriaal, Op 2 omgedraaid met ruwdeel uit Op 1) en per geïndexeerde
  richting: 3D-adaptief ruwen (alu Ø16), restmateriaal (alu Ø4), steep & shallow nafrezen, en centreren + boren van
  alle gaten langs hun eigen as. Heidenhain-uitvoer met `PLANE SPATIAL`. NC blijft achter de 5-as-reviewgate:
  simuleer en post vanuit het `.f3d`.
- **Gereedschapsbibliotheek synchroniseren:** Download `GET /api/tools/export/fusion.json` (of gebruik de knop in `/tools`) en importeer direct in Fusion's **Tool Library**.

## 6. NC-controle en Fusion-valkuilen (v6.1)

**NC-controle (Z-map).** Na elke Fusion-taak speelt de server het Heidenhain-programma na op een hoogtekaart van het
ruwdeel en vergelijkt met het 3D-model: insnijdingen, restmateriaal, ijlgangen door materiaal en taps dieper dan
het boorgat. De uitkomst staat als regel in de NC-kop, bij de taak (CAM & NC-tab) en in `nc_verify.json` / `.png`
(`GET …/cam/tasks/{task}/artifact/verify` en `verify_png`). Het vervangt de machine-simulator niet; 3+2-programma's
(PLANE SPATIAL) worden nog niet nagespeeld.

**Radiuscorrectie op de TNC.** Omtrek- en eilandnafrezen worden als contour met RL/RR gepost (`control`): de TNC
rekent met R + DR uit de gereedschapstabel. Zet dus de echte straal in R en de slijtage in DR.

**Valkuilen die de add-in nu zelf afhandelt:**
- een gesloten 2D-contour op een kamer-/eilandvloer werd aan de verkeerde kant gefreesd → nafrezen via 2D-pocket;
- de post slaat ongeldige toolpaths stil over → opnieuw genereren en elke bewerking in de NC controleren;
- na een Fusion-crash blokkeert het venster *Recovered Documents* de generatie → sluiten (of de lijst leegmaken via
  *File > Recover Documents*); de add-in geeft op na 10 min zonder voortgang;
- `ChainSelection.isOpen` zetten crasht Fusion → nooit gebruiken.
