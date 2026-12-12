# Chamfer met Docker & Docker Compose

Chamfer draait volledig gecontaineriseerd (FastAPI + build123d/OCCT + React/Three.js SPA in één multi-stage image) met behoud van de **loopback-only** beveiliging op de host en volledige compatibiliteit met de lokale **Fusion 360 Bridge Add-In**, **Tailscale Serve**, **Cloudflare Tunnel** en **LAN 3D-printers**.

---

## 1. Snelstart

```bash
cp .env.example .env
# Vul in .env minimaal DEEPSEEK_API_KEY in (of zet DEEPSEEK_MOCK=true voor offline/test)
docker compose up -d --build
```

Open daarna in je browser: **http://127.0.0.1:8620** (volgt automatisch `PORT` uit `.env`, of overschrijf met `CHAMFER_PORT`).

De container publiceert standaard uitsluitend op `127.0.0.1:8620` en slaat alle blijvende data op in `./data` op de host (`jobs.db`, STEP/GLB-artefacten, gereedschappen, bankschroeven, SOP-recepten, tarieven en 3D-printervloot).

---

## 2. Optionele open-source toolchains meebouwen

Standaard bouwt het image slank en snel zonder zware extra CAD/FEM-pakketten. Met build-arguments kun je optionele vrije toolchains direct in het image opnemen:

| Build arg | Pakket in container | Functie |
|---|---|---|
| `INSTALL_FEM=1` | `gmsh` + `calculix-ccx` | 3D-mesh & CalculiX FEM voor-check op productfamilies |
| `INSTALL_SLICER=1` | `prusa-slicer` | Headless STL/3MF → G-code slicing in `/printers` & 3D-print workflow |
| `INSTALL_FREECAD=1` | `freecad-python3` | Headless FreeCAD Tier-2 CAM-backup naast Fusion 360 |

Voorbeeld (in `.env` of eenmalig op de command line):

```bash
INSTALL_FEM=1 INSTALL_SLICER=1 docker compose up -d --build
```

---

## 3. Fusion 360 Bridge Add-In op Windows / macOS

Autodesk Fusion draait op de host-machine. Omdat Docker Compose poort `127.0.0.1:8620` (uit `.env`) doorzet naar de host, werkt de bestaande **`PdfToStepCamBridge`** add-in zonder wijziging:

- `api_base_url` in `fusion_addin/PdfToStepCamBridge/config.json`: `http://127.0.0.1:8620`
- De add-in haalt STEP-modellen, `fixture_vise.step` / `softjaws.step`, `Chamfer shop` gereedschap en 7-staps SOP / 3+2 taken gewoon via `127.0.0.1:8620` op en uploadt `.f3d` + `.h`/`.nc` terug naar `./data/jobs/...`.

---

## 4. 3D-Printer Fleet Manager (`/printers`) vanuit Docker

Vanuit een standaard Docker bridge-netwerk bereikt de container direct alle LAN-IP's op je netwerk (Moonraker/Klipper, OctoPrint, PrusaLink, Bambu Lab LAN FTPS 990 + MQTT 8883). Voor services op de host zelf is `host.docker.internal` automatisch beschikbaar.

---

## 5. Extern beschikbaar maken (Tailscale of Cloudflare Tunnel)

- **Tailscale Serve (aanbevolen voor eigen werkplaats):**
  ```bash
  tailscale serve --bg 8620
  ```
- **Cloudflare Tunnel sidecar (optioneel Compose-profiel):**
  Zet `CLOUDFLARE_TUNNEL_TOKEN` en `BRIDGE_SHARED_SECRET` in `.env` en start met:
  ```bash
  docker compose --profile tunnel up -d
  ```
  De `BridgeAuthMiddleware` blijft fail-closed actief voor alle verkeer via Cloudflare.

---

## 6. Ontwikkelen met live reload

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

---

## 7. Upgraden & back-ups

Alle gegevens staan in `./data` op de host:

```bash
# Back-up maken
tar -czf chamfer-backup-$(date +%Y%m%d).tar.gz data/

# Image opnieuw bouwen na git pull
docker compose up -d --build
```
