---
title: Handleiding in gewone taal
description: Wat Chamfer doet en waar je waarvoor moet zijn — zonder vakjargon.
---

## Wat doet Chamfer eigenlijk?

Je krijgt een **2D-tekening (PDF)**, een **3D-model van een klant (STEP)**, een **handschets op papier**, of je wilt
zelf snel een **flens, as, velg of waaier** maken. Normaal kost het veel klikwerk om daar een strak 3D-bestand, een
werktekening, een prijs, een CNC-programma én een meetformulier van te maken.

**Chamfer doet die hele keten op één plek, op je eigen werkplek:**

1. **Inlezen of ontwerpen** → een exact 3D-bestand (`STEP`) dat elke CAD- en CAM-software begrijpt.
2. **Controleren** → kan de frees er wel bij? Zijn de wanden niet te dun? Welk ruw materiaal heb je nodig?
3. **Werkplaatspapier en kleuren** → een ISO-tekening, een opspanblad met QR-code en kleuren op het 3D-model
   (blauw = schroefdraad, rood = strakke passing, groen = je nulpunt).
4. **CNC-programma** → een basisprogramma, of automatisch via Fusion volgens een vaste werkplaatsstandaard van
   zeven stappen.
5. **Controleren, meten en offreren** → het programma wordt nagefreesd tegen het model, je tikt maten af op een
   tablet en vergelijkt prijzen tussen machines.

## 1. Een nieuw onderdeel beginnen

Begin met wat je voor je hebt:

- **PDF of screenshot.** Sleep een PDF of afbeelding naar de werkplek, of maak een schermafbeelding
  (`Win+Shift+S`) en druk op **`Ctrl+V`**. In de stand **Auto** herkent Chamfer zelf of het een tekening of een
  A4-schetsblad is. Zie je een klein verschil? Pas het getal aan en klik **Herbereken STEP** — binnen een seconde
  herbouwd, zonder AI.
- **Een pak tekeningen tegelijk.** Sleep één offerte-PDF met meerdere pagina's in **Batches**; Chamfer knipt hem op
  per onderdeel en geeft één ZIP terug.
- **STEP + PDF samen.** Stuurt de klant een 3D-model mee? Dan blijft dat model ongewijzigd. Je klikt in 3D op de
  vlakken om toleranties en schroefdraad uit de PDF eraan te koppelen.
- **Draaiwerk.** Voor assen, bussen en naven: teken of importeer de doorsnede en krijg een rond 3D-model en een
  veilig draaiprogramma (het maximumtoerental `G50` staat altijd vóór constante snijsnelheid `G96`).
- **Productfamilies.** Kies een **flensnaaf**, **monoblock-wiel** of **open waaier**, vul de hoofdmaten in en je hebt
  een foutloos 3D-model — met optioneel een sterkte-voorcontrole die in kleur toont waar de spanning zit.
- **Zelf schetsen.** Gebruik het **2D-schetsbord**, kies een **sjabloon**, of print het A4-schetsblad en fotografeer
  het met je telefoon.

## 2. Van model naar CNC-programma

Op elk onderdeel staat de **procesflow**: tekening → model → CAM → NC → controle. De volgende stap is altijd
gemarkeerd.

- **Basisprogramma:** meteen een Heidenhain- (`.h`) of ISO-programma (`.nc`) met standaard boor-, tap- en
  kamercycli. Handig voor platen en gatenpatronen.
- **Fusion:** Chamfer praat met jouw Fusion, laadt het gekleurde model, bouwt opspanning en bewerkingen en zet een
  `.f3d` klaar. Je volgt het **live**, bewerking per bewerking.

### De zeven vaste stappen

1. **Vlakfrezen** — bovenkant schoon op `Z0`
2. **Ruwen** — snel materiaal weg, altijd met overmaat voor de nafrees
3. **Nafrezen** — wanden en bodems op eindmaat
4. **Centerboren** — zodat boren niet weglopen
5. **Boren met spaanbreken** — automatisch de juiste kernboor bij tapgaten
6. **Synchroon tappen** — voeding vast op `toerental × spoed`
7. **Afbramen** — scherpe randen breken

:::caution[Veiligheid voorop]
Elk programma krijgt bovenaan een waarschuwing: controleer nulpunt, opspanning en gereedschapslengte vóór je start.
Bij 5-assig simultaan werk of een mogelijke houderbotsing pauzeert Chamfer bewust (`READY_FOR_CAM_REVIEW`) tot een
programmeur in Fusion heeft meegekeken.
:::

### Het programma controleert zichzelf

Na elke Fusion-run wordt het programma "nagefreesd" op een virtueel blok en vergeleken met het 3D-model. Bovenaan het
programma lees je bijvoorbeeld *"NC-controle: geen insnijdingen, ijlgangen door materiaal of restmateriaal"* — of
precies waar het misloopt (welke bewerking, welke X/Y). In de **TNC-weergave** speel je het programma af met
backplot, positie-uitlezing en bloklijst.

### Ingewikkelde 3D-delen

Een STEP van een gegoten of vrijgevormd onderdeel (een motorblok, een cilinderkop) stuur je via **meerdere
opspanningen** naar Fusion. Je krijgt een `.f3d` met twee opspanningen voor de 5-asser: eerst in de bankschroef,
daarna omgedraaid. Alle freesbanen staan erin; jij simuleert en post in Fusion.

## 3. Op de werkvloer

- **Kiosk aan de machine.** Grote knoppen, de lijst met opdrachten en een **QR-scanner**. Scan de QR op het
  opspanblad en je ziet het onderdeel in 3D; tik een vlak aan voor maat, tolerantie en gereedschap.
- **Meten zonder tabelboekje.** Chamfer rekent ISO-passingen (`Ø20 H7`, `g6`) exact uit. Tik je meetwaarde in →
  groen (**OK**), oranje (**op het randje**) of rood (**afkeur**), en maak met één knop een **PDF-meetrapport**.
- **Prijzen.** Vergelijk wat een onderdeel kost op een 3-asser, 5-asser of draai-freesbank. Kies het materiaal uit
  de materiaalkiezer; zodra de CAM de echte looptijd kent, wordt de offerte bijgewerkt.
- **Instellingen.** Machines, opspanklauwen, tarieven en gereedschappen beheer je in de browser; de
  gereedschapslijst gaat met één klik naar Fusion.
