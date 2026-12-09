---
title: Fusion add-in
description: Install and configure the Chamfer add-in and what it does inside Fusion.
---

The add-in uses a **pull queue**: Fusion asks the local backend for work, never the other way round, so Fusion does
not open any ports.

## Install

1. Copy or link `fusion_addin/PdfToStepCamBridge/` into Fusion's add-in folder:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\PdfToStepCamBridge\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/PdfToStepCamBridge/`
2. Check `config.json` — `api_base_url` must match the backend (`http://127.0.0.1:8620` with the service script);
   set `custom_post_dir` if you use your own `.cps` posts.
3. In Fusion: `Shift + S` → **Add-Ins** tab → select the add-in → tick **Run on Startup** → **Run**.
4. Within ten seconds **Fusion** shows as *online* in the workspace.

:::note[Name]
The folder and manifest ID are still `PdfToStepCamBridge` (Chamfer's former name), so existing installations keep
working without changes.
:::

## What it does

- **7-step SOP:** builds the setup (stock, datum, clamping) and every operation, generates and posts them, and reports
  progress per operation.
- **Multiple setups:** Op 1 … Op N with stock from the previous setup and optional soft jaws.
- **3+2:** a tool orientation per indexed direction.
- **Turning:** a turning setup from the rotational profile.
- **Tools:** your tool list is synced to a Fusion library called **Chamfer shop**. An older library with the former
  name stays where it is; delete it if you no longer use it.

## What it handles for you

- **Invalid toolpaths** are skipped silently by the post — the add-in regenerates them and checks that every operation
  is in the program.
- **Empty chamfers** are retried with reversed chains, then without leads.
- **The *Recovered Documents* window** after a crash blocks generation — the add-in tries to close it and gives up
  with a clear message after ten minutes without progress.
- **Cutter compensation** is posted as `control` for Heidenhain (RL/RR in the control); `wear` would apply it twice.

The log is `bridge.log` in the add-in folder.
