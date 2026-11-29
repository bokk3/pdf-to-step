# SPEC v4.8 — 5-Assige Bereikbaarheid, Multi-Setup Fusion 85%-Handoff & Multi-Machine Quoting v2

> **Versie:** 4.8.0  
> **Bouwt voort op:** `SPEC_V3_5_HYBRID_CAM_ENGINE.md` (v3.5), `SPEC_V4_0_STEP_PDF_DUAL_INPUT.md` (v4.0), `SPEC_V4_5_TURN_MILL_ROTATIONAL.md` (v4.5)  
> **Doel:** Complexe meerzijdige, 3+2- en 5-assige onderdelen (zoals autovelgen, waaiers, hydrauliekblokken en Turn-Mill stukken) terugbrengen van uren handmatig CAM-werk naar een **85%-klare, gecontroleerde `.f3d` handoff** plus een realistische multi-machine offerte:
> 1. **3+2 / 5-Assige Bereikbaarheidsanalyse (`accessibility.py`):** Analyseert alle vlaknormalen en ondersnijdingen op een 3D-STEP, berekent de minimale set 3+2-indexhoeken `(SPA, SPB, SPC / A, C)` binnen de echte kantellimieten van de machine, en markeert expliciet welke zones **5-assig simultaan** vereisen.
> 2. **Gekoppelde Multi-Setup Fusion Bridge (`cam_executor.py` v2):** Bouwt in één run één `.f3d` met gekoppelde vervolg-setups (bijv. Op 1 Draaien → Op 2 5-Assig Frezen, of Op 1 Frezen → Op 2 Softjaw), waarbij de rest-stock van Op 1 automatisch als uitgangsmateriaal (*From Preceding Setup*) voor Op 2 geldt en de klauwplaat of `softjaws.step` als collision-fixture wordt ingeladen.
> 3. **Houder-Botsing & Gereedschapsuitsteekrapport (`HolderClearanceReport`):** Haalt uit Fusion (en via deterministische B-Rep check) alle gereedschaps-stickouts, minimale houder-vrijlopen en mogelijke botsingen terug naar een 5-minuten programmeur-checklist in de web-UI.
> 4. **Multi-Machine Quoting Engine v2 (`quoting_v2.py`):** Berekent realistische instel- en cyclustijden en staffelprijzen (1 / 5 / 10 / 25 / 50 / 100 stuks) over meerdere machines heen (draaibank + 3-asser / 5-asser), inclusief omspantijd, gereedschapswissels, materiaal-MRR en restmateriaal-volume.

---

## 0. Copy-Paste Kickoff Prompt voor Coding Agents

Plak onderstaande prompt rechtstreeks in Antigravity / Claude Code zodra `SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md` en `v4_8_starter_pack.zip` in de repo staan:

```text
Lees SPEC_V3_5_HYBRID_CAM_ENGINE.md, SPEC_V4_0_STEP_PDF_DUAL_INPUT.md, SPEC_V4_5_TURN_MILL_ROTATIONAL.md en SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md volledig door voordat je code schrijft.

Note: 6 geverifieerde v4.8 starter-bestanden uit `v4_8_starter_pack.zip` staan AL in de repo:
- `data/quoting_rates_v2.json`
- `backend/app/schemas/multi_setup_5ax.py`
- `backend/app/services/cam_5ax/__init__.py`
- `backend/app/services/cam_5ax/accessibility.py`
- `backend/app/services/cam_5ax/quoting_v2.py`
- `backend/tests/test_v4_8_starter.py`

Implementeer v4.8 strikt volgens SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md met de volgende harde randvoorwaarden:
1. 85%-HANDOFF FILOSOFIE (GEEN BLINDE 5-ASSIGE G-CODE): Voor 5-assig simultaan of complexe 3D-spaken is het doel een volledig opgebouwde, gecontroleerde Fusion `.f3d` + `HandoffChecklist` voor 5 minuten menselijke verificatie. Als een onderdeel `requires_5ax_simultaneous=True` of een `ERROR` in `holder_collisions` heeft, MOET automatische directe NC-export worden geblokkeerd (status `READY_FOR_CAM_REVIEW`) totdat de programmeur in Fusion simuleert en bevestigt.
2. DETERMINISTISCHE KINEMATICA & SET-COVER: Behoud de vector-naar-(A,C)/PLANE SPATIAL wiskunde en greedy set-cover in `accessibility.py` en `test_v4_8_starter.py` 100% groen. Valideer elke berekende 3+2-hoek tegen de echte machine-kantellimieten (`a_min_deg..a_max_deg`).
3. FUSION MAIN-THREAD REGEL BLIJFT HEILIG: Elke uitbreiding in `fusion_addin/PdfToStepCamBridge/cam_executor.py` voor multi-setup (`From Preceding Setup`), fixture-bodies en collision-uitlezing draait strikt op Fusion's main UI-thread via `CustomEventHandler`. Nooit `ui.messageBox`.
4. ECHTE REST-STOCK KOPPELING: In een multi-setup `.f3d` (Op 1 Turning -> Op 2 Milling of Op 1 Mill -> Op 2 Softjaw) gebruikt Op 2 verplicht `From Preceding Setup` (`continueRestMachining=True`) én laadt `softjaws.step` of `chuck_fixture.step` in als actieve fixture-body voor botsingscontrole.
5. MULTI-MACHINE QUOTING CONSISTENTIE: Gebruik `quoting_v2.py` + `data/quoting_rates_v2.json` als enige bron voor offertes en ERP-export (v3.0 `erp_export.py`), met achterwaartse compatibiliteit voor enkelvoudige 3-assige v2.0 quotes.

Start met Fase 1 (DB-migraties `accessibility_reports` + `quotes_v2`, `multi_setup_planner.py` en `api/cam_5ax.py`), bouw daarna Fase 2 (`cam_executor.py` v2 multi-setup + houder-botsingsrapportage), en sluit af met Fase 3 (`Accessibility5AxPanel.tsx` + `MultiSetupHandoffCard.tsx` + `QuoteV2Panel.tsx`).
```

---

## 1. De 85%-Handoff Workflow voor Complexe 3D- & 5-Assige Stukken

```text
STEP + Bindings (v4.0) of Turn-Mill PartSpecV3 (v4.5)
                        │
                        ▼
        1. 3+2 / 5-Assige Bereikbaarheidsanalyse (`accessibility.py`)
           - Clustert vlaknormalen -> minimale set (A, C) / PLANE SPATIAL hoeken
           - Flagt 5-assig simultaan zones (spaken, vrijgevormde bsplines, undercuts)
           - Controleert machine-kantellimieten (bijv. A ∈ [-110°, +110°])
                        │
                        ▼
        2. Multi-Setup Planner (`multi_setup_planner.py`)
           - Koppelt sequentiële setups:
             * Op 1: Turning (klauwplaat) -> Op 2: 5-Ax Milling (opspanmal)
             * OF Op 1: 3+2 Milling (klem) -> Op 2: Softjaw Milling (softjaws.step)
           - Berekening Multi-Machine Offerte (`quoting_v2.py`)
                        │
                        ▼
        3. Tier 3 Fusion Bridge v2 (`cam_executor.py`)
           - Bouwt één .f3d met alle gekoppelde setups (`From Preceding Setup`)
           - Laadt fixture-bodies (softjaws/klauwplaat) + 3D/5-ax .f3dhsm-templates
           - Draait toolpath-generatie + houder-botsings- & stickout-extractie
                        │
                        ▼
        4. 5-Minuten Programmeur Handoff (`MultiSetupHandoffCard.tsx`)
           - Download `cam_multisetup.f3d` + `HolderClearanceReport` + `HandoffChecklist`
           - Programmeur simuleert 5 min in Fusion, checkt gele/rode punten & post-processt
```

---

## 2. Nieuwe Bestanden & Mappenstructuur (Delta t.o.v. v4.5)

```text
pdf-to-step/
├── data/
│   ├── quoting_rates_v2.json                     # STARTER: Uurtarieven per machinetype, MRR, omspantijden & staffels
│   └── fusion_templates/                         # UITBREIDING: 3D/5-assige .f3dhsm-templates
│       ├── 5ax_adaptive_steep_shallow.f3dhsm-template
│       └── turn_od_id_standard.f3dhsm-template
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── cam_5ax.py                        # NIEUW: Accessibility, Multi-Setup plan, Fusion v2 run, Quote v2
│   │   ├── schemas/
│   │   │   └── multi_setup_5ax.py                # STARTER: Pydantic v2 contracten voor 5-ax, multi-setup & quoting v2
│   │   └── services/
│   │       └── cam_5ax/
│   │           ├── __init__.py                   # STARTER
│   │           ├── accessibility.py              # STARTER: 3+2 vector->(A,C)/PLANE SPATIAL + greedy set cover + 5ax flags
│   │           ├── quoting_v2.py                 # STARTER: Multi-machine cyclustijd-, instel- & staffelcalculator
│   │           ├── multi_setup_planner.py        # NIEUW: Koppelt Op 1 -> Op 2 setups, rest-stock, fixtures & templates
│   │           └── handoff_evaluator.py          # NIEUW: Bouwt 5-minuten HandoffChecklist uit DFM + collisions + 5ax flags
│   └── tests/
│       ├── test_v4_8_starter.py                  # STARTER: 3+2 kinematica, set cover, 5-ax flags & quoting v2 tests
│       ├── test_multi_setup_planner.py           # NIEUW: Turn->5Ax & Mill->Softjaw keten + ERP integratie tests
│       └── test_fusion_multisetup_api.py         # NIEUW: Multi-setup queue payload + collision report upload tests
├── fusion_addin/
│   └── PdfToStepCamBridge/
│       └── cam_executor.py                       # UPDATE v2: Linked setups, From Preceding Setup, fixtures & collision extract
└── frontend/
    └── src/
        └── components/
            ├── Accessibility5AxPanel.tsx         # NIEUW: 3+2 indexhoeken tabel + 3D kleurweergave per oriëntatie / 5-ax zones
            ├── MultiSetupHandoffCard.tsx         # NIEUW: 85%-klaar `.f3d` handoff, botsingsrapport & 5-minuten checklist
            └── QuoteV2Panel.tsx                  # NIEUW: Multi-machine kostprijsopbouw + staffeltabel (1..100 stuks)
```

---

## 3. Module 1 — 3+2 / 5-Assige Bereikbaarheidsanalyse (`accessibility.py` — in starter pack)

Analyseert `StepGeometryInventory` (uit v4.0) + optionele `Dfm3DReport`-undercuts deterministisch:

1. **Kinematica-omrekening (`vector_to_trunnion_ac`):**
   * Rekent elke genormaliseerde aanvalsvector $\vec{v} = (v_x, v_y, v_z)$ (de richting waarin de spil naar het werkstuk kijkt, dus de buitenwaartse normaal van het bewerkte vlak) deterministisch om naar:
     * **A/C Trunnion-hoeken** (standaard 5-assige wiegtafel, bijv. Hermle / DMG / Haas UMC):
       $$A = \arccos(\text{clamp}(v_z, -1, 1)), \quad C = \operatorname{atan2}(v_x, -v_y)$$
       *(met $A = 0^\circ, C = 0^\circ$ voor $+Z$)*
     * **Heidenhain `PLANE SPATIAL` equivalent (`spa_deg`, `spb_deg`, `spc_deg`)** direct bruikbaar voor 3+2-indexering.
   * Valideert elke berekende hoek tegen de machine-limieten (`KinematicConfig.a_min_deg` / `a_max_deg`, standaard `[-110°, +110°]`). Een vlak dat een $-Z$ of $>110^\circ$ kanteling vereist, forceert automatisch een tweede opspanning (Op 2 omspannen).
2. **Clusteren & Minimale 3+2 Set-Cover:**
   * Clustert vlaknormalen binnen een hoek-tolerantie (`angle_cluster_deg = 12°`) en past een deterministische **greedy set-cover** toe (met voorrang voor `+Z` en de 4 hoofdrichtingen `±X, ±Y`) om het minimale aantal index-oriëntaties te vinden dat alle 3+2-bereikbare vlakken dekt.
   * Een enkel blok met 2 schuine gaten onder `A+30°` en `A+45°` krijgt bijv. exact `3 oriëntaties` (`+Z`, `A30 C0`, `A45 C0`) in **1 opspanning** op een 5-asser, of `3 opspanningen` op een 3-asser.
3. **5-Assig Simultaan Detectie:**
   * Vlakken van type `bspline` met hoge oppervlakte-kromming, of vlakken die in v4.0 `Dfm3DReport` op alle vaste 3+2-assen als `undercut` zijn gemarkeerd (typisch bij holle, verlopende autovelg-spaken en waaierbladen), worden gegroepeerd in `simultaneous_5ax_face_indices` met `requires_5ax_simultaneous = True`.
   * Resultaat: `recommended_machine_class` (`"3_axis"`, `"3plus2_5axis"`, `"5axis_simultaneous"`, of `"lathe_plus_5axis"`).

---

## 4. Module 2 — Multi-Setup Planner & Fusion Bridge v2

### 4.1 Multi-Setup Planner (`multi_setup_planner.py`)
Genereert een `MultiSetupPlan` met een geordende lijst van `LinkedSetupSpec`-objecten:

* **Patroon A — Turn-Mill / Velg / Flens (`rotational_hint == True` + freesfeatures):**
  * `Setup 1 (Turning)`: Cilindrische staf/buis of smeedling (`forging`), klauwplaat-opspanning, template `turn_od_id_standard.f3dhsm-template`.
  * `Setup 2 (Milling 3+2 / 5-Ax)`: `stock_from_preceding_setup = True`, opspanfixture (`opspanmal` / `softjaws.step`), 3+2 index-oriëntaties uit `accessibility.py`, template `5ax_adaptive_steep_shallow.f3dhsm-template`.
* **Patroon B — Meerzijdig Prismatisch (`op_count >= 2` op 3-asser of 6-zijdig op 5-asser):**
  * `Setup 1 (Milling)`: Klemopspanning op ruwblok, alle `+Z` en zijdelingse 3+2 features.
  * `Setup 2 (Milling — Op 2)`: `stock_from_preceding_setup = True`, laadt v2.0 `softjaws.step` automatisch in als fixture-body, vlakt achterzijde en bewerkt `-Z` features.

### 4.2 Fusion Bridge v2 Uitbreiding (`fusion_addin/PdfToStepCamBridge/cam_executor.py`)
Breidt de main-thread executor uit zodat één taak een volledige `setups: list[LinkedSetupSpec]` array kan verwerken in één `.f3d`-bestand:

1. **Sequentiële Setup-Creatie:**
   * Maakt voor elk item in `task["setups"]` de juiste Fusion `OperationTypes` aan (`TurningOperation` of `MillingOperation`).
   * Zet bij `setup.stock_from_preceding_setup == True` expliciet `job_stockMode = 'fromPrecedingSetup'` en `continueRestMachining = True` zodat Op 2 geen lucht staat te frezen op materiaal dat Op 1 al heeft weggehaald.
   * Importeert per setup het bijbehorende fixture-STEP (bijv. `softjaws.step`) in een aparte sub-component en koppelt de bodies aan `setup_input.fixtures` (`fixtureEnabled = True`).
2. **Template-toepassing & Toolpath-generatie:**
   * Past per setup de toegewezen `.f3dhsm-template` toe, draait `cam.generateAllToolpaths(False)` en leest per setup én totaal de machinetijd (`getMachiningTime`) uit.
3. **Houder-Botsings- & Stickout-Extractie:**
   * Loopt na `generateAllToolpaths` over elke `op` in `setup.allOperations`:
     * Leest `op.hasError`, `op.hasWarning`, `op.error` en `op.warning` uit (Fusion rapporteert houder-botsingen, schacht-aanrakingen en te korte snijlengtes direct op de operatie-status!).
     * Leest gebruikte tool-lengte (`bodyLength` / stickout) vs. diameter ($L/D$-verhouding > `5.0` → automatische trillingswaarschuwing).
   * Stuurt `holder_collisions_json` en `setup_cycle_times_json` mee in het multipart `/complete` verzoek.
4. **85%-Handoff Gate (`handoff_evaluator.py`):**
   * Als `requires_5ax_simultaneous == True` OF er een `ERROR` zit in `holder_collisions` OF er een dunne-wand-warning (< 2,0 mm) actief is:
     * Status wordt `READY_FOR_CAM_REVIEW` (blauw/oranje badge) met een concrete **5-Minuten Programmeur Checklist**:
       - [ ] Open `cam_multisetup.f3d` in Fusion Manufacture
       - [ ] Controleer houdervrijloop op operatie `Op2_SteepShallow` (stickout $L/D = 5.6$)
       - [ ] Verifieer 5-assige simultaan-zones op spaken (`faces 42..58`) in Machine Simulation
       - [ ] Bevestig opspanhoogte op `softjaws.step` en post-proces naar machine

---

## 5. Module 3 — Multi-Machine Quoting Engine v2 (`quoting_v2.py` — in starter pack)

Vervangt de simpele enkel-machine schatting uit v2.0 voor complexe en multi-proces stukken:

* **Tarieven & Factoren (`data/quoting_rates_v2.json`):**
  * Configureerbare uurtarieven per machineklasse:
    * `lathe_2ax`: €75/uur (insteltijd 30 min)
    * `mill_3ax`: €80/uur (insteltijd 35 min)
    * `mill_5ax`: €125/uur (insteltijd 55 min)
    * `turnmill_cy`: €115/uur (insteltijd 45 min)
  * Materiaal-MRR (`cm³/min`), materiaaldichtheid (`kg/dm³`), grondstofprijs (`€/kg`) en verspanings-moeilijkheidsfactor (Alu 6082 `1.0`, S355 `1.65`, 42CrMo4 `2.1`, RVS 304 `2.45`, Titanium Ti-6Al-4V `3.8`).
* **Deterministische Cyclustijd per Setup:**
  * Berekent per setup:
    1. **Verspaand volume** ($\Delta V_{\text{setup}}$ in cm³, gesplitst tussen Op 1 Draaien en Op 2 Frezen zodat hetzelfde materiaal niet dubbel wordt gerekend).
    2. **Ruwfreestijd / Ruwdraaitijd** = $\Delta V_{\text{setup}} / \text{MRR}_{\text{materiaal,proces}}$.
    3. **Nafreestijd** op basis van bewerkt oppervlak (`surface_area_cm2`) en complexiteitsfactor (`1.0` prismatisch, `1.45` 3+2, `2.1` 5-assig simultaan).
    4. **Gereedschapswisseltijd** ($N_{\text{tools}} \times 18\text{ s}$) + **omspantijd per stuk** (bijv. 2,5 min tussen Op 1 en Op 2) + **QC-meettijd** (evenredig aan aantal ISO 286 passingen).
  * **Staffelprijzen (`quantity_breaks`):** Berekent direct stukprijs en totaalprijs voor `[1, 5, 10, 25, 50, 100]` stuks waarbij instel- en programmeerkosten eerlijk over de seriegrootte worden afgeschreven plus een instelbare materiaal- & margefactor.
  * **Fusion Override:** Zodra Tier 3 Fusion echte `estimated_cycle_sec` per setup terugstuurt, vervangt `quoting_v2.py` de MRR-schatting automatisch door de exacte CAM-looptijd (+ 15% werkplaats-buffering voor beladen/meten) en markeert de offerte als `source="cam_verified"`.

---

## 6. Database-Migraties & REST API-Endpoints (v4.8)

### SQLite Migratie (`backend/app/db.py`)

```sql
CREATE TABLE IF NOT EXISTS accessibility_reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    kinematic_profile_id TEXT NOT NULL,
    recommended_machine_class TEXT NOT NULL,
    setup_count_3ax INTEGER NOT NULL,
    setup_count_5ax INTEGER NOT NULL,
    requires_5ax_simultaneous INTEGER NOT NULL DEFAULT 0,
    orientations_json TEXT NOT NULL,
    simultaneous_faces_json TEXT NOT NULL,
    unreachable_faces_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS multi_setup_handoffs (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    cam_task_id TEXT REFERENCES cam_tasks(id) ON DELETE SET NULL,
    status TEXT NOT NULL,                  -- PLANNED | RUNNING | READY_FOR_CAM_REVIEW | APPROVED | FAILED
    plan_json TEXT NOT NULL,
    collisions_json TEXT NOT NULL DEFAULT '[]',
    checklist_json TEXT NOT NULL DEFAULT '[]',
    f3d_filename TEXT,
    approved_by TEXT,
    approved_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quotes_v2 (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source TEXT NOT NULL,                  -- mrr_estimated | cam_verified
    material TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR',
    breakdown_json TEXT NOT NULL,
    quantity_breaks_json TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```

### Nieuwe REST API-Endpoints (`backend/app/api/cam_5ax.py`)

| Method | Endpoint | Beschrijving |
|---|---|---|
| `POST` | `/api/jobs/{job_id}/accessibility` | Draait 3+2 / 5-assige bereikbaarheidsanalyse op `StepGeometryInventory` + `Dfm3DReport` voor een machineprofiel. |
| `GET` | `/api/jobs/{job_id}/accessibility` | Haalt het opgeslagen `AccessibilityReport` op. |
| `POST` | `/api/jobs/{job_id}/multi-setup/plan` | Bouwt het gekoppelde `MultiSetupPlan` (Op 1 → Op 2 met rest-stock, fixtures en templates). |
| `POST` | `/api/jobs/{job_id}/multi-setup/send-to-fusion` | Zet het volledige `MultiSetupPlan` in de Tier-3 Fusion Bridge wachtrij voor één gekoppelde `.f3d` handoff. |
| `POST` | `/api/jobs/{job_id}/multi-setup/{handoff_id}/approve` | Programmeur vinkt de 5-minuten handoff-checklist af (`Tailscale-User-Login`) → status `APPROVED`. |
| `POST` | `/api/jobs/{job_id}/quote-v2` | Berekent multi-machine offerte + staffeltabel (1/5/10/25/50/100) via `quoting_v2.py` (met automatische CAM-tijd override indien beschikbaar). |
| `GET` | `/api/jobs/{job_id}/quote-v2` | Retourneert de nieuwste v2 offerte voor deze job en koppelt direct aan v3.0 ERP-export. |

---

## 7. Parallelle Taakverdeling voor Coding Agents (Agents 33 t/m 36)

### Agent 33 — Multi-Setup Planner, Handoff Evaluator & API
- **Scope:** `services/cam_5ax/multi_setup_planner.py`, `handoff_evaluator.py`, `api/cam_5ax.py`, `db.py` migraties, `tests/test_multi_setup_planner.py`.
- **Definition of Done:** Genereert voor zowel een **velg/flens** (Op 1 Turning → Op 2 5-Axis) als een **6-zijdig blok** (Op 1 3+2 → Op 2 Softjaw) een geldig `MultiSetupPlan`; blokkeert directe NC-export wanneer `requires_5ax_simultaneous=True` of `holder_collisions` een `ERROR` bevat; slaat offertes op en koppelt ze aan `erp_export.py`.

### Agent 34 — Fusion Bridge v2 Multi-Setup & Collision Extractor
- **Scope:** `fusion_addin/PdfToStepCamBridge/cam_executor.py` (v2 uitbreiding), uitbreiding `api/cam.py` `/complete` endpoint (`holder_collisions_json`, `setup_cycle_times_json`), `tests/test_fusion_multisetup_api.py`.
- **Definition of Done:** `cam_executor.py` maakt meerdere setups in één `.f3d` met `fromPrecedingSetup` op Op 2, koppelt fixture-bodies, extraheert operatie-errors/warnings en tool $L/D$-stickouts naar `holder_collisions_json`, en blijft 100% main-thread safe.

### Agent 35 — 3D Accessibility Visualizer & 5-Ax UI (`Accessibility5AxPanel.tsx`)
- **Scope:** `frontend/src/components/Accessibility5AxPanel.tsx`, integratie met `StepFaceBinder.tsx` 3D-kleuroverlays.
- **Definition of Done:** Toont tabel met berekende 3+2 `(A, C)` / `PLANE SPATIAL` oriëntaties, kleurt de bijbehorende `face_indices` per oriëntatie in de Three.js-viewer, en markeert 5-assig simultaan zones in opvallend magenta.

### Agent 36 — 85%-Handoff Checklist & Multi-Machine Quote UI
- **Scope:** `frontend/src/components/MultiSetupHandoffCard.tsx`, `QuoteV2Panel.tsx`, integratie in job-overzicht en ERP-exportknop.
- **Definition of Done:** Toont gekoppelde Op 1 → Op 2 setup-keten, één-klik **"Bouw 85%-klare .f3d in Fusion"**, interactieve 5-minuten checklist met houder-botsingswaarschuwingen, en een overzichtelijke multi-machine staffeltabel (1..100 stuks) met badge *"MRR-schatting"* vs. *"CAM-geverifieerd"*; `npm run build` slaagt met nul fouten.

---

## 8. Acceptatiecriteria (Release Gate v4.8)

1. **Autovelg / Complex 3D Dual-Input (STEP + PDF):** `accessibility.py` herkent de minimale 3+2-oriëntaties én markeert de spaken als `requires_5ax_simultaneous=True` → `multi_setup_planner.py` bouwt `Op 1 Turning` + `Op 2 5-Axis Milling` → Fusion Bridge levert `cam_multisetup.f3d` + `HandoffChecklist` (`READY_FOR_CAM_REVIEW`).
2. **Multi-Machine Offerte:** `POST /api/jobs/{id}/quote-v2` berekent transparant materiaalkost + Op 1 draaitijd (€75/u) + Op 2 5-assige freestijd (€125/u) + omspantijd + QC-tijd over staffels 1..100, en schakelt na Fusion-terugmelding automatisch over naar `source="cam_verified"`.
3. **Veiligheidsgate:** Geen enkele 5-assige simultaan-taak of taak met houder-botsing `ERROR` kan ongemerkt als goedgekeurde machine-NC worden vrijgegeven zonder expliciete programmeur-approve.
