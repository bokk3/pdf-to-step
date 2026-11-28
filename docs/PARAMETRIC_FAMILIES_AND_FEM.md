# Parametrische 3D Productfamilies & Lokale Headless FEM Pre-Check (v5.0)

Met **v5.0** voegt het platform volledig deterministische, engineering-gevalideerde 3D-productfamilies toe (**Zero-AI-CAD**) plus een lokale **Headless FEM Pre-Check** die spanningen en veiligheidsfactoren direct als 3D-overlay op het model visualiseert.

---

## 1. Architectuurprincipe: Zero-AI-CAD & Invariants First

Voor hoogwaardige, complexe 3D-productfamilies (flensnaven, gesmede monoblock-wielen, open waaiers) wordt **geen LLM-code gegenereerd** voor de geometrie:

1. **Zero-AI-CAD Intake (`POST /api/families/{family_id}/intake`):** De intake (`backend/app/services/families/family_intake.py`) leest parameters deterministisch uit formulieren, PDF-tabellen of JSON-specs — zonder dat een LLM 3D-code mag verzinnen.
2. **Invariants First (HTTP `422`):** Nog vóórdat Open CASCADE / `build123d` draait, valideert elke familie haar fysische en maakbaarheids-invarianten (`POST /api/families/{family_id}/validate`). Ongeldige combinaties (bijv. boutcirkel te dicht op centerboring of naafwand te dun) worden direct geblokkeerd met gestructureerde foutmeldingen.
3. **Deterministische `build123d` Compiler (`POST /api/families/{family_id}/build`):** Compileert één waterdichte, analytische B-Rep solid (`Watertight B-Rep Gate`), exporteert XCAF-gekleurde STEP (`AP214`/`AP242`) + `preview.glb` (met face-indexing voor Face Binder en 5-as analyse) en maakt direct een volledige job aan die door kan naar 3D-DFM, 5-as toegankelijkheid, CAM/SOP, QC en Calculatie v2.

---

## 2. Ingebouwde Productfamilies (`/families`)

Open in de web-UI **Productfamilies** (`/families`, `FamilyConfiguratorPage.tsx`) of bevraag `GET /api/families`:

| Family ID | Naam | Toepassing & Geometrie | Belangrijkste Invarianten |
|---|---|---|---|
| `precision_flange_hub` | **Precisie Flensnaaf** | ISO/DIN flensnaven met centrale pasboring (`H7`), schouder/kraag, spiebaan, boutcirkel (PCD) en afschuiningen | Minimale wanddikte tussen centerboring en PCD-gaten, positieve flens- en kraaghoogte, geldige boutgatafstand |
| `monoblock_wheel` | **Monoblock Wiel (ETRTO)** | Gesmeed CNC-wiel met ETRTO bead-seat velgprofiel, concave spaken zonder barrel-penetratie, centerbore, PCD-boutpatroon en offset (`ET`) | Geldige ETRTO velgdiameter & breedte, spaakdikte/sterkte, geen intersectie van spaken met remklauw-/velgbed, centerbore < PCD |
| `open_impeller` | **Open Waaier (Impeller)** | Open centrifugale pomp-/compressorwaaier met conische naaf, gekromde 3D-schoepen (gesweept zonder co-cilindrische tangency-fouten), centrale boring en spiebaan | Schoephoogte, minimaal schoepenaantal en bladdikte, vloeibare overgang naaf→schoep, geldige buiten-/binnendiameterverhouding |

Elke gegenereerde familie-job heeft direct toegang tot:
- **3D-viewer + XCAF CAM-kleuren**,
- **5-assige toegankelijkheidsanalyse** (vooral relevant voor `monoblock_wheel` en `open_impeller`),
- **Multi-Setup Fusion 85%-Handoff**,
- **Multi-Machine Calculatie v2**,
- **Lokale Headless FEM Pre-Check**.

---

## 3. Lokale Headless FEM Pre-Check (`fem_runner.py`)

Met één klik op het tabblad / paneel **FEM Pre-Check** (`FemStressOverlay.tsx`, `POST /api/jobs/{id}/fem-precheck`, `GET /api/jobs/{id}/fem-precheck`) voert de backend lokaal een lineair-elastische statische spanningsanalyse uit op de B-Rep STEP.

### Twee uitvoeringsmodi (automatische detectie)
1. **Volledige 3D Headless FEA (`Gmsh` + `CalculiX ccx`):**
   - **Meshing:** `gmsh` genereert een 3D tetraëder-mesh uit `model.step` (`FEM_GMSH_TIMEOUT_S=30`).
   - **Solver:** CalculiX `ccx` berekent verplaatsingen en **von Mises spanningen** (MPa) op basis van materiaal (`E`-modulus, Poisson-ratio, vloeigrens `Re`), inklemming en belasting (`FEM_CCX_TIMEOUT_S=120`).
   - **3D Visualisatie:** Genereert `fem_stress.glb` met **vertex-kleuring** (blauw → groen → geel → rood) voor directe weergave als overlay in `Step3DViewer`.
2. **Automatische Analytische Fallback (`< 10 ms`):**
   - Als `gmsh` of `ccx` niet op de machine geïnstalleerd zijn, schakelt `fem_runner.py` zonder foutmelding automatisch over op een snelle analytische pre-check (schatting maximale von Mises spanning, veiligheidsfactor en kritieke zones) en geeft expliciet aan welke solver-modus gebruikt is (`gmsh_calculix` vs `analytical_fallback`).

### Optionele installatie van Gmsh & CalculiX `ccx`
Wil je volledige 3D FEA lokaal draaien, installeer dan `gmsh` en CalculiX `ccx` en voeg ze toe aan `PATH` — of wijs ze expliciet aan in `.env`:

```env
GMSH_CMD=C:\Tools\gmsh\gmsh.exe
CCX_CMD=C:\Tools\calculix\ccx.exe
FEM_GMSH_TIMEOUT_S=30
FEM_CCX_TIMEOUT_S=120
```

### Verplichte Engineering-Disclaimer
> [!IMPORTANT]
> Elke FEM-uitvoer (zowel in de JSON-API als in `FemStressOverlay.tsx`) bevat een verplichte disclaimer: de FEM Pre-Check is uitsluitend een **indicatieve voorcontrole tijdens werkvoorbereiding/ontwerp** en **geen gecertificeerde sterkteberekening** (zoals TÜV, ECE R124, ASME of EN 13445). Veiligheidskritische componenten vereisen altijd een formele FEA-verificatie en/of fysieke beproeving.
