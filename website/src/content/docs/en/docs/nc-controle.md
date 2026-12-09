---
title: NC check
description: How Chamfer replays every Heidenhain program against the 3D model, and what it does and does not find.
---

After every Fusion run the server replays the posted Heidenhain program on a **height map (Z-map)** of the stock and
compares the result with the 3D model.

## What is checked

| Finding | Meaning |
|---|---|
| **Gouge** | the tool goes deeper or further than the model allows |
| **Leftover** | material remains where the model is empty |
| **Rapid through material** | an `FMAX` move passes through the stock |
| **Tap too deep** | a tapping cycle goes deeper than the drilled hole |
| *Chamfer deviation* | small deviation (≤ 1 mm) while deburring — informational, not counted as an error |

The check understands linear and circular moves (`L`, `CC`/`C`, `CR`, `CP`), cutter compensation `RL`/`RR`
(including removing loops in the offset), drilling cycles (`200`, `207`) with `M99`, and the `BLK FORM`.

## Where you see the result

- as a line **at the top of the program**;
- on the task in **CAM & NC**, with operation, block number and X/Y position per finding;
- as `nc_verify.json` and `nc_verify.png` next to the task;
- in the **TNC view**: play the program back with backplot, DRO, block list and transport controls.

## Limits

- It does not replace **simulation on the machine**. Always check datum, clamping and tool length yourself.
- 3+2 programs (`PLANE SPATIAL`) are not replayed yet; they stay behind the review gate.
- Details smaller than the grid (about 0.2 mm) are not judged.

## Cutter compensation on the TNC

Because contours are posted with `RL`/`RR`, the control uses `R + DR` from the tool table. Put the **real radius in
R** and the **wear in DR**.
