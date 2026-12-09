# Chamfer CAM-bridge — lokale Autodesk Fusion-add-in (`PdfToStepCamBridge`)

Lokale resident Python Add-In voor **Autodesk Fusion 360** waarmee de Chamfer-server via een veilige lokale pull-wachtrij:

- **v3.5 Tier 3 CAM:** XCAF-gekleurde STEP-modellen inlaadt, `.f3dhsm-template` CAM-sjablonen toepast, een bewerkbare `.f3d` opslaat en post-processt naar `.h`/`.nc`.
- **v4.5 Turn-Mill:** Rotationele `TurningOperation`-setups aanmaakt voor draaifreeswerk.
- **v4.8 Multi-Setup 85%-Handoff:** Gekoppelde Op 1..N setups aanmaakt met `From Preceding Setup` en Op 2 `softjaws.step`, met automatische `READY_FOR_CAM_REVIEW`-pauze bij 5-as simultaan of houderbotsing.
- **v5.5 7-Staps CAM SOP Engine:** De gestandaardiseerde 7-staps frees-SOP (`face_mill` → `rough_adaptive` → `finish_contour` → `spot_drill` → `peck_drill` → `rigid_tap` → `chamfer_deburr`) direct op Fusion's main thread uitvoert met server-side gevalideerde tapvoedingen (`F = S × pitch`).

## Installatie in 3 stappen (Windows / macOS)

1. **Kopieer de map** `PdfToStepCamBridge/` naar:
   - **Windows:** `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\PdfToStepCamBridge\`
   - **macOS:** `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/PdfToStepCamBridge/`
2. **Controleer `config.json`:**
   - Zorg dat `api_base_url` overeenkomt met de poort van je lokale FastAPI-server:
     - `http://127.0.0.1:8620` bij starten via `.\scripts\service.ps1` / `scripts/start_tailscale.sh`
     - `http://127.0.0.1:8000` bij directe `uvicorn` met standaardpoort
   - Stel optioneel `custom_post_dir` in als je eigen `.cps` post-processors gebruikt.
3. **Activeer in Autodesk Fusion:**
   - Druk in Fusion op `Shift + S` (**Scripts and Add-Ins**).
   - Ga naar het tabblad **Add-Ins** en selecteer `PdfToStepCamBridge`.
   - Vink **Run on Startup** aan en klik op **Run**.

## Verificatie & Troubleshooting

- Binnen 10 seconden verschijnt **Tier 3 · Fusion Bridge: Online** (inclusief Fusion-versie) in de web-UI en via `GET /api/cam/health`.
- Logs worden weggeschreven naar `bridge.log` in dezelfde Add-In-map.
- Zie voor de volledige configuratie, gereedschapssynchronisatie (`GET /api/tools/export/fusion.json`) en SOP-uitleg: [docs/CNC_CAM_AND_SOP_GUIDE.md](../../docs/CNC_CAM_AND_SOP_GUIDE.md).
- De gereedschapslijst wordt gesynchroniseerd naar de Fusion-bibliotheek **Chamfer shop**. Een oudere bibliotheek met de vroegere naam (*PDF-to-STEP shop*) blijft staan; verwijder ze in Fusion als je ze niet meer gebruikt.
