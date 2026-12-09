---
title: Draaiwerk
description: Rotatiedelen in radiuscoördinaten, draaiprogramma's met diameterprogrammering en G50 vóór G96.
---

Voor assen, bussen, naven en koppelstukken met C/Y-as-nabewerking gebruikt Chamfer een rotatieprofiel.

## Radius in het model, diameter op de machine

Om halve of dubbele diameterfouten uit te sluiten hanteert Chamfer één strikte scheiding:

- **Model:** het profiel wordt altijd opgeslagen in **radiuscoördinaten** `(r, z)` en rond de Z-as gedraaid.
- **Draaiprogramma:** elke radiale coördinaat wordt bij het posten omgezet naar **diameterprogrammering**
  (`X = 2 × r`).
- **`G50` vóór elke `G96`:** bij constante snijsnelheid wordt altijd eerst het maximumtoerental begrensd, zodat de
  klauwplaat bij kleine diameters niet op hol slaat.

## Mogelijkheden

- **Profielcontrole met live doorsnede:** gesloten profiel, geldige radii (`r ≥ 0`), oplopende Z-segmenten.
- **Draai- en freesfeatures:** buiten- en binnendraaien, steken, schroefdraad, en op de C/Y-as sleutelvlakken,
  spiebanen en dwarsgaten.
- **ISO-draaicode:** langsdraaien ruw (`G71`) en na (`G70`), kopboren (`G74`), steken (`G75`), draadsnijden (`G76`),
  afgestemd op de draaibankprofielen in je configuratie.
- **QC en Fusion:** meetpunten voor diameters, boringen, rondloop en schouderlengtes, en een Fusion-draaisetup.
