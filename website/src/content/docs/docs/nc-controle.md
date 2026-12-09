---
title: NC-controle
description: Hoe Chamfer elk Heidenhain-programma naspeelt tegen het 3D-model, en wat het wel en niet vindt.
---

Na elke Fusion-run speelt de server het geposte Heidenhain-programma opnieuw af op een **hoogtekaart (Z-map)** van
het ruwdeel en vergelijkt het resultaat met het 3D-model.

## Wat er gecontroleerd wordt

| Bevinding | Betekenis |
|---|---|
| **Insnijding** | het gereedschap komt dieper of verder dan het model toelaat |
| **Restmateriaal** | er blijft materiaal staan waar het model leeg is |
| **IJlgang door materiaal** | een `FMAX`-beweging gaat door het ruwdeel |
| **Tap te diep** | een tapcyclus gaat dieper dan het geboorde gat |
| *Afschuiningsafwijking* | kleine afwijking (≤ 1 mm) bij afbramen — informatief, telt niet als fout |

De controle begrijpt lineaire en cirkelbewegingen (`L`, `CC`/`C`, `CR`, `CP`), radiuscorrectie `RL`/`RR` (inclusief
het wegwerken van lussen in de offset), boorcycli (`200`, `207`) met `M99` en de `BLK FORM`.

## Waar je het resultaat ziet

- als regel **bovenaan het programma**, bijvoorbeeld:

  ```text
  ; NC-controle (Z-map tegen het CAD-model): geen insnijdingen, ijlgangen door materiaal of restmateriaal.
  ```

- bij de taak in **CAM & NC**, met per bevinding de bewerking, het bloknummer en de X/Y-positie;
- als bestanden `nc_verify.json` en `nc_verify.png` (kaart van de afwijkingen) bij de taak;
- in de **TNC-weergave**: speel het programma af met backplot, positie-uitlezing, bloklijst en transportknoppen.

## Wat het al gevonden heeft

Tijdens de ontwikkeling vond de controle fouten die de keten nu zelf vermijdt: afwerkingen van kamers en eilanden aan
de verkeerde kant van hun contour, verzinkingen 0,2 mm te diep, Heidenhain-compensatie die dubbel werd toegepast, en
bewerkingen die de post stil had overgeslagen.

## Grenzen

- De controle vervangt de **simulatie op de machine** niet. Controleer nulpunt, opspanning en gereedschapslengte
  altijd zelf.
- 3+2-programma's (`PLANE SPATIAL`) worden nog niet nagespeeld; die blijven achter de reviewpoort.
- De nauwkeurigheid hangt af van de rasterstap van de hoogtekaart; heel kleine details (< 0,2 mm) worden niet
  beoordeeld.

## Radiuscorrectie op de TNC

Omdat contouren met `RL`/`RR` gepost worden, rekent de besturing met `R + DR` uit de gereedschapstabel. Zet dus de
**echte straal in R** en de **slijtage in DR**.
