# SPEC v3.0 — Brug naar de CNC-Machine, EN ISO 286 QC & Werkplaats/ERP-Koppeling

> **Versie:** 3.0.0  
> **Bouwt voort op:** `ARCHITECTURE.md` (v1.0), `DRAWING_ENGINE_SPEC.md` (v1.1), `SPEC_V1_5_CAM_SHOPFLOOR.md` (v1.5), `SPEC_V2_0_MULTISIDE_FIXTURING.md` (v2.0), `SPEC_V2_5_SELFLEARNING_TEMPLATES.md` (v2.5)  
> **Doel:** De cirkel sluiten van tekening naar de echte freesmachine, eindcontrole (QC) en administratie — met **parametrische NC-skeletten (Heidenhain Klartext & ISO G-code)**, een **deterministische EN ISO 286 QC-module (PDF + tablet)**, een **watch-folder / webhook / ERP-integratielaag**, en een **Shopfloor Kiosk-modus** achter Tailscale.

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in je agent-orchestrator (Cursor / Antigravity / Claude Code) om v3.0 te starten:

```text
Lees ARCHITECTURE.md, SPEC_V1_5_CAM_SHOPFLOOR.md, SPEC_V2_0_MULTISIDE_FIXTURING.md, SPEC_V2_5_SELFLEARNING_TEMPLATES.md en SPEC_V3_0_CNC_BRIDGE_QC_ERP.md volledig door voordat je code schrijft.

Implementeer v3.0 strikt volgens SPEC_V3_0_CNC_BRIDGE_QC_ERP.md met de volgende harde randvoorwaarden:
1. VEILIGHEID BOVEN ALLES (NC-Generator): Alle gegenereerde NC-programma's (.h en .nc) zijn uitsluitend deterministische, cyclusgebaseerde SIMULATOR-SKELETTEN via Jinja2-templates. Gebruik NOOIT een LLM om G-code of Heidenhain-code te genereren. Voeg verplicht een veiligheidswaarschuwing in de header toe, blokkeer vrije-vorm/complex_3d features expliciet met een duidelijke melding, en valideer elke snelheid, voeding, gereedschapslengte en veiligheids-Z tegen machine_profiles.json en tools.json.
2. DETERMINISTISCHE EN ISO 286-1/-2 BEREKENING: Implementeer de volledige standaard passingtabellen (fundamentele afwijkingen + IT-graden IT5 t/m IT12 voor nominale maten 1..500 mm) in pure Python zonder externe betaalde libs. Verifieer elke bekende passing (bijv. Ø20 H7 = +0.021/0.000, Ø20 g6 = -0.007/-0.020, Ø10 H7 = +0.015/0.000) met unit tests.
3. GEEN EXTERNE BROKER NODIG: Watch-folder draait als asyncio/watchdog background task binnen FastAPI; webhooks gebruiken SQLite outbox + async httpx retries (HMAC-SHA256 gesigneerd).
4. TAILSCALE-IDENTITEIT: Gebruik de `Tailscale-User-Login` header (wanneer aanwezig via `tailscale serve`) als audit-identiteit voor QC-metingen, goedkeuringen en Kiosk-acties, met lokale fallback `"local-operator"` voor dev.
5. VOLLEDIGE TESTDEKKING: Schrijf pytest-tests voor Heidenhain Klartext syntax (incl. CYCL DEF 200/205/207/251/252/253/232, LBL, Q-parameters en PLANE SPATIAL), ISO G-code syntax, EN ISO 286 tolerantiegrenzen, watch-folder deduplicatie (SHA-256) en ERP-exportformaten.

Start met het opzetten van machine_profiles.json, iso286.py en de database-migraties, en verdeel daarna de werkstromen over Agents 17 t/m 20.
```

---

## 1. Architectuurprincipes & Harde Veiligheidsregels (v3.0)

Zodra software direct raakt aan NC-code en kwaliteitscontrole, gelden strengere regels dan bij pure CAD-generatie:

1. **Zero-LLM NC Generation:** Geen enkele regel NC-code (Heidenhain of ISO) mag ooit door een taalmodel worden gegenereerd. Alle output komt 100% deterministisch uit gevalideerde Jinja2-templates gevoed door `PartSpec v2.0`, `SetupPlan`, `tools.json` en `machine_profiles.json`.
2. **Simulator-First Contract:** Elk NC-bestand is een **skelet/kladprogramma** voor een 2.5D- of 3+2-assige bewerking. De gebruiker moet expliciet een machineprofiel kiezen, alle DFM-errors (severity `ERROR`) moeten opgelost zijn, en het bestand bevat bovenaan een onverwijderbaar waarschuwingsblok voor droogloop/simulatie.
3. **Geen 5-assig simultaan of vrije-vorm freespaden:** Als een onderdeel `requires_complex_3d_fallback == true` heeft of niet-ondersteunde vrije-vorm features bevat, genereert de NC-module uitsluitend de ondersteunde 2.5D/boor-operaties en markeert de resterende features expliciet als `; TODO IN CAM: <feature_id> — vrije vorm vereist CAM-toolpath`.
4. **Traceerbare Kwaliteit (QC Audit Trail):** Elke ingevoerde meetwaarde op een QC-rapport wordt onveranderlijk (append-only revisie of timestamped log) opgeslagen met: `part_number`, `revision`, `batch_id`, `serial_number`, `inspector` (via `Tailscale-User-Login`), `instrument_used`, `measured_mm`, `status` (`PASS` / `FAIL` / `WAIVED`).
5. **Idempotente Automatisering:** De watch-folder rekent voor elk binnenkomend bestand een SHA-256 hash uit. Dezelfde PDF twee keer in de map gooien mag nooit dubbele jobs of dubbele ERP-regels aanmaken (tenzij expliciet `force_reprocess` actief is).

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v2.5)

```text
pdf-to-step/
├── data/
│   ├── machine_profiles.json             # NIEUW: CNC-machineprofielen (Heidenhain / ISO)
│   ├── webhooks.json                     # NIEUW: Uitgaande webhook-configuratie
│   └── inbox/                            # NIEUW: Watch-folder structuur
│       ├── incoming/                     # Dropzone (PDF, DXF, STEP)
│       ├── processing/                   # Tijdelijk tijdens ingest
│       ├── processed/                    # Succesvol verwerkt (met job_id prefix)
│       └── failed/                       # Mislukt + .error.txt logbestand
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── nc.py                     # NIEUW: NC-skelet generatie, preview & download
│   │   │   ├── qc.py                     # NIEUW: EN ISO 286 berekening, QC PDF & tablet logs
│   │   │   ├── integrations.py           # NIEUW: Watch-folder status, webhooks, ERP export
│   │   │   └── kiosk.py                  # NIEUW: Lichtgewicht Shopfloor Kiosk API
│   │   ├── schemas/
│   │   │   ├── machine_profile.py        # NIEUW: Machine limieten & post-processor config
│   │   │   ├── nc_program.py             # NIEUW: NCProgramResult, OperationPlan, SafetyCheck
│   │   │   ├── qc_report.py              # NIEUW: QCSpecItem, QCMeasurement, QCSession
│   │   │   └── erp_export.py             # NIEUW: ERPWorkOrderPayload, WebhookEvent
│   │   ├── services/
│   │   │   ├── nc_planner.py             # NIEUW: PartSpec + SetupPlan + tools -> OperationPlan
│   │   │   ├── nc_generator.py           # NIEUW: Jinja2 renderer + safety validator
│   │   │   ├── nc_templates/
│   │   │   │   ├── heidenhain_tnc.h.j2   # NIEUW: Heidenhain Klartext (CYCL DEF, LBL, Q, PLANE)
│   │   │   │   └── iso_gcode.nc.j2       # NIEUW: Fanuc/Haas/Siemens ISO G-code skelet
│   │   │   ├── iso286.py                 # NIEUW: Pure Python EN ISO 286-1/-2 + ISO 2768-mK
│   │   │   ├── qc_sheet_pdf.py           # NIEUW: Printable QC-meetrapport PDF (WeasyPrint/SVG)
│   │   │   ├── watchfolder.py            # NIEUW: Watchdog observer + SHA-256 dedup
│   │   │   ├── webhooks.py               # NIEUW: SQLite outbox + HMAC-SHA256 dispatcher
│   │   │   └── erp_export.py             # NIEUW: JSON, CSV & UBL-XML export
│   └── tests/
│       ├── test_nc_heidenhain.py         # NIEUW: Klartext syntax, BLK FORM, cycles, PLANE SPATIAL
│       ├── test_nc_iso.py                # NIEUW: ISO G-code syntax, canned cycles, safety
│       ├── test_iso286.py                # NIEUW: Verificatie tegen officiële ISO 286 tabellen
│       ├── test_watchfolder.py           # NIEUW: File ingest, dedup, failed handling
│       └── test_erp_webhooks.py          # NIEUW: HMAC signing, retries, CSV/JSON/XML validatie
└── frontend/
    └── src/
        ├── pages/
        │   ├── KioskHome.tsx             # NIEUW: Tablet-geoptimaliseerde werkplaats-kiosk
        │   └── QcInspectionPage.tsx      # NIEUW: Mobiele/tablet QC-invoer via QR-code
        └── components/
            ├── NcSkeletonPanel.tsx       # NIEUW: Machinekeuze, code-preview met syntax highlighting
            ├── QcReportPanel.tsx         # NIEUW: ISO 286 inspectieplan + PDF download + sessies
            └── IntegrationsSettings.tsx  # NIEUW: Machineprofielen, Watch-folder, Webhooks, ERP
```

---

## 3. Module 1 — Parametrische NC-Skelet Generator (`nc_planner.py` & `nc_generator.py`)

### 3.1 Machineprofielen (`data/machine_profiles.json`)
Elke werkplaats heeft specifieke besturingen en limieten. De NC-generator leest deze uit `machine_profiles.json`:

```json
{
  "profiles": [
    {
      "id": "hh_tnc640_5ax",
      "name": "Heidenhain TNC 640 (3+2 Assig)",
      "dialect": "heidenhain_klartext",
      "file_extension": ".h",
      "axes": 5,
      "supports_tilted_planes": true,
      "tilted_plane_syntax": "PLANE_SPATIAL_STAY",
      "max_rpm": 18000,
      "max_feed_mm_min": 8000,
      "rapid_z_clearance_mm": 50.0,
      "setup_clearance_mm": 2.0,
      "default_preset_number": 1,
      "travel_limits_mm": { "x": 800, "y": 600, "z": 500 },
      "coolant_m_code": "M8",
      "spindle_cw_m_code": "M3",
      "program_end_m_code": "M30"
    },
    {
      "id": "iso_haas_3ax",
      "name": "Haas / Fanuc 3-Asser (ISO)",
      "dialect": "iso_gcode",
      "file_extension": ".nc",
      "axes": 3,
      "supports_tilted_planes": false,
      "max_rpm": 12000,
      "max_feed_mm_min": 6000,
      "rapid_z_clearance_mm": 50.0,
      "setup_clearance_mm": 2.0,
      "default_work_offset": "G54",
      "travel_limits_mm": { "x": 762, "y": 406, "z": 508 },
      "coolant_m_code": "M08",
      "spindle_cw_m_code": "M03",
      "program_end_m_code": "M30"
    }
  ]
}
```

### 3.2 Operation Planner (`nc_planner.py`)
Zet een `Setup` (uit v2.0 `SetupPlan`) + `PartSpec v2.0` + `tools.json` deterministisch om in een geordende lijst van `MachiningOperation`-objecten.

**Vaste bewerkingsvolgorde (best practice werkplaats):**
1. **Vlakfrezen (`face_mill`)** — wanneer ruwmateriaal Z-overmaat > 0 (`stock_raw.z - stock_finished.z`).
2. **Buitencontour voor- & nafrezen (`outer_contour`)** — indien X/Y-overmaat aanwezig.
3. **Kamers / Pockets (`pocket_rect`, `pocket_circle`)** — opgedeeld in voorfrezen (0,2 mm wand- en bodemtoegift) en nafrezen.
4. **Sleuven (`slot`)** — rechte/afgeronde sleufcyclus.
5. **Centeren / Voorboren (`spot_drill`)** — gegroepeerd voor alle gaten op hetzelfde vlak.
6. **Boren (`drill` / `peck_drill`)** — automatisch `peck_drill` zodra `depth > 3 × diameter`.
7. **Verzinken (`counterbore` / `countersink`)** — met passende frees of verzinkboor.
8. **Ruimen (`ream`)** — voor gaten met nauwe passing (`H7`, `H8` etc.) met voorboormaat uit tabel.
9. **Schroefdraad tappen (`tap`)** — met kerngatdiameter uit ISO metrische tabel (`M6` → `Ø5.0`, `M8` → `Ø6.8`, `M10` → `Ø8.5`, etc.) en spoed (`P1.0`, `P1.25`, `P1.5`).
10. **Afschuinen / Ontbramen (`chamfer`)** — met 90° afschuinfrees op `edge_treatments`.

**Snijsnelheid- & voedingsberekening (`cutting_data.py`):**
- Berekent automatisch $n = \min\left(\text{max\_rpm}, \frac{1000 \cdot V_c}{\pi \cdot D}\right)$ en $F = \min\left(\text{max\_feed}, n \cdot z \cdot f_z\right)$ op basis van `material` (Alu 6082, S355, RVS 304, POM) en het geselecteerde gereedschap uit `tools.json`.
- Bij tappen (Heidenhain `CYCL DEF 207` / ISO `G84`) wordt voeding direct gekoppeld aan de exacte spoed ($F = n \cdot P$ voor ISO of direct `Q239=+P` voor Heidenhain).

### 3.3 Heidenhain TNC Klartext Template (`heidenhain_tnc.h.j2`)
Het gegenereerde `.h`-bestand moet schoon, idiomatisch en direct in de Heidenhain TNC-simulator te laden zijn:

* **Header & Veiligheid:**
  * `BEGIN PGM <SAFE_NAME> MM`
  * Verplichte commentaarregels met `; *** DRAFT SIMULATOR SKELETON — VERIFIEER IN SIMULATOR VOOR GEBRUIK ***`, materiaal, ruwmaat, nulpunt (`PRESET`), en revisie.
  * `BLK FORM 0.1 Z X<x_min> Y<y_min> Z<z_min>` en `BLK FORM 0.2 X<x_max> Y<y_max> Z<z_max>` exact uitgelijnd op het actieve opspan-nulpunt.
* **Parametrische Q-Parameters bovenaan:**
  * `FN 0: Q1 = +2.0 ; VEILIGHEIDSAFSTAND`
  * `FN 0: Q2 = +50.0 ; TERUGTREKHOOGTE Z`
  * `FN 0: Q3 = +0.2 ; VOORFREESTOEGIFT WAND/BODEM`
* **Gekantelde vlakken (3+2-assig bij `tilted_planes`):**
  * Gebruikt `PLANE RESET STAY` aan het begin en einde van gekantelde operaties.
  * Activeert elk gekanteld vlak via `PLANE SPATIAL SPA+<rot_a> SPB+<rot_b> SPC+<rot_c> STAY SEQ- TABLE ROT` (configureerbaar in machineprofiel).
* **Standaard Heidenhain Cycli:**
  * Vlakfrezen: `CYCL DEF 232 VLAKFREZEN`
  * Rechthoekige kamer: `CYCL DEF 251 RECHTH. KAMER` (met `Q215=1` voorfrezen en optioneel `Q215=2` nafrezen, hoekradius `Q220`)
  * Ronde kamer: `CYCL DEF 252 RONDE KAMER`
  * Sleuf: `CYCL DEF 253 SLEUF FREZEN`
  * Boren: `CYCL DEF 200 BOREN` (ondiep) of `CYCL DEF 205 UNIV. DIEPGATBOREN` (diep)
  * Tappen zonder compensatiehouder: `CYCL DEF 207 DRAADSN. GS NIEUW` (met spoed `Q239`)
* **Gatenpatronen via Subprogramma-Labels (`LBL`):**
  * Identieke gaten (zelfde diameter, diepte, type) worden gegroepeerd in één positie-label (`LBL 10` ... `LBL 0`) en hergebruikt voor centeren → boren → tappen/ruimen via `CALL LBL 10`. Zo blijft de code compact, leesbaar en makkelijk aanpasbaar aan de besturing.
* **Regelnummering:** Post-processor nummert alle regels automatisch vanaf `0` (`0 BEGIN PGM ...`, `1 ; ...`, ... `N END PGM ... MM`).

### 3.4 ISO G-Code Template (`iso_gcode.nc.j2`)
* Standaard veilig startblok: `G90 G94 G17 G40 G49 G80 G21`
* Werkstuknulpunt (`G54`), gereedschapswissel (`T<nr> M06`), lengtecompensatie (`G43 H<nr> Z50.`), koeling (`M08`).
* Gaten via vaste cycli: `G81` (centeren/ondiep), `G83` (diepgat met `Q`-stap), `G84` (tappen met `F = S × P` of `G95`), afgesloten met `G80`.
* Kamers/sleuven: gecommentarieerd spiraal-inloop + laag-voor-laag rechthoekig/circulair pad of duidelijke macro-call voor een 3-asser.
* Veilig eindblok: `M09`, `G91 G28 Z0.`, `G90`, `M30`.

### 3.5 Pre-Export Safety Validator (`nc_generator.py`)
Weigert generatie (HTTP 422 met gedetailleerde redenen) indien:
- Het onderdeel onopgeloste `ERROR`-meldingen heeft in het v1.5 DFM-rapport.
- Het onderdeel buiten de `travel_limits_mm` van het gekozen machineprofiel valt.
- Een gekanteld vlak (`tilted_planes`) vereist is op een 3-assig machineprofiel (`supports_tilted_planes == false`) zonder aparte opspanning.
- Een vereist gereedschap ontbreekt in `tools.json` (tenzij de gebruiker expliciet `allow_placeholder_tools=true` aanvinkt; dan verschijnt `; WAARSCHUWING: PLACEHOLDER TOOL T99` in de NC-code).

---

## 4. Module 2 — EN ISO 286 QC-Meetrapport & Tablet Eindcontrole

### 4.1 Deterministische EN ISO 286-1/-2 Engine (`iso286.py`)
Pure Python-implementatie van de Europese passingnorm:

* **Nominale maatbereiken:** Alle 13 standaard ISO-stappen van `>1–3 mm` tot `>400–500 mm`.
* **Standaard tolerantiegraden (IT):** `IT5` t/m `IT12` exact berekend volgens ISO 286-1 formules ($i = 0{,}45 \sqrt[3]{D} + 0{,}001 D$ met meetkundig gemiddelde $D = \sqrt{D_{\min} D_{\max}}$ en standaard IT-factoren, geverifieerd tegen de gepubliceerde afrondingstabel).
* **Fundamentele afwijkingen (Gaten & Assen):**
  * Gaten (hoofdletters): `H`, `JS`, `G`, `F`, `E`, `D`, `K`, `M`, `N`, `P`, `R`, `S` (dekkend voor >99% van CNC-werk).
  * Assen (kleine letters): `h`, `js`, `g`, `f`, `e`, `d`, `k`, `m`, `n`, `p`, `r`, `s`.
* **Algemene tolerantie fallback (`ISO 2768-mK` / `ISO 2768-fH`):** Voor kritische maten zonder ISO 286-passing berekent de module automatisch de grenswaarden uit de ISO 2768-1 tabel (bijv. `30–120 mm` klasse `m` → `±0,3 mm`).
* **Voorbeeld output API-object:**
  ```json
  {
    "callout": "Ø20 H7",
    "nominal_mm": 20.0,
    "iso_class": "H7",
    "upper_dev_um": 21,
    "lower_dev_um": 0,
    "min_mm": 20.000,
    "max_mm": 20.021,
    "suggested_instrument": "Driepunts-binnenmicrometer (20–25 mm) of penkaliber H7"
  }
  ```

### 4.2 Automatische Inspectieplan-Extractie (`qc_planner.py`)
Leest `PartSpec v2.0` en bouwt automatisch een `QCInspectionPlan` op met genummerde ballon-ID's (`QC-01`, `QC-02`, ...):
1. Alle features met een expliciete `tolerance` (zoals `H7`, `±0.02`, `g6`).
2. Alle schroefdraden (`M4` t/m `M24`) → controle-item met `GO / NO-GO draadkaliber` (boolean pass/fail).
3. Hoofdafmetingen van het werkstuk (`stock.length_x`, `width_y`, `thickness_z`) onder algemene tolerantie (`ISO 2768-mK`).
4. Alle pocketdieptes en kritische gatposities (optioneel uitbreidbaar door operator/werkvoorbereider).
5. Visuele eindchecks (vaste checklist: *"Scherpe kanten gebroken conform ISO 13715"*, *"Geen bramen in schroefdraad"*, *"Oppervlakteruwheid OK"*).

### 4.3 Printbaar QC-Meetrapport PDF & Interactieve Tablet-View
* **PDF (`qc_report.pdf`):** Strakke A4-tabel gegenereerd met WeasyPrint/SVG: kopblok (onderdeelnummer, revisie, batchnummer, materiaal, QR-code naar `/jobs/{job_id}/qc`), tabel met `Ballon | Feature | Nominaal | Tolerantie | Min (mm) | Max (mm) | Meetmiddel | Gemeten | OK/NOK`, plus handtekeningsveld controleur & datum.
* **Interactieve Tablet-View (`QcInspectionPage.tsx`):**
  * Openbaar via de QR-code op de werkbon of vanuit de Kiosk-modus.
  * Operator voert `batch_id` + `serial_number` in (bijv. `Stuk #1 van 10`).
  * Grote numerieke invoervelden per `QC-xx` punt; zodra een waarde wordt ingevuld kleurt de rij direct **groen (IN TOLERANTIE)** of **rood (BUITEN TOLERANTIE + afwijking in µm)**.
  * Bij draadkalibers en visuele checks grote `GO / NO-GO` knoppen.
  * Slaat de volledige meetreeks op in SQLite (`qc_sessions` & `qc_measurements`), vuurt webhook `qc.passed` of `qc.failed` af, en kan direct een ingevulde `qc_report_<serial>.pdf` genereren om mee te sturen met de levering aan de klant.

---

## 5. Module 3 — Watch-Folder, Webhooks & ERP-Integratie

### 5.1 Watch-Folder Daemon (`watchfolder.py`)
Draait automatisch mee in de FastAPI lifespan (uit te schakelen via `WATCHFOLDER_ENABLED=false` in `.env`):

* **Ondersteunde bestanden:** `.pdf`, `.dxf`, `.step`, `.stp` (case-insensitive).
* **Stabiliteitscheck:** Wacht tot de bestandsgrootte 1,5 seconde ongewijzigd is voordat verwerking start (voorkomt half gekopieerde SMB/netwerkbestanden).
* **Bestandsnaam-conventie (optioneel):** Ondersteunt optionele metadata via mapstructuur of bestandsnaam, bijv. `incoming/<klantnaam>/<ordernr>_<onderdeel>.pdf` → vult direct `customer` en `order_ref` in de job-metadata.
* **Deduplicatie:** Berekent SHA-256 en controleert tabel `ingested_files`. Bestaat de hash al? Logt waarschuwing, verplaatst bestand naar `processed/duplicate_<filename>` en maakt geen dubbele job aan.
* **Multi-page PDF's:** Roept automatisch de v1.5 `batch_splitter` aan wanneer een PDF > 1 pagina heeft.
* **Foutafhandeling:** Mislukt een bestand? Verplaatst het naar `data/inbox/failed/` naast een `<filename>.error.txt` met de exacte oorzaak.

### 5.2 Webhook Dispatcher (`webhooks.py`)
Gebruikt het **transactional outbox pattern** in SQLite (`webhook_deliveries` tabel) zodat events nooit verloren gaan bij een herstart:

* **Events:** `job.created`, `job.ready`, `job.approved`, `nc.generated`, `qc.passed`, `qc.failed`, `quote.calculated`.
* **Beveiliging:** Elke POST-request bevat header `X-Signature-256: sha256=<HMAC_HEX>` berekend met het per-webhook geconfigureerde `secret` en een unieke `X-Event-Id`.
* **Retries:** Max 5 pogingen met exponentiële backoff (`10s`, `30s`, `2m`, `10m`, `30m`). Status zichtbaar in UI met "Opnieuw versturen"-knop.

### 5.3 ERP / Administratie Export (`erp_export.py`)
Exporteert elke goedgekeurde job (of batch van jobs) in 3 schone, direct inleesbare formaten:

| Formaat | Endpoint | Doel |
|---|---|---|
| **JSON** | `GET /api/jobs/{id}/export/erp.json` | Directe API/n8n/Python-koppeling |
| **CSV** | `GET /api/jobs/{id}/export/erp.csv` (of batch) | Excel, Exact Online, Odoo, Ridder iQ, MKG |
| **XML (BOM/Order)** | `GET /api/jobs/{id}/export/erp.xml` | Gestructureerde ERP-import (stuklijst + bewerkingsregels) |

**Verplichte velden in ERP-payload:**
- `job_id`, `part_number`, `revision`, `customer`, `order_ref`, `approved_by`, `approved_at`
- `material_spec`, `raw_stock_label`, `raw_stock_cut_mm` (`LxBxH`), `raw_weight_kg`, `finished_weight_kg`, `chip_weight_kg`
- `setup_count`, `estimated_setup_min`, `estimated_cycle_min_per_part`, `batch_qty`, `unit_price_eur`, `total_price_eur`
- `tools_required` (lijst van `tool_id` + beschrijving)
- `qc_status` (`PENDING` / `PASSED` / `FAILED`), `qc_pass_count`, `qc_fail_count`
- `artifact_urls` (relatieve paden naar `.step`, `drawing.pdf`, `setup_sheet.pdf`, `qc_report.pdf`, `program.h/.nc`)

---

## 6. Module 4 — Shopfloor Kiosk-Modus & Tailscale Identiteit

### 6.1 Identiteit & Lichtgewicht Rollen (`auth_tailscale.py`)
Omdat de app achter `tailscale serve` draait, injecteert Tailscale automatisch vertrouwde HTTP-headers op elk verzoek:
- `Tailscale-User-Login` (bijv. `jan@werkplaats.be`)
- `Tailscale-User-Name` (bijv. `Jan Peeters`)

We gebruiken dit zonder zware login-schermen of wachtwoordbeheer:
* **`data/roles.json` (optioneel):** Koppelt Tailscale-logins aan `"engineer"` (volledige toegang: `PartSpec` bewerken, goedkeuren, instellingen wijzigen) of `"operator"` (Kiosk, 3D-viewer, PDF's bekijken, NC downloaden, QC-metingen loggen).
* Als `roles.json` leeg/afwezig is of bij lokaal testen (`127.0.0.1` zonder header), geldt standaard `"engineer"` met naam `"local-user"` zodat ontwikkeling en single-user gebruik nul frictie hebben.

### 6.2 Shopfloor Kiosk UI (`KioskHome.tsx` op `/kiosk`)
Speciaal ontworpen voor een touchscreen-tablet (iPad / Android / Windows touch) naast de CNC-machine:
* **Grote touch-targets (min. 48×48 px)** en hoog contrast (leesbaar onder werkplaats-TL-verlichting).
* **Directe zoekbalk + Camera QR-scanner** (via `html5-qrcode` of native camera-intent) om een werkbon te scannen en direct naar de juiste job te springen.
* **4 grote tabbladen per job in Kiosk-view:**
  1. **3D & Maten:** Interactieve Three.js viewer met aanraakbare maat-inspectie en doorsnede-slider.
  2. **Tekening & Opspanblad:** Directe weergave van `drawing.pdf` en `setup_sheet.pdf` (inclusief gereedschapslijst).
  3. **NC-Skelet:** Alleen-lezen syntax-gekleurde weergave van het goedgekeurde `.h`/`.nc`-skelet met grote knoppen voor *Download naar USB/Netwerk* en *Kopieer*.
  4. **Eindcontrole (QC):** Directe invoer van meetwaarden voor het huidige werkstuknummer.

---

## 7. Database-Migraties (SQLite v3.0)

Voeg deze tabellen toe via idempotente migratie in `backend/app/db.py`:

```sql
CREATE TABLE IF NOT EXISTS nc_artifacts (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    setup_index INTEGER NOT NULL,
    machine_profile_id TEXT NOT NULL,
    dialect TEXT NOT NULL,
    filename TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qc_sessions (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    batch_id TEXT,
    serial_number TEXT NOT NULL,
    inspector TEXT NOT NULL,
    overall_status TEXT NOT NULL, -- IN_PROGRESS | PASSED | FAILED
    notes TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS qc_measurements (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES qc_sessions(id) ON DELETE CASCADE,
    balloon_id TEXT NOT NULL,
    feature_id TEXT,
    nominal_mm REAL,
    min_mm REAL,
    max_mm REAL,
    measured_mm REAL,
    bool_result INTEGER, -- Voor GO/NO-GO en visuele checks
    instrument TEXT,
    status TEXT NOT NULL, -- PASS | FAIL | WAIVED
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingested_files (
    sha256 TEXT PRIMARY KEY,
    original_filename TEXT NOT NULL,
    source_path TEXT NOT NULL,
    job_id TEXT,
    status TEXT NOT NULL, -- PROCESSED | DUPLICATE | FAILED
    error_message TEXT,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id TEXT PRIMARY KEY,
    webhook_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL, -- PENDING | DELIVERED | FAILED
    attempts INTEGER NOT NULL DEFAULT 0,
    last_http_status INTEGER,
    last_error TEXT,
    next_retry_at TEXT,
    created_at TEXT NOT NULL
);
```

---

## 8. Nieuwe REST API-Endpoints (v3.0)

| Method | Endpoint | Beschrijving |
|---|---|---|
| `GET` | `/api/machines` | Lijst van geconfigureerde CNC-machineprofielen (`machine_profiles.json`). |
| `POST` | `/api/jobs/{job_id}/nc/generate` | Genereert deterministisch NC-skelet voor `{setup_index, machine_profile_id, allow_placeholder_tools}`. Retourneert code, warnings, gebruikte tools en download-URL. |
| `GET` | `/api/jobs/{job_id}/nc` | Lijst van eerder gegenereerde NC-skeletten voor deze job. |
| `GET` | `/api/iso286/lookup?nominal=20&fit=H7` | Publieke helper-endpoint voor snelle passing-berekening in de UI. |
| `GET` | `/api/jobs/{job_id}/qc/plan` | Berekent/retourneert het geballonneerde QC-inspectieplan met alle EN ISO 286 en ISO 2768-mK grenzen. |
| `GET` | `/api/jobs/{job_id}/qc/plan.pdf` | Download blanco printbaar QC-meetrapport PDF. |
| `POST` | `/api/jobs/{job_id}/qc/sessions` | Start nieuwe QC-meetsessie voor een `batch_id` + `serial_number`. |
| `PATCH` | `/api/qc/sessions/{session_id}/measurements` | Slaat één of meer gemeten waarden op, berekent live PASS/FAIL en update `overall_status`. |
| `GET` | `/api/qc/sessions/{session_id}/report.pdf` | Genereert het volledig ingevulde en ondertekende QC-eindrapport PDF voor de klant. |
| `GET` | `/api/integrations/watchfolder/status` | Status van watch-folder daemon + laatste 20 verwerkte/mislukte bestanden. |
| `POST` | `/api/integrations/webhooks/test` | Stuurt een gesigneerd test-event naar een geconfigureerde webhook. |
| `GET` | `/api/jobs/{job_id}/export/erp.{ext}` | Exporteert werkorder/BOM (`ext` = `json`, `csv`, of `xml`). |
| `GET` | `/api/kiosk/jobs` | Compacte lijst van actieve en goedgekeurde jobs voor de Shopfloor Kiosk. |

---

## 9. Parallelle Taakverdeling voor Coding Agents (Agents 17 t/m 20)

### Agent 17 — CNC Operation Planner & Heidenhain/ISO NC-Generator
- **Scope:** `data/machine_profiles.json`, `schemas/machine_profile.py`, `schemas/nc_program.py`, `services/nc_planner.py`, `services/nc_generator.py`, `services/nc_templates/heidenhain_tnc.h.j2`, `iso_gcode.nc.j2`, `api/nc.py`, `tests/test_nc_*.py`.
- **Definition of Done:**
  - Genereert voor een 2.5D-plaat met vlakfrezen, rechthoekige kamer, 4x M8 tapgaten en 2x Ø10 H7 pasgaten zowel een foutloos genummerd Heidenhain `.h`-programma (met `BLK FORM`, `Q`-parameters, `CYCL DEF 232/251/200/207` en gedeelde `LBL` voor het gatenpatroon) als een geldig ISO `.nc`-programma (`G54`, `G81`/`G83`/`G84`).
  - Genereert bij een v2.0 onderdeel met `tilted_planes` correcte `PLANE SPATIAL` / `PLANE RESET STAY` blokken voor een 5-assig Heidenhain-profiel, en weigert netjes met HTTP 422 op een 3-assig profiel.
  - Voert alle safety-checks uit en plaatst altijd het verplichte simulator-waarschuwingsblok in de header.

### Agent 18 — EN ISO 286 Engine & QC-Meetrapport Module
- **Scope:** `services/iso286.py`, `services/qc_planner.py`, `services/qc_sheet_pdf.py`, `schemas/qc_report.py`, `api/qc.py`, `tests/test_iso286.py`.
- **Definition of Done:**
  - `test_iso286.py` verifieert minstens 30 bekende standaardpassingen uit het mechanica-tabellenboek (o.a. `Ø6 H7`, `Ø10 H7`, `Ø20 H7`, `Ø20 g6`, `Ø25 JS7`, `Ø30 f7`, `Ø40 H8`, `Ø50 k6`, `Ø100 H7`, `Ø250 h6`) op de exacte µm zonder enige afwijking.
  - Genereert zowel blanco als ingevulde QC-rapport PDF's met ballonnummers, meetmiddeladvies en berekende min/max grenzen.
  - Slaat QC-sessies met `Tailscale-User-Login` audit-trail op in SQLite.

### Agent 19 — Watch-Folder, Webhooks, ERP-Export & Tailscale Roles
- **Scope:** `services/watchfolder.py`, `services/webhooks.py`, `services/erp_export.py`, `auth_tailscale.py`, `api/integrations.py`, `api/kiosk.py`, `db.py` migraties, `tests/test_watchfolder.py`, `tests/test_erp_webhooks.py`.
- **Definition of Done:**
  - Een PDF die in `data/inbox/incoming/` wordt gekopieerd, verschijnt binnen 3 seconden als verwerkte job in SQLite en verhuist naar `processed/`. Dezelfde PDF nogmaals kopiëren wordt gededuped via SHA-256.
  - Webhooks worden correct gesigneerd met `X-Signature-256` (HMAC-SHA256) en herhalen automatisch bij HTTP 500/timeout.
  - ERP-export levert valide JSON, UTF-8 CSV (met `;` of `,` optie voor Europese Excel) en goed gevormde XML.

### Agent 20 — Kiosk UI, Tablet QC-View & NC/Integratie-Panelen (Frontend)
- **Scope:** `frontend/src/pages/KioskHome.tsx`, `QcInspectionPage.tsx`, `components/NcSkeletonPanel.tsx`, `QcReportPanel.tsx`, `IntegrationsSettings.tsx`.
- **Definition of Done:**
  - `/kiosk` werkt vloeiend op tablet-resoluties (768px–1280px) met grote touch-knoppen en werkende zoek/QR-navigatie.
  - `QcInspectionPage.tsx` geeft directe live groen/rood feedback (inclusief afwijking in µm) tijdens het invoeren van meetwaarden en laat de ingevulde klant-PDF met één klik downloaden.
  - `NcSkeletonPanel.tsx` toont een rode/oranje veiligheidswaarschuwing boven de syntax-gekleurde Heidenhain/ISO-code, toont alle gegenereerde warnings en biedt één-klik download als `.h` of `.nc`.

---

## 10. Acceptatiecriteria (Release Gate v3.0)

De v3.0-release is pas gereed wanneer deze volledige end-to-end werkplaatsketen zonder handmatige database-ingrepen slaagt:

1. **Drop-in Ingest:** Een klant-PDF wordt in `data/inbox/incoming/` geplaatst → Watch-folder start de job automatisch.
2. **Engineering Review:** Engineer opent de job over Tailscale, bevestigt `PartSpec v2.0`, keurt STEP + EN ISO tekening + Softjaws goed → Webhook `job.approved` vuurt succesvol af.
3. **NC-Skelet naar Simulator:** Engineer kiest profiel `hh_tnc640_5ax` → downloadt `program.h` → bestand laadt foutloos zonder syntaxfout in de Heidenhain TNC-simulator.
4. **Shopfloor Kiosk & QC:** Operator scant de QR-code op het opspanblad op een tablet → bekijkt 3D-model en gereedschappen → meet het eerste gefreesde onderdeel na in `/jobs/{id}/qc` → `Ø20 H7` met meetwaarde `20.014` kleurt groen → downloadt ingevuld `qc_report_SN001.pdf`.
5. **Administratie:** ERP-export (`erp.csv` / `erp.json`) bevat correcte zaagmaat, materiaalkost, berekende looptijd en QC-status `PASSED`.
