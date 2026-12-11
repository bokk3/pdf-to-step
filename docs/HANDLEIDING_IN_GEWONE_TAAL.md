# Chamfer uitgelegd in gewone mensentaal

Geen dikke programmeertaal, gewoon helder uitgelegd wat jouw hele CNC-platform kan en waar je waarvoor moet zijn.

---

## Wat doet dit programma eigenlijk?

Stel: je krijgt een **2D-tekening (PDF)**, een **klant-3D-model (STEP)**, een **handschets op papier**, of je wilt zelf snel een **flens, as, velg of waaier** ontwerpen. Normaal kost het een hoop klikwerk om dat om te zetten naar een strak 3D-bestand, een werkplaatstekening, een kostprijsberekening, een CNC-programma én een meetformulier.

**Chamfer doet die hele keten op één plek op je eigen laptop:**

1. **Inlezen of ontwerpen** → direct een exact, glad 3D-bestand (`STEP`) dat elke CNC- en CAM-software snapt.
2. **Controleren op fouten** → kan jouw frees daar überhaupt wel bij? Zijn de wanden niet te dun? Welk stuk ruw materiaal heb je nodig?
3. **Werkplaatspapier & 3D-kleuren** → een nette ISO-tekening, een 1-pagina opspanblad met QR-code, en kleurcodes op het 3D-model (blauw = schroefdraad, rood = strakke passing, groen = je `G54`-nulpunt).
4. **CNC-programma maken** → direct een basisprogramma, of automatisch via **FreeCAD** of **Autodesk Fusion 360** volgens een vaste 7-staps werkplaatsstandaard.
5. **Meten, offreren & op afstand openen** → maten aftikken op een tablet, prijzen vergelijken tussen machines, en alles zelfs veilig openen vanaf school op **`https://cad.example.com`**.

---

## 1. Hoe begin je een nieuw onderdeel? (6 makkelijke routes)

Je hoeft niet altijd met een PDF te beginnen — kies gewoon wat je voor je hebt:

- **Klant-PDF of screenshot uploaden (sleep of `Ctrl+V`):** Sleep een PDF of screenshot (`.png`/`.jpg`/`.webp`) naar het hoofdscherm — of maak een schermafbeelding met `Win+Shift+S` en druk direct op **`Ctrl+V`**. In de standaardstand **Auto** herkent het systeem vanzelf of het een screenshot is (dan wordt die verliesvrij als PDF-tekening gelezen) of een geprint A4-schetssjabloon; je kunt ook handmatig schakelen naar **Afbeelding als PDF** of **A4-Schets**. Zie je na het inlezen iets kleins? Pas het getal aan en klik op **Herbereken STEP** — binnen 1 seconde herbouwd, zonder AI.
- **Een dik pak tekeningen tegelijk (`/batches`):** Sleep één grote offerte-PDF met meerdere pagina's erin; het systeem knipt die netjes per onderdeel op en maakt één ZIP-map met alle 3D-modellen en tekeningen.
- **STEP + PDF samen ("Dual-Input"):** Stuurt een klant al een complex 3D-bestand mee? Dan blijft dat 3D-model 100% origineel. Je klikt in 3D op de vlakken om toleranties en schroefdraad uit de PDF eraan vast te plakken.
- **Draaiwerk & draai-freeswerk ("Turn-Mill"):** Voor assen, bussen en naven. Je tekent of importeert de doorsnede en krijgt direct een rond 3D-model én een veilig ISO-draaiprogramma (waarbij het maximum toerental `G50` verplicht vóór constante snijsnelheid `G96` staat, zodat je klauwplaat nooit op hol slaat).
- **Kant-en-klare 3D-productfamilies (`/families`):** Kies een **Precisie Flensnaaf**, **Monoblock Wiel** of **Open Waaier**, vul de hoofdmaten in en je hebt in één klik een foutloos 3D-model — plus optioneel een snelle **sterkte-voorcontrole (FEM)** die met kleurtjes laat zien waar de grootste spanning zit.
- **Zelf snel schetsen of een papierschets fotograferen:** Gebruik het ingebouwde **2D-schetsbord**, kies een **Sjabloon** (`/templates`), of print het A4-schetsblad en maak er een foto van met je telefoon.

---

## 2. Van 3D-model naar CNC-programma (in 3 versnellingen)

Op elk onderdeel vind je het **CAM-paneel** met drie niveaus — van razendsnel naar maximaal uitgebreid:

| Niveau | Wat is het? | Wanneer handig? |
|---|---|---|
| **1. Basis-skelet** | Maakt direct een Heidenhain (`.h`) of ISO (`.nc`) programma met standaard boor-, tap- en kamercycli. | Simpele platen, gatenpatronen, direct een net basisprogramma zonder extra software. |
| **2. FreeCAD (volautomatisch)** | Draait stil op de achtergrond op je laptop (**FreeCAD 1.1.4**) en berekent echte freesbanen. | Als je snel echte gereedschapspaden wilt zonder zelf Fusion open te klikken. |
| **3. Autodesk Fusion 360 Bridge** | Praat rechtstreeks met jouw openstaande Fusion 360: laadt het gekleurde model in, past jouw sjablonen toe en zet het kant-en-klaar neer. | Complex werk, meerdere opspanningen (inclusief zachte bekken voor Op 2) en 3+2 / 5-assig werk. |

### De 7-Staps Werkplaatsstandaard (`7-Staps CAM SOP`)
In plaats van losse rommelige bewerkingen werkt de **7-Staps CAM SOP** altijd netjes in dezelfde vaste volgorde (met eigen recepten voor **Aluminium** en **Staal**):

1. **Vlakfrezen** (bovenkant schoon op `Z0`)
2. **Ruwen** (snel materiaal weghalen, maar altijd met overmaat voor de nafrees!)
3. **Nafrezen** (wanden en bodems strak op eindmaat)
4. **Centerboren** (zodat boren niet weglopen)
5. **Boren met spaanbreken** (automatisch de juiste kernboor bij tapgaten!)
6. **Synchroon tappen** (voeding wiskundig vergrendeld op `toerental × spoed` — nooit meer een gebroken tap door een typefout)
7. **Afbramen** (scherpe randen netjes breken)

> **Veiligheid voorop:** Elk CNC-programma krijgt bovenaan een duidelijke waarschuwing dat je nulpunt, opspanning en gereedschapslengte altijd even controleert vóór je op de groene knop drukt. En bij 5-assig simultaan werk of een mogelijke houderbotsing zet het systeem de boel bewust op pauze (**`READY_FOR_CAM_REVIEW`**) zodat jij eerst even meekijkt in Fusion.

### Nieuw: het programma controleert zichzelf
Elk Fusion-programma wordt na afloop door de server "nagefreesd" op een virtueel blok en vergeleken met het
3D-model. Bovenaan het NC-programma lees je dan bijvoorbeeld *"NC-controle: geen insnijdingen, ijlgangen door
materiaal of restmateriaal"* — of precies waar het misloopt (welke bewerking, welke X/Y). Simuleer op de machine
toch altijd zelf nog even.

### Nieuw: ingewikkelde 3D-delen (motorblok, cilinderkop)
Laad een STEP-bestand op en stuur het via **meerdere opspanningen** naar Fusion. Je krijgt een `.f3d` met twee
opspanningen voor de 5-asser: eerst in de bankschroef (boven en alle zijkanten, ook schuine vlakken en schuine
gaten), daarna omgedraaid. Alle freesbanen staan erin; jij simuleert in Fusion en post daar het NC-programma.

---

## 3. Op de werkvloer, meten & kosten berekenen

- **Op de tablet aan de machine (`/kiosk`):** Grote knoppen, lijst met actuele opdrachten en een **QR-scanner** via de camera. Scan de QR op het opspanblad en je ziet het 3D-onderdeel op je scherm: tik een vlak aan en je ziet meteen de maat, tolerantie en welk gereedschap erbij hoort.
- **Kwaliteitscontrole zonder tabelboekje (`/jobs/<id>/qc`):** Het systeem rekent ISO-passingen (zoals `Ø20 H7` of `g6`) exact voor je uit. Tik tijdens het meten je gemeten waarde in → direct groen (**OK**), oranje (**op het randje**) of rood (**afkeur**), en aan het einde één knop voor een net **PDF-meetrapport**.
- **Slimme prijzen & ERP:** Vergelijk automatisch wat een onderdeel kost op een 3-asser, 5-asser of draai-freesbank. Zodra CAM de echte looptijd heeft uitgerekend, wordt de offerte vanzelf bijgewerkt met de echte machinetijd en kun je alles met één klik exporteren naar Excel/CSV/XML.
- **Alles op één plek instellen (`/settings/machines`, `/settings/printers` & `/tools`):** Merkoafhankelijk — stel zelf je CNC-machines (GRBL, LinuxCNC, ISO/Fanuc, Heidenhain), je 3D-printers (Generic, Voron/Klipper, Bambu, Prusa, Creality…), je filamenten, opspanklauwen en gereedschappen in.
- **Verspanen én 3D-printen in één platform:** Schakel bovenaan elke job in één klik tussen **`Verspanen`** en **`3D-Printen`** — of sleep direct een `.stl` / `.3mf` naar binnen. Je krijgt overhang-kleuren op het 3D-model, automatische beste printstand, universele `.3mf`/`.stl` bestanden (voor OrcaSlicer, PrusaSlicer, Cura…), directe upload via Moonraker/OctoPrint/PrusaLink en een prijsvergelijking tussen 3D-printen en CNC-frezen (zie [Additief & Substractief Gids](PRINTING_WORKFLOW_GUIDE.md)).

---

## 4. Veilig werken vanaf school of onderweg

Je hoeft je zware laptop met Open CASCADE, FreeCAD en Fusion 360 niet mee te sjouwen. Laat hem thuis aan de lader staan en open vanuit elke browser:

**`https://cad.example.com`**

Je logt in met je wachtwoord én je 6-cijferige **Proton Authenticator**-code. Meer uitleg (ook over wat je doet als er iets hapert) staat in de aparte gids: **[Veilig werken vanaf school of onderweg](CLOUDFLARE_REMOTE_ACCESS.md)**.
