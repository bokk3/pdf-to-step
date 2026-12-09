---
title: Productfamilies & FEM
description: Parametrische 3D-families zonder AI en een lokale sterkte-voorcontrole.
---

## Productfamilies

Voor terugkerende 3D-producten genereert Chamfer **geen** code met een taalmodel. Een familie is een vaste,
gevalideerde bouwer: je vult parameters in, Chamfer controleert ze en bouwt één waterdicht model.

| Familie | Toepassing | Bewaakte voorwaarden |
|---|---|---|
| **Precisie-flensnaaf** | Flensnaven met pasboring (`H7`), kraag, spiebaan, steekcirkel en afschuiningen | wanddikte tussen boring en steekcirkelgaten, positieve flens- en kraaghoogte, geldige gatafstand |
| **Monoblock-wiel** | Gefreesd wiel met velgprofiel, spaken, naafboring, steekcirkel en inpersdiepte | geldige velgmaten, spaakdikte, geen botsing van spaken met velgbed, naafboring < steekcirkel |
| **Open waaier** | Pomp- of compressorwaaier met conische naaf en gekromde schoepen | schoephoogte, aantal en dikte, vloeiende overgang naaf→schoep, diameterverhouding |

Ongeldige combinaties worden geweigerd **vóór** er geometrie gebouwd wordt, met een duidelijke melding per
voorwaarde. Een gebouwde familie is een gewone opdracht: 3D-maakbaarheid, 5-assige bereikbaarheid, CAM, offerte en
QC werken er meteen op.

## Sterkte-voorcontrole (FEM)

Met één klik voert Chamfer lokaal een lineair-elastische statische berekening uit op het model.

- **Volledige 3D-berekening** als Gmsh en CalculiX `ccx` geïnstalleerd zijn: tetraëdernet, verplaatsingen en
  von Mises-spanningen, getoond als kleuroverlay (blauw → rood) op het model.
- **Analytische snelcontrole** als ze ontbreken: een schatting van de maximale spanning, de veiligheidsfactor en de
  kritieke zones, in enkele milliseconden. Chamfer vermeldt altijd welke methode gebruikt is.

Paden en time-outs stel je in met `GMSH_CMD`, `CCX_CMD`, `FEM_GMSH_TIMEOUT_S` en `FEM_CCX_TIMEOUT_S`.

:::danger[Geen gecertificeerde berekening]
De FEM-voorcontrole is een indicatie tijdens werkvoorbereiding en ontwerp, geen gecertificeerde sterkteberekening.
Veiligheidskritische onderdelen vragen altijd een formele analyse en/of beproeving.
:::
