# Documentatie — Chamfer (v1.0 – v6.1)

Welkom in de documentatie van het lokale **Chamfer** CNC CAD/CAM/QC-platform (voorheen *PDF → STEP*). Deze map bevat praktijkgerichte handleidingen voor alles wat gebouwd is van **v2.5 t/m v5.5**, naast de formele architectuur- en mijlpaalspecificaties in de projectroot.

## Handleidingen per onderwerp

| Gids | Inhoud & versies |
|---|---|
| **[Begin hier: Handleiding in gewone mensentaal](HANDLEIDING_IN_GEWONE_TAAL.md)** | Helder overzicht zonder jargon van alles wat het platform kan — van PDF/STEP/productfamilies tot CNC, tablet-meten en werken vanaf school. |
| **[Architectuurfilosofie (v6.0+ kompas voor agents)](ARCHITECTUUR_FILOSOFIE_V6.md)** | De 8 ontwerpprincipes, 5-lagen beslisboom (laag 0 t/m 4), harde invarianten en de v6.0-bouwvolgorde, (*Geometrie ≠ Bemating ≠ Proces*) en taxonomie van werkplaatsfeatures zonder feature-explosie. |
| **[Veilig werken vanaf school of onderweg (`cad.example.com`)](CLOUDFLARE_REMOTE_ACCESS.md)** | Praktijkgids voor de Cloudflare Worker + Tunnel gateway, inloggen met wachtwoord + Proton Authenticator (QR), slaapstand & watchdog en troubleshooting. |
| **[CNC, 3-Tier CAM & 7-Staps SOP Gids](CNC_CAM_AND_SOP_GUIDE.md)** | v3.0 NC-skeletten (Heidenhain TNC / ISO), v3.5 3-Tier Hybrid CAM Engine, **v5.5 7-Staps CAM SOP Engine** (4 harde CNC-veiligheidsregels), **FreeCAD 1.1.4** setup & **Autodesk Fusion 360 Bridge** (`PdfToStepCamBridge`). |
| **[Additief & Substractief Gids (3D-Printen & Merkoafhankelijke Machines)](PRINTING_WORKFLOW_GUIDE.md)** | Schakelbare `Verspanen` ↔ `3D-Printen` lens zonder functieverlies, eigen machine-/printer-/filamentprofielen (GRBL/LinuxCNC/ISO/Heidenhain & Voron/Bambu/Prusa/Generic), OrcaSlicer/PrusaSlicer/CuraEngine CLI, Moonraker/OctoPrint/PrusaLink en 3D-Print vs. CNC offertevergelijking. |
| **[Dual-Input, Turn-Mill & 5-Assen Gids](DUAL_INPUT_TURNMILL_5AX.md)** | v4.0 STEP+PDF Dual-Input (Complexity Gatekeeper, B-Rep Face Binder, 3D-DFM v3, XCAF), v4.5 Turn-Mill (RADIUS vs DIAMETER, `G50`/`G96`, ISO draaicycli), v4.8 5-Assige toegankelijkheid, Multi-Setup 85%-Handoff & Multi-Machine Calculatie v2. |
| **[Parametrische Productfamilies & FEM Gids](PARAMETRIC_FAMILIES_AND_FEM.md)** | v5.0 Deterministische 3D Productfamilies (`precision_flange_hub`, `monoblock_wheel`, `open_impeller`, Zero-AI-CAD intake, Invariants First) en Lokale Headless FEM Pre-Check (`Gmsh` + `CalculiX ccx` + analytische fallback). |
| **[Werkplaats, QC, Kiosk & ERP Gids](WORKSHOP_QC_ERP_OPERATIONS.md)** | v3.0 EN ISO 286 QC-inspectie & PDF-rapporten, Werkplaats-Kiosk (`/kiosk` + live QR-camera), Shopfloor-weergave, Watch-Folder, HMAC-SHA256 Webhooks, ERP-export, Machineprofielen (`/settings/machines`) en Tailscale-beveiliging. |
| **[Fusion 360 Add-In Handleiding](../fusion_addin/PdfToStepCamBridge/README.md)** | Snelle 3-staps installatie, `config.json` (poort `8620`) en troubleshooting voor de lokale Fusion Bridge. |

---

## Snelstart per rol

- **Operator / Werkplaats:**
  - Open `/kiosk` op een tablet om orders via QR-code te scannen of de wachtrij te bekijken ([Werkplaats & Kiosk](WORKSHOP_QC_ERP_OPERATIONS.md#2-werkplaats-kiosk--live-qr-scanner-kiosk--shopfloorid)).
  - Open `/shopfloor/<job_id>` voor 3D-snijvlakken, CAM-kleurfilters en toleranties per vlak.
  - Voer maatcontroles in via `/jobs/<job_id>/qc` met automatische EN ISO 286 beoordeling ([EN ISO 286 QC](WORKSHOP_QC_ERP_OPERATIONS.md#1-en-iso-286-kwaliteitscontrole-qc)).
- **CAM-Programmeerder:**
  - Gebruik het **CAM Orchestrator**-paneel op een job voor Tier 1 (NC-skelet), Tier 2 (**FreeCAD 1.1.4** headless), Tier 3 (**Fusion 360 Bridge**) en de tab **"7-Staps CAM SOP (v5.5)"** ([CNC & CAM Gids](CNC_CAM_AND_SOP_GUIDE.md)).
  - Voor 5-assige of meerzijdige delen: bereken toegankelijkheid `(A, C)` / `PLANE SPATIAL` en stuur een gekoppeld Multi-Setup project naar Fusion ([5-Assen & Multi-Setup](DUAL_INPUT_TURNMILL_5AX.md#3-v48--5-assige-toegankelijkheid-multi-setup-85-handoff--calculatie-v2)).
- **Werkvoorbereider / Engineer:**
  - Upload STEP + PDF samen voor complexe klantmodellen zonder geometrieverlies ([Dual-Input](DUAL_INPUT_TURNMILL_5AX.md#1-v40--steppdf-dual-input--3d-dfm-v3)).
  - Genereer terugkerende 3D-productfamilies in `/families` en draai een lokale FEM Pre-Check ([Productfamilies & FEM](PARAMETRIC_FAMILIES_AND_FEM.md)).
  - Vergelijk 3-as, 3+2, 5-as en Turn-Mill kostprijzen via **Calculatie v2** en exporteer naar ERP.
- **Beheerder / Integraties:**
  - Beheer freesmachines (`/settings/machines`), opspanklauwen (`/settings/vises`), uurtarieven (`/settings/rates`) en Watch-Folder/Webhooks (`/settings/integrations`).
  - Synchroniseer één gereedschapsbibliotheek (`/tools`) naar zowel FreeCAD ToolBits als Fusion 360 `.json`.

---

## Release-overzicht (v1.0 – v5.5)

| Versie | Kernfunctionaliteit | Formele Specificatie |
|---|---|---|
| **v1.0 – v1.1** | PDF → `PartSpec` → `build123d` B-Rep STEP, zelfherstel, EN ISO 2D tekeningen (PDF/SVG/DXF), DXF/STEP/Schets-intake | [ARCHITECTURE.md](../ARCHITECTURE.md), [DRAWING_SPEC.md](specs/DRAWING_SPEC.md) |
| **v1.5** | XCAF CAM-kleuren, gereedschapsbibliotheek DFM v2, stafmateriaal-advies, A4 setup-sheet + QR, batch RFQ | [SPEC_V1_5_CAM_SHOPFLOOR.md](specs/SPEC_V1_5_CAM_SHOPFLOOR.md) |
| **v2.0 – v2.5** | Meerzijdig & 3+2 (`PartSpec v2.0`), Op 2 softjaws, Rev A/B boolean diff, calculatie, sjablonen, 2D-schetsbord, zelflerende feedbackloop | [SPEC_V2_0_MULTISIDE_FIXTURING.md](specs/SPEC_V2_0_MULTISIDE_FIXTURING.md), [SPEC_V2_5_SELFLEARNING_TEMPLATES.md](specs/SPEC_V2_5_SELFLEARNING_TEMPLATES.md) |
| **v3.0** | Deterministische Heidenhain/ISO NC-skeletten, EN ISO 286 QC-module, Werkplaats-Kiosk, Watch-Folder, HMAC Webhooks, ERP-export | [SPEC_V3_0_CNC_BRIDGE_QC_ERP.md](specs/SPEC_V3_0_CNC_BRIDGE_QC_ERP.md) |
| **v3.5** | 3-Tier Hybrid CAM Engine (Tier 1 Skelet, Tier 2 FreeCAD 1.1.4 Headless, Tier 3 Fusion 360 Bridge) & Tool Sync | [SPEC_V3_5_HYBRID_CAM_ENGINE.md](specs/SPEC_V3_5_HYBRID_CAM_ENGINE.md) |
| **v4.0** | STEP+PDF Dual-Input, Complexity Gatekeeper, interactieve B-Rep Face Binder, 3D-DFM v3, XCAF AP214/AP242 | [SPEC_V4_0_STEP_PDF_DUAL_INPUT.md](specs/SPEC_V4_0_STEP_PDF_DUAL_INPUT.md) |
| **v4.5** | Turn-Mill rotationele CAD/CAM (`PartSpec v3.0`), strikte RADIUS→DIAMETER regel, `G50`/`G96` draai-NC, rotationele QC | [SPEC_V4_5_TURN_MILL_ROTATIONAL.md](specs/SPEC_V4_5_TURN_MILL_ROTATIONAL.md) |
| **v4.8** | 5-Assige toegankelijkheid (`(A,C)` / `PLANE SPATIAL`), Multi-Setup Linked Fusion 85%-Handoff, Multi-Machine Calculatie v2 | [SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md](specs/SPEC_V4_8_5AX_MULTI_SETUP_HANDOFF.md) |
| **v5.0** | Parametrische 3D Productfamilies (`precision_flange_hub`, `monoblock_wheel`, `open_impeller`) & Lokale Headless FEM Pre-Check | [SPEC_V5_0_PARAMETRIC_FAMILIES_FEM.md](specs/SPEC_V5_0_PARAMETRIC_FAMILIES_FEM.md) |
| **v5.5** | Gestandaardiseerde 7-Staps CAM SOP Engine (Alu/Staal JSON SOP's, 4 harde CNC-veiligheidsregels, FreeCAD 1.1.4 + Fusion 360) | [SPEC_V5_5_CAM_SOP_ENGINE.md](specs/SPEC_V5_5_CAM_SOP_ENGINE.md) |
