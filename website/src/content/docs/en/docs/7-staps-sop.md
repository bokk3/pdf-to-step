---
title: 7-step SOP
description: The fixed shop sequence, recipes per material and the four hard safety rules.
---

Every milling job is built to a fixed, repeatable shop standard (*standard operating procedure*) instead of loose
operations.

## The sequence

| Step | Operation | Purpose |
|---|---|---|
| **1** | `face_mill` | face the top to `Z0` |
| **2** | `rough_adaptive` | rough contour and pockets with radial/axial step and **stock to leave** |
| **3** | `finish_contour` | finish walls and floors to size |
| **4** | `spot_drill` | spot every drilled and tapped hole |
| **5** | `peck_drill` | peck drilling, with the correct tap drill for threaded holes |
| **6** | `rigid_tap` | rigid tapping (`CYCL DEF 207` on Heidenhain, `M29` + `G84` on ISO) |
| **7** | `chamfer_deburr` | deburr and chamfer edges and holes |

Steps without relevant features are skipped, with the reason shown in the preview.

In Fusion, pocket, island and step finishes run as a 2D pocket with finishing passes (a closed 2D contour on a pocket
floor otherwise cuts the wrong side), and countersinks are milled to their real cone height.

## Recipes per material

The SOP definitions are editable JSON files in `data/cam_sops/`: `standard_milling_alu.json` (aluminium, also used
for brass, bronze and plastics) and `standard_milling_steel.json` (steel, alloy steel, stainless and titanium). The
part's material sets the starting recipe; you can switch it when starting a run.

## The four hard safety rules

Before every run the server checks:

1. **Tapping feed locked:** `F = S × pitch` (e.g. `S400 × 1.25 mm = F500`). Deviations are overridden or blocked.
2. **Tap drill against the thread table:** for `M3` to `M20` (e.g. `Ø6.8` for `M8 × 1.25`).
3. **Positive stock to leave when roughing:** at least `0.20 mm` radial and `0.10 mm` axial when a finish follows.
4. **Safe spot and deburr depth:** limited by tool diameter and point angle.
