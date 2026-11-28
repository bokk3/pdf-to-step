# SPEC v5.0 — Parametrische 3D-Productfamilies, AI Parameter-Intake & Lokale FEM Pre-Check

> **Versie:** 5.0.0  
> **Bouwt voort op:** `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` (v3.0), `SPEC_V3_5_HYBRID_CAM_ENGINE.md` (v3.5), `SPEC_V4_0_STEP_PDF_DUAL_INPUT.md` (v4.0), `SPEC_V4_5_TURN_MILL_ROTATIONAL.md` (v4.5), `SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md` (v4.8)  
> **Doel:** Vanaf nul deterministische, productieklare 3D-onderdelen binnen complexe productfamilies genereren (zoals precisie-flenzen/lagerhuizen, custom monoblock autovelgen/velgharten en open waaiers) zonder één regel onbetrouwbare AI-CAD-code — compleet met automatische invariant-bewaking, AI parameter-intake en een lokale FEM-sterkte voorfilter:
> 1. **Modulaire Productfamilie-Engine (`backend/app/services/families/`):** Plug-in architectuur (`ProductFamily` ABC + `FamilyRegistry`) met 3 ingebouwde deterministische `build123d`-generatoren:
>    - `precision_flange_hub` (Precisie-flenzen, lagerhuizen & adapter-naven — hoogste directe werkplaatswaarde).
>    - `monoblock_wheel` (Custom gesmede monoblock velg / 2-3 delig velghart volgens ETRTO-velgbedmaten).
>    - `open_impeller` (Centrifugaal open waaier / rotor met parametrische schoepen & spiebaan).
> 2. **Hard Geometric Invariants (`invariants.py`):** Controleert vóórdat de CAD-kernel start alle fysieke en verspaantechnische randvoorwaarden (wanddiktes, steekcirkel-randafstanden, spaak-overlap, ET-inbouw, remklauwvrijloop) zodat fillets en booleans nooit kapotgaan.
> 3. **AI-Gestuurde Parameter-Intake (`family_intake.py`):** Vertaalt een klantmail, specificatietekst of ruwe schets via `deepseek-flash` uitsluitend naar het strikte JSON-schema van een familie + `missing_params` — de deterministische kernel bouwt vervolgens de waterdichte STEP, EN ISO-tekening, QC-plan en v4.8 Multi-Setup Fusion `.f3d`.
> 4. **Lokale Headless FEM Pre-Check (`Gmsh` + `CalculiX ccx` + Analytische Fallback):** Draait een lichte lineair-statische sterkte- en vervormingscheck met kleuroverlay (`fem_stress.glb`) in Three.js, altijd voorzien van de harde disclaimer dat dit een ontwerp-voorfilter is en géén formele certificering (TÜV/JWL/CE).

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra `SPEC_V5_0_PARAMETRIC_FAMILIES_FEM.md` en `v5_0_starter_pack.zip` in de repo staan:

```text
Lees SPEC_V4_5_TURN_MILL_ROTATIONAL.md, SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md en SPEC_V5_0_PARAMETRIC_FAMILIES_FEM.md volledig door voordat je code schrijft.

Note: 7 geverifieerde v5.0 starter-bestanden uit `v5_0_starter_pack.zip` staan AL in de repo:
- `data/etrto_rim_profiles.json`
- `backend/app/schemas/product_families.py`
- `backend/app/services/families/__init__.py`
- `backend/app/services/families/base.py`
- `backend/app/services/families/invariants.py`
- `backend/app/services/families/fem_inp_builder.py`
- `backend/tests/test_v5_0_starter.py`

Implementeer v5.0 strikt volgens SPEC_V5_0_PARAMETRIC_FAMILIES_FEM.md met de volgende harde randvoorwaarden:
1. ZERO-AI CAD CODE: `deepseek-flash` mag in v5.0 UITSLUITEND familie-parameters extraheren naar `FamilyIntakeResult` (met `missing_params` en `confidence`). Alle 3D-geometrie wordt 100% deterministisch gebouwd door de `build123d` familie-plug-ins.
2. INVARIANTS FIRST: Elke familie-generator MOET eerst `validate_invariants(params)` aanroepen en bij `is_valid=False` direct HTTP 422 retourneren zonder de CAD-kernel aan te spreken. Behoud alle checks in `invariants.py` en `test_v5_0_starter.py` 100% groen.
3. WATERTIGHT B-REP GATE: Elke gegenereerde STEP moet slagen op `part.is_valid == True` en `len(part.solids()) == 1`, inclusief automatische XCAF-kleurcodering op kritische passingen (naafgat H7, lagerzitting, schroefdraad) én directe koppeling met v3.0 QC en v4.8 Multi-Setup/Quoting.
4. FEM DISCLAIMER (VERPLICHT & ONVERWIJDERBAAR): Elk `FemPrecheckReport` (zowel CalculiX als analytische fallback) en de frontend FEM-viewer MOETEN de expliciete melding tonen dat de resultaten uitsluitend een indicatief ontwerp-voorfilter zijn en géén formele sterkte- of wegtoelatingscertificering (TÜV/JWL/CE/ASME) vervangen.
5. GRACEFUL DEGRADATION VOOR GMSH/CALCULIX: Als `gmsh` of `ccx` (CalculiX) niet lokaal geïnstalleerd zijn, blijft de hele applicatie 100% werken en valt `/fem-precheck` automatisch en transparant terug op de analytische pre-estimator in `invariants.py` (`method="analytical_precheck"`).

Start met Fase 1 (de 3 deterministische `build123d` familie-builders + `FamilyRegistry` registratie), bouw daarna Fase 2 (`family_intake.py`, `fem_runner.py` met Gmsh+CalculiX+vertex-colored GLB en `api/families.py`), en sluit af met Fase 3 (`FamilyConfiguratorPage.tsx` + `FemStressOverlay.tsx`).
```

---

## 1. Architectuur: Plug-in Productfamilies gekoppeld aan de Volledige Maakketen

```text
Klantmail / Schets / Configurator UI
                │
                ▼  (optioneel via deepseek-flash: uitsluitend JSON-parameters + missing_params)
    Strict Pydantic Family Params (FlangeHubParams | MonoblockWheelParams | OpenImpellerParams)
                │
                ▼
    1. Engineering Invariants (`invariants.py`) ──► FAIL: HTTP 422 + concrete oorzaak
                │ PASS
                ▼
    2. Deterministic `build123d` Family Builder (`families/<family>.py`)
       -> Waterdichte `model.step` + XCAF kleuren + `StepGeometryInventory`
       -> Automatisch gekoppeld `MultiSetupPlan` (v4.8) + `QCInspectionPlan` (v3.0)
                │
       ┌────────┴───────────────────────────────┐
       ▼                                        ▼
  3. Lokale FEM Pre-Check (`fem_runner.py`)   4. Directe Productie-Pipeline
     - Gmsh (.step -> .inp tet-mesh)             - v1.1 EN ISO 2D-tekening PDF
     - CalculiX ccx (Von Mises + vervorming)     - v4.8 Multi-Machine Offerte v2
     - Fallback: Analytische pre-estimator       - v3.5/v4.8 Fusion .f3d Handoff
     - Output: `fem_stress.glb` + Veiligheidsfactor
```

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v4.8)

```text
pdf-to-step/
├── data/
│   └── etrto_rim_profiles.json                   # STARTER: ETRTO velgmaten, PCD-presets & materiaaleigenschappen (E, Rp0.2)
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── families.py                       # NIEUW: Lijst families, intake, invariant-check, build, FEM pre-check
│   │   ├── schemas/
│   │   │   └── product_families.py               # STARTER: Pydantic v2 schema's voor alle 3 families & FEM-rapport
│   │   └── services/
│   │       └── families/
│   │           ├── __init__.py                   # STARTER: Registry exports
│   │           ├── base.py                       # STARTER: ProductFamily ABC & FamilyRegistry
│   │           ├── invariants.py                 # STARTER: Deterministische geometrie-invariants + analytische stress check
│   │           ├── fem_inp_builder.py            # STARTER: CalculiX .inp generator + .frd Von Mises parser
│   │           ├── flange_hub_family.py          # NIEUW: build123d Precisie-flens / Lagerhuis builder
│   │           ├── monoblock_wheel_family.py     # NIEUW: build123d ETRTO Monoblock Velg / Velghart builder
│   │           ├── open_impeller_family.py       # NIEUW: build123d Centrifugaal Open Waaier builder
│   │           ├── family_intake.py              # NIEUW: DeepSeek parameter-intake vanuit tekst/PDF/schets
│   │           └── fem_runner.py                 # NIEUW: Headless Gmsh + CalculiX ccx runner + vertex-colored `fem_stress.glb`
│   └── tests/
│       ├── test_v5_0_starter.py                  # STARTER: ETRTO, schema's, invariants, analytische stress & .inp tests
│       ├── test_family_builders.py               # NIEUW: build123d STEP solid validity & bbox tests voor alle 3 families
│       └── test_fem_runner.py                    # NIEUW: Mocked + optionele live Gmsh/ccx test + fallback verificatie
└── frontend/
    └── src/
        ├── pages/
        │   └── FamilyConfiguratorPage.tsx        # NIEUW: Live parametrische configurator + AI-tekst intake + 3D preview
        └── components/
            └── FemStressOverlay.tsx              # NIEUW: Von Mises 3D heatmap, kleurschaal, veiligheidsfactor & disclaimer
```

---

## 3. De 3 Ingebouwde Deterministische Productfamilies

### 3.1 Familie 1 — Precisie-Flens & Lagerhuis (`flange_hub_family.py`)
*Hoogste directe ROI in elke verspanende werkplaats.*
* **Geometrie (`build123d`):**
  1. `Revolve` rond Z-as: flensplaat + optionele centreer-kraag (`pilot_spigot_od_mm` met `g6`/`h6`) + doorlopende of getrapte lagerzitting (`bearing_seat_diam_mm` met `H7` en borst) + optionele O-ring groef (`oring_groove`).
  2. Axiale `PolarLocations` voor bevestigingsgaten (`bolt_count`, `pcd_mm`, `bolt_hole_diam_mm`, doorlopend of getapt met optionele cilindrische verzinking).
  3. Automatische veilige afrondingen (`fillet`) op de flens-naar-naaf overgang en afschuiningen (`chamfer`) op lagerzitting en buitendiameter.
* **Automatische downstream metadata:** XCAF Rood op `H7`/`g6`, Blauw op schroefdraad, `MultiSetupPlan` (Op 1 Draaien → Op 2 Frezen) en compleet EN ISO 286 QC-plan.

### 3.2 Familie 2 — Custom Monoblock Velg / Velghart (`monoblock_wheel_family.py`)
* **Geometrie (`build123d`):**
  1. **ETRTO-velgbed (`revolve`):** Leest bead-seat diameter (`rim_diameter_inch * 25.4`), J-breedte (`rim_width_j * 25.4`), hielrandhoogte (`17.5 mm`), dubbele veiligheidshump (`H2`) en drop-center well uit `data/etrto_rim_profiles.json` en draait de volledige ton (of uitsluitend de velghart-ring bij `construction="center_only"` voor 2-/3-delige velgen).
  2. **Naaf & Montagevlak:** Gepositioneerd exact op de gevraagde inbouwdiepte (`offset_et_mm` t.o.v. velgmidden), met naafgat (`centerbore_mm`, `H7`), conische 60° of R14 bolconische wielboutzittingen (`lug_count` op `pcd_mm`) en optionele gewichtsuitsparingen (*back-pad pocketing*) aan de achterzijde.
  3. **Parametrische Spaken (`spoke_style`):**
     * `"straight_5_to_10"` / `"split_y"` / `"concave_tapered"`: Bouwt één spaak via een deterministische `loft` of `sweep` tussen de naaf-doorsnede (`spoke_width_root_mm × spoke_thickness_mm`) en de velgbed-aansluiting (`spoke_width_tip_mm`) met veilige variabele/constante overgangsradius, kopieert deze polair (`PolarLocations(count=spoke_count)`) en voegt via boolean union samen met velgbed en naaf.
     * Snijdt het ventielgat (`Ø11.3 mm`) op de ETRTO-ventielpositie.
  4. **Automatische downstream metadata:** Flagt spaken direct voor v4.8 `LATHE_PLUS_5AX` 85%-Fusion handoff (`Op 1 Turning` van de smeedling → `Op 2 5-Axis Milling` van spaken & `5x112` steekcirkel).

### 3.3 Familie 3 — Centrifugaal Open Waaier / Rotor (`open_impeller_family.py`)
* **Geometrie (`build123d`):**
  1. `Revolve` van achterplaat (*shroud/backplate*) + centrale naaf + pasboring (`bore_diameter_mm`, `H7`) + optionele DIN 6885 spiebaan (`keyway_width_mm × keyway_depth_mm`).
  2. Parametrische schoepen (`blade_count`, `blade_height_mm`, `blade_thickness_mm`, `blade_sweep_angle_deg` van recht `0°` tot achterovergebogen `45°`) gegenereerd via 2D-boogprofiel + `extrude` + veilige voet-afronding (`root_fillet_mm`) en polaire array.
  3. Optionele balanceergaten in de achterplaat.

---

## 4. Module 2 — AI Parameter-Intake (`family_intake.py`)

Maakt het mogelijk dat een klant of verkoper een korte tekst plakt (bijv. *"Klant vraagt een 19x8.5J gesmede 10-spaaks velg in 6061-T6 voor Audi RS3: 5x112, ET42, naaf 57.1, 60 graden conisch"*) of een ruwe schets uploadt:

* `deepseek-flash` krijgt het exacte JSON-schema van de gekozen familie + de preset-lijst uit `data/etrto_rim_profiles.json` en retourneert:
  ```json
  {
    "family_id": "monoblock_wheel",
    "extracted_params": {
      "rim_diameter_inch": 19,
      "rim_width_j": 8.5,
      "offset_et_mm": 42.0,
      "pcd_mm": 112.0,
      "lug_count": 5,
      "centerbore_mm": 57.1,
      "spoke_count": 10,
      "material": "AlSi1MgMn (6061-T6)"
    },
    "missing_params": ["spoke_thickness_mm", "max_wheel_load_kg"],
    "applied_defaults": {"spoke_thickness_mm": 18.0, "max_wheel_load_kg": 750.0},
    "confidence": 0.91
  }
  ```
* Velden uit `missing_params` lichten oranje op in `FamilyConfiguratorPage.tsx`; pas na bevestiging draait de 100% deterministische builder.

---

## 5. Module 3 — Lokale Headless FEM Pre-Check (`fem_runner.py` & `fem_inp_builder.py`)

### 5.1 Twee Uitvoeringsmodi (Automatische Fallback)
1. **Volledige Lokale 3D FEM (`method="calculix_fem"` — wanneer `gmsh` + `ccx` aanwezig zijn):**
   * **Meshing (`gmsh` Python API of CLI):** Laadt `model.step`, genereert een tweedegraads tetraëder-mesh (`C3D10` of snel `C3D4` in preview-modus) binnen max. 30 seconden en selecteert knoopgroepen voor inklemming (`FIX_NODES`, bijv. montagevlak / pasboring) en belasting (`LOAD_NODES`, bijv. velgrand / flensrand / schoepvlak).
   * **Deck-generatie (`fem_inp_builder.py` — in starter pack):** Schrijft een schoon CalculiX `.inp`-bestand met `*MATERIAL`, `*ELASTIC` (`E_mpa`, `poisson_nu`), `*BOUNDARY`, `*CLOAD` / `*DLOAD` en `*NODE FILE (U)` + `*EL FILE (S)`.
   * **Oplossen (`ccx` subprocess, timeout 120 s):** Draait CalculiX volledig lokaal en leest maximale Von Mises spanning ($\sigma_{\text{vM},\max}$) en maximale vervorming ($\delta_{\max}$) uit het `.frd` / `.dat`-resultaat.
   * **3D Heatmap (`fem_stress.glb`):** Mapt Von Mises spanning per oppervlakte-knoop naar een intuïtieve kleurschaal (Blauw → Groen → Geel → Rood bij ≥ 80% van $R_{p0,2}$) als vertex colors in `.glb` voor directe weergave in Three.js.
2. **Analytische Snelle Pre-Check (`method="analytical_precheck"` — altijd beschikbaar, <10 ms):**
   * Gebruikt klassieke, conservatieve mechanica-formules in `invariants.py` (o.a. spaak-buigspanning onder radiale/bochtbelasting, flens-afschuiving/buiging, centrifugaal-schoepspanning bij opgegeven RPM) om direct een eerste veiligheidsfactor (`SF = Rp0.2 / sigma_est`) te geven, zelfs op machines zonder CalculiX.

### 5.2 Beoordelingsdrempels & Verplichte Disclaimer
* `PASS`: Veiligheidsfactor `SF >= 2.0` (voor roterende/dynamische delen zoals velgen/waaiers `SF >= 2.5`)
* `WARN`: `1.5 <= SF < 2.0` (of `1.8 <= SF < 2.5` bij dynamische delen)
* `FAIL`: `SF < 1.5` (of `< 1.8` dynamisch) → toont concrete aanpassingstip (bijv. *"Verhoog `spoke_thickness_mm` van 12 mm naar minstens 16 mm"*).
* **Onverwijderbare Disclaimer op elk rapport & UI:**
  > *"INDICATIEF ONTWERP-VOORFILTER: Deze vereenvoudigde lineair-statische berekening dient uitsluitend voor vroege geometrie- en wanddiktecontrole. Het vervangt geen vermoeiings-, impact- of normcertificering (zoals TÜV, JWL/VIA, CE of ASME)."*

---

## 6. Database-Migratie & REST API-Endpoints (`backend/app/api/families.py`)

### SQLite Migratie (`backend/app/db.py`)

```sql
CREATE TABLE IF NOT EXISTS family_builds (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    family_id TEXT NOT NULL,
    params_json TEXT NOT NULL,
    invariants_json TEXT NOT NULL,
    step_filename TEXT NOT NULL,
    glb_filename TEXT,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fem_reports (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    method TEXT NOT NULL,                  -- calculix_fem | analytical_precheck
    material TEXT NOT NULL,
    load_case_json TEXT NOT NULL,
    max_von_mises_mpa REAL NOT NULL,
    yield_strength_mpa REAL NOT NULL,
    min_safety_factor REAL NOT NULL,
    max_displacement_mm REAL NOT NULL,
    verdict TEXT NOT NULL,                 -- PASS | WARN | FAIL
    stress_glb_filename TEXT,
    disclaimer TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```

### Nieuwe REST API-Endpoints

| Method | Endpoint | Beschrijving |
|---|---|---|
| `GET` | `/api/families` | Lijst alle geregistreerde productfamilies, hun JSON Schema, presets (`etrto_rim_profiles.json`) en FEM-engine status (`gmsh`/`ccx`). |
| `POST` | `/api/families/{family_id}/intake` | Vertaalt vrije tekst of schets via `deepseek-flash` naar familie-parameters + `missing_params`. |
| `POST` | `/api/families/{family_id}/validate` | Draait deterministische engineering-invariants + snelle analytische sterkte-indicatie (<10 ms, live tijdens typen in UI). |
| `POST` | `/api/families/{family_id}/build` | Maakt een volledige job aan, compileert deterministische `model.step` + XCAF + `preview.glb`, en koppelt direct v1.1 tekening, v3.0 QC en v4.8 Multi-Setup/Offerte. |
| `POST` | `/api/jobs/{job_id}/fem-precheck` | Draait lokale Gmsh + CalculiX FEM (of automatische analytische fallback) en retourneert `FemPrecheckReport` + URL naar `fem_stress.glb`. |
| `GET` | `/api/jobs/{job_id}/fem-precheck` | Haalt het laatste `FemPrecheckReport` voor deze job op. |

---

## 7. Parallelle Taakverdeling voor Coding Agents (Agents 37 t/m 40)

### Agent 37 — Deterministische `build123d` Familie-Builders (Flens, Velg, Waaier)
- **Scope:** `services/families/flange_hub_family.py`, `monoblock_wheel_family.py`, `open_impeller_family.py`, `tests/test_family_builders.py`.
- **Definition of Done:** Alle 3 families bouwen op standaard presets een waterdichte `build123d` solid (`is_valid == True`, `len(solids()) == 1`) met exacte bbox/boringmaten (`±0.05 mm`), schrijven XCAF-kleuren weg en registreren zich in `FamilyRegistry`.

### Agent 38 — AI Parameter-Intake & Families REST API
- **Scope:** `services/families/family_intake.py`, `api/families.py`, `db.py` migraties (`family_builds`, `fem_reports`).
- **Definition of Done:** Vrije klanttekst wordt betrouwbaar gemapt op familie-JSON met expliciete `missing_params`; `/validate` weigert ongeldige geometrie binnen 50 ms; `/build` koppelt het resultaat naadloos aan bestaande job-artifacts, v3.0 QC en v4.8 Quote v2.

### Agent 39 — Headless Gmsh + CalculiX FEM Runner & Heatmap Exporter
- **Scope:** `services/families/fem_runner.py`, `tests/test_fem_runner.py`.
- **Definition of Done:** Detecteert `gmsh`/`ccx` via healthcheck; genereert bij aanwezigheid een tet-mesh + `.inp` (via `fem_inp_builder.py`), draait `ccx`, parsed Von Mises + vervorming en schrijft vertex-colored `fem_stress.glb`; valt bij afwezigheid van `gmsh`/`ccx` foutloos terug op `analytical_precheck` met de verplichte disclaimer.

### Agent 40 — Frontend Productfamilie Configurator & 3D FEM Stress Overlay
- **Scope:** `frontend/src/pages/FamilyConfiguratorPage.tsx`, `frontend/src/components/FemStressOverlay.tsx`, navigatielink in hoofdbalk.
- **Definition of Done:** Gebruiker kiest een familie (of plakt een klantmail in "AI Intake"), ziet live invariant-fouten tijdens het schuiven van sliders/maten, bouwt de 3D STEP met één klik, schakelt de Von Mises FEM-heatmap in Three.js aan/uit met duidelijke kleurlegenda + veiligheidsfactor + onverwijderbare disclaimer; `npm run build` slaagt met nul fouten.

---

## 8. Acceptatiecriteria (Release Gate v5.0)

1. **Precisie-Flens (`precision_flange_hub`):** Configureer Ø180 flens met Ø62 H7 lagerzitting en `6x Ø10.5 PCD 140` → valideert direct → bouwt waterdichte STEP + XCAF + EN ISO tekening + QC-plan + Op 1/Op 2 Multi-Setup.
2. **Custom Monoblock Velg (`monoblock_wheel`):** Plak klantmail *"19x8.5J 5x112 ET42 CB66.6 10-spaaks 6061-T6"* in AI Intake → bevestig spaakdikte → bouwt geldige ETRTO-velg STEP → v4.8 herkent direct `LATHE_PLUS_5AX` → FEM pre-check toont veiligheidsfactor & disclaimer.
3. **Invariant-bescherming:** Poging om een velg met te grote steekcirkel of overlappende spaken te bouwen wordt direct geblokkeerd (HTTP 422) met concrete foutmelding zonder CAD-kernel crash.
4. **Offline / Zonder CalculiX veerkracht:** Op een workstation zonder `gmsh`/`ccx` levert `/fem-precheck` binnen <50 ms een duidelijke analytische voorcheck zonder serverfout.
