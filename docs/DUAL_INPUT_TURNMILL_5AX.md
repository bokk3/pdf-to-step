# Dual-Input (STEP+PDF), Turn-Mill & 5-Assen Gids (v4.0 · v4.5 · v4.8)

Deze gids beschrijft de drie geavanceerde geometrie- en bewerkingsmodules die de overstap maken van 2.5D-prismewerk naar complexe klant-STEP-modellen, draaifreeswerk en 5-assige meerzijdige productie.

---

## 1. v4.0 — STEP+PDF Dual-Input & 3D-DFM v3

Voor complexe 3D-delen (vrije vormen, schuine vlakken, gietstukken, 5-assige behuizingen) is het onnodig én foutgevoelig om 3D-geometrie uit een 2D-PDF te reconstrueren wanneer de klant al een STEP-bestand meestuurt.

### Workflow
1. **Complexity Gatekeeper:** Wanneer een complexe 2D-PDF wordt geüpload zonder STEP, herkent de gatekeeper automatisch complexe 3D-kenmerken en pauzeert de job in status `awaiting_step`. De operator krijgt direct een banner (`ComplexityGatekeeperBanner`) om het klant-STEP te koppelen (`POST /api/jobs/{id}/attach-step`) — of bewust door te forceren als 2.5D (`POST /api/jobs/{id}/force-2-5d`).
2. **Directe Dual-Input Upload:** Upload STEP + PDF in één keer via `DualInputUpload` (`POST /api/jobs/dual-input`).
   - De **klant-STEP blijft 100% ongewijzigd** (zero geometry loss — nooit herbouwd uit een mesh of 2D-schets).
   - De PDF wordt gelezen voor PMI/callouts: schroefdraad (`M8 ↧12`), passingen (`Ø20 H7`), oppervlakteruwheid (`Ra 0.8`), geometrische toleranties.
3. **Interactieve B-Rep Face Binder (`StepFaceBinder`):**
   - De backend inventariseert alle analytische B-Rep-vlakken (`GET /api/jobs/{id}/dual-input/inventory`) en doet automatische voorstellen om elke PDF-callout aan exacte `face_index`-nummers te koppelen (`GET /api/jobs/{id}/dual-input/bindings`).
   - De operator klikt in de 3D-viewer op vlakken om koppelingen te bevestigen of bij te sturen (`PATCH /api/jobs/{id}/dual-input/bindings/{callout_id}`).
4. **XCAF AP214/AP242 Export:** `POST /api/jobs/{id}/dual-input/export-xcaf` schrijft de gebonden toleranties en CAM-kleuren terug op de originele B-Rep-vlakken als XCAF-gekleurde STEP — direct klaar voor Tier 2 FreeCAD of Tier 3 Fusion 360.
5. **3D-DFM v3 (`OCP` + `trimesh`):** `GET /api/jobs/{id}/dfm-3d` analyseert de echte 3D B-Rep op:
   - **Dunne wanden** (3D raycasting),
   - **Kleine inwendige afrondingsstralen** (te klein voor beschikbare frezen),
   - **Diepe kamers / slechte L/D-verhoudingen**.
   - Bevindingen lichten met kleurcodes op in de 3D-viewer (`Dfm3DOverlayPanel`).

---

## 2. v4.5 — Turn-Mill Rotationele CAD & CAM

Voor draaiwerk en draai-freeswerk (assen, bussen, naven, koppelstukken met C/Y-as nabewerking) introduceert v4.5 `PartSpec v3.0`.

### Kritieke Veiligheidsregel: RADIUS (CAD) vs. DIAMETER (CNC)
Om halve/dubbele diameterfouten op de draaibank uit te sluiten, hanteert het platform één strikte scheiding:
- **CAD & `PartSpec v3.0` (`turn_mill` compiler):** Het 2D-revolutieprofiel wordt altijd opgeslagen en gecompileerd in **RADIUS-coördinaten `(r_mm, z_mm)`** en rond de Z-as gedraaid met `build123d.revolve()`.
- **CNC Draai-NC (`turning_nc.py`):** Bij het genereren van ISO draaicode wordt elke radiale coördinaat deterministisch omgezet naar **DIAMETER-programmering (`X = 2 × r_mm`)**.
- **Verplichte `G50 Smax` vóór elke `G96`:** Bij constante snijsnelheid (`G96 S...`) wordt **altijd** direct vooraf een maximale spiltoerentalbegrenzing (`G50 S<max_rpm>`) uitgestuurd zodat de klauwplaat bij kleine diameters niet op hol slaat.

### Mogelijkheden
- **Profielvalidatie & live 2D-preview:** `POST /api/turn-mill/validate-profile` controleert gesloten profiel, geldige radii (`r ≥ 0`), monotone Z-segmenten en toont een live snede in `RevolveProfilePreview.tsx`.
- **Rotationele & C/Y-as features:** Buiten-/binnendraaien, groeven, schroefdraad (`M` / metrisch), plus radiale/axiale freesvlakken (sleutelvlakken, spiebanen, dwarse gaten op C/Y-as).
- **ISO Draai-NC genereren (`POST /api/jobs/{id}/turn-mill/nc`):**
  - Langsdraaien ruwen (`G71`) en nadraaien (`G70`),
  - Kopboren / diepgatboren (`G74`), steken/groeven (`G75`), draadsnijden (`G76`),
  - C/Y-as nabewerking gekoppeld aan de draaibankprofielen in `data/config/lathes.json` (`GET /api/lathes`).
- **Rotationele QC & Fusion Turning:** Automatische controlepunten voor buitendiameters, boringen, rondloop en schouderlengtes in het QC-plan, plus directe Fusion `TurningOperation` handoff.

---

## 3. v4.8 — 5-Assige Toegankelijkheid, Multi-Setup 85%-Handoff & Calculatie v2

Wanneer een onderdeel vanuit meerdere richtingen of onder een hoek (3+2 of 5-as) bewerkt moet worden, berekent v4.8 automatisch de optimale machine-opspanning, toegankelijkheid en kostprijs.

### 5-Assige Toegankelijkheid (`accessibility.py`)
- Endpoint: `POST /api/jobs/{id}/accessibility` (en `GET`).
- Analyseert alle B-Rep-vlaknormalen en een gereedschapshouder-kegel tegen omringende geometrie.
- Berekent per opspanrichting de exacte **indexeerhoeken `(A, C)`** en de bijbehorende **Heidenhain `PLANE SPATIAL SPA... SPB... SPC...`** oriëntatie.
- Detecteert **houderbotsingen** (`OK` / `WARNING` / `ERROR`) en markeert vlakken die **5-as simultaan** vereisen.
- De uitkomst wordt direct als kleur-overlay over het 3D-model gelegd (`Accessibility5AxPanel.tsx`).

### Multi-Setup Linked Fusion 85%-Handoff
- Endpoint: `POST /api/jobs/{id}/multi-setup/plan` → `POST /api/jobs/{id}/multi-setup/send-to-fusion`.
- Bouwt een gekoppeld meer-opspanningenplan (**Op 1, Op 2, ..., Op N**):
  - **Op 1:** Uit ruw staf-/plaatmateriaal op machineklem of nulpuntsysteem.
  - **Op 2+:** Gebruikt **Fusion `From Preceding Setup`** zodat restmateriaal van Op 1 automatisch doorloopt, en koppelt desgewenst gegenereerde **`softjaws.step`** (zachte bekken) als opspanfixture.
- **Harde veiligheidsgate (`READY_FOR_CAM_REVIEW`):**
  - Zodra een multi-setup plan **5-as simultane bewerkingen** of een **`ERROR` houderbotsing** bevat, mag de handoff **niet** automatisch naar NC post-processen. De status wordt vergrendeld op `READY_FOR_CAM_REVIEW` en Fusion levert een open `.f3d` ter beoordeling door de CAM-programmeur.
  - Vrijgave vereist expliciete goedkeuring via `POST /api/jobs/{id}/multi-setup/{handoff_id}/approve` (knop in `MultiSetupHandoffCard.tsx`).

### Multi-Machine Calculatie v2 (`quoting_v2.py`)
- Endpoints: `GET /api/quoting-rates-v2`, `POST /api/jobs/{id}/quote-v2`, `GET /api/jobs/{id}/quote-v2`.
- Configuratie in `data/config/quoting_rates_v2.json` met machine-specifieke uurtarieven, omsteltijden en minimale marges voor:
  - **3-as verticaal** (`3ax`),
  - **5-as 3+2 geïndexeerd** (`5ax_3plus2`),
  - **5-as simultaan** (`5ax_sim`),
  - **Turn-Mill** (`turn_mill`).
- Vergelijkt automatisch alle geschikte machinetypes (incl. staffelprijzen per aantal) en markeert de gunstigste optie in `QuoteV2Panel.tsx`.
- **Automatische upgrade naar `cam_verified`:** Zodra er een echte CAM-cyclustijd bekend is (uit Tier 2 FreeCAD of Tier 3 Fusion), schakelt de offerte automatisch over van geometrische schatting naar `cam_verified` en vloeit de geactualiseerde kostprijs direct door naar de ERP-exports (`JSON`/`CSV`/`XML`).
