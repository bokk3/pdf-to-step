---
title: Offerte & materialen
description: Prijzen vergelijken tussen machines, de materiaalkiezer en hoe een offerte de echte CAM-tijd volgt.
---

## Offerte

De offerte vergelijkt automatisch alle geschikte machinetypes, met staffelprijzen per aantal, en markeert de
gunstigste optie:

| Machine | Sleutel |
|---|---|
| 3-assig verticaal | `3ax` |
| 5-assig 3+2 geïndexeerd | `5ax_3plus2` |
| 5-assig simultaan | `5ax_sim` |
| Draai-frezen | `turn_mill` |

Uurtarieven, omsteltijden, programmeer- en QC-tijd, marges en staffels staan in `data/config/quoting_rates_v2.json`
(bewerkbaar onder **Instellingen → Tarieven**).

**De prijs volgt de CAM.** Zolang er alleen een geometrische schatting is, staat de offerte op *schatting*. Zodra een
FreeCAD- of Fusion-run de echte cyclustijd kent, schakelt ze naar `cam_verified` en gaat de geactualiseerde prijs mee
in de ERP-export.

## Materiaalkiezer

Overal waar je een materiaal kiest — de offerte, de feature-editor, de dual-input-upload — gebruik je dezelfde
kiezer:

- **zoeken** op naam, werkstofnummer of AISI (bv. `6082`, `1.4301`, `messing`);
- **families** als filter: aluminium, staal, gelegeerd & gereedschapsstaal, RVS, titaan, messing & brons, kunststof;
- per kwaliteit het **werkstofnummer**, de **dichtheid**, de **kiloprijs** en een balk voor **verspaanbaarheid**;
- **vrije invoer** kan altijd; de kiezer toont dan met welke tarieffamilie de offerte rekent — of waarschuwt als
  het materiaal niet herkend wordt (dan rekent ze als staal).

De catalogus bevat onder meer EN AW-6082/6061/7075/5083/2017A, S235JR, S355J2, C45, 11SMnPb30, 42CrMo4, 16MnCr5,
1.2312, 1.4301/1.4404/1.4305, titaan grade 2 en 5, CuZn39Pb3, CuSn8, POM-C, PA6, PEEK, PTFE en HDPE.

### Hoe een materiaal aan een familie gekoppeld wordt

Elke tarieffamilie heeft trefwoorden. Het **langste trefwoord dat in de materiaalnaam voorkomt** wint (zo wordt
`RVS 1.4305` RVS en niet staal). Geen treffer → staal, met een waarschuwing in de kiezer.

| Familie | Dichtheid | Kiloprijs | Bewerkingstijd t.o.v. alu |
|---|---|---|---|
| Aluminium | 2,70 kg/dm³ | € 7,50 | ×1,00 |
| Staal | 7,85 kg/dm³ | € 3,20 | ×1,65 |
| Gelegeerd staal | 7,85 kg/dm³ | € 5,40 | ×2,10 |
| RVS | 7,95 kg/dm³ | € 8,80 | ×2,45 |
| Titaan | 4,43 kg/dm³ | € 65,00 | ×3,80 |
| Messing & brons | 8,50 kg/dm³ | € 9,50 | ×0,80 |
| Kunststof | 1,41 kg/dm³ | € 14,00 | ×0,75 |

*Standaardwaarden; pas ze aan je eigen inkoop aan.*

Het materiaal bepaalt ook het startrecept van de [7-staps SOP](/docs/7-staps-sop/).
