---
title: CAM overview
description: Chamfer's three CAM levels and when to use which.
---

Chamfer has three CAM levels. The workspace picks the best level available at that moment and shows what is
happening in the process flow.

| Level | When | Needs | Output |
|---|---|---|---|
| **1 · Basic program** | plates, hole patterns, threads, quick price indication | nothing extra | Heidenhain `.h` or ISO `.nc` with standard cycles |
| **2 · FreeCAD (headless)** | automatic 2.5D toolpaths without Fusion | FreeCAD 1.1+ | `.FCStd`, `.h`/`.nc`, toolpath preview |
| **3 · Fusion** | the full route: 7-step SOP, multiple setups, 3+2, NC check | Autodesk Fusion + add-in | `.f3d` project, `.h`/`.nc`, live progress |

## Level 1 — basic program

The NC generator turns the PartSpec, your tools and machine profile into readable code without AI:

- **Heidenhain TNC 640 / 620 Klartext:** `BEGIN PGM`, `BLK FORM`, `TOOL CALL`, cycles `200` (drilling), `203`
  (universal drilling), `207` (rigid tapping), `251`/`252` (rectangular and circular pocket), ending with `M30`.
- **ISO G-code:** `G21 G17 G40 G49 G80 G90`, `G54`, `T… M6`, `G81`/`G83`/`G84`, `M30`.

## Level 2 — FreeCAD

Chamfer runs FreeCAD in the background, builds a job with separate tool controllers for roughing and finishing and
posts to Heidenhain or ISO. `FreeCADCmd.exe` is found automatically; override with `FREECAD_CMD`.

## Level 3 — Fusion

The [Fusion add-in](/en/docs/fusion-add-in/) pulls tasks from a local queue, builds setups, stock and operations in
your Fusion, generates the toolpaths, posts the program and reports every step back. The workspace shows **Fusion
live**: per operation its tool, status and run time. The [NC check](/en/docs/nc-controle/) follows automatically.

## Safety header

Every program starts with a mandatory block: *program not proven in simulation — check datum, clamping and tool
length before release*, with job ID, revision, machine profile, timestamp and the result of the NC check.
