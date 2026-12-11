# 3D-Printen Workflow Gids (Prusa / FDM) — Zonder CNC-functies te verliezen

Chamfer ondersteunt naast CNC-verspanen nu ook een volledige **3D-print (FDM / Prusa)** werkstroom via het principe **"Één geometriekern, twee proceslenzen"**.

---

## 1. CNC ↔ 3D Print in één klik (Geen functieverlies)

- **Per job schakelen:** Bovenaan elke job zit een schakelaar **`CNC` | `3D Print`** (`PATCH /api/jobs/{id}/manufacturing-mode`).
  - Maak vandaag een pasmodel of prototype op een **Prusa CORE One / MK4S / MINI+ / XL** (PETG/PLA) en klik morgen terug naar **`CNC`** voor je 7-staps Fusion/FreeCAD CAM SOP en Heidenhain-programma — alle data en `PartSpec` blijven 100% bewaard.
  - Zelfs in **CNC-modus** kun je via **Acties → Exporteer `.3MF` / `.STL`** direct een 3D-printbestand downloaden voor een pasprint vóór je aluminium gaat frezen.
- **Standaard werkplaatslens:** Links boven de upload-dropzone kies je jouw persoonlijke standaard (**`CNC`** of **`3D Print`**). Nieuwe uploads (PDF, screenshot, DXF, STEP, 2D-schetsbord) openen direct in die modus.
- **STL / 3MF uploads:** Sleep een `.stl` of `.3mf` naar de dropzone (`POST /api/jobs/from-mesh`) — die opent altijd direct in **`3D Print`**-modus met 3D-viewer, printbaarheidscontrole, auto-oriëntatie en offerte in minder dan 2 seconden.
  - *(Let op: ruwe STL/3MF-meshes worden bewust niet "nep" naar STEP omgezet; voor CNC-CAM gebruik je een B-Rep STEP, PDF, DXF of het 2D-schetsbord.)*

---

## 2. Printbaarheid (DFM), Overhang-Heatmap & Auto-Oriëntatie

Op tabblad **`1 · Model & Printbaarheid`** controleert Chamfer je 3D-model automatisch tegen de gekozen Prusa-printer en het filament:

- **Mesh-integriteit & eenhedencontrole:** Controleert op open randen (niet-waterdicht), omgekeerde normalen en veelvoorkomende STL-schaalfouten (meters of inches i.p.v. mm), met 1-klik knoppen **Herstel gaten & normalen**, **Schaal ×25,4 (inch → mm)** en **Schaal ×1000 (m → mm)**.
- **Overhang-heatmap op het 3D-model:** Klik op **Overhang-heatmap** om direct op het 3D-model te zien:
  - **Groen:** vlak op de bouwplaat (hechtvlak),
  - **Oranje:** overhang 45°–60°,
  - **Rood:** steile overhang (> 60°, supports nodig).
- **Auto-oriëntatie advies:** Beoordeelt de 6 orthogonale standen plus de grootste schuine vlakken op bouwplaat-fit, overhang-oppervlak, bedcontact en printhoogte. Klik op **Toepassen** om de beste stand te kiezen — het CNC-nulpunt van `model.step` blijft daarbij ongewijzigd!
- **FDM-specifieke praktijkadviezen:** Herkent dunne wanden (`< 2 × nozzle`), open printer + `ASA`/`ABS`/`PC` (warping-risico), en bij `PartSpec`-jobs automatische tips voor **krimpcompensatie bij kleine boringen** en **messing insmeltmoeren (Ruthex / CNC Kitchen)** voor `M3`–`M8` schroefdraad.

---

## 3. Slicen, `.3MF` / `.STL` Export & PrusaLink (Tabblad `Slicing & Printer`)

Net als bij CNC-CAM werkt 3D-printen in twee tiers:

| Tier | Engine | Wat doet het? |
|---|---|---|
| **Tier 1** *(altijd online)* | `estimator` | Deterministische printtijd-, grammen-, meter- en laagschatting + directe export van georiënteerde **`.3MF`** (met millimeterschaal & Prusa-metadata) en binaire **`.STL`** (`draft` / `standard` / `fine`). |
| **Tier 2** *(optioneel lokaal)* | `prusaslicer_cli` | Zodra **PrusaSlicer** (`prusa-slicer-console.exe` / `prusa-slicer`) geïnstalleerd is (of `PRUSASLICER_CMD` in `.env` staat), slicet Chamfer headless naar exacte **`.gcode`** met echte PrusaSlicer-tijd en grammen. |

### Optionele PrusaSlicer CLI & PrusaLink instellen
- **PrusaSlicer CLI:** Installeer PrusaSlicer op de thuisserver (standaardpad `C:\Program Files\Prusa3D\PrusaSlicer\prusa-slicer-console.exe` wordt automatisch herkend) of zet `PRUSASLICER_CMD=...` in `.env`. Eigen `.ini` printerbundels kun je optioneel plaatsen onder `data/config/prusaslicer_profiles/<printer_id>.ini`.
- **3D-Printers & PrusaLink (`/settings/printers`):** Beheer je printers (standaard vooringevuld: **Prusa CORE One**, **MK4S**, **MINI+**, **XL**). Vul een lokale `PrusaLink URL` (bijv. `http://192.168.1.50`) + API-key env-var in om geslicete G-code met één klik rechtstreeks naar je Prusa-printer te sturen!

---

## 4. 3D-Print Offerte & Vergelijking met CNC

Op tabblad **`Offerte & controle`** berekent Chamfer automatisch:
- Filamentkosten (incl. supports & purge), machinetijd, voorbereiding/supportverwijdering en overhead.
- **Automatische bouwplaat-nesting** voor staffelaantallen (`1, 5, 10, 25, 50` stuks — hoeveel onderdelen er tegelijk op één Prusa-plaat passen).
- **3D-Print vs. CNC vergelijking:** Voor elk B-Rep onderdeel zie je naast elkaar wat 1 stuk in PETG/PLA kost tegenover aluminium/staal op de CNC-freesbank!
