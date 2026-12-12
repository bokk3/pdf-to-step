# Chamfer met Docker & Docker Compose

Chamfer is **Docker-first** opgezet: FastAPI + `build123d`/OCCT + React/Three.js SPA draaien samen in één multi-stage container (`ghcr.io/bokk3/chamfer:latest`) met behoud van **loopback-only** beveiliging op de host (`127.0.0.1:8620`) en volledige compatibiliteit met de lokale **Fusion 360 Bridge Add-In (`ChamferCamBridge`)**, **Tailscale Serve**, **Cloudflare Tunnel** en **LAN 3D-printers**.

```mermaid
flowchart LR
    subgraph Host["Host (Windows / Linux / macOS)"]
        Browser["Browser / Tablet\nhttp://127.0.0.1:8620"] --> Port["127.0.0.1:8620"]
        Fusion["Autodesk Fusion\nChamferCamBridge"] <--> Port
        TS["Tailscale Serve\n(optioneel)"] --> Port
        subgraph Compose["Docker Compose Stack"]
            Port --> App["chamfer container (:8000)\nFastAPI · OCCT · React SPA"]
            CF["cloudflared sidecar\n(--profile tunnel)"] --> App
            App <--> Data[("./data host volume\nSQLite · Jobs · Tools · SOPs")]
        end
    end
    App -->|"LAN"| Printers["3D Printer Fleet\nKlipper · OctoPrint · PrusaLink · Bambu"]
```

---

## 1. Snelstart

```bash
git clone https://github.com/bokk3/Chamfer.git
cd Chamfer
cp .env.example .env
# Vul in .env minimaal DEEPSEEK_API_KEY in (of zet DEEPSEEK_MOCK=true voor offline/test)
docker compose up -d --build
```

Of gebruik het voorgebouwde image vanuit GitHub Container Registry (GHCR):

```bash
docker compose pull && docker compose up -d
```

Open daarna in je browser: **http://127.0.0.1:8620** (volgt automatisch `PORT` uit `.env`, of overschrijf met `CHAMFER_PORT`).

De container publiceert standaard uitsluitend op `127.0.0.1:8620` en slaat alle blijvende data op in `./data` op de host (`jobs.sqlite3`, STEP/GLB-artefacten, gereedschappen, bankschroeven, SOP-recepten, tarieven en 3D-printervloot).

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

## 3. Fusion 360 Bridge Add-In (`ChamferCamBridge`) op Windows / macOS

Autodesk Fusion draait op de host-machine. Omdat Docker Compose poort `127.0.0.1:8620` doorzet naar de host, werkt **`ChamferCamBridge`** direct samen met de container:

- Installeer op Windows in één commando: `.\fusion_addin\install_addin.ps1`
- `api_base_url` in `config.json`: `http://127.0.0.1:8620`
- De add-in haalt STEP-modellen, `fixture_vise.step` / `softjaws.step`, `Chamfer shop` gereedschap en 7-staps SOP / 3+2 taken via `127.0.0.1:8620` op en uploadt `.f3d` + `.h`/`.nc` terug naar `./data/jobs/...`.

---

## 4. 3D-Printer Fleet Manager (`/printers`) vanuit Docker

Vanuit een standaard Docker bridge-netwerk bereikt de container direct alle LAN-IP's op je netwerk (Moonraker/Klipper, OctoPrint, PrusaLink, Bambu Lab LAN FTPS 990 + MQTT 8883). Voor services op de host zelf is `host.docker.internal` automatisch beschikbaar.

---

## 5. Extern beschikbaar maken (Tailscale of Cloudflare Tunnel)

- **Tailscale Serve (aanbevolen voor eigen werkplaats):**
  ```bash
  tailscale serve --bg 8620
  ```
  Draai je Chamfer achter een eigen Tailscale-domein of interne reverse proxy (Caddy/nginx/Traefik) zonder Cloudflare Tunnel? Voeg je hostnaam toe aan `CHAMFER_TRUSTED_HOSTS` in `.env`, bijvoorbeeld:
  ```dotenv
  CHAMFER_TRUSTED_HOSTS=chamfer.tail1234.ts.net,chamfer.lan
  ```
  Cloudflare-headers (`CF-*`) en `X-Bridge-*` forceren altijd fail-closed HMAC-authenticatie, ook als een host in `CHAMFER_TRUSTED_HOSTS` staat. `Tailscale-User-*` identity headers worden uitsluitend geaccepteerd vanaf loopback (`127.0.0.1` / `::1`, zoals `tailscale serve`).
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

# Image updaten
git pull
docker compose up -d --build
```

---

## 8. Platform- en architectuurondersteuning (`amd64` vs `arm64`)

- **`linux/amd64` (x86_64) & Windows x64:** volledig getest en aanbevolen voor productie (inclusief `ghcr.io/bokk3/chamfer:latest`).
- **`linux/arm64` (`aarch64`):** experimenteel. Upstream `cadquery-ocp` (OpenCASCADE / OCCT) Python-wheels kunnen op sommige `aarch64`-omgevingen crashen met een native segfault (`BrokenProcessPool`). Chamfer vangt dit vanaf `v0.8.0` veilig af (eenmalige herpoging op een nieuwe worker-pool, daarna directe foutmelding met exitcode/signaal zonder herhaalde AI-calls), maar voor betrouwbare CAD-compilatie raden we een **`linux/amd64`** host aan (of Docker `platform: linux/amd64` met Rosetta/binfmt op Apple Silicon).
