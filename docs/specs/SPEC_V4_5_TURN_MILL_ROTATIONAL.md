# SPEC v4.5 — Draai-Frees (`Turn-Mill`), Rotatiegeometrie (`PartSpec v3.0`) & ISO Draai-NC

> **Versie:** 4.5.0  
> **Bouwt voort op:** `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` (v3.0), `SPEC_V3_5_HYBRID_CAM_ENGINE.md` (v3.5), `SPEC_V4_0_STEP_PDF_DUAL_INPUT.md` (v4.0)  
> **Doel:** De volledige draaibank- en draai-freeshelft van de werkplaats ontsluiten voor assen, bussen, naven, flenzen en velgbedden — volledig deterministisch van 2D-PDF of parameters naar 3D B-Rep STEP, Multi-Proces SetupPlan, ISO draai-NC skelet, Fusion Turning en rotatie-QC:
> 1. **`PartSpec v3.0` (Achterwaarts compatibel):** Nieuwe ruwmateriaaltypes (`cylinder`, `tube`, `ring`, `forging`), 2D `revolve_profile` (buiten- & binnencontour), `polar_pattern` (steekcirkels & radiale dwarsgaten), draaigroeven, uit-/inwendige draad en sleutelvlakken (`wrench_flat` / `hex`).
> 2. **Deterministische `build123d` Turn-Mill Compiler:** Bouwt uit `revolve_profile` een waterdichte omwentelingssolid (`revolve()` om de Z-as), past axiale/radiale `polar_pattern`-features en sleutelvlakken toe en tagt passingvlakken (`h6`/`g6`/`H7`) voor XCAF.
> 3. **Multi-Proces `SetupPlan` (Op 1 Draaien → Op 2 Frezen):** Splitst bewerkingen automatisch op in draaibewerkingen (klauwplaat-opspanning, kopvlakken, langs-/binnendraaien, steken, draadsnijden, afsteken) en freesbewerkingen (steekcirkel, sleuven, sleutelvlakken) — of combineert ze op een C/Y-as Turn-Mill centrum.
> 4. **Tier 1 Deterministische ISO Draai-NC (`iso_turning.nc.j2`):** Genereert simulator-klare Fanuc/ISO draaicycli (`G50` + `G96`, `G71`/`G70`, `G75`, `G76`, `G74`) met harde veiligheidsregels (o.a. verplichte toerentalbegrenzing `G50` en strikte radius-naar-diameterconversie `X = 2 × R`).
> 5. **Tier 3 Fusion Bridge Turning & Rotatie-QC:** Breidt `cam_executor.py` uit met `TurningOperation` setups en voegt rondloop/slingering (`↗`) + as-passingen (`h6`/`g6`/`k6`) toe aan het QC-plan.

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra `SPEC_V4_5_TURN_MILL_ROTATIONAL.md` en `v4_5_starter_pack.zip` in de repo staan:

```text
Lees SPEC_V3_0_CNC_BRIDGE_QC_ERP.md, SPEC_V3_5_HYBRID_CAM_ENGINE.md, SPEC_V4_0_STEP_PDF_DUAL_INPUT.md en SPEC_V4_5_TURN_MILL_ROTATIONAL.md volledig door voordat je code schrijft.

Note: 6 geverifieerde v4.5 starter-bestanden uit `v4_5_starter_pack.zip` staan AL in de repo:
- `data/lathe_profiles.json`
- `backend/app/schemas/part_spec_v3.py`
- `backend/app/services/turn_mill/__init__.py`
- `backend/app/services/turn_mill/profile_validator.py`
- `backend/app/services/nc_templates/iso_turning.nc.j2`
- `backend/tests/test_v4_5_starter.py`

Implementeer v4.5 strikt volgens SPEC_V4_5_TURN_MILL_ROTATIONAL.md met de volgende harde randvoorwaarden:
1. ACHTERWAARTSE COMPATIBILITEIT: Bestaande v1.0/v2.0 prismatische `PartSpec`-JSON's (`stock_type="block"`) moeten zonder migratieverlies blijven valideren en compileren.
2. RADIUS vs. DIAMETER (KRITIEKE DRAAIBANK-VEILIGHEIDSREGEL): `RevolveProfile` slaat CAD-punten strikt op in RADIUS `(r_mm, z_mm)` voor `build123d.revolve()`. Elke ISO draai-NC output gebruikt strikt DIAMETER-programmering (`X = 2.0 * r_mm`) en `Z0.0` op het afgewerkte kopvlak (onderdeel in negatieve `Z`). Meng deze twee conventies NOOIT.
3. VERPLICHTE `G50` TOERENTALBEGRENZING: Elke `G96` (constante snijsnelheid CSS) in `iso_turning.nc.j2` MOET worden voorafgegaan door `G50 S<max_rpm>` (geclamped aan zowel machineprofiel als klauwplaat-limiet) om opslingeren bij `X -> 0` te voorkomen.
4. ZERO-LLM NC GENERATION: Gebruik nooit een LLM om draai-G-code te genereren. Gebruik uitsluitend `turning_planner.py` + `iso_turning.nc.j2` + `safety_header.py`.
5. PROFILE VALIDATOR FIRST: Valideer elk `RevolveProfile` eerst via `profile_validator.py` (geen negatieve radiussen, gesloten contour, stang/buis-zaagmaat incl. klauwplaat-opspanlengte en afsteekbreedte) vóórdat `build123d.revolve()` wordt aangeroepen.
6. BEHOUD STARTER TESTS GROEN: Laat `test_v4_5_starter.py` en alle eerdere v1–v4.0 tests 100% groen.

Start met Fase 1 (`turn_mill_compiler.py` + `turn_mill_planner.py`), bouw daarna Fase 2 (`turning_planner.py` + Tier 1/3 draai-integratie + rotatie-QC) en sluit af met Fase 3 (`RevolveProfilePreview.tsx` + Turn-Mill UI).
```

---

## 1. Coördinaten- & Normconventies voor Rotatiegeometrie

Om fouten tussen CAD (`build123d`), CAM (Fusion/FreeCAD) en draai-NC (Fanuc/ISO) uit te sluiten, gelden in de hele codebase deze vaste conventies:

| Domein | As-conventie | Nulpunt (`Z = 0`) | Radiale eenheid |
|---|---|---|---|
| **`PartSpec v3.0` (`RevolveProfile`)** | Omwentelingsas = **Z-as**; radiale as = **R (≥ 0)** | Afgewerkte rechter/voorste kopvlak = `Z = 0`, stuk loopt naar `Z = -L` (of genormaliseerd tijdens planning) | **Radius `r_mm`** (1:1 met `build123d` XZ-schets) |
| **`build123d` Compiler** | Schets in **XZ-vlak** (`X = r`, `Y_sketch = z`), `revolve(Axis.Z)` | Identiek aan `PartSpec v3.0` | **Radius** |
| **ISO Draai-NC (`iso_turning.nc.j2`)** | Spilas = **Z-as**, dwars-slede = **X-as** | Afgewerkt kopvlak = `Z0.0`; ruw voorvlak op `Z+face_allowance`; stuk in `Z-` | **Diameter (`X = 2 × r_mm`)** |

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v4.0)

```text
pdf-to-step/
├── data/
│   └── lathe_profiles.json                       # STARTER: CNC draaibank- & Turn-Mill machineprofielen + beitels
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── turn_mill.py                      # NIEUW: Profile validatie, bar-stock advies, Turn-Mill compile & NC
│   │   ├── schemas/
│   │   │   └── part_spec_v3.py                   # STARTER: PartSpecV3, StockSpecV3, RevolveProfile, PolarPattern
│   │   └── services/
│   │       ├── nc_templates/
│   │       │   └── iso_turning.nc.j2             # STARTER: Fanuc/ISO draaicycli (G50/G96, G71/G70, G75, G76, G74)
│   │       └── turn_mill/
│   │           ├── __init__.py                   # STARTER
│   │           ├── profile_validator.py          # STARTER: R>=0 check, undercut check, staf/buis zaagmaat & volume
│   │           ├── turn_mill_compiler.py         # NIEUW: build123d revolve() + polar_pattern + wrench_flats + XCAF
│   │           ├── turn_mill_planner.py          # NIEUW: Multi-proces SetupPlan (Op 1 Turning -> Op 2 Milling)
│   │           ├── turning_planner.py            # NIEUW: RevolveProfile -> G71/G70/G75/G76/G74 OperationPlan
│   │           └── rotational_qc.py              # NIEUW: As-passingen (h6/g6/k6) + rondloop/concentriciteit QC items
│   └── tests/
│       ├── test_v4_5_starter.py                  # STARTER: Schema, validator & ISO turning template tests
│       ├── test_turn_mill_compiler.py            # NIEUW: build123d revolve + 5x112 steekcirkel + sleutelvlakken tests
│       └── test_turn_mill_nc.py                  # NIEUW: End-to-end draai-NC + G50 veiligheid + Fusion turning payload
├── fusion_addin/
│   └── PdfToStepCamBridge/
│       └── cam_executor.py                       # UPDATE: Voeg TurningOperation setup toe naast MillingOperation
└── frontend/
    └── src/
        └── components/
            ├── RevolveProfilePreview.tsx         # NIEUW: Interactieve 2D (R,Z) doorsnede + klauwplaat + steekcirkel SVG
            └── TurnMillSetupPanel.tsx            # NIEUW: Multi-proces Op 1 Draaien / Op 2 Frezen + staf-zaagadvies
```

---

## 3. Module 1 — `PartSpec v3.0` & Profile Validator (in starter pack)

### 3.1 Nieuwe Geometrie-objecten (`part_spec_v3.py`)
* **`StockSpecV3`:**
  * `stock_type`: `"block"` (v1/v2 default), `"cylinder"` (massieve rondstaf), `"tube"` (dikwandige buis met `inner_diameter_mm`), `"ring"` (gewalste/gesmede ring), `"forging"` (smeedling met opmaat `forging_allowance_mm`).
* **`RevolveProfile`:**
  * Geordende lijst van `ProfileVertex(r_mm, z_mm, segment_type="line"|"arc_cw"|"arc_ccw", arc_radius_mm, edge_break_kind="none"|"chamfer"|"fillet", edge_break_mm, iso_fit, roughness_ra)`.
  * Gescheiden semantische secties of een gesloten halve doorsnede: `od_vertices` (van voorvlak `Z=0` naar achtervlak `Z=-L`) en optionele `id_vertices` (doorgaande of blinde boring).
  * `profile_validator.py` reconstrueert en valideert hieruit automatisch de exacte gesloten 2D-lus voor `build123d.revolve()`, controleert op negatieve radiussen en zelf-kruisingen, en berekent:
    * `max_od_mm`, `min_id_mm`, `total_length_mm`
    * Aanbevolen ruwmateriaalstaf/buis (`raw_od_mm`, `raw_id_mm`, `saw_cut_length_mm = total_length + face_allowance + chuck_grip + parting_width`)
    * Waarschuwingen voor draai-ondersnijdingen (negatieve Z-stappen of diepe steekgroeven die een aparte linkse beitel of Op 1B omspannen vereisen).
* **`PolarPattern`:**
  * `orientation`: `"axial"` (gaten/kamers op voor- of achtervlak, bijv. `5x M14x1.5` op `PCD 112`) of `"radial"` (dwarsgaten/stelschroeven op de omtrek bij vaste `z_mm`).
  * `count`, `pcd_mm`, `start_angle_deg`, `span_angle_deg` (standaard `360.0`), `face` (`"front"` | `"back"` | `"od"`), en onderliggende feature (`hole`, `slot`, `pocket_circle`).
* **`TurnGroove`, `TurnThread` & `WrenchFlat`:**
  * `TurnGroove`: axiale of radiale steekgroef (bijv. seegerringgroef of DIN 509 uitloopgroef).
  * `TurnThread`: uitwendige of inwendige schroefdraad (`M20x1.5`, `M42x1.5`, `G1/2`) met start-Z, eind-Z en uitloop.
  * `WrenchFlat`: 2 parallelle sleutelvlakken (SW) of zeskant (`hex`, 6 vlakken) op een gegeven Z-bereik.

---

## 4. Module 2 — Deterministische `build123d` Turn-Mill Compiler (`turn_mill_compiler.py`)

Bouwt elke `PartSpecV3` met `stock_type != "block"` deterministisch naar een geldige B-Rep solid:

1. **Basis-omwenteling (`revolve`):**
   * Roept eerst `validate_revolve_profile(spec)` aan; bij `is_valid == False` → directe `ValueError` met exacte foutlijst.
   * Bouwt de gesloten 2D-wire in `Plane.XZ` met `Polyline` / `RadiusArc` + lokale hoek-chamfers/fillets op basis van `edge_break_kind`.
   * Voert `revolve(axis=Axis.Z, revolution_arc=360)` uit.
2. **Draaigroeven (`turn_grooves`):**
   * Snijdt extra steekgroeven (radiaal op OD/ID of axiaal op kopvlak) via een tweede `revolve(..., mode=Mode.SUBTRACT)` zodat basisprofiel en groeven modulair bewerkbaar blijven.
3. **Polaire Frees- & Boorpatronen (`polar_patterns`):**
   * **Axiaal (`front`/`back`):** `PolarLocations(radius=pcd_mm/2, count=count, start_angle=start_angle_deg)` op het doel-Z-vlak → `Circle` / `SlotOverall` + `extrude(..., mode=Mode.SUBTRACT)` (incl. verzinkingen/conische zittingen).
   * **Radiaal (`od`):** Roteert een werkvlak loodrecht op de radiale straal op `(z_mm, angle)` → `Circle` + `extrude(..., mode=Mode.SUBTRACT)` voor dwarsgaten en olieboringen.
4. **Sleutelvlakken & Zeskant (`wrench_flats`):**
   * Berekent voor sleutelwijdte `across_flats_mm` (`SW`) de exacte afstand `SW / 2` vanaf de Z-as en snijdt 2 (flat) of 6 (hex) vlakken weg over `[z_start, z_end]`.
5. **Validatie & XCAF:**
   * Verifieert `part.is_valid`, `len(part.solids()) == 1`, buitendiameter en lengte binnen `±0.01 mm`.
   * Kleurt alle cilindrische vlakken met een `iso_fit` (`h6`, `g6`, `H7`) Rood en `TurnThread`/tapgaten Blauw in de AP214/XCAF STEP-export.

---

## 5. Module 3 — Multi-Proces `SetupPlan` & ISO Draai-NC

### 5.1 Multi-Proces Planner (`turn_mill_planner.py`)
Bepaalt automatisch de werkvolgorde en machine-toewijzing:
* **Pure draai-onderdelen** (geen `polar_patterns`, geen `wrench_flats`, geen niet-ronde pockets):
  * `Op 1 (Turning — Voorzijde)` + optioneel `Op 1B (Turning — Achterzijde / Zachte Klauwplaten)` als er achteraan geprofileerd moet worden of een diepe ondersnijding zit.
* **Draai-frees onderdelen** (bijv. velgnaaf, flens met steekcirkel `5x112`, as met sleutelvlakken):
  * **Route A (Gescheiden machinepark — default):** `Op 1 (CNC Draaibank: Draaien + Centergat)` → `Op 2 (3-Asser / 5-Asser Frees: Steekcirkel, sleuven, sleutelvlakken)`.
  * **Route B (Turn-Mill Centrum met C/Y-as):** `Op 1 (Gecombineerde Turn-Mill Setup)` wanneer de gebruiker profiel `turnmill_cy_5ax` kiest.

### 5.2 Deterministische ISO Draai-NC (`turning_planner.py` + `iso_turning.nc.j2`)
Gebruikt uitsluitend `iso_turning.nc.j2` (in starter pack) gevoed door `lathe_profiles.json`:

1. **Veiligheidsstartblok:** `G21 G40 G99 G18 G80` + `G28 U0. W0.` + verplichte `DRAFT SIMULATOR SKELETON` header.
2. **Kopvlakken (Facing):** `G50 S<max_rpm>` → `G96 S<vc> M03` → enkele of meerstaps vlakgang van `X<raw_od + 2>` naar `X-1.6` (door het hart heen tegen achterblijvend pitje) op `Z0.0`.
3. **OD Ruw- & Nadraaien (`G71` + `G70`):**
   * Berekent `X = 2.0 * r_mm` voor elk profielpunt in `N100..N200`.
   * Emiteert tweeregelige Fanuc `G71 U<doc> R<retract>` + `G71 P100 Q200 U<fin_x> W<fin_z> F<f_rough>`, direct gevolgd door de finish-beitel met `G70 P100 Q200 F<f_finish>`.
4. **Centraal Boren & ID Ruw-/Nadraaien (`G74` + `G71` ID):**
   * Voor holle bussen/naven met `min_id > 0`: eerst `G74` spaanbrekend voorboren op `X0.`, daarna binnendraaibeitel met `G71 U<doc> R<retract>` + `G71 P300 Q400 U-<fin_x> W<fin_z>` (let op **negatieve `U`** bij inwendig draaien!) + `G70 P300 Q400`.
5. **Steekgroeven (`G75`) & Schroefdraad (`G76`):**
   * `G75` steekcyclus met berekende groefbreedte en peck-stap.
   * `G76` tweeregelige draadsnijcyclus met **G97 vast toerental** (nooit `G96` tijdens draadsnijden!), exacte kerndiameter, draadhoogte $H_1 = 0{,}6134 \cdot P$ en spoed `F<pitch>`.
6. **Veiligheidsvalidator:** Blokkeert generatie (HTTP 422) als `max_od_mm` groter is dan `max_swing_mm` van de draaibank, als `total_length_mm > max_turning_length_mm`, of als een binnendraaibeitel niet in de voorboordiameter past.

---

## 6. Module 4 — Tier 3 Fusion Turning & Rotatie-QC

### 6.1 Fusion Bridge Turning Uitbreiding (`cam_executor.py`)
Wanneer een Tier-3 CAM-taak een `setup_plan` met `process == "turning"` ontvangt:
* Maakt `cam.setups.createInput(adsk.cam.OperationTypes.TurningOperation)` aan met cilindrische stock (`job_stockMode = 'relativecylinder'`), geconfigureerde klauwplaat-overmaat op de achterzijde en voorvlak-overmaat `Z+1.0 mm`.
* Past het draai-sjabloon (`.f3dhsm-template`) toe en koppelt een eventuele vervolg-freesopspanning (`MillingOperation`) in dezelfde `.f3d` met stock-modus *From Preceding Setup* (opstap naar v4.8).

### 6.2 Rotatie-QC (`rotational_qc.py`)
Breidt v3.0 `qc_planner.py` uit voor `PartSpecV3`:
* Extraheert automatisch alle uitwendige as-passingen (`h6`, `g6`, `k6`, `m6`) en inwendige boring-passingen (`H7`, `H8`) uit `RevolveProfile` en berekent exacte grenzen via `iso286.py`.
* Voegt automatisch **rondloop-/slingeringchecks (`↗ 0.02 A`)** en **concentriciteit (`◎`)** toe op alle pasvlakken met `iso_fit`, met meetmiddeladvies (*"Prisma-blok + meetklok 0,001 mm"* of *"Tussen centers op meetbank"*).
* Voegt steekcirkel-positiechecks en uitwendige draadringkaliber-checks (`GO / NO-GO draadring M20x1.5`) toe.

---

## 7. Nieuwe REST API-Endpoints (`backend/app/api/turn_mill.py`)

| Method | Endpoint | Beschrijving |
|---|---|---|
| `GET` | `/api/lathes` | Retourneert draaibank- en Turn-Mill machineprofielen uit `data/lathe_profiles.json`. |
| `POST` | `/api/turn-mill/validate-profile` | Valideert een `RevolveProfile` deterministisch en retourneert fouten, onderlossingen, volume en staf-/buis-zaagadvies. |
| `POST` | `/api/jobs/{job_id}/turn-mill/compile` | Compileert `PartSpecV3` naar `model.step` (met XCAF), `preview.glb` en multi-proces `SetupPlan`. |
| `POST` | `/api/jobs/{job_id}/turn-mill/nc` | Genereert deterministisch ISO draai-NC skelet (`program_op1_turn.nc`) voor een gekozen draaibankprofiel. |
| `POST` | `/api/jobs/from-turn-mill-pdf` | Vision-extractie via `deepseek-flash` gericht op rotatie-tekeningen (extraheert `RevolveProfile` + `PolarPattern` in `PartSpecV3`). |

---

## 8. Parallelle Taakverdeling voor Coding Agents (Agents 29 t/m 32)

### Agent 29 — `build123d` Turn-Mill Compiler & Multi-Proces SetupPlan
- **Scope:** `services/turn_mill/turn_mill_compiler.py`, `turn_mill_planner.py`, `tests/test_turn_mill_compiler.py`.
- **Definition of Done:** Compileert zowel de **velgnaaf** (`revolve` + `5x112` axiale steekcirkel + `Ø66.6 H7`) als de **getrapte as** (`revolve` + `Ø20 g6` + draaigroef + `SW17` sleutelvlakken) naar geldige, waterdichte STEP-bestanden met exacte afmetingen (`±0.01 mm`) en XCAF-kleuren; splitst `SetupPlan` correct in Op 1 Turning + Op 2 Milling.

### Agent 30 — ISO Turning Planner, Safety Validator & Fusion Turning Extension
- **Scope:** `services/turn_mill/turning_planner.py`, `api/turn_mill.py`, `fusion_addin/PdfToStepCamBridge/cam_executor.py` (TurningOperation), `tests/test_turn_mill_nc.py`.
- **Definition of Done:** Genereert via `iso_turning.nc.j2` een foutloos draai-NC bestand met `G50` vóór elke `G96`, exacte `X = 2 * r_mm` diametercoördinaten, `G71`/`G70` voor OD en ID (met negatieve `U` op ID), `G75` groef en `G76` draad (onder `G97`); blokkeert te grote diameters of ontbrekende binnendraaivrijloop met HTTP 422.

### Agent 31 — Rotational PDF Vision Extractor & Rotational QC
- **Scope:** `services/turn_mill/rotational_qc.py`, uitbreiding `deepseek_client.py` (Turn-Mill extractieprompt), uitbreiding `api/qc.py`.
- **Definition of Done:** Genereert automatisch QC-plannen voor assen/flenzen met zowel as-passingen (`Ø20 g6` → `19.980 – 19.993 mm`) als rondloopchecks (`↗`) en uitwendige draadringen (`GO/NO-GO`).

### Agent 32 — Frontend 2D Doorsnede-Viewer & Multi-Proces Turn-Mill Panel
- **Scope:** `frontend/src/components/RevolveProfilePreview.tsx`, `TurnMillSetupPanel.tsx`, integratie in job-editor en `CamOrchestratorPanel.tsx`.
- **Definition of Done:** Toont een live gesynchroniseerde 2D `(R, Z)` halve-doorsnede SVG (inclusief spilas, klauwplaat-aanduiding, berekende ruwstaf-omtrek en een 2D vooraanzicht met de `polar_pattern`-steekcirkel); laat gebruiker Op 1 (Draaien) en Op 2 (Frezen) afzonderlijk of als Turn-Mill draaien; `npm run build` slaagt met nul fouten.

---

## 9. Acceptatiecriteria (Release Gate v4.5)

1. **Getrapte As (`Ø20 g6` + `M20x1.5` + groef + `SW17`):** `PartSpecV3` compileert deterministisch naar een geldige STEP (`±0.01 mm`), plant Op 1 Draaien + Op 2 Frezen, genereert valide ISO draai-NC (`G50`/`G96`/`G71`/`G70`/`G75`/`G76`) + Heidenhain frees-skelet, en genereert QC-rapport met `Ø20 g6` (`19.980 – 19.993 mm`) en rondloopcheck.
2. **Velgnaaf / Flens (`Ø66.6 H7` + `5x112`):** `revolve()` + axiale `polar_pattern` levert een geldige STEP, berekent correcte buis/staf-zaagmaat incl. klauwplaat-opspanning, en levert zowel draai-NC (Op 1) als boor/tap-NC (Op 2).
3. **Veiligheid & Zero Regressie:** Geen enkele `G96` zonder voorafgaande `G50`, alle `X`-coördinaten in diameter, alle v1.0–v4.0 `pytest`-tests blijven 100% groen.
