---
title: Integraties
description: Watch-folder, ondertekende webhooks en ERP-export.
---

## Watch-folder

Zet PDF-, DXF- of STEP-bestanden in `data/inbox/incoming/` (bijvoorbeeld vanuit een netwerkshare of je ERP).
Chamfer wacht tot het bestand niet meer groeit (`WATCHFOLDER_STABILITY_S`, standaard 1,5 s), verplaatst het naar
`processing/` → `processed/` (of `failed/`) en start de juiste intake. Status en handmatig scannen onder
**Instellingen → Integraties & CAM**.

## Webhooks

Gebeurtenissen zoals `job.ready`, `job.verified`, `qc.completed` en `cam.completed` gaan transactioneel in een
SQLite-outbox — geen aparte message broker nodig. Elke aflevering is een HTTP `POST` met deze headers:

| Header | Inhoud |
|---|---|
| `X-Event-Id` | unieke ID van de aflevering |
| `X-Event-Type` | type gebeurtenis, bv. `cam.completed` |
| `X-Signature-256` | `sha256=<hex>`: HMAC-SHA256 van de body met het geheim van de webhook |

Controleer de handtekening aan jouw kant door zelf de HMAC van de ruwe body te berekenen en constant-time te
vergelijken. Mislukte afleveringen worden met oplopende wachttijd opnieuw geprobeerd, of handmatig herstart vanuit
het afleveringslogboek.

## ERP-export

- Eén opdracht als `JSON`, `CSV` of `XML`; een hele offerteaanvraag (batch) als `CSV`.
- CSV gebruikt standaard `;` voor Europese Excel- en ERP-imports (`ERP_CSV_DELIMITER`).
- Is er een offerte of een `cam_verified` cyclustijd, dan gaan bewerkingstijd, machinekeuze en stuksprijs
  automatisch mee.

## API

Alles wat de werkplek doet, kan ook via de REST-API op `http://127.0.0.1:8620/api/…`. De interactieve
OpenAPI-documentatie staat op `/docs` van je eigen installatie.
