<p align="center"><img src="brand/chamfer-lockup.svg" alt="Chamfer" height="58"></p>

<p align="center">
  <b>From drawing to first chip — measured, machined, proven.</b><br>
  <i>Van tekening tot eerste spaan — gemeten, gefreesd, gecontroleerd.</i>
</p>

<p align="center">
  <a href="https://github.com/bokk3/Chamfer/actions/workflows/ci.yml"><img src="https://github.com/bokk3/Chamfer/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/bokk3/Chamfer/pkgs/container/chamfer"><img src="https://img.shields.io/badge/docker-ghcr.io%2Fbokk3%2Fchamfer-13767c?logo=docker&logoColor=white" alt="GHCR Docker Image"></a>
  <a href="https://github.com/bokk3/Chamfer/releases"><img src="https://img.shields.io/badge/release-v0.8.0-1d2024" alt="Release v0.8.0"></a>
  <img src="https://img.shields.io/badge/python-3.12-3776ab?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/react-19-61dafb?logo=react&logoColor=1d2024" alt="React 19">
</p>

---

**Chamfer** is a local-first, **Docker-first** CAD, CAM, 3D-Print & Shopfloor QC platform. It turns engineering drawings (vector PDF, phone photos of shopfloor sheets, hand sketches, DXF, STEP, or STL/3MF) into dimensionally exact **B-Rep STEP** models, machine-ready **7-step CAM SOPs & 3+2 toolpaths**, **verified Heidenhain / ISO NC programs**, **3D-print fleet jobs**, and **EN ISO 286 QC reports** — all running locally with zero cloud lock-in.

- **Measured:** Vector CAD PDFs are read directly from their geometry and locked; phone photos of paper workshop drawings are auto-deskewed and shadow-cleaned before extraction; deterministic `build123d` / OCCT compiles exact analytical B-Rep solids (`±0.01 mm` gate).
- **Machined:** Standardized 7-step CAM SOPs (with 4 hard CNC safety rules & existing-blank rework mode) run across **Tier 1** (instant NC skeletons), **Tier 2** (headless FreeCAD 1.1), and **Tier 3** (Autodesk Fusion `ChamferCamBridge` with 3D vise/softjaw collision fixtures) — plus a full **Additive 3D Printing & Printer Fleet Manager**.
- **Proven:** Every posted Heidenhain Klartext or ISO (`G68.2` / `G43.4`) program is replayed on a Z-map / 3+2 voxel engine against the CAD solid & vise fixture, with live WebGL voxel material removal in the browser and closed-loop EN ISO 286 QC calibration.

---

## 60-Second Docker Quickstart

```bash
git clone https://github.com/bokk3/Chamfer.git
cd Chamfer
cp .env.example .env
# Set DEEPSEEK_API_KEY in .env (or DEEPSEEK_MOCK=true for offline/demo mode)
docker compose up -d --build
```

Open **http://127.0.0.1:8620** in your browser.

| Deployment Mode | Command | Notes |
|---|---|---|
| **Standard (Local Build)** | `docker compose up -d --build` | FastAPI + OCCT/build123d + React/Three.js SPA on `127.0.0.1:8620`, persistent `./data` |
| **Prebuilt GHCR Image** | `docker compose pull && docker compose up -d` | Pulls `ghcr.io/bokk3/chamfer:latest` |
| **With Free Open-Source Toolchains** | `INSTALL_FEM=1 INSTALL_SLICER=1 INSTALL_FREECAD=1 docker compose up -d --build` | Bundles `gmsh` + `calculix-ccx`, `prusa-slicer`, and `freecad-python3` inside the container |
| **With Cloudflare Tunnel Sidecar** | `docker compose --profile tunnel up -d` | Adds zero-trust `cloudflared` edge with fail-closed HMAC auth |
| **Live-Reload Development** | `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build` | Mounts `./backend/app` with `uvicorn --reload` |

> **Full Docker & Remote Access Guide:** [docs/DOCKER.md](docs/DOCKER.md) · **Fusion 360 Add-In (`ChamferCamBridge`):** run `.\fusion_addin\install_addin.ps1` on Windows ([README](fusion_addin/ChamferCamBridge/README.md)).
>
> **Platform note:** Prebuilt container images (`ghcr.io/bokk3/chamfer`) and the native OCCT/`build123d` kernel are tested on **`linux/amd64`** (and native Windows x64). **`linux/arm64` (`aarch64`)** is currently experimental due to upstream `cadquery-ocp` / OCCT wheel stability (see [#17](https://github.com/bokk3/Chamfer/issues/17)).

---

## System Topology & Security Boundary

Chamfer binds strictly to **host loopback (`127.0.0.1:8620`)**. Remote tablets/phones connect only via **Tailscale Serve** or the optional **Cloudflare Worker + Tunnel** gateway (`cloudflare-gateway/`).

```mermaid
flowchart LR
    subgraph Clients["Shopfloor & Engineering Clients"]
        Phone["Mobile / Tablet\nPhoto · Sketch · Kiosk · QC"]
        Desktop["Engineer Browser\n3D CAD · NC Sim · Quotes"]
    end

    subgraph Edge["Zero-Trust Remote Edge (Optional)"]
        TS["Tailscale Serve\nHTTPS :8445"]
        CF["cloudflared Sidecar\n--profile tunnel + HMAC"]
    end

    subgraph Host["Workstation Host (127.0.0.1:8620 Loopback Only)"]
        subgraph Docker["Docker Container · ghcr.io/bokk3/chamfer"]
            API["FastAPI + Uvicorn\nSPA · REST · SSE (:8000)"]
            OCCT["build123d / OCCT\nB-Rep · XCAF · ISO Drawing"]
            CLI["Optional Bundled CLIs\nFreeCAD · Gmsh/ccx · Slicer"]
        end
        DATA[("./data Host Volume\nSQLite · STEP/GLB · Tools · SOPs")]
        FUS["Autodesk Fusion\nChamferCamBridge Add-In"]
    end

    subgraph LAN["Workshop LAN"]
        PRN["3D Printer Fleet\nKlipper · OctoPrint · PrusaLink · Bambu"]
    end

    Phone --> TS & CF
    Desktop --> TS & CF
    TS & CF -->|"127.0.0.1:8620"| API
    API <--> OCCT & CLI
    Docker <--> DATA
    FUS <-->|"HTTP Poll 127.0.0.1:8620"| API
    Docker -->|"LAN HTTP / FTPS / MQTT"| PRN
```

---

## End-to-End Manufacturing Workflow

```mermaid
flowchart TD
    subgraph Intake["1. Multi-Modal Intake"]
        I1["CAD PDF / Multi-Page RFQ"]
        I2["Phone Photo / Hand Sketch"]
        I3["Layered DXF / Templates / Families"]
        I4["Native STEP / STEP+PDF / STL·3MF"]
    end

    subgraph Core["2. Deterministic PartSpec & B-Rep Gate"]
        P1["Photo Deskew + Vector Reader + DeepSeek Vision"]
        P2["Typed PartSpec v2.0 / v3.0\nGeometry Lock + Missing-Dim Gate"]
        P3["build123d / OCCT Compiler\nWatertight STEP + XCAF Colours + GLB"]
        P4{"Geometry & DFM Gate\n±0.01 mm · Tooling · Self-Heal"}
    end

    subgraph Mfg["3. Dual-Process Manufacturing"]
        subgraph CNC["Subtractive CNC"]
            C1["7-Step CAM SOP Compiler\n4 Hard Safety Rules + Rework Blank Mode"]
            C2["3-Tier CAM Execution\nTier 1 Skeleton · Tier 2 FreeCAD · Tier 3 Fusion"]
            C3["Z-Map & 3+2 Voxel NC Verifier\n+ Browser WebGL Material Sim"]
        end
        subgraph FDM["Additive 3D Printing"]
            A1["Mesh DFM + Auto-Orientation"]
            A2["Headless CLI Slicer\nOrcaSlicer / PrusaSlicer / Cura"]
            A3["Fleet Queue + Bed-Clear Gate"]
        end
    end

    subgraph Shop["4. Shopfloor QC & Closed-Loop Calibration"]
        Q1["EN ISO 2D Drawing + A4 Setup Sheet + QR"]
        Q2["EN ISO 286 Tablet QC + Cycle-Time Logging"]
        Q3["Cpk Drift & Quoting v2 Auto-Calibration"]
    end

    I1 & I2 --> P1 --> P2
    I3 --> P2
    I4 --> P3
    P2 --> P3 --> P4
    P4 -->|"Discrepancy (max 3 retries)"| P1
    P4 -->|"Verified B-Rep"| CNC & FDM & Q1
    C1 --> C2 --> C3 --> Q2
    A1 --> A2 --> A3 --> Q2
    Q2 --> Q3
```

---

## 3-Tier Hybrid CAM & Safety Gate Flow

```mermaid
flowchart LR
    SPEC["Verified PartSpec + B-Rep STEP\n+ tools.json + vises.json"] --> SOP["7-Step CAM SOP Compiler\nF = S × pitch · Stock-to-Leave\nJaw Clearance · Rework REF Filter"]
    SOP --> ROUTER{"CAM Tier Router"}

    ROUTER -->|"Tier 1 (Instant)"| T1["Heidenhain TNC 640/620\n& ISO G-Code Skeleton"]
    ROUTER -->|"Tier 2 (Headless)"| T2["FreeCAD 1.1 Worker\nmodel_cam.FCStd + .h/.nc"]
    ROUTER -->|"Tier 3 (Workstation)"| T3["Fusion ChamferCamBridge\n.f3d + Op1 Vise / Op2 Softjaws + .h/.nc"]

    T1 & T2 & T3 --> VER["Z-Map / 3+2 Voxel NC Verifier\nGouges · Rapids · Tap Depth · Vise Collisions"]
    VER --> SIM["Browser 3+2 / 5-Axis Simulator\nTrunnion/Spindle + Live WebGL Voxel Carving"]
```

---

## Key Capabilities (v0.1.0 – v0.7.0)

| Domain | Highlights |
|---|---|
| **Intakes & Vision** | Vector-first CAD PDF extraction with geometry lock, CamScanner-style automatic phone photo deskew & shadow normalization (`photo_preprocess.py`), ArUco A4 hand-sketch intake, layered DXF, native STEP, STEP+PDF Dual-Input Face Binder, and multi-page RFQ batch splitting. |
| **Deterministic CAD & Standards** | Native `build123d` / OCCT B-Rep STEP with XCAF AP214/AP242 CAM face colours, 6-face + `SPATIAL_XYZ` 3+2 planes, generic `ProfileGroove` (DIN 650 T-slot, DIN 6885 keyway, dovetail, O-ring, **24° trapezoid seal groove**), Layer-0 PMI (`ProcessAttribute`), 6 parametric templates (incl. **EN 1092-1 DN50–DN200 flat flange**), and 4 Zero-AI product families (incl. exact B-spline `involute_gear_spline` + Lewis/CalculiX FEM pre-check). |
| **CNC CAM, SOP & Verification** | Standardized **7-Step CAM SOP Engine** with 4 server-enforced CNC safety rules and **Existing Blank / Rework Mode** (`rework_blank_mode` + `REF` features), heavy metric tooling (`M3–M20` + ball end mills + `Ø16` steel), Op 1 3D vise & Op 2 softjaw fixtures, Turn-Mill ISO `G50/G96` lathe cycles, **Heidenhain & ISO (`G68.2`/`G43.4`) 3+2 Voxel NC verification**, and live WebGL voxel material removal in the browser. |
| **3D Printing & Fleet Manager** | Dual-process `Machining` ↔ `3D Printing` lens, STL/3MF overhang & wall-thickness DFM, vendor-agnostic headless slicing (OrcaSlicer / PrusaSlicer / CuraEngine), and live `/printers` Fleet Manager for **Klipper/Moonraker**, **OctoPrint**, **PrusaLink**, and **Bambu Lab LAN-mode** with mandatory *"Bed clear?"* gate (`HTTP 409`). |
| **Shopfloor QC & Closed Loop** | EN ISO 2D detail drawings (PDF/SVG/DXF), A4 setup sheets with QR codes, touchscreen Kiosk (`/kiosk`), **EN ISO 286 QC** tablet inspection + PDF reports, Multi-Machine **Quoting v2**, and statistical **Cpk / cycle-time closed-loop calibration** (`/accuracy`). |

---

## Documentation Sitemap

| Document | Purpose |
|---|---|
| **[docs/DOCKER.md](docs/DOCKER.md)** | Docker Compose setup, optional FEM/Slicer/FreeCAD build args, GHCR pulls & Cloudflare tunnel sidecar |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | Core system architecture, 6-stage pipeline contract, security invariants & repo layout |
| **[docs/ARCHITECTUUR_FILOSOFIE_V6.md](docs/ARCHITECTUUR_FILOSOFIE_V6.md)** | 8 engineering principles & 5-Layer decision tree (Geometry vs. Dimensioning vs. Manufacturing Intent) |
| **[docs/README.md](docs/README.md)** | Complete index of workshop, CAM SOP, 3D printing, Turn-Mill, 5-axis, FEM & QC guides |
| **[fusion_addin/ChamferCamBridge/README.md](fusion_addin/ChamferCamBridge/README.md)** | 1-script Windows/macOS install for the Autodesk Fusion 360 Bridge Add-In |
| **[CHANGELOG.md](CHANGELOG.md)** · **[ROADMAP.md](ROADMAP.md)** | Strict SemVer (`0.x.y`) release history & upcoming milestones |
| **[CONTRIBUTING.md](CONTRIBUTING.md)** · **[SECURITY.md](SECURITY.md)** | Contributor workflow, test order rules, and security boundaries |
| **[brand/README.md](brand/README.md)** · **[website/README.md](website/README.md)** | Brand kit (`make-brand.mjs`) and bilingual NL/EN Starlight docs site |
