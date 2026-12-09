---
title: 3+2 & 5-assig
description: Bereikbaarheid, meerdere opspanningen en volledige 3+2-freesbanen voor vrije vormen.
---

## Bereikbaarheid

Chamfer analyseert alle vlaknormalen van het model samen met een gereedschapshouderkegel en berekent:

- per richting de **indexeerhoeken (A, C)** en de bijbehorende **`PLANE SPATIAL`**-oriëntatie;
- **houderbotsingen** (`OK` / `WARNING` / `ERROR`);
- welke vlakken **5-assig simultaan** vragen.

De uitkomst ligt als kleuroverlay over het 3D-model.

## Meerdere opspanningen

Chamfer bouwt een gekoppeld plan **Op 1 … Op N**:

- **Op 1:** uit stafmateriaal of plaat in de bankschroef of op een nulpuntsysteem;
- **Op 2+:** met het ruwdeel van de vorige opspanning (*From Preceding Setup*) en desgewenst gegenereerde **zachte
  bekken** (`softjaws.step`).

## 3+2 voor vrije vormen

Voor een STEP-onderdeel met vrije vormen (een gegoten motorblok, een cilinderkop) bouwt Chamfer in Fusion:

1. **Op 1** in de bankschroef op 10 mm klemmateriaal, **Op 2** omgedraaid met het ruwdeel uit Op 1;
2. per geïndexeerde richting: **3D-adaptief ruwen** (aluminium Ø16), **restmateriaal** (Ø4) en **steep & shallow
   nafrezen** (0,5 mm stapdiepte);
3. **alle gaten** gecentreerd en geboord langs hun eigen as — ook schuine poorten — met een controle dat de aanloop
   vrij is;
4. Heidenhain-uitvoer met **`PLANE SPATIAL`**.

Getest op een luchtgekoeld modelmotorblok (468 vlakken, 18 koelribben, 34/34 bewerkingen) en de bijbehorende
cilinderkop (33/33).

## Reviewpoort

Zodra een plan **5-assig simultane** bewerkingen of een **`ERROR`-botsing** bevat — en voor elk 3+2-programma —
wordt niet automatisch gepost. De status blijft `READY_FOR_CAM_REVIEW` en je krijgt een open `.f3d`. Na simulatie in
Fusion geeft een programmeur het plan expliciet vrij.
