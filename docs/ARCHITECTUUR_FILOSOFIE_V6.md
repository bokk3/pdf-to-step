# Architectuurfilosofie — Van 2D-Tekening naar de Volledige Werktuigbouwkundige Werkelijkheid

> **Doel van dit document:** Een richtinggevend kompas voor alle toekomstige ontwikkelaars en AI-agents die aan **Chamfer** (voorheen PDF → STEP, v6.0+) werken.
> Lees dit document vóórdat je een nieuw feature-type, een schema-uitbreiding, een CAM-operatie of een UI-formulier toevoegt.

> **Scope (november 2026):** de primaire acceptatietest is dat **de schooloefeningen correct en volledig afgewerkt worden tot een
> machineklaar CAM-product**: tekening (PDF / foto / schets) → juiste PartSpec → STEP + ISO-tekening → opspanplan → 7-staps
> CAM-SOP → NC-skelet dat in de simulator draait. Elke nieuwe versie bewijst eerst dat dit pad nog sluit. Op termijn komt
> **AI-ondersteuning voor ingewikkeldere stukken**, maar altijd via Beginsel 7: de AI leest en stelt voor, deterministische
> code bouwt.

---

## 1. De Kernvraag: Hoe vang je een oneindige werkplaats in een helder systeem?

In de metaalbewerking bestaat geen eindige lijst van vormen. Naast gaten, verzinkingen en kamers kom je in de echte werkplaats altijd opnieuw variaties tegen:

- **Uitsparingen & holtes:** doorgaande/blinde gaten, paspenboringen (soms met ontluchtingskanaal), counterbores, countersinks, getrapte kamers met eilanden, tapse wanden.
- **Groeven & profielen:** spiebanen (`DIN 6885`), T-gleuven (`DIN 650`), zwaluwstaartgleuven, smeergroeven, O-ring-groeven, Seegerring-groeven (`DIN 471`/`472`), uitloopgroeven en vrijsteken (`DIN 509` / `DIN 76`).
- **Randen, vlakken & nabewerkingen:** afschuiningen (`chamfer`), afrondingen (`fillet`), borsten/trappen (`step`/`shoulder`), vlakslijpen, rondslijpen, honen, leppen, graveren, harden en anodiseren.
- **Specifieke 3D- & normvormen:** evolvente tandwielen, `DIN 5480` splines, schroefvormen, matrijs-caviteiten, vrije 3D-oppervlakken, scherpe snijkanten (messen/beitels) en draadvonkvormen (EDM) met haarscherpe binnenhoeken (`R0`).

### De valkuil van "Feature-Explosie"
De grootste verleiding voor een software-agent is om voor elke nieuwe werkplaatsvorm een eigen `Feature`-klasse, een eigen compiler-tak, een eigen AI-promptregel en een eigen formulier toe te voegen.

Dat loopt binnen 3 releases vast:
1. **Het schema explodeert** tot 40+ overlappende types die elkaar tegenspreken.
2. **De Vision-AI verdrinkt** in keuzes en kiest vaker het verkeerde type.
3. **CAM, DFM, QC en tekening-export breken** omdat nieuwe types vergeten worden in downstream-modules.
4. **De operator raakt verdwaald** in onlogische formulieren die zijn gebouwd rond de interne wiskunde van de CAD-kernel in plaats van rond hoe een tekening bemaat is.

### Ons leidende principe
> **Houd de wiskundige kern klein, canoniek en waterdicht — en bouw rijke, menselijke taal aan de randen (invoer, normen, bewerkingsintentie en DFM).**

---

## 2. De Zeven Grondbeginselen

### Beginsel 1 — Scheid *Geometrie*, *Bematingstaal* en *Fabricage-intentie*
Dit is het belangrijkste architecturale inzicht van het hele platform:

| Dimensie | Vraag die het beantwoordt | Waar hoort het thuis? | Voorbeeld |
|---|---|---|---|
| **Geometrie** (B-Rep) | *Welke exacte 3D-vorm bestaat in de ruimte?* | `PartSpec` + `build123d` / OCCT | Een sleuf met twee eindboog-middelpunten `(start, end)` en breedte `W`. |
| **Bematingstaal** (Mens & Tekening) | *Hoe geeft de tekening of operator de maten op?* | Spec Editor (UI-vertalers) + Vision-extractieregels | Middelpunt `(20, 60)`, hoek `-60°`, **totaallengte `35`** (of H.o.H. `19`), of normkeuze `DIN 6885 as Ø25`. |
| **Fabricage-intentie** (Proces / PMI) | *Welke bewerking, nauwkeurigheid of nabehandeling is vereist?* | XCAF-vlakattributen, DFM, CAM/SOP, QC & Calculatie | *Vlakslijpen* (`Ra 0.2`, `// 0.005`, `+0.25 mm` slijpovermaat), *synchroon tappen*, *draadvonken*. |

**Regel voor agents:** Stop géén bemating-varianten in aparte CAD-feature-types en maak géén aparte 3D-geometrie voor processtappen die de nominale vorm niet veranderen.

---

### Beginsel 2 — De 5-Lagen Beslisboom, Laag 0 t/m 4 (Waar hoort iets nieuws thuis?)
Elke nieuwe werktuigbouwkundige behoefte valt in precies **één van vijf lagen (Laag 0 t/m 4)**. Kies altijd de laagste, eenvoudigste laag die de werkelijkheid eerlijk afdekt:

```text
  Nieuwe werktuigbouwkundige vorm of eis
        │
        ├── Verandert het de nominale 3D-vorm NIET (bv. vlakslijpen, honen, harden, Ra, GD&T)?
        │     └──► LAAG 0 · Proces- & Vlakattributen (PMI / XCAF / CAM-overmaat / QC)
        │
        ├── Is het een standaard 2.5D of Turn-Mill basisbewerking (gat, kamer, sleuf, borst, draaiprofiel)?
        │     └──► LAAG 1 · Canonieke PartSpec-primitief + Slimme UI-bematingvertaler
        │
        ├── Is het een groef of randprofiel langs een pad (T-gleuf, zwaluwstaart, spiebaan, O-ring, smeergroef, vrijsteek)?
        │     └──► LAAG 2 · Generieke ProfileGroove (2D-doorsnede × pad: revolve voor gesloten rotatiegroeven,
        │                 anders sweep) + DIN-presets
        │
        ├── Is het een wiskundig gespecialiseerde normvorm (tandwiel, DIN 5480 spline, waaier, velg, flensnaaf)?
        │     └──► LAAG 3 · Parametrische Productfamilie (Zero-AI-CAD + Invariants First)
        │
        └── Is het een vrije 3D-vorm, matrijs-caviteit, gietstuk of complexe snijkant?
              └──► LAAG 4 · STEP+PDF Dual-Input (klant-STEP 100% intact + Face Binder + 3D-DFM + 5-as)
```

---

### Beginsel 3 — *Bewerking ≠ Geometrie* (Het Vlakslijpen-inzicht)
Een gevlakt en geslepen blok staal ziet er in 3D precies hetzelfde uit als een grof gefreesd blok. Toch verandert de eis **"vlakslijpen `Ra 0.2`, parallel `0.005`"** de hele werkplaatsketen:

1. **In STEP / 3D-viewer (XCAF):** Het vlak krijgt een eigen proceskleur (herkenbaar voor programmeur én operator).
2. **In CAM / 7-Staps SOP:** Het freesprogramma mag dit vlak **niet** op eindmaat afwerken, maar laat automatisch **slijpovermaat** (bv. `+0.25 mm`) staan.
3. **In Calculatie v2 & ERP:** Er komt automatisch een extra processtap (*vlakslijpen* met eigen uurtarief en omsteltijd) bij.
4. **In EN ISO 286 / QC:** Het meetplan voegt automatisch een meetpunt voor vlakheid/paralleliteit en oppervlakteruwheid toe.

Hetzelfde geldt voor **honen, leppen, harden (HRC), anodiseren (laagdikte!) en laser-/freesgraveren**. Modelleer deze altijd als **vlak- of onderdeel-procesattributen**, nooit als losse CAD-hacks.

**Face-binding contract (verplicht voor elk Laag-0 attribuut).** Een procesattribuut zonder eenduidig doelvlak is onbruikbaar
voor CAM. Elk attribuut draagt precies één binding:

| Binding | Betekenis |
|---|---|
| `target: "top_face"` / `"bottom_face"` | stockvlak (volgens de frames van `schemas/frames.py`) |
| `target: "feature:<id>:floor"` / `"feature:<id>:wall"` | bodem of wanden van één feature |
| `face_indices: [..]` | Dual-Input (Laag 4): B-Rep-vlakindices uit de Face Binder |

Zo weet de 7-staps CAM-SOP exact waar slijpovermaat (`+0.25 mm`) moet blijven staan, kleurt XCAF exact het juiste vlak, en
krijgt QC exact één meetpunt.

**Warmtebehandeling is altijd een 2-staps routing**, nooit een vlakkleur: `zacht voorbewerken met overmaat → harden →
nabewerken (slijpen / EDM / hardfrezen)`. Het opspanplan, de SOP en de calculatie tonen beide stappen expliciet.

---

### Beginsel 4 — Eén Generieke `ProfileGroove` Verslaat Tien Losse Groef-Types
Kijk naar de lijst met groeven uit de werkplaats:
- T-gleuf (`DIN 650`)
- Zwaluwstaartgleuf (45° / 60°)
- Spiebaan (`DIN 6885`)
- Smeergroef (recht, kruis/X, spiraal, halfrond of V-vorm)
- O-ring-groef (rechthoekig of zwaluwstaart)
- Seegerring-groef (`DIN 471`/`472`)
- Vrijsteek / uitloopgroef (`DIN 509` / `DIN 76`)

Wiskundig zijn ze **allemaal identiek**:
> **Een 2D-doorsnedeprofiel** (`section_type` + parameters) **gesleept langs een pad** (`line`, `arc`, `circle`, `polyline`, `helix`).

**OCCT-robuustheid (verplicht):**
- **Gesloten circulaire / rotatiegroeven** (`DIN 471/472`, `DIN 509/76`, O-ring op draaiwerk) worden intern via `revolve()` van
  de doorsnede gebouwd, niet via `sweep()` langs een cirkel: dat vermijdt de bekende naad-crashes van OCCT.
- **`sweep()`-doorsneden steken altijd `+0.5 mm` boven het startvlak uit** (*proud top extension*) en gebruiken een vaste
  referentievector (`is_frenet=False`): geen coplanaire boolean-fouten, geen twist langs het pad.
- **DFM in-/uitloopcheck voor ondersneden groeven:** een T-gleuf (`DIN 650`) of zwaluwstaart moet uitkomen aan een open rand of
  aan een startgat `>= D_frees`; anders is het een DFM-`ERROR` met het voorstel waar het startgat moet komen.

Door dit als **één enkele generieke `profile_groove`-primitief** te implementeren (met kant-en-klare DIN-voorinstellingen in de UI):
- blijft de `build123d`-compiler klein (één betrouwbare `sweep()`),
- kan DFM automatisch ondersnijdingen (*undercuts*) herkennen (T-gleuf / zwaluwstaart → vereist voorfrees-sleuf + speciaalfrees),
- en breid je het systeem uit met nieuwe normgroeven door enkel een **preset-tabel** toe te voegen, niet door de compiler open te breken.

---

### Beginsel 5 — De Operator Denkt in Tekeningen & Normen, Niet in Sinus en Cosinus
De echte praktijktest uit `Oefening 12` (de 60°-sleuf) leerde ons een gouden UX-les:
- De tekening gaf: *middelpunt `(20, 60)`, hoek `60°`, breedte `16`, totaallengte `35`*.
- De oude Spec Editor toonde alleen: `start_x, start_y, end_x, end_y`.
- Als een vakman een rekenmachine moet pakken om een maat uit een tekening in te voeren, **is de interface nog niet af**.

**Standaard voor elke editor-uitbreiding:**
- Laat de operator kiezen uit de gangbare bemating-stijlen van de tekening (zoals bij de nieuwe Sleuf-editor: *Middelpunt + Hoek*, *Start + Hoek*, *Start + Eind*, met *H.o.H.* en *Totaallengte* live naast elkaar én een visueel stand-icoontje).
- Bied norm-presets waar normen leidend zijn (`DIN 6885` spiebaan op basis van asdiameter, `DIN 650` T-gleuf op basis van boutmaat `M8`/`M10`/`M12`, `ISO` metrische draad + kernboor).
- Behoud de canonieke opslag in `PartSpec` zodat bestaande jobs, CAM, NC-generatoren en testen 100% blijven werken.
- **Round-trip van de bematingstaal:** elke feature mag een optioneel, niet-geometrisch veld `ui_dimension_mode` dragen (bv.
  `center_angle_total` voor de 60°-sleuf). De Spec Editor heropent de feature in dezelfde bemating, en de EN ISO 2D-tekening
  bemaat ze opnieuw zo (middelpunt, hoek, totaallengte) i.p.v. afgeronde start/eind-coördinaten. De compiler negeert het veld.

---

### Beginsel 6 — Eerlijke Maakbaarheid (DFM als Vakman, Niet als Foutmelding)
Een geavanceerd CNC-platform zegt bij een lastige vorm niet domweg *"ONGELDIG"*, maar herkent **welk productieproces** nodig is:

| Geometrisch signaal | Vakman-advies in DFM & Calculatie |
|---|---|
| Binnenhoek `R = 0` (of `R < kleinste frees`) in metaal | *Niet freesbaar met vingerfrees → vereist **draadvonken (EDM)**, **brootsen** of **vrijloop-dogbone**.* |
| Ondersnijding (`T-gleuf`, `zwaluwstaart`, interne groef) | *Vereist voorbewerking (sleuffrees) + **T-frees / zwaluwstaartfrees** of speciaal steekgereedschap.* |
| `Ra ≤ 0.4` of vorm-/plaatstolerantie `≤ 0.01 mm` | *Buiten standaard freestolerantie → markeer als **vlakslijpen / rondslijpen / honen** + slijpovermaat.* |
| Dunne wand / diepe kamer (`L/D > 5`) | *Trillingsrisico → kies lange-bereik gereedschap, aangepaste snedediepte of 5-as aanstelling.* |
| Complexe 3D-vrije vorm (matrijs, organisch, snijkant) | *Trigger **Complexity Gatekeeper (`awaiting_step`)** → vraag klant-STEP voor Dual-Input i.p.v. 2D-gokwerk.* |

---

### Beginsel 7 — AI Interpreteert; Deterministische Wiskunde Bouwt en Bewaakt Veiligheid
AI (Vision LLM) is onmisbaar om rommelige klant-PDF's, scans en screenshots te lezen — maar **AI is nooit de eindautoriteit** voor geometrie, CNC-code of veiligheid:

1. **AI mag lezen, voorstellen en twijfels uitspreken** (`confidence`, `ambiguities`, maatlijnen traceren zoals *eindigt de maatlijn op het hartkruisje of op de buitenste boog?*).
2. **Deterministische code bouwt de geometrie** (`build123d` / OCCT, exacte B-Rep, binnen ~1 seconde herhaalbaar via `PATCH /spec` zonder AI).
3. **Harde veiligheidsgordels mogen nooit door een nieuwe feature omzeild worden:**
   - Synchroon tappen altijd wiskundig vergrendeld op `F = S × spoed` (v5.5).
   - Draaien altijd `RADIUS` in CAD → `DIAMETER (2×r)` in NC, met verplichte `G50 Smax` vóór elke `G96` (v4.5).
   - Ruwen altijd met positieve overmaat (`stock_to_leave > 0`) als er een nabewerking of slijpbewerking volgt.
   - 5-as simultaan of `ERROR`-houderbotsing vergrendelt altijd op `READY_FOR_CAM_REVIEW` (v4.8).
   - Elk NC-bestand opent met de verplichte werkplaats-veiligheidsheader, en elke FEM-uitvoer draagt de niet-certificeringsdisclaimer (v5.0).
4. **Een nabewerking mag nooit het onderdeel breken:** per-feature chamfers / fillets draaien als geïsoleerde best-effort stap
   (`try/except` + veilige maximale grootte t.o.v. de aangrenzende wanden). Mislukt er één, dan wordt die feature-rand
   overgeslagen met een DFM-waarschuwing; de STEP-export van het onderdeel gaat altijd door.

---

### Beginsel 8 — De Interface Toont Wat Deze Job Nodig Heeft (Feature-explosie in de UI)
Feature-explosie dreigt niet alleen in het schema maar ook op het scherm: een jobpagina met twintig panelen onder elkaar is
even onbruikbaar als een schema met veertig types. Regels:
- De jobpagina volgt de **werkvolgorde** (1 Tekening & 3D · 2 PartSpec · 3 CAM & NC · 4 QC & offerte), elk tabblad past op één scherm.
- Een paneel verschijnt alleen als het **relevant is voor het type en de route van deze job** (geen draaipanelen bij een plaat,
  5-assige analyse ingeklapt onder "Geavanceerd").
- De kop toont maximaal vijf dagelijkse acties; al de rest zit in één menu "Acties".
- Een nieuwe functie krijgt eerst een plaats in deze structuur; een nieuw los paneel bovenaan de pagina is nooit het antwoord.

---

## 3. Volledige Mapping: Werkplaatsvormen → Architectuurlaag

> **"Volledig" betekent hier: gebouwd en getest op synthetische onderdelen.** Pas wanneer een vorm in een echte schooloefening
> van tekening tot gesimuleerde NC is meegegaan, telt hij als *geverifieerd op een echt onderdeel*. Houd die lijst bij in
> `ROADMAP.md`.

| Werkplaatsfeature | Juiste laag | Status vandaag (v5.5) | Wat nodig is voor volledige dekking |
|---|---|---|---|
| Gaten, blinde/doorgaande boringen, draad, `H7`-passingen | Laag 1 (`hole`) | **Volledig** | Ontluchtingskanaal / Helicoil-preset als optie |
| Counterbore & Countersink | Laag 1 (`hole`) | **Volledig** | DIN 74 / ISO 4762 boutkop-presets in editor |
| Kamers (`pocket_rect`, `pocket_circle`, `pocket_polygon`) | Laag 1 | **Volledig** | Hoekpunt-invoer (`Xmin,Ymin`), getrapte kamers / eilanden, tapse wanden |
| Sleuven (recht & geroteerd) | Laag 1 (`slot`) | **Volledig (incl. nieuwe editor)** | Cirkelvormige/boogsleuf (*arc slot*) als optionele uitbreiding |
| Borst / Trap (`step_cut`) & schuine vlakken (`3+2`) | Laag 1 | **Volledig** | Directe keuze voor 1-zijdige / meerzijdige overgangsradius |
| Buitenrand-chamfers & fillets | Laag 1 (`edge_treatments`) | **Volledig** | **Per-feature randbewerking** (chamfer/fillet op bovenrand van specifiek gat of kamer), altijd best-effort (Beginsel 7.4) |
| Spiebaan (`DIN 6885`) | Laag 2 (`profile_groove` / preset) | Deels (Turn-Mill & Flensnaaf) | Eerste-klas 2.5D frees-feature met DIN 6885-tabel |
| T-gleuf (`DIN 650`), Zwaluwstaart, O-ring, Seegerring (`DIN 471/472`), Smeergroef, Vrijsteek (`DIN 509`/`76`) | **Laag 2 (`profile_groove`)** | Nog niet als 2.5D-primitief | Eén generieke `sweep`-primitief + normpresets + DFM undercut-check |
| Vlakslijpen, rondslijpen, honen, harden, anodiseren, graveren | **Laag 0 (PMI / Procesattributen)** | Basis (`Ra`/GD&T + XCAF) | Expliciete `process_finish` per vlak → automatische CAM-overmaat + Calculatie v2 + QC |
| Draadvonken (EDM) / brootsen (scherpe binnenhoeken `R0`) | Laag 0 + DFM-procesherkenning | Basis (`R_min` waarschuwing) | Proces-classificatie *"EDM / brootsen vereist"* + calculatieregel |
| Flensnaaf, Monoblock Wiel, Open Waaier | **Laag 3 (Productfamilies)** | **Volledig (`/families`)** | — |
| Evolvente tandwielen & `DIN 5480` splines | **Laag 3 (Productfamilies)** | Nog niet | Nieuwe deterministische familie (`involute_gear` / `din_spline`, Zero-AI-CAD) |
| Matrijsvormen, caviteiten, organische 3D, complexe snijkanten | **Laag 4 (STEP+PDF Dual-Input)** | **Volledig (v4.0 + v4.8)** | Face Binder koppelen aan Laag 0 procesattributen (bv. polijsten/slijpen/EDM per vlak) |

---

## 4. Checklist voor Morgen (Voor Elke Agent die een Feature Bouwt)

Beantwoord deze **6 vragen** voordat je een enkele regel code schrijft:

1. **Welke laag is het?** *(Laag 0 PMI · Laag 1 Basisprimitief · Laag 2 `ProfileGroove` · Laag 3 Productfamilie · Laag 4 Dual-Input?)* Maak nooit een nieuw feature-type als een UI-vertaler, preset of `ProfileGroove` het schoner oplost.
2. **Blijven oude jobs 100% werken?** Elk nieuw veld in `PartSpec` moet optioneel zijn met een veilige standaardwaarde; bestaande `v1.0`/`v2.0`/`v3.0` jobs moeten ongewijzigd laden en compileren.
3. **Hoe bemaat een mens dit op een echte tekening?** Ontwerp de Spec Editor vanuit de tekening (inclusief norm-presets en visuele richting/samenvatting), niet vanuit de interne velden van Open CASCADE.
4. **Wat moet de Vision-AI precies zien?** Schrijf een korte, concrete visuele regel voor `deepseek_client.py` (waarop moet de AI letten om fouten zoals H.o.H. vs. totaallengte te vermijden?).
5. **Wat is de impact op de rest van de keten?** Check altijd **DFM** (gereedschap/undercut/proceskeuze), **XCAF-kleuren**, **CAM / 7-Staps SOP** (overmaat & veiligheidsregels), **Calculatie v2** en **EN ISO 286 QC**.
6. **Is het getest op echte geometrie?** Schrijf minimaal één deterministische `build123d` + B-Rep/volume/watertightness-test en één API/UI-validatietest.

---

## 5. Bouwvolgorde voor v6.0 (afhankelijkheden eerst)

Laag 0 komt eerst: de face-binding is de fundering waarop slijpovermaat, per-feature randen en QC-meetpunten rusten.

1. **v6.0a — Laag-0 PMI / procesattributen + robuuste randen + bematingstaal:**
   `vlakslijpen` / `harden` (2-staps routing) / `EDM` / `graveren` met het face-binding contract (Beginsel 3) → slijpovermaat in
   de 7-staps SOP, procesregel in Calculatie v2, meeteis in QC. Per-feature chamfers / fillets als best-effort nabewerking
   (Beginsel 7.4). `ui_dimension_mode` behouden in editor en ISO-tekening (Beginsel 5).
2. **v6.0b — Generieke `ProfileGroove`:** `revolve` / `sweep`-routing met proud top extension en `is_frenet=False`,
   presets `DIN 650` T-gleuf, `DIN 6885` spiebaan, O-ring / Seegerring, smeergroef; DFM in-/uitloopcheck voor ondersnijdingen.
3. **v6.0c — Productfamilie `involute_gear_spline`:** exacte B-spline evolvente (geen cirkelboog-benadering), naaf / boring +
   spiebaan, verplichte `DIN 5480` meetrolmaat (`M_dk` / `M_di`) en tandwijdte `W_k` in de v3.0 QC.
4. **v6.5 (later spoor) — Closed-loop shopfloor-optimalisatie:** werkelijke QC-metingen en machinetijden terugkoppelen naar
   de SOP-recepten en Calculatie v2.

## 6. Harde Invarianten (Nooit Breken)

1. **Zero-LLM CAD / CAM / NC:** de AI (`deepseek-flash`) doet alleen visuele extractie, callout-herkenning en parameter-intake
   met `confidence` en `ambiguities`; nooit G-code, Klartext, FreeCAD- / Fusion-scripts of familiegeometrie.
2. **NC-uitvoer:** elke tier draagt de header `DRAFT SIMULATOR SKELETON`; Heidenhain-vervolgregels na `~` binnen `CYCL DEF`
   krijgen nooit een eigen bloknummer; synchroon tappen altijd `F = S × spoed` (`CYCL DEF 207` / `M29 + G84`).
3. **Draaien:** `RevolveProfile` in RADIUS (`r_mm >= 0`), ISO-NC in DIAMETER (`X = 2·r`), `Z0` op het afgewerkte kopvlak,
   `G50 S<max>` direct vóór elke `G96`.
4. **FreeCAD / Fusion:** FreeCAD 1.1 via `FreeCADCmd -c "import freecad_cam_worker; freecad_cam_worker.run_from_env()"` met
   manifestcheck; Fusion-add-in met `daemon=True` polling + `fireCustomEvent` naar de UI-thread, zonder modale dialogen;
   5-as simultaan of een `ERROR`-houderbotsing blokkeert op `READY_FOR_CAM_REVIEW`.
5. **7-staps SOP:** omtrekfrezen op Op 1 stopt boven de klem (`max_perimeter_z = -(part_z - clamp_bite - safety)`);
   kamer nafrezen `D_finish <= 1.6 · R_corner` (of waarschuwing + 25 % voedingsreductie); chamferen `tip_offset >= 1.2 mm`
   met wandbotsingsfilter.
6. **Meten & FEM:** EN ISO 286 uit vaste tabellen (op de µm); elke FEM-uitvoer toont de niet-certificeringsdisclaimer.
7. **Schetsinvoer (ArUco):** `DICT_4X4_50`, EXIF-correctie, multi-scale detectie met ruime drempels, gedeelde ID-constanten
   tussen sjabloon en detector; 3 van de 4 markers volstaan, en zonder markers valt een foto terug op de gewone
   tekeningroute i.p.v. te blokkeren.
8. **Netwerk:** de server bindt uitsluitend op loopback (`127.0.0.1:8620`, een vaste poort naast de andere lokale diensten).
   Toegang van buiten loopt via `tailscale serve` (identiteit uit `Tailscale-User-Login`) of via de Cloudflare-bridge, die
   alleen HMAC-ondertekende verzoeken doorlaat na wachtwoord + TOTP. Persoonlijke setupgegevens (domein, tailnet-naam) staan
   nooit in git.
