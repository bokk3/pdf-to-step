# SPEC v4.0 — `STEP + PDF` Dual-Input, B-Rep Tolerantie-Matching & 3D-DFM Gatekeeper

> **Versie:** 4.0.0  
> **Bouwt voort op:** `ARCHITECTURE.md` (v1.0), `SPEC_V1_5_CAM_SHOPFLOOR.md` (v1.5), `SPEC_V2_0_MULTISIDE_FIXTURING.md` (v2.0), `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` (v3.0), `SPEC_V3_5_HYBRID_CAM_ENGINE.md` (v3.5)  
> **Doel:** Complexe 3D-klantonderdelen (zoals autovelgen, behuizingen, waaiers, spruitstukken en 5-assige constructiedelen) met **90–95% betrouwbaarheid** verwerken zonder risicovolle AI-3D-reconstructie:
> 1. **Dual-Input (`STEP + PDF`):** De `.step` levert 100% exacte B-Rep-geometrie; DeepSeek Vision leest uit de `.pdf` *uitsluitend* de productie-callouts (passingen, schroefdraad, ruwheid, GD&T, materiaal, revisie).
> 2. **Deterministische B-Rep Feature Matcher:** Koppelt elke PDF-callout automatisch aan de exacte STEP-vlakken (`face_index`), inclusief interactieve 3D-klikbevestiging bij twijfelgevallen.
> 3. **XCAF-Kleurcodering & EN ISO 286 QC op vreemde klant-STEP's:** Schrijft gematchte toleranties/draden direct als AP214/XCAF-kleuren weg en genereert het QC-meetrapport zónder dat er een `PartSpec` gemodelleerd hoeft te worden.
> 4. **2D-PDF Complexity Gatekeeper:** Detecteert organische/vrijgevormde 3D-stukken op single-PDF uploads vóórdat de vision-pipeline gaat hallucineren, en vraagt direct om het `.step`-bestand.
> 5. **3D-DFM Engine v3:** Analyseert willekeurige 3D-STEP-modellen op ondersnijdingen (undercuts per opspan-as), dunne wanden/spaken en gereedschapsbereik tegen `data/tools.json`.

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra `SPEC_V4_0_STEP_PDF_DUAL_INPUT.md` en `v4_0_starter_pack.zip` in de repo staan:

```text
Lees SPEC_V3_0_CNC_BRIDGE_QC_ERP.md, SPEC_V3_5_HYBRID_CAM_ENGINE.md en SPEC_V4_0_STEP_PDF_DUAL_INPUT.md volledig door voordat je code schrijft.

Note: 6 geverifieerde v4.0 starter-bestanden uit `v4_0_starter_pack.zip` staan AL in de repo:
- `data/dfm_3d_rules.json`
- `backend/app/schemas/dual_input.py`
- `backend/app/services/dual_input/__init__.py`
- `backend/app/services/dual_input/brep_matcher.py`
- `backend/app/services/dual_input/complexity_gatekeeper.py`
- `backend/tests/test_v4_0_starter.py`

Implementeer v4.0 strikt volgens SPEC_V4_0_STEP_PDF_DUAL_INPUT.md met de volgende harde randvoorwaarden:
1. GEEN 3D-RECONSTRUCTIE UIT PDF IN DUAL-INPUT: Wanneer een job zowel `.step` als `.pdf` ontvangt, blijft de geüploade `.step` de enige geometrische bron van waarheid. `deepseek-flash` extraheert UITSLUITEND `PdfAnnotationSet` (callouts, toleranties, schroefdraad, ruwheid, GD&T, titelblok) — nooit blokmaten of CAD-code.
2. GEEN STILZWIJGEND GOKKEN BIJ MATCHING: Behoud de logica in `brep_matcher.py` en `test_v4_0_starter.py` 100% groen. Bij meerdere mogelijke vlakgroepen wordt een binding verplicht gemarkeerd als `AMBIGUOUS` met alle kandidaat-`face_indices` zodat de gebruiker het juiste vlak kan aanklikken in de 3D-viewer.
3. KERN- & NOMINALE DIAMETER VOOR SCHROEFDRAAD: Klant-STEP's modelleren tapgaten soms op kerndiameter (bijv. Ø12.5 voor M14x1.5) en soms op nominale diameter (Ø14.0). `brep_matcher.py` ondersteunt beide deterministisch — behoud deze regel ook in de STEP-inspector en XCAF-kleurcoder.
4. ECHTE B-REP 3D-DFM (OCCT/OCP): Ondersnijdingen, dunne wanden en gereedschapsbereik worden berekend op de echte B-Rep/mesh-geometrie via `build123d`/OCP + `trimesh` raycasting (nooit op basis van bounding-box vuistregels alleen) en getoetst aan `data/tools.json` + `data/dfm_3d_rules.json`.
5. GEEN BREEKPUNTEN OP v1.0–v3.5: Bestaande single-PDF jobs, DXF-jobs, templates, NC-skeletten, 3-Tier CAM en QC-sessies blijven 100% achterwaarts compatibel.

Start met Fase 1 (DB-migraties `step_face_bindings` + `dfm_3d_reports`, STEP geometry extractor en PDF annotation extractor), bouw daarna XCAF annotator + 3D-DFM v3 + QC-koppeling, en sluit af met de Dual-Input UI & interactieve 3D Face Binder (`StepFaceBinder.tsx`).
```

---

## 1. Architectuurprincipe: Van "AI Bouwt 3D" naar "STEP = Vorm, PDF = Eisen"

```text
                      ┌─► Single PDF ──► Complexity Gatekeeper ──► PRISMATIC_OK ──► Bestaande v1–v3.5 pipeline
                      │                          │
Upload (UI/Inbox) ────┤                          └─► BLOCK_REQUIRES_STEP ──► Vraag om .step (Dual-Input)
                      │
                      └─► Dual-Input (STEP + PDF)
                              │
         ┌────────────────────┴────────────────────┐
         ▼                                         ▼
  STEP B-Rep Inspector                    DeepSeek Vision (deepseek-flash)
  (OCP / build123d)                       Alleen PdfAnnotationSet JSON
  -> StepGeometryInventory                -> Passingen, draad, Ra, GD&T, titelblok
         │                                         │
         └────────────────────┬────────────────────┘
                              ▼
                   B-Rep Feature Matcher (`brep_matcher.py`)
                   -> AUTO_MATCHED | AMBIGUOUS | UNMATCHED
                              │
                              ▼
             Interactieve 3D Face Binder (`StepFaceBinder.tsx`)
             (Engineer klikt alleen oranje AMBIGUOUS/UNMATCHED aan)
                              │
         ┌────────────────────┼────────────────────┬────────────────────┐
         ▼                    ▼                    ▼                    ▼
  XCAF-Gekleurde STEP   3D-DFM Engine v3    EN ISO 286 QC Plan    Tier 2/3 CAM
  (AP214 voor CAM)      (Undercuts/Walls/   (Zonder PartSpec!)    (Fusion .f3d /
                         Tool Reach)                               FreeCAD)
```

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v3.5)

```text
pdf-to-step/
├── data/
│   └── dfm_3d_rules.json                         # STARTER: Wanddikte-, undercut-, XCAF- en gatekeeper-regels
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── dual_input.py                     # NIEUW: Dual upload, bindings PATCH, 3D-DFM, XCAF export, QC sync
│   │   ├── schemas/
│   │   │   └── dual_input.py                     # STARTER: Pydantic v2 contracten (PdfAnnotationSet, Inventory, Dfm3D)
│   │   └── services/
│   │       └── dual_input/
│   │           ├── __init__.py                   # STARTER
│   │           ├── step_inspector.py             # NIEUW: OCP/build123d B-Rep -> StepGeometryInventory + face-tagged GLB
│   │           ├── pdf_annotator.py              # NIEUW: PyMuPDF + deepseek-flash -> PdfAnnotationSet JSON
│   │           ├── brep_matcher.py               # STARTER: Deterministische callout-to-STEP-face matcher
│   │           ├── complexity_gatekeeper.py      # STARTER: 2D-PDF complexiteitsdetector (voorkomt 3D-hallucinatie)
│   │           ├── xcaf_annotator.py             # NIEUW: Schrijft bevestigde bindings als AP214 XCAF-kleuren op klant-STEP
│   │           ├── dfm_3d.py                     # NIEUW: Undercut-, dunne-wand-, interne-radius- & tool-reach-analyse
│   │           └── qc_bridge.py                  # NIEUW: Bouwt v3.0 QCInspectionPlan rechtstreeks uit bevestigde bindings
│   └── tests/
│       ├── test_v4_0_starter.py                  # STARTER: Matcher + Gatekeeper + Schema unit tests
│       ├── test_step_inspector.py                # NIEUW: B-Rep cilinder/PCD/vlak-extractie op build123d test-STEPs
│       ├── test_dfm_3d.py                        # NIEUW: Undercut-, dunne-wand- en tool-reach-detectie tests
│       └── test_dual_input_api.py                # NIEUW: End-to-end API flow (upload -> bind -> XCAF -> QC)
└── frontend/
    └── src/
        └── components/
            ├── DualInputUpload.tsx               # NIEUW: Gecombineerde STEP + PDF dropzone + Gatekeeper alert
            ├── StepFaceBinder.tsx                # NIEUW: Interactieve Three.js face-picker voor AMBIGUOUS/UNMATCHED callouts
            └── Dfm3DOverlayPanel.tsx             # NIEUW: 3D-DFM heatmap/kleuroverlay (undercuts, dunne wanden, bereik)
```

---

## 3. Module 1 — STEP B-Rep Inspector & Face-Indexed GLB (`step_inspector.py`)

Om een klant-STEP deterministisch te matchen én in de browser per vlak aanklikbaar te maken, extraheert `step_inspector.py` één stabiele vlaknummering (`face_index: 0..N-1` in de exacte volgorde van `TopExp_Explorer(shape, TopAbs_FACE)`):

1. **Vlak-inventaris (`StepFaceSummary`):**
   * Voor elk B-Rep-vlak: `face_index`, `surface_type` (`plane`, `cylinder`, `cone`, `torus`, `bspline`, `sphere`, `other`), `area_mm2`, `centroid`, `normal` (voor vlakken), `axis` + `diameter_mm` + `is_internal` (voor cilinders via naar binnen/buiten gerichte normaal), en `z_min`/`z_max`.
2. **Cilindergroepering & Steekcirkel-detectie (`StepCylinderGroup`):**
   * Groepeert interne cilinders (gaten/boringen) op `(gekwantiseerde diameter ±0.05 mm, asrichting ±1°, z_min/z_max ±0.1 mm)`.
   * **Automatische PCD-detectie (Bolt Circle):** Voor elke groep met `count >= 3` parallelle gaten berekent de inspector de best passende cirkel door hun middelpunten in het vlak loodrecht op de gat-as. Als alle middelpunten binnen `±0.05 mm` op dezelfde cirkel liggen, worden `pcd_mm`, `pcd_center` en `is_bolt_circle=True` vastgelegd (cruciaal voor velgen zoals `5x112` en flenzen!).
   * **Rotatie-hint (`is_predominantly_rotational`):** Controleert welk percentage van het totale oppervlak uit coaxiale omwentelingsvlakken (`cylinder`, `cone`, `torus` rond een gedeelde hoofdas) bestaat. Boven `45%` wordt `rotational_hint=True` gezet (klaar voor v4.5 Turn-Mill en Tier 3 Turning).
3. **Face-Tagged Preview Mesh (`preview_faces.glb` + `face_map.json`):**
   * Tesselate elk B-Rep-vlak afzonderlijk met OCCT `BRepMesh_IncrementalMesh` en bouw één `.glb`-bestand met per-triangle `face_index`-mapping (in `face_map.json` of per-face sub-meshes `face_<idx>`).
   * Zo weet `StepFaceBinder.tsx` bij een muisklik in Three.js direct: *"Gebruiker klikte op `face_42`"* — en licht alle vlakken van een binding direct op in 3D.

---

## 4. Module 2 — PDF Annotation Extractor (`pdf_annotator.py`)

Hergebruikt de bewezen `PyMuPDF` tekst/vector-extractie + high-res tiling uit v1.0, maar stuurt een **streng afgebakende annotatie-prompt** naar `deepseek-flash`:

* **Wat de AI WEL doet:** Extraheert uitsluitend `PdfAnnotationSet`:
  * Titelblok (`part_name`, `part_number`, `revision`, `material`, `general_tolerance`, `units`).
  * Lijst van `PdfCallout`-objecten:
    * `hole_tolerance`: bijv. `Ø66.6 H7` (`nominal_mm=66.6`, `iso_fit="H7"`, `count=1`)
    * `thread`: bijv. `5x M14x1.5` op `PCD 112` (`thread_spec="M14x1.5"`, `count=5`, `pcd_mm=112.0`, `depth_mm=22.0`)
    * `surface_roughness`: bijv. `Ra 1.6` op pasvlak (`roughness_ra=1.6`, `target_hint="mounting_face"`)
    * `gdt`: bijv. rondloop `↗ 0.05 A` of haaksheid `⊥ 0.02 A` (`gdt_symbol`, `gdt_value_mm`, `datum_ref`)
    * `linear_tolerance`: kritische enkelvoudige maten buiten algemene tolerantie (bijv. `ET 35 ±0.1` of flensdikte `18.0 ±0.05`).
* **Wat de AI NOOIT doet:** Geen poging tot 3D-vormbeschrijving, geen spaakgeometrie, geen `build123d`-code. Daardoor daalt de tokenkost én stijgt de nauwkeurigheid op callouts naar >95%.

---

## 5. Module 3 — Deterministische B-Rep Matcher (`brep_matcher.py` — in starter pack)

Koppelt elke `PdfCallout` deterministisch aan `StepGeometryInventory`:

1. **Schroefdraad-matching (`thread`):**
   * Berekent via ISO metrische tabel zowel de **kerngatdiameter** (`nominal - pitch`, bijv. `M14x1.5` → `12.5 mm`, `M8` → `6.8 mm`) als de **nominale buitendiameter** (`14.0 mm` / `8.0 mm`).
   * Matcht op `(diameter match ±0.15 mm) + (count match) + (optionele PCD match ±0.2 mm)`.
   * Exact 1 groep gevonden → `AUTO_MATCHED` (`confidence >= 0.92`).
   * Meerdere kandidaatgroepen → `AMBIGUOUS` met alle `candidate_face_indices` zodat de gebruiker klikt in 3D.
2. **Gat- & as-passingen (`hole_tolerance`):**
   * Matcht interne cilinders (bij hoofdletter ISO-passing zoals `H7`) of externe cilinders (bij kleine letter zoals `g6`/`h6`) op `diameter ±0.05 mm` + `count` + optionele `pcd_mm`.
   * Vult automatisch `iso286_min_mm`, `iso286_max_mm` en `suggested_instrument` in via `app/services/iso286.py` (v3.0).
3. **Oppervlakteruwheid & GD&T (`surface_roughness`, `gdt`):**
   * Als de callout op een specifieke diameter slaat (bijv. `Ra 0.8` op `Ø66.6`), matcht hij die cilinder; anders markeert hij kandidaat-referentievlakken (grootste pasvlakken / top-bottom planes) als `AMBIGUOUS` voor snelle 1-klik bevestiging door de engineer.

---

## 6. Module 4 — XCAF-Kleurcodering & Directe QC-Koppeling

### 6.1 XCAF-Annotator (`xcaf_annotator.py`)
Zodra alle bindings zijn bevestigd (of op expliciete export-actie), leest `xcaf_annotator.py` de originele klant-STEP in via `OCP.STEPCAFControl_Reader`, wijst de vaste werkplaatskleuren uit `data/dfm_3d_rules.json` toe aan elke gebonden `TopoDS_Face` via `XCAFDoc_ColorTool`, en schrijft `annotated_model.step` weg als ISO 10303 AP214/AP242:
* **Blauw `(0.10, 0.45, 0.95)`:** Schroefdraad (`thread`)
* **Rood `(0.90, 0.15, 0.15)`:** Nauwe passing / ISO 286 (`hole_tolerance`, `linear_tolerance` ≤ ±0.05 mm)
* **Geel `(0.95, 0.80, 0.10)`:** Fijne oppervlakteruwheid (`Ra <= 1.6`)
* **Paars `(0.65, 0.25, 0.85)`:** GD&T kritisch vlak / datum (`gdt`)

### 6.2 QC-Bridge (`qc_bridge.py`)
Breidt v3.0 `qc_planner.py` uit zodat `GET /api/jobs/{job_id}/qc/plan` ook zonder `PartSpec` werkt wanneer de job een `dual_input` job is:
* Elke bevestigde `hole_tolerance` → `QC-xx` item met exacte EN ISO 286 min/max uit `iso286.py`.
* Elke bevestigde `thread` → `QC-xx` item met `GO / NO-GO draadkaliber <thread_spec>`.
* Elke `gdt` / `surface_roughness` → `QC-xx` controle-item met meetmiddeladvies (meetklok / ruwheidsmeter / CMM).
* Hoofdafmetingen (bounding box X/Y/Z of buitendiameter bij rotatie-onderdelen) → `QC-xx` onder algemene tolerantie (`ISO 2768-mK`).

---

## 7. Module 5 — 2D-PDF Complexity Gatekeeper (`complexity_gatekeeper.py` — in starter pack)

Draait vóór Vision-extractie op elke **single-PDF** upload (`POST /api/jobs`) om zinloze AI-3D-reconstructie op vrije 3D-vormen te stoppen:

* **Invoer:** Deterministische vectorstatistieken uit `PyMuPDF` (`page.get_drawings()`): aantal rechte lijnen, cirkels/bogen, kubische Bézier-curves/splines, geëxtraheerde tekst (zoals `SURFACE PROFILE`, `CASTING`, `FORGING`, `3D MODEL MASTER`, `REFER TO CAD`, `R-VAR`, `ET`, `PCD`), en aantal aanzichten/doorsneden.
* **Uitvoer (`ComplexityReport`):**
  * `PRISMATIC_OK`: Normaal 2.5D/prismatisch werk → ga direct door met v1–v3.5 pipeline.
  * `WARN_COMPLEX`: Grensgeval (bijv. veel doorsneden of enkele splines) → ga door maar toon gele banner met *"Upload optioneel een `.step` voor hogere nauwkeurigheid"*.
  * `BLOCK_REQUIRES_STEP`: Hoge spline-dichtheid, expliciete *"CAD/STEP is master"*-noot of vrijgevormde 3D-kenmerken → pauzeer job in status `awaiting_step` met heldere uitleg en directe knop **"Voeg .STEP toe (Dual-Input)"** (met override-knop `"Toch forceren als 2.5D"` voor de engineer).

---

## 8. Module 6 — 3D-DFM Engine v3 (`dfm_3d.py`)

Analyseert elke B-Rep STEP (zowel Dual-Input als directe STEP-uploads) tegen `data/dfm_3d_rules.json` en `data/tools.json`:

1. **Ondersnijding-detectie (Undercuts) per opspan-as (`+Z`, `-Z`, `+X`, `-X`, `+Y`, `-Y`):**
   * Berekent voor elke kandidaat-aanvalsrichting $\vec{d}$ via `trimesh` raycasting vanaf elk vlak-samplepunt in richting $+\vec{d}$ of een ander deel van het werkstuk de zichtlijn blokkeert (schaduwtest).
   * Rapporteert per as welke `face_indices` onbereikbaar zijn, raadt de beste minimale set opspan-assen aan, en geeft `WARNING` (*"3-assig niet volledig bereikbaar: vereist 3+2 / 5-assig of extra opspanning"*).
2. **Dunne-wand & spaakdikte-analyse:**
   * Schiet vanuit vlak-samplepunten stralen langs de **inwaartse normaal** $-\vec{n}$ naar de tegenoverliggende wand van het mesh (`ray.intersects_location`).
   * Markeert zones met wanddikte onder `min_wall_thickness_mm[material]` (bijv. `< 2.5 mm` voor aluminium, `< 1.5 mm` voor staal) met exacte `(x, y, z)`-locatie, gemeten dikte en `face_index` voor de 3D-overlay.
3. **Gereedschapsbereik & Interne Radius Check:**
   * Voor elk intern gat/cilinder en elke concave interne afronding (`cylinder` / `torus` met naar binnen gerichte normaal): vergelijkt diepte en radius direct met `flute_length_mm`, `overall_length_mm` en `diameter_mm` uit `data/tools.json`.
   * Flagt `ERROR` als geen enkele frees of boor in het magazijn het bereik of de radius haalt (inclusief exact voorstel van benodigde gereedschapsmaat).

---

## 9. Database-Migraties & REST API-Endpoints (v4.0)

### SQLite Migratie (`backend/app/db.py`)

```sql
CREATE TABLE IF NOT EXISTS dual_input_bindings (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    callout_id TEXT NOT NULL,
    callout_json TEXT NOT NULL,
    status TEXT NOT NULL,                  -- AUTO_MATCHED | AMBIGUOUS | UNMATCHED | USER_CONFIRMED | REJECTED
    confidence REAL NOT NULL,
    bound_face_indices_json TEXT NOT NULL, -- JSON lijst van bevestigde/gematchte ints
    candidate_face_indices_json TEXT NOT NULL,
    match_reason TEXT,
    iso286_json TEXT,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dfm_3d_reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    material TEXT,
    recommended_axes_json TEXT NOT NULL,
    requires_5_axis INTEGER NOT NULL DEFAULT 0,
    rotational_hint INTEGER NOT NULL DEFAULT 0,
    findings_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```

### Nieuwe REST API-Endpoints (`backend/app/api/dual_input.py`)

| Method | Endpoint | Beschrijving |
|---|---|---|
| `POST` | `/api/jobs/dual-input` | Multipart upload van `step_file` (`.step`/`.stp`) + `pdf_file` (`.pdf`). Start STEP-inspectie, PDF-annotatie-extractie, automatische B-Rep matching en 3D-DFM v3. |
| `POST` | `/api/jobs/{job_id}/attach-step` | Voegt een `.step` toe aan een door de Complexity Gatekeeper gepauzeerde `awaiting_step` job en schakelt hem om naar Dual-Input. |
| `GET` | `/api/jobs/{job_id}/dual-input/inventory` | Retourneert `StepGeometryInventory` + URL naar `preview_faces.glb` & `face_map.json`. |
| `GET` | `/api/jobs/{job_id}/dual-input/bindings` | Retourneert alle `FaceAnnotationBinding`-regels (inclusief `AMBIGUOUS` kandidaten en berekende EN ISO 286 grenzen). |
| `PATCH` | `/api/jobs/{job_id}/dual-input/bindings/{callout_id}` | Bevestigt, wijzigt of verwerpt gekoppelde `face_indices` vanuit de 3D Face Binder (`status=USER_CONFIRMED` of `REJECTED`). |
| `POST` | `/api/jobs/{job_id}/dual-input/export-xcaf` | Genereert `annotated_model.step` met AP214/XCAF vlakkleuren en synchroniseert het QC-plan. |
| `GET` | `/api/jobs/{job_id}/dfm-3d` | Retourneert het volledige `Dfm3DReport` (undercuts, dunne wanden, tool reach, aanbevolen opspan-assen). |

---

## 10. Parallelle Taakverdeling voor Coding Agents (Agents 25 t/m 28)

### Agent 25 — STEP B-Rep Inspector, Face-Indexed GLB & XCAF Annotator
- **Scope:** `services/dual_input/step_inspector.py`, `xcaf_annotator.py`, `tests/test_step_inspector.py`.
- **Definition of Done:** Extraheert uit elke `build123d` test-STEP (incl. een gesimuleerde velgnaaf met `Ø66.6` naafgat + `5x Ø12.5` op `PCD 112`) een exacte `StepGeometryInventory` met `is_bolt_circle=True` en `pcd_mm ≈ 112.0`; exporteert `preview_faces.glb` + `face_map.json`; schrijft AP214 XCAF-kleuren weg die bij herinlezen via `STEPCAFControl_Reader` verifieerbaar op de juiste vlakken zitten.

### Agent 26 — PDF Annotation Extractor, Complexity Gatekeeper Wiring & QC Bridge
- **Scope:** `services/dual_input/pdf_annotator.py`, `qc_bridge.py`, integratie van `complexity_gatekeeper.py` in `pipeline.py`, uitbreiding `api/qc.py`.
- **Definition of Done:** `pdf_annotator.py` levert valide `PdfAnnotationSet` via `deepseek-flash` (zonder CAD-code); single-PDF uploads met hoge spline-dichtheid pauzeren netjes in `awaiting_step`; `GET /api/jobs/{id}/qc/plan` werkt volledig op een Dual-Input job zonder `PartSpec`.

### Agent 27 — 3D-DFM Engine v3 & Dual-Input API
- **Scope:** `services/dual_input/dfm_3d.py`, `api/dual_input.py`, `db.py` migraties, `tests/test_dfm_3d.py`, `tests/test_dual_input_api.py`.
- **Definition of Done:** `test_dfm_3d.py` bewijst deterministische detectie op synthetische STEP-fixtures van: (a) een 1,2 mm dunne wand (flagt `WARNING`/`ERROR`), (b) een T-gleuf ondersnijding op `+Z` (flagt undercut), en (c) een 50 mm diep Ø4 gat dat niet in `tools.json` past (flagt tool reach `ERROR`).

### Agent 28 — Frontend Dual-Input, 3D Face Binder & 3D-DFM Overlay
- **Scope:** `frontend/src/components/DualInputUpload.tsx`, `StepFaceBinder.tsx`, `Dfm3DOverlayPanel.tsx`, integratie in upload- en job-scherm.
- **Definition of Done:** Gebruiker kan `.step` + `.pdf` samen uploaden; split-screen toont links de PDF + calloutlijst en rechts de klikbare 3D-STEP (`StepFaceBinder.tsx`) waarbij een klik op een 3D-vlak het oranje `AMBIGUOUS` item direct groen (`USER_CONFIRMED`) maakt; `Dfm3DOverlayPanel.tsx` kleurt dunne wanden en undercuts aan/uit in 3D; `npm run build` slaagt met nul fouten.

---

## 11. Acceptatiecriteria (Release Gate v4.0)

1. **Complex Klantstuk (Velgnaaf / Behuizing) via Dual-Input:** Upload `.step` + `.pdf` → `Ø66.6 H7` en `5x M14x1.5` op `PCD 112` worden automatisch op de juiste STEP-vlakken gematcht (`AUTO_MATCHED`), ambigue items kunnen in 3D aangeklikt worden → `annotated_model.step` bevat de juiste AP214-kleuren → QC-meetrapport toont direct `Ø66.6 H7` (`66.600 – 66.630 mm`) en `5x M14x1.5 GO/NO-GO`.
2. **Complexity Gatekeeper:** Een single-PDF van een vrijgevormd onderdeel met hoge spline-dichtheid wordt direct gestopt in `awaiting_step` met een knop om het `.step`-bestand toe te voegen, terwijl een normale 2.5D-montageplaat ongestoord doorloopt.
3. **3D-DFM v3:** Ondersnijdingen, wanden dunner dan materiaalgrens en te diepe kamers/gaten t.o.v. `tools.json` verschijnen als gestructureerde findings én als zichtbare kleuroverlay in de 3D-viewer.
4. **Doorstroming naar CAM (v3.5):** De geannoteerde klant-STEP kan met één klik doorgestuurd worden naar Tier 2 (FreeCAD) of Tier 3 (Fusion Bridge) inclusief XCAF-kleuren.
