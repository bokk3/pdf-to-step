---
title: Configuratie
description: Instellingen in .env en de configuratiebestanden van de werkplaats.
---

## `.env`

Instellingen staan in `.env` in de projectmap (zie `.env.example`).

| Variabele | Standaard | Doel |
|---|---|---|
| `DEEPSEEK_API_KEY` | – | sleutel voor het visiemodel; blijft op de server |
| `DEEPSEEK_VISION_MODEL` / `DEEPSEEK_CODE_MODEL` | – | modellen voor extractie en complexe 3D-terugval |
| `DEEPSEEK_MOCK` | `false` | offline nep-model forceren (tests, demo's) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` (`8620` via de scripts) | alleen loopback toegestaan |
| `STEP_SCHEMA` | `AP214` | `AP214` of `AP242` |
| `ENABLE_XCAF_CAM_COLORS` | `true` | CAM-kleuren op de vlakken |
| `DFM_*` | | hoekradius 1,5 mm, gatdiepte 5×D, kamer 4×R, wand 1,5 mm, bbox ±0,01 mm |
| `MAX_HEAL_RETRIES` | `3` | herstelpogingen bij een ongeldig model |
| `MAX_CONCURRENT_JOBS` | `2` | parallelle opdrachten in een batch |
| `PUBLIC_TAILSCALE_URL` | – | basisadres in QR-codes |
| `WATCHFOLDER_ENABLED` / `WATCHFOLDER_POLL_S` | `true` / `1.0` | watch-folder |
| `WEBHOOK_WORKER_ENABLED` / `WEBHOOK_POLL_S` | `true` / `2.0` | webhook-outbox |
| `ERP_CSV_DELIMITER` | `;` | scheidingsteken in CSV-exports |
| `FREECAD_CMD` / `FREECAD_TIMEOUT_S` | automatisch / `180` | FreeCAD |
| `FUSION_HEARTBEAT_TTL_S` | `15` | seconden voor Fusion als offline geldt |
| `GMSH_CMD` / `CCX_CMD` | automatisch | FEM-hulpprogramma's |

## Werkplaatsbestanden (`data/config/`)

| Bestand | Inhoud | In de werkplek |
|---|---|---|
| `tools.json` | gereedschappen met diameter, snijlengte, uitsteek, houder, snijwaarden | **Gereedschap** (import uit Fusion of CSV) |
| `machines.json` / `lathes.json` | freesmachines en draaibanken | **Instellingen → Machineprofielen** |
| `vises.json` | bankschroeven en klemmen, voor zachte bekken | **Instellingen → Bankschroeven** |
| `stock_catalog.json` | standaard ruwdelen | **Gereedschap** |
| `quoting_rates_v2.json` | machines, materialen, tarieven, staffels | **Instellingen → Tarieven** |
| `cam_colors.json` | CAM-kleuren | – |

De 7-staps recepten staan in `data/cam_sops/`.

:::caution
De configuratieschema's zijn strikt. Voeg je een veld toe na een update, herstart dan eerst de service vóór je de
configuratie bewaart — anders ziet een oude versie het bestand als ongeldig en zet ze de standaardwaarden terug (het
oude bestand blijft als `*.broken-*` bewaard).
:::
