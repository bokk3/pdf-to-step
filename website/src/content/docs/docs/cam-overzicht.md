---
title: CAM-overzicht
description: De drie CAM-niveaus van Chamfer en wanneer je welk gebruikt.
---

Chamfer heeft drie CAM-niveaus. De werkplek kiest automatisch het beste niveau dat op dat moment beschikbaar is, en
toont in de procesflow wat er gebeurt.

| Niveau | Wanneer | Nodig | Uitvoer |
|---|---|---|---|
| **1 · Basisprogramma** | platen, gatenpatronen, schroefdraad, snelle prijsindicatie | niets extra | Heidenhain `.h` of ISO `.nc` met standaardcycli |
| **2 · FreeCAD (headless)** | automatische 2,5D-banen zonder Fusion | FreeCAD 1.1+ | `.FCStd`, `.h`/`.nc`, banenvoorbeeld |
| **3 · Fusion** | het volledige pad: 7-staps SOP, meerdere opspanningen, 3+2, NC-controle | Autodesk Fusion + add-in | `.f3d`-project, `.h`/`.nc`, live voortgang |

## Niveau 1 — basisprogramma

De NC-generator vertaalt de PartSpec samen met je gereedschappen en machineprofiel zonder AI naar leesbare code:

- **Heidenhain TNC 640 / 620 Klartext:** `BEGIN PGM`, `BLK FORM`, `TOOL CALL`, cycli `200` (boren), `203`
  (universeel boren), `207` (synchroon tappen), `251`/`252` (rechthoekige en ronde kamer), afsluiting met `M30`.
- **ISO G-code:** `G21 G17 G40 G49 G80 G90`, `G54`, `T… M6`, `G81`/`G83`/`G84`, `M30`.

## Niveau 2 — FreeCAD

Chamfer start FreeCAD op de achtergrond, bouwt een job met aparte gereedschapscontrollers voor ruwen en nafrezen en
post naar Heidenhain of ISO. Het pad naar `FreeCADCmd.exe` wordt automatisch gevonden; afwijken kan met
`FREECAD_CMD`.

## Niveau 3 — Fusion

De [Fusion-add-in](/docs/fusion-add-in/) haalt taken op uit een lokale wachtrij, bouwt setups, ruwdeel en
bewerkingen in jouw Fusion, genereert de banen, post het programma en meldt elke stap terug. In de werkplek zie je
**Fusion live**: per bewerking het gereedschap, de status en de looptijd. Daarna volgt automatisch de
[NC-controle](/docs/nc-controle/).

## Machineprofielen

Freesmachines (besturing, toerentallen, ijlgang, werkbereik, post) en draaibanken beheer je onder
**Instellingen → Machineprofielen**. De offerte gebruikt dezelfde profielen.

## Veiligheidskop

Elk programma begint met een verplicht blok: *programma niet gevolgd in simulatie — controleer nulpunt, opspanning en
gereedschapslengte vóór vrijgave*, met opdracht-ID, revisie, machineprofiel, tijdstip en het resultaat van de
NC-controle.
