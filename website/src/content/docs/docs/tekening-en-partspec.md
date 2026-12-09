---
title: Tekening & PartSpec
description: Hoe Chamfer een tekening leest, wat een PartSpec is en hoe je maten nakijkt.
---

Alles wat Chamfer over een onderdeel weet, staat in de **PartSpec**: een getypeerde beschrijving met ruwdeel,
nulpunt, materiaal en features (contouren, kamers, eilanden, trappen, gaten, schroefdraad, afschuiningen) met hun
toleranties. Uit de PartSpec bouwt een deterministische compiler het 3D-model — er zit geen AI tussen een maat en
het model.

## Intake-routes

| Bron | Hoe het gelezen wordt |
|---|---|
| **CAD-PDF** (vector) | Lijnen en bogen rechtstreeks uit de PDF, op het tekenraster gelegd; steekcirkels en patronen herkend |
| **Scan / screenshot** | Verliesvrij als PDF-pagina gelezen; een visiemodel leest de maatvoering |
| **A4-schets** | Foto van het geprinte schetsblad, rechtgezet via ArUco-markers |
| **DXF** | Deterministisch per laag ingelezen |
| **STEP** | Het model blijft origineel; features worden herkend voor CAM (zie [STEP & dual-input](/docs/step-en-dual-input/)) |
| **Sjabloon / productfamilie** | Parameters invullen, geen AI |

## Vector-first: meten in plaats van raden

Bij een CAD-PDF zijn de lijnen in het bestand exact. Chamfer gebruikt ze als bron van waarheid:

1. De vectorpaden worden gesplitst in gesloten lussen (buitencontour, kamers, eilanden, gaten).
2. Coördinaten worden op het raster van de maatvoering gelegd; gatenpatronen en steekcirkels worden als patroon
   herkend.
3. Het taalmodel krijgt de lussen te zien en **benoemt** ze alleen (kamer, eiland, doorgaand gat, M8…).
4. Een deterministische bouwer maakt de PartSpec.
5. Een **geometrieslot** houdt gemeten geometrie vast: een latere AI-correctie mag benamingen en toleranties
   aanpassen, maar geen gemeten maat verschuiven.

## Maten nakijken

De werkplek toont tekening en 3D-model naast elkaar. In de **feature-editor**:

- waarden met lage zekerheid zijn **amber** gemarkeerd — kijk die eerst na;
- pas een getal aan en klik **Herbereken STEP**: het model is binnen ongeveer een seconde opnieuw gebouwd, zonder AI;
- **Opnieuw extraheren** laat het model de tekening opnieuw lezen (handig na het toevoegen van een tweede pagina);
- **Vrijgeven** zet de versie vast; daarna verdwijnt het *DRAFT*-watermerk van de werktekening.

Elke correctie wordt bewaard en voedt de zelflerende lus: veelgemaakte fouten worden als voorbeelden aan volgende
extracties meegegeven.

## Wat je terugkrijgt

- **STEP** (AP214 of AP242), één waterdichte solid, gecontroleerd op ±0,01 mm, met **CAM-kleuren** op de vlakken
  (schroefdraad blauw, passingen IT ≤ 7 rood, verzinkingen paars, fijne Ra amber, nulpunt groen);
- een **ISO-werktekening** (aanzichten, maatvoering, kader en titelblok) als PDF, SVG en DXF;
- een **opspanblad** (A4) met QR-code naar de 3D-weergave op de werkvloer;
- een **DFM-rapport**: hoekradii tegen je kleinste frees, gatdiepte, kamerdiepte, wanddikte, en het kleinste passende
  ruwdeel uit je voorraadcatalogus.
