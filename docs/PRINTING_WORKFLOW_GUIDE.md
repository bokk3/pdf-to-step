# Additief & Substractief — Merkoafhankelijke Werkstroom (3D-Printen & CNC)

Chamfer hanteert één heldere scheiding op het hoogste niveau — **Substractief (`Verspanen`)** versus **Additief (`3D-Printen`)** — zonder aan te nemen welk merk machine of software je hebt. Je stelt je eigen machines, materialen en de beste gratis open-source tools zelf in.

---

## 1. Verspanen ↔ 3D-Printen in één klik (Geen functieverlies)

- **Per job schakelen:** Bovenaan elke job zit een schakelaar **`Verspanen` | `3D-Printen`** (`PATCH /api/jobs/{id}/manufacturing-mode`).
  - Print vandaag een pasmodel in PETG/PLA op om het even welke FDM-printer en klik morgen terug naar **`Verspanen`** voor je CNC-opspanplan, gereedschapslijst, FreeCAD/Fusion CAM en NC-code — alle data en `PartSpec` blijven 100% intact.
  - Zelfs in **Verspanen**-modus kun je via **Acties → Exporteer `.3MF` / `.STL`** direct een 3D-printbestand downloaden voor een pasprint vóór je metaal gaat frezen.
- **Persoonlijke standaardlens:** Links boven de upload-dropzone kies je jouw standaardproces (**`Verspanen`** of **`3D-Printen`**).
- **STL / 3MF uploads:** Sleep een `.stl` of `.3mf` naar de dropzone (`POST /api/jobs/from-mesh`) — die opent direct in **`3D-Printen`**-modus met 3D-viewer, printbaarheidscontrole, auto-oriëntatie en offerte in minder dan 2 seconden.

---

## 2. Zelf je machines configureren (Met gratis open-source tools als basis)

### Substractief (`/settings/machines`)
- Kies een kant-en-klare preset of voer je eigen machine in:
  - **GRBL / FluidNC** (`.nc`, gratis open-source hobby/desktop CNC)
  - **LinuxCNC** (`.ngc`, gratis open-source 3-as & 5-as CNC)
  - **Standaard ISO / Fanuc / Haas** (`.nc`)
  - **Heidenhain Klartext** (`.h`)
- **Gratis CAM-keten:** Ingebouwde NC-skeletten (Tier 1) + **FreeCAD 1.1+** headless CAM & 7-Staps SOP (Tier 2, 100% gratis en open-source), plus optionele Fusion 360 Bridge (Tier 3) voor wie daar al mee werkt.

### Additief (`/settings/printers`)
- Standaard begint Chamfer merkoafhankelijk met een generieke **FDM 250×250×250** en **Open-Frame 220×220×250**.
- Via **+ Voeg printer-preset toe…** voeg je in één klik een eigen machine toe (Generic CoreXY, **Voron 2.4 / Klipper**, **Bambu Lab P1S/X1C/A1 Mini**, **Prusa CORE One / MK4S**, **Creality K1 / Ender-3 V3**, of helemaal zelf ingesteld).
- In hetzelfde scherm beheer je ook je **eigen Filamenten** (spoelprijs €/kg, dichtheid, nozzle-/bedtemperaturen en behuizingseis).

---

## 3. Printbaarheid (DFM), Overhang-Heatmap & Auto-Oriëntatie

Op tabblad **`1 · Model & Printbaarheid`** controleert Chamfer je model deterministisch tegen de gekozen printer en het filament:

- **Mesh-integriteit & schaalcontrole:** Detecteert niet-waterdichte randen en veelvoorkomende STL-eenhedenfouten (inch/meter i.p.v. mm), met 1-klik knoppen **Herstel gaten & normalen**, **Schaal ×25,4** en **Schaal ×1000**.
- **Overhang-heatmap op het 3D-model:** Groen = bedcontact, oranje = 45°–60°, rood = > 60° (supports aanbevolen).
- **Auto-oriëntatie advies:** Rangschikt de 6 orthogonale standen + grootste schuine vlakken op bouwplaat-fit, overhang-oppervlak, bedcontact en printhoogte — zonder het CNC-nulpunt van `model.step` aan te passen.
- **FDM-praktijkadviezen:** Dunne wanden (`< 2 × nozzle`), behuizingseis voor `ASA`/`ABS`/`PC`, krimpcompensatie op kleine boringen en messing insmeltmoeren (heat-set inserts) bij `M3`–`M8` draad.

---

## 4. Open-Source Slicers & Universele Netwerkkoppelingen

| Tier | Engine | Wat doet het? |
|---|---|---|
| **Tier 1** *(altijd online)* | `estimator` | Ingebouwde printtijd-, grammen-, meter- en laagschatting + universele **`.3MF`** (millimeterschaal + metadata) & binaire **`.STL`** (`draft` / `standard` / `fine`) — werkt met **elke** slicer. |
| **Tier 2** *(optioneel gratis CLI)* | `orcaslicer_cli` / `prusaslicer_cli` / `cura_cli` | Detecteert automatisch gratis open-source CLI-slicers (**OrcaSlicer**, **PrusaSlicer** of **CuraEngine**, of via `SLICER_CMD` in `.env`) voor directe G-code en exacte slicertijden. |

### Optionele directe printer-upload & vlootbeheer (`/settings/printers` & `/printers`)
Kies per 3D-printer het lokale netwerkprotocol dat bij jouw printer past (100% lokaal, geen cloud vereist):
- **Moonraker / Klipper** (`POST /server/files/upload` — Voron, RatRig, Creality K1, Qidi, Sovol, etc.)
- **OctoPrint** (`POST /api/files/local` — werkt met vrijwel elke Marlin/USB-printer)
- **PrusaLink** (`PUT /api/v1/files/local/<file>`)
- **Bambu Lab LAN-mode** (impliciete FTPS poort `990` + lokale MQTT TLS poort `8883` via open-source `paho-mqtt`, met LAN Access Code en serienummer — werkt zonder Bambu Cloud)
- **Geen** (gewoon `.3MF` / `.STL` / `.GCODE` downloaden voor je eigen slicer of SD/USB).

---

## 5. Ingebouwde 3D-Printer Manager (`/printers`)

Via **`3D-Printers`** in de bovenbalk open je de live vloot- en wachtrijmanager:
- **Live telemetrie & veilige bediening:** Parallelle status-polling van alle gekoppelde printers (status, nozzle/bed/kamertemperatuur, voortgang, laagnummer, ETA) + knoppen voor **Pauzeer**, **Hervat** en **Annuleer** (met bevestiging).
- **Webcam-preview & directe Web-UI link:** Server-side webcam-snapshot proxy (`/api/printers/{id}/camera/snapshot`) zodat API-keys nooit naar de browser lekken, plus een directe link naar Mainsail, Fluidd, OctoPrint of PrusaLink.
- **Printwachtrij met "Bed leeg?"-veiligheidsdrempel:** Voeg onderdelen (met aantallen en prioriteit) toe aan de wachtrij. Chamfer matcht automatisch compatibele printers (bouwvolume, behuizing, maximale temperatuur) en blokkeert een nieuwe start totdat de operator bevestigt dat het bouwbed leeg is.

---

## 6. Additieve Offerte & Vergelijking met Verspanen

Op tabblad **`Offerte & controle`** berekent Chamfer filament-, machine- en voorbereidingskosten inclusief **automatische bouwplaat-nesting** voor staffels (`1, 5, 10, 25, 50` stuks) — én toont voor elk B-Rep onderdeel een directe **3D-Print vs. CNC vergelijking**.
