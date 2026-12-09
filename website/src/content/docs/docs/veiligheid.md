---
title: Veiligheid
description: Welke gegevens Chamfer waar verwerkt en welke veiligheidspoorten in de keten zitten.
---

## Gegevens

- **Lokaal:** de backend bindt alleen op `127.0.0.1` en weigert bij het opstarten elk ander adres. Toegang vanaf
  andere toestellen gaat via een versleutelde tunnel die jij beheert.
- **Wat de werkplek verlaat:** alleen het lezen van een gescande of gerasterde tekening of schets stuurt beelden naar
  het visiemodel. Vector-PDF, DXF, STEP, dual-input, draaiwerk, sjablonen, productfamilies, FEM, CAM, NC-controle en
  QC draaien volledig lokaal.
- **Sleutels** staan alleen in `.env` op de server en gaan nooit naar de browser.

## Gegenereerde code

Alleen voor de terugval bij complexe 3D-delen kan een taalmodel `build123d`-code schrijven. Die draait in een apart
proces met een AST-toelatingslijst, beperkte builtins en een time-out.

## Veiligheidspoorten in de keten

| Poort | Wat |
|---|---|
| Geometriepoort | elk model één waterdichte solid, bbox ±0,01 mm, maximaal drie herstelpogingen |
| Geometrieslot | AI-correcties kunnen gemeten maten niet verschuiven |
| Vier SOP-regels | tapvoeding `S × spoed`, kernboor tegen taptabel, positieve overmaat, veilige centreer- en afbraamdiepte |
| NC-aanwezigheid | elke bewerking moet in het geposte programma staan |
| NC-controle | Z-map tegen het model; resultaat in de NC-kop |
| Reviewpoort | 5-assig simultaan, `ERROR`-botsingen en 3+2 → `READY_FOR_CAM_REVIEW`, vrijgave door een programmeur |
| Veiligheidskop | elk programma: controleer nulpunt, opspanning en gereedschapslengte vóór vrijgave |
| FEM-disclaimer | voorcontrole, geen gecertificeerde berekening |

:::danger
Chamfer maakt programma's om na te kijken, niet om ongezien te draaien. Simuleer op de machine en controleer
nulpunt, opspanning en gereedschapslengte vóór je start.
:::
