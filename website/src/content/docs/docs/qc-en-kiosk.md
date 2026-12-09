---
title: QC & kiosk
description: Meetplannen volgens ISO 286, tabletinvoer, meetrapporten en de kiosk aan de machine.
---

## Kwaliteitscontrole volgens ISO 286

### Passingen

Chamfer rekent ISO 286-2-passingen exact uit: boven- en onderafwijking en de grenzen in millimeter, voor de gangbare
werkplaatspassingen (`H7`, `H8`, `G6`, `g6`, `h6`, `js6`, `k6`, `m6`, `p6`, …).

### Meetplan en meetsessie

1. **Meetplan** — alle kritieke maten uit de PartSpec (en bij dual-input of draaiwerk ook de gekoppelde toleranties
   en rotatiematen), met nominale waarde, grenzen en aanbevolen meetmiddel (schuifmaat, driepuntsmicrometer,
   draadkaliber). Ook als PDF.
2. **Meetsessie** — per serie of serienummer, met de naam van de meter.
3. **Invoer op de tablet** — elk meetpunt krijgt meteen een status:
   - **OK** (groen): binnen tolerantie met marge;
   - **Grens** (amber): binnen tolerantie maar ≥ 85 % van de tolerantie benut;
   - **Afkeur** (rood): buiten tolerantie.
4. **Meetrapport** — een ondertekenbaar A4-rapport met alle metingen, afwijkingen en het eindoordeel.

## Kiosk aan de machine

- Grote knoppen, geschikt voor handschoenen en aanraakschermen.
- De actuele opdrachtenlijst met materiaal en status, met links naar de 3D-weergave en de meting.
- **QR-scanner** via de camera van de tablet (met handmatige invoer als terugval): scan de QR-code op een werktekening
  of opspanblad en de juiste opdracht opent.

## 3D-weergave op de werkvloer

Alleen-lezen, met snijvlakken, filters op CAM-kleur (schroefdraad, passing, verzinking, fijne Ra, nulpunt) en
**tik-op-een-vlak** voor tolerantie, ruwheid en aanbevolen gereedschap.

Wil je dat QR-codes naar een adres op je netwerk wijzen, zet dan `PUBLIC_TAILSCALE_URL` (zie
[Installatie](/docs/installatie/#toegang-vanaf-andere-toestellen)).
