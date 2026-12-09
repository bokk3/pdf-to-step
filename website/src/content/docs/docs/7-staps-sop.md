---
title: 7-staps SOP
description: De vaste werkplaatsvolgorde, recepten per materiaal en de vier harde veiligheidsregels.
---

Elke freesopdracht wordt opgebouwd volgens een vaste, herhaalbare werkplaatsstandaard (*standard operating
procedure*) in plaats van losse bewerkingen.

## De volgorde

| Stap | Bewerking | Doel |
|---|---|---|
| **1** | `face_mill` | vlakfrezen van de bovenzijde op `Z0` |
| **2** | `rough_adaptive` | ruwen van contour en kamers met radiale/axiale snede en **overmaat** |
| **3** | `finish_contour` | nafrezen van wanden en bodems op eindmaat |
| **4** | `spot_drill` | centeren van alle boor- en tapgaten |
| **5** | `peck_drill` | boren met spaanbreken, met de juiste kernboor voor tapgaten |
| **6** | `rigid_tap` | synchroon tappen (`CYCL DEF 207` op Heidenhain, `M29` + `G84` op ISO) |
| **7** | `chamfer_deburr` | afbramen en afschuinen van randen en gaten |

Stappen zonder relevante features worden overgeslagen, met de reden in de preview.

In Fusion worden kamer-, eiland- en trapafwerkingen als 2D-pocket met afwerkpassen uitgevoerd (een gesloten
2D-contour op een kamervloer freest anders aan de verkeerde kant), en worden verzinkingen tot de echte kegelhoogte
gefreesd.

## Recepten per materiaal

De SOP-definities zijn bewerkbare JSON-bestanden in `data/cam_sops/`:

- `standard_milling_alu.json` — aluminium (6082, 7075, …), ook gebruikt voor messing, brons en kunststof;
- `standard_milling_steel.json` — staal, gelegeerd staal, RVS en titaan.

Het materiaal van het onderdeel (uit de [materiaalkiezer](/docs/offerte-en-materialen/)) bepaalt het startrecept;
je kunt het bij het starten van een run omzetten.

## De vier harde veiligheidsregels

Vóór elke run controleert de server:

1. **Tapvoeding vast:** `F = S × spoed` (bv. `S400 × 1,25 mm = F500`). Afwijkingen worden overschreven of
   geblokkeerd.
2. **Kernboor tegen de taptabel:** voor `M3` t/m `M20` (bv. `Ø6,8` voor `M8 × 1,25`, `Ø5,0` voor `M6`, `Ø8,5` voor
   `M10`).
3. **Positieve overmaat bij ruwen:** zodra er nagefreesd wordt, laat het ruwen minstens `0,20 mm` radiaal en
   `0,10 mm` axiaal staan.
4. **Veilige centreer- en afbraamdiepte:** begrensd op gereedschapsdiameter en tophoek.

## Gebruik

1. Open een opdracht en ga naar **CAM & NC**.
2. Kies het recept (aluminium/staal) en het machineprofiel; de start-balk neemt het materiaal van het onderdeel over.
3. **Voorbeeld** toont alle stappen, gereedschappen, snijwaarden en de vier regels.
4. **Starten** voert de SOP uit in Fusion (of FreeCAD). Eerdere runs blijven bewaard, met tijdstip.
