---
title: Installation
description: Install Chamfer on a Windows workstation, with Fusion and optionally FreeCAD.
---

Chamfer runs as a local web application: a Python backend (FastAPI + Open CASCADE) that also serves the workspace to
the browser. The backend only listens on `127.0.0.1`.

## Requirements

| Component | Needed for |
|---|---|
| **Windows 10/11** (or Linux/macOS without the Fusion route) | the workspace |
| **Python 3.12** and [uv](https://docs.astral.sh/uv/) | the backend (build123d / OCP) |
| **Node.js 20+** | building the workspace |
| **Autodesk Fusion** + the Chamfer add-in | full CAM, 3+2, NC check |
| FreeCAD 1.1+ (optional) | headless CAM without Fusion |
| Gmsh + CalculiX `ccx` (optional) | full 3D FEM instead of the analytical pre-check |
| An API key for the vision model (optional) | reading scanned or rasterised drawings |

Without an API key everything deterministic works: vector PDF, DXF, STEP, dual input, turning, templates, product
families, CAM, NC check and QC.

## Install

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

Optionally set the vision model key in `.env`.

## Run

| Command | Result |
|---|---|
| `.\scripts\service.ps1` | backend + workspace on `http://127.0.0.1:8620` |
| `.\scripts\service.ps1 install` | the same, plus a scheduled task that watches the service at sign-in and every 5 minutes |
| `.\scripts\service.ps1 status` · `stop` · `restart` · `uninstall` | management; logs in `logs\` |
| `.\scripts\dev.ps1` | development: backend with reload + Vite on `127.0.0.1:5620` |

Then open `http://127.0.0.1:8620`.

## Connect Fusion

Install the add-in as described in [Fusion add-in](/en/docs/fusion-add-in/). Within ten seconds **Fusion** shows as
*online* in the workspace.

## Access from other devices

The backend deliberately binds to loopback only. To use the workspace on a tablet at the machine or from another PC,
publish it through an encrypted tunnel you control — for example `tailscale serve` inside your own tailnet — and set
`PUBLIC_TAILSCALE_URL` so QR codes on drawings and setup sheets point to that address.

## Check

```powershell
curl http://127.0.0.1:8620/api/health
curl http://127.0.0.1:8620/api/cam/health
```
