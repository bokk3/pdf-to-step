---
title: STEP & dual-input
description: Klantmodellen ongewijzigd gebruiken en toleranties uit de PDF aan exacte vlakken koppelen.
---

Voor complexe 3D-delen — vrije vormen, schuine vlakken, gietstukken — is het onnodig en foutgevoelig om een model
uit een 2D-tekening te reconstrueren als de klant een STEP meestuurt. Chamfer gebruikt dan het klantmodel zelf.

## Complexiteitspoort

Upload je een complexe PDF zonder STEP, dan herkent Chamfer de 3D-kenmerken en zet de opdracht op **wacht op STEP**.
Je koppelt het klantmodel, of kiest bewust om het als 2,5D-onderdeel verder te behandelen.

## Dual-input: STEP + PDF

Upload STEP en PDF samen:

- het **klantmodel blijft 100 % ongewijzigd** — nooit herbouwd uit een mesh of een schets;
- de PDF wordt gelezen voor de aanduidingen: schroefdraad (`M8 ↧12`), passingen (`Ø20 H7`), ruwheid (`Ra 0.8`) en
  vorm- en plaatstoleranties.

### Vlakken koppelen

Chamfer inventariseert alle analytische vlakken van het model en stelt voor welke aanduiding bij welk vlak hoort. Jij
klikt in de 3D-weergave op een vlak om een koppeling te bevestigen of te verleggen. Daarna schrijft Chamfer de
toleranties en CAM-kleuren terug op de originele vlakken als een gekleurde STEP (AP214/AP242), klaar voor CAM.

## 3D-maakbaarheid

Op het echte model controleert Chamfer:

- **dunne wanden** (raycasting door het volume);
- **inwendige afrondingen** die kleiner zijn dan je kleinste frees;
- **diepe kamers** met een slechte lengte/diameter-verhouding.

Bevindingen lichten in kleur op in de 3D-weergave.

## Zware modellen

Voor modellen met honderden vlakken (een motorblok met koelribben) maakt Chamfer de aanzichten met een snelle
polygonale verborgen-lijnberekening: seconden per aanzicht in plaats van minuten. Hoe je zo'n model freest staat in
[3+2 & 5-assig](/docs/3plus2-en-5-assig/).
