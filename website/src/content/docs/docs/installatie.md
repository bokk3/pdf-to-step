---
title: Installatie
description: Chamfer installeren op een Windows-werkplek, met Fusion en optioneel FreeCAD.
---

Chamfer draait als een lokale webapplicatie: een Python-backend (FastAPI + Open CASCADE) die ook de werkplek in de
browser serveert. De backend luistert alleen op `127.0.0.1`.

## Benodigdheden

| Onderdeel | Nodig voor |
|---|---|
| **Windows 10/11** (of Linux/macOS zonder Fusion-route) | de werkplek |
| **Python 3.12** en [uv](https://docs.astral.sh/uv/) | de backend (build123d / OCP) |
| **Node.js 20+** | het bouwen van de werkplek |
| **Autodesk Fusion** + de Chamfer-add-in | volledige CAM, 3+2, NC-controle |
| FreeCAD 1.1+ (optioneel) | headless CAM zonder Fusion |
| Gmsh + CalculiX `ccx` (optioneel) | volledige 3D-FEM in plaats van de analytische voorcontrole |
| Een API-sleutel voor het visiemodel (optioneel) | lezen van gescande of gerasterde tekeningen |

Zonder API-sleutel werkt alles wat deterministisch is: vector-PDF, DXF, STEP, dual-input, draaiwerk, sjablonen,
productfamilies, CAM, NC-controle en QC.

## Installeren

```powershell
git clone <repository-url> chamfer
cd chamfer\backend
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
cd ..\frontend
npm install
npm run build
cd ..
copy .env.example .env
```

Zet in `.env` eventueel de sleutel voor het visiemodel. Alle instellingen staan in [Configuratie](/docs/configuratie/).

## Starten

| Commando | Resultaat |
|---|---|
| `.\scripts\service.ps1` | backend + werkplek op `http://127.0.0.1:8620` |
| `.\scripts\service.ps1 install` | idem, plus een geplande taak die de service bij aanmelden en elke 5 minuten bewaakt |
| `.\scripts\service.ps1 status` · `stop` · `restart` · `uninstall` | beheer; logs staan in `logs\` |
| `.\scripts\dev.ps1` | ontwikkelmodus: backend met reload + Vite op `127.0.0.1:5620` |

Open daarna `http://127.0.0.1:8620`.

## Fusion koppelen

Installeer de add-in zoals beschreven in [Fusion-add-in](/docs/fusion-add-in/). Binnen tien seconden staat
**Fusion** op *online* in de werkplek.

## Toegang vanaf andere toestellen

De backend bindt bewust alleen op loopback. Wil je de werkplek op een tablet aan de machine of vanaf een andere pc
gebruiken, publiceer hem dan via een versleutelde tunnel die jij beheert — bijvoorbeeld `tailscale serve` binnen je
eigen tailnet. Stel dan `PUBLIC_TAILSCALE_URL` in zodat QR-codes op tekeningen en opspanbladen naar dat adres wijzen.

## Controleren

```powershell
curl http://127.0.0.1:8620/api/health
curl http://127.0.0.1:8620/api/cam/health
```

De eerste geeft de status van de backend, de tweede welke CAM-niveaus online zijn.
