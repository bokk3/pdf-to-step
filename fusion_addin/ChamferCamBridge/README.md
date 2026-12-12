# Chamfer CAM Bridge — Local Autodesk Fusion Add-In (`ChamferCamBridge`)

Resident Python add-in for **Autodesk Fusion** that connects your local Fusion workstation to a Dockerized or bare-metal **Chamfer** server over loopback (`http://127.0.0.1:8620`):

- **Tier 3 CAM:** Imports XCAF-coloured STEP models, applies `.f3dhsm-template` CAM templates, saves editable `.f3d` projects, and posts Heidenhain / ISO NC.
- **7-Step CAM SOP Engine:** Executes the standardized 7-step milling sequence (`face_mill` → `rough_adaptive` → `finish_contour` → `spot_drill` → `peck_drill` → `rigid_tap` → `chamfer_deburr`) on Fusion's main thread with server-enforced safety rules (`F = S × pitch`).
- **3+2 & Multi-Setup 85%-Handoff:** Builds linked Op 1..N setups with `From Preceding Setup`, Op 1 `fixture_vise.step` / Op 2 `softjaws.step` collision fixtures, ball end mills for steep & shallow finishing, and automatic `READY_FOR_CAM_REVIEW` gating.
- **Turn-Mill:** Creates rotational `TurningOperation` setups for lathe + C/Y-axis work.

## Quick Install (Windows)

Run the included installer script from the repository root (also cleans up any legacy `PdfToStepCamBridge` folder so two pollers never run simultaneously):

```powershell
.\fusion_addin\install_addin.ps1
```

Or install manually on **Windows / macOS**:

1. **Copy** `fusion_addin/ChamferCamBridge/` to:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\ChamferCamBridge\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/ChamferCamBridge/`
2. **Verify `config.json`:**
   - Ensure `api_base_url` matches your Chamfer server port (`http://127.0.0.1:8620` for Docker Compose or `scripts/service.ps1`; `http://127.0.0.1:8000` for default `uvicorn`).
   - Optionally set `custom_post_dir` for custom `.cps` post-processors.
3. **Enable in Autodesk Fusion:**
   - Press `Shift + S` (**Scripts and Add-Ins**) → **Add-Ins** tab → select **`ChamferCamBridge`**.
   - Check **Run on Startup** and click **Run**.

## Verification & Troubleshooting

- Within 10 seconds, **Tier 3 · Fusion Bridge: Online** appears in the Chamfer UI and `GET /api/cam/health`.
- Runtime logs are written to `bridge.log` inside the installed add-in folder.
- Tool sync writes to the **Chamfer shop** library in Fusion. See [docs/CNC_CAM_AND_SOP_GUIDE.md](../../docs/CNC_CAM_AND_SOP_GUIDE.md) for details.
