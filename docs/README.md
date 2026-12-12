# Documentatie — Chamfer (v1.0 – v7.0)

Welkom in de documentatie van het lokale, **Docker-first** **Chamfer** CAD/CAM/3D-Print/QC-platform. Deze map bevat praktijkgerichte handleidingen voor alles wat gebouwd is van **v1.0 t/m v7.0**, naast de formele architectuur- en mijlpaalspecificaties in de projectroot en `docs/specs/`.

## Handleidingen per onderwerp

| Gids | Inhoud & versies |
|---|---|
| **[Docker & Docker Compose (Start hier)](DOCKER.md)** | Aanbevolen Docker-first installatie (`docker compose up -d --build` / GHCR), optionele FEM/Slicer/FreeCAD toolchains, Fusion-koppeling en Cloudflare Tunnel sidecar. |
| **[Handleiding in gewone mensentaal](HANDLEIDING_IN_GEWONE_TAAL.md)** | Helder overzicht zonder jargon van alles wat het platform kan — van PDF/foto/STEP/productfamilies tot CNC, tablet-meten en werken vanaf school. |
| **[Architectuurfilosofie (v6.0+ kompas voor agents)](ARCHITECTUUR_FILOSOFIE_V6.md)** | De 8 ontwerpprincipes, 5-lagen beslisboom (laag 0 t/m 4), harde invarianten (*Geometrie ≠ Bemating ≠ Proces*) en taxonomie van werkplaatsfeatures zonder feature-explosie. |
| **[Veilig werken vanaf school of onderweg (`cad.example.com`)](CLOUDFLARE_REMOTE_ACCESS.md)** | Praktijkgids voor de Cloudflare Worker + Tunnel gateway (`chamfer-gateway`), inloggen met wachtwoord + Proton Authenticator (QR), slaapstand & watchdog en troubleshooting. |
| **[CNC, 3-Tier CAM & 7-Staps SOP Gids](CNC_CAM_AND_SOP_GUIDE.md)** | v3.0 NC-skeletten (Heidenhain TNC / ISO), v3.5 3-Tier Hybrid CAM Engine, **v5.5 7-Staps CAM SOP Engine** (4 harde CNC-veiligheidsregels), **FreeCAD 1.1.4** setup & **Autodesk Fusion 360 Bridge** (`ChamferCamBridge`). |
| **[Additief & Substractief Gids (3D-Printen & Merkoafhankelijke Machines)](PRINTING_WORKFLOW_GUIDE.md)** | Schakelbare `Verspanen` ↔ `3D-Printen` lens, eigen machine-/printer-/filamentprofielen, OrcaSlicer/PrusaSlicer/CuraEngine CLI, `/printers` Fleet Manager (Klipper/OctoPrint/PrusaLink/Bambu) en offertevergelijking. |
| **[Dual-Input, Turn-Mill & 5-Assen Gids](DUAL_INPUT_TURNMILL_5AX.md)** | v4.0 STEP+PDF Dual-Input (Complexity Gatekeeper, B-Rep Face Binder, 3D-DFM v3, XCAF), v4.5 Turn-Mill (RADIUS vs DIAMETER, `G50`/`G96`, ISO draaicycli), v4.8 5-Assige toegankelijkheid, Multi-Setup 85%-Handoff & Calculatie v2. |
| **[Parametrische Productfamilies & FEM Gids](PARAMETRIC_FAMILIES_AND_FEM.md)** | v5.0 & v6.0c Deterministische 3D Productfamilies (`precision_flange_hub`, `monoblock_wheel`, `open_impeller`, `involute_gear_spline`) en Lokale Headless FEM Pre-Check (`Gmsh` + `CalculiX ccx` + analytische fallback). |
| **[Werkplaats, QC, Kiosk & ERP Gids](WORKSHOP_QC_ERP_OPERATIONS.md)** | v3.0 EN ISO 286 QC-inspectie & PDF-rapporten, Werkplaats-Kiosk (`/kiosk` + live QR-camera), Shopfloor-weergave, Watch-Folder, HMAC-SHA256 Webhooks, ERP-export, Machineprofielen (`/settings/machines`) en Tailscale-beveiliging. |
| **[Fusion 360 Add-In Handleiding](../fusion_addin/ChamferCamBridge/README.md)** | 1-script installatie (`install_addin.ps1`), `config.json` (poort `8620`) en troubleshooting voor de lokale Fusion Bridge. |

---

## Snelstart per rol

- **Operator / Werkplaats:**
  - Open `/kiosk` op een tablet om orders via QR-code te scannen of de wachtrij te bekijken ([Werkplaats & Kiosk](WORKSHOP_QC_ERP_OPERATIONS.md#2-werkplaats-kiosk--live-qr-scanner-kiosk--shopfloorid)).
  - Open `/shopfloor/<job_id>` voor 3D-snijvlakken, CAM-kleurfilters en toleranties per vlak.
  - Voer maatcontroles & werkelijke machinetijden in via `/jobs/<job_id>/qc` met automatische EN ISO 286 beoordeling ([EN ISO 286 QC](WORKSHOP_QC_ERP_OPERATIONS.md#1-en-iso-286-kwaliteitscontrole-qc)).
- **CAM-Programmeerder:**
  - Gebruik het **CAM Orchestrator**-paneel op een job voor Tier 1 (NC-skelet), Tier 2 (**FreeCAD 1.1** headless), Tier 3 (**Fusion 360 `ChamferCamBridge`**), de tab **"7-Staps CAM SOP"** en de **3+2/5-as browser voxel-simulator** ([CNC & CAM Gids](CNC_CAM_AND_SOP_GUIDE.md)).
- **Werkvoorbereider / Engineer:**
  - Fotografeer werkplaatsvellen met automatische deskew & belichtingsnormalisatie, gebruik **Bestaand halffabricaat (rework)** voor DIN-flenzen, upload STEP + PDF samen voor complexe klantmodellen, of genereer productfamilies in `/families`.
  - Kalibreer calculatietarieven en SOP-recepten op echte werkplaatsdata via `/accuracy`.
- **Beheerder / Integraties:**
  - Draai de hele stack met `docker compose up -d --build` ([Docker Gids](DOCKER.md)), beheer machines (`/settings/machines`), opspanklauwen (`/settings/vises`), gereedschap (`/tools`) en 3D-printers (`/printers`).

---

## Release-overzicht (v1.0 – v7.0)

| Versie | Kernfunctionaliteit | Formele Specificatie / Gids |
|---|---|---|
| **v1.0 – v1.1** | PDF → `PartSpec` → `build123d` B-Rep STEP, zelfherstel, EN ISO 2D tekeningen (PDF/SVG/DXF), DXF/STEP/Schets-intake | [ARCHITECTURE.md](../ARCHITECTURE.md), [DRAWING_SPEC.md](specs/DRAWING_SPEC.md) |
| **v1.5** | XCAF CAM-kleuren, gereedschapsbibliotheek DFM v2, stafmateriaal-advies, A4 setup-sheet + QR, batch RFQ | [SPEC_V1_5_CAM_SHOPFLOOR.md](specs/SPEC_V1_5_CAM_SHOPFLOOR.md) |
| **v2.0 – v2.5** | Meerzijdig & 3+2 (`PartSpec v2.0`), Op 2 softjaws, Rev A/B boolean diff, calculatie, sjablonen, 2D-schetsbord, zelflerende feedbackloop | [SPEC_V2_0_MULTISIDE_FIXTURING.md](specs/SPEC_V2_0_MULTISIDE_FIXTURING.md), [SPEC_V2_5_SELFLEARNING_TEMPLATES.md](specs/SPEC_V2_5_SELFLEARNING_TEMPLATES.md) |
| **v3.0 – v3.5** | Heidenhain/ISO NC-skeletten, EN ISO 286 QC, Kiosk, Watch-Folder, Webhooks, ERP-export, 3-Tier Hybrid CAM Engine & Tool Sync | [SPEC_V3_0_CNC_BRIDGE_QC_ERP.md](specs/SPEC_V3_0_CNC_BRIDGE_QC_ERP.md), [SPEC_V3_5_HYBRID_CAM_ENGINE.md](specs/SPEC_V3_5_HYBRID_CAM_ENGINE.md) |
| **v4.0 – v4.8** | STEP+PDF Dual-Input, 3D-DFM v3, Turn-Mill (`G50`/`G96`), 5-Assige toegankelijkheid, Multi-Setup 85%-Handoff & Calculatie v2 | [DUAL_INPUT_TURNMILL_5AX.md](DUAL_INPUT_TURNMILL_5AX.md) |
| **v5.0 – v5.5** | Parametrische 3D Productfamilies + Lokale FEM Pre-Check (`Gmsh`/`ccx`) & Gestandaardiseerde 7-Staps CAM SOP Engine | [PARAMETRIC_FAMILIES_AND_FEM.md](PARAMETRIC_FAMILIES_AND_FEM.md), [CNC_CAM_AND_SOP_GUIDE.md](CNC_CAM_AND_SOP_GUIDE.md) |
| **v6.0 – v6.5** | Laag-0 PMI, generieke `ProfileGroove`, `involute_gear_spline`, Vector-first, 3D-Print + `/printers` Fleet Manager, 3+2/5-as Voxel NC & live browser-sim, Closed-Loop QC/cyclustijd-kalibratie, Docker | [ARCHITECTUUR_FILOSOFIE_V6.md](ARCHITECTUUR_FILOSOFIE_V6.md), [DOCKER.md](DOCKER.md), [PRINTING_WORKFLOW_GUIDE.md](PRINTING_WORKFLOW_GUIDE.md) |
| **v7.0** | CamScanner-stijl foto-deskew & belichting, Bestaand halffabricaat (`rework_blank_mode` / `REF`), `24°` trapezium-afdichtgroef, `M14`/`M16`/`M20` gereedschap & `din_flange_en1092` flenssjabloon | [ROADMAP.md](../ROADMAP.md) |
