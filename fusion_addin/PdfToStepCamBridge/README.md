# PdfToStepCamBridge — Lokale Fusion 360 Add-In (Tier 3)

Lokale resident Python Add-In voor Autodesk Fusion waarmee de PDF-to-STEP backend via een pull-wachtrij XCAF-gekleurde STEP-bestanden kan inladen, `.f3dhsm-template` CAM-sjablonen toepast, een bewerkbare `.f3d` opslaat en post-processt naar `.h`/`.nc`.

## Installatie in 3 stappen (Windows)

1. **Kopieer de map** `PdfToStepCamBridge/` naar:
   `%APPDATA%\Autodesk\Autodesk Fusion 360\API\AddIns\PdfToStepCamBridge\`
   *(macOS: `~/Library/Application Support/Autodesk/Autodesk Fusion 360/API/AddIns/PdfToStepCamBridge/`)*
2. **Controleer `config.json`:** Standaard wijst `api_base_url` naar `http://127.0.0.1:8000` (de lokale FastAPI-server). Pas desgewenst `custom_post_dir` aan als je eigen `.cps` post-processors gebruikt.
3. **Activeer in Fusion:**
   - Druk in Fusion op `Shift + S` (**Scripts and Add-Ins**).
   - Ga naar het tabblad **Add-Ins**, selecteer `PdfToStepCamBridge`.
   - Vink **Run on Startup** aan en klik op **Run**.

Binnen 10 seconden verschijnt **Tier 3 · Fusion Bridge: Online** in de web-UI. Logs worden weggeschreven naar `bridge.log` in dezelfde map.
