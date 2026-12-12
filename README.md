<p align="center"><img src="brand/chamfer-lockup.svg" alt="Chamfer" height="56"></p>

<p align="center"><b>From drawing to first chip — measured, machined, proven.</b><br>
<i>Van tekening tot eerste spaan — gemeten, gefreesd, gecontroleerd.</i></p>

**Chamfer** reads an engineering drawing (PDF, DXF, sketch or STEP), builds a dimensionally exact B-Rep STEP model,
sets up the machining in Autodesk Fusion and delivers a Heidenhain program that has been re-machined against the
model before it reaches the machine — running locally on a Windows workstation.

- **Measured:** CAD PDFs are read from their vectors (lines, arcs, bolt circles) and snapped to the drawing grid;
  the LLM only labels loops, a deterministic builder makes the PartSpec and a geometry lock protects measured values.
- **Machined:** a complete Fusion CAM project in a fixed 7-step shop sequence (or 3+2 for free-form parts), with
  your own tool library and cutting data.
- **Proven:** every posted Heidenhain program is replayed on a Z-map of the stock and compared with the model
  (gouges, leftover, rapids through material, taps deeper than the hole).

> Chamfer was previously called *PDF → STEP*. Code identifiers keep the old name on purpose (repository and folder
> names, Python packages, the `PdfToStepCamBridge` add-in folder, API paths, `pts.*` browser keys) so existing
> installations keep working. Brand assets live in [brand/](brand/README.md); the public website and documentation
> (Astro + Starlight, NL/EN) in [website/](website/README.md).

> **Documentation:** the public guides are in [website/src/content/docs](website/src/content/docs/docs/); the
> engineering guides in [docs/README.md](docs/README.md) and the formal specifications in [docs/specs/](docs/specs/)
> with [ARCHITECTURE.md](ARCHITECTURE.md) as the core contract.

![pipeline](https://img.shields.io/badge/pipeline-drawing%20%E2%86%92%20STEP%20%E2%86%92%20Fusion%20CAM%20%E2%86%92%20Heidenhain%20NC%20%E2%86%92%20NC%20check-13767c)
![version](https://img.shields.io/badge/release-v6.1-1d2024)
![python](https://img.shields.io/badge/python-3.12-3776ab)
![react](https://img.shields.io/badge/react-19-61dafb)

## Architecture & Pipeline Overview

```text
  INTAKES
  ├── 2D PDF / Multi-Page RFQ ──► PyMuPDF parse + DeepSeek Vision (PartSpec) + Complexity Gatekeeper
  ├── STEP + PDF Dual-Input   ──► Native B-Rep (zero loss) + interactive PDF↔B-Rep Face Binder + 3D-DFM v3
  ├── Turn-Mill (Lathe/Y-Ax)  ──► PartSpec v3.0 revolve profile (RADIUS r_mm, z_mm) + radial/axial C/Y features
  ├── Parametric Families     ──► Zero-AI-CAD intake → deterministic build123d (Flange Hub, Wheel, Impeller)
  └── DXF / STEP / Sketch A4  ──► Deterministic DXF parser / STEP recognizer / ArUco photo rectification / 2D Sketchpad
                │
                ▼
  GEOMETRY, VERIFICATION & ENGINEERING
  ├── Deterministic build123d / OCCT compiler → watertight B-Rep STEP (XCAF AP214/AP242 CAM face colours) + GLB
  ├── Geometry Gate (±0.01 mm), Self-Heal (max 3), Tool-Library DFM v2 & B-Rep 3D-DFM v3, 5-Axis Accessibility
  ├── Local Headless FEM Pre-Check (Gmsh + CalculiX ccx + vertex-coloured stress GLB + analytical fallback)
  └── EN ISO 2D Drawing (PDF/SVG/DXF), A4 Setup Sheet + QR, Op 2 Softjaws, Rev A vs Rev B Boolean Diff
                │
                ▼
  CAM, SHOPFLOOR, QC & ERP
  ├── 3-Tier Hybrid CAM Engine: Tier 1 (Heidenhain/ISO NC Skeleton) · Tier 2 (FreeCAD 1.1.4 Headless) · Tier 3 (Fusion 360 Bridge)
  ├── 7-Step CAM SOP Engine (v5.5): Standardized Alu/Steel SOPs → 4 hard CNC safety rules → FreeCAD & Fusion execution
  ├── Multi-Setup 85%-Handoff (Op 1..N + From Preceding Setup + Softjaws + Holder Collision Gate) & Turning ISO NC (G50/G96)
  └── EN ISO 286 QC Tablet Inspection & PDF Reports · Shopfloor Kiosk (/kiosk) · Quoting v2 · Watch-Folder · Webhooks · ERP Export
```

## Capabilities by Release

### Core CAD, DFM, ISO Drawings & Shopfloor (v1.0 – v2.5)
- **Native B-Rep STEP (never mesh-to-STEP):** Typed Pydantic `PartSpec` → deterministic `build123d` / Open CASCADE compiler → verified single watertight solid with ±0.01 mm bounding-box check and self-healing (up to 3 iterations).
- **CAM-Coloured XCAF STEP (AP214 / AP242):** Threads blue, fits IT ≤ 7 red, counterbore/countersink purple, fine finishes amber, G54 datum green (`data/config/cam_colors.json`).
- **EN ISO 2D Detail Drawings:** First-angle orthographic + isometric views, baseline dimensions, ISO callouts, EN ISO 5457 frame & 7200 title block (`DRAFT` watermark until verified) exported as vector PDF, SVG, and layered DXF.
- **Shop-Aware DFM & Raw Blank Advisor:** Validates against your tool library (`/tools`, Fusion 360 `.json` / CSV import) and selects the smallest standard raw blank from `data/config/stock_catalog.json`.
- **Multi-Sided & 3+2 (`PartSpec v2.0`), Softjaws & Revision Diff:** 6 faces + tilted `SPATIAL_XYZ` planes, 3-axis vs 5-axis setup plans, one-click Op 2 softjaws (`softjaws.step`), B-Rep boolean Rev A vs Rev B diff, and deterministic quoting.
- **Batch RFQ Intake, Templates, 2D Sketchpad & Self-Learning (`/accuracy`):** Multi-page RFQ splitter (`/batches`), AST-safe parametric templates (`/templates`), interactive 2D face sketchpad (`Schets`), and golden-dataset few-shot feedback loop.

### CNC NC Skeletons, EN ISO 286 QC, Kiosk & ERP Integrations (v3.0)
- **Deterministic NC Skeletons:** Heidenhain TNC 640 / 620 Klartext (`BEGIN PGM`, `BLK FORM`, `CYCL DEF 200/203/207/251/252`, `M30`) and ISO G-code (`G54`, `G81/G83/G84`) generated directly from `PartSpec`, `tools.json`, and editable machine profiles (`data/config/machines.json`, editable in `/settings/machines`).
- **EN ISO 286 QC Module (`/jobs/:id/qc`):** Exact ISO 286-2 tolerance lookup (`H7`, `g6`, `h6`, `js6`, etc.), auto-generated inspection plans, touch-friendly tablet measurement entry with live `PASS`/`WARN`/`FAIL` badges, and printable PDF inspection reports.
- **Shopfloor Kiosk & Tailscale Identity (`/kiosk`):** Big-button touchscreen kiosk with live camera QR scanner (`BarcodeDetector` + manual fallback), active job queue, and Tailscale user/role resolution (`GET /api/auth/me`).
- **Watch-Folder, HMAC-SHA256 Webhooks & ERP Export:** Automatic `data/inbox/incoming/` ingest, persistent SQLite webhook outbox with retry + HMAC-SHA256 signatures, and `JSON`/`CSV`/`XML` ERP exports (`/settings/integrations`).

### 3-Tier Hybrid CAM Engine (v3.5 + Live FreeCAD 1.1.4 & Fusion 360 Bridge)
- **Tier 1 (`cycle_template`):** Instant deterministic Heidenhain/ISO cycle skeleton (always online, zero external dependencies).
- **Tier 2 (`freecad_headless`):** Headless FreeCAD 1.1.4 CAM execution (`Path.Main.Job` + `ToolBit` + `PostProcessorFactory`) producing real 2.5D/3D toolpaths (`model_cam.FCStd` + `.h`/`.nc` + toolpath preview). Live-verified on Windows with FreeCAD 1.1.4 (including sibling `bin\python.exe` launcher and deterministic Heidenhain Klartext exporter).
- **Tier 3 (`fusion_bridge`):** Local Autodesk Fusion 360 resident Add-In (`fusion_addin/PdfToStepCamBridge`) polling the local backend queue, applying `.f3dhsm-template` CAM templates, saving editable `.f3d` projects, and post-processing via Fusion `.cps` posts.
- **Unified Tool Sync & Safety Header:** Single source of truth in `data/config/tools.json` syncing to FreeCAD ToolBits (`POST /api/tools/sync-freecad`) and Fusion 360 (`GET /api/tools/export/fusion.json`), with mandatory CNC safety headers (`PROGRAMMA NIET GEVOLGD IN SIMULATIE`).

### STEP + PDF Dual-Input & 3D-DFM v3 (v4.0)
- **Complexity Gatekeeper:** Automatically detects complex 3D / multi-axis / freeform drawings (`awaiting_step`) so operators attach the native customer STEP instead of reconstructing complex 3D from 2D PDF.
- **Interactive B-Rep Face Binder (`StepFaceBinder`):** Preserves 100% of the customer STEP geometry untouched while binding 2D PDF callouts (tolerances, threads, surface roughness `Ra`) to exact B-Rep `face_index` entities and exporting XCAF AP214/AP242 annotated STEP.
- **3D-DFM v3 (`OCP` + `trimesh`):** Geometric wall-thickness raycasting, internal fillet-radius verification, and deep-pocket aspect ratio checks highlighted directly on the 3D viewer.

### Turn-Mill Rotational CAD & CAM (v4.5)
- **Rotational `PartSpec v3.0`:** Deterministic `build123d.revolve()` compiled strictly from **RADIUS** `(r_mm, z_mm)` profiles plus radial/axial C/Y-axis milled flats, cross-holes, and keyways.
- **ISO Turning NC Generator:** Strict **RADIUS → DIAMETER (`X = 2 × r_mm`)** conversion, mandatory **`G50 Smax`** spindle clamp before every **`G96`** constant surface speed block, and `G71`/`G70`/`G74`/`G75`/`G76` turning/grooving/threading cycles plus rotational QC and Fusion `TurningOperation` handoff.

### 5-Axis Accessibility, Multi-Setup 85%-Handoff & Quoting v2 (v4.8)
- **5-Axis Accessibility Engine:** B-Rep normal & holder-cone analysis computing exact `(A, C)` indexing angles and Heidenhain `PLANE SPATIAL` orientations, with 3D accessibility colour overlay.
- **Multi-Setup Linked Fusion 85%-Handoff:** Automatic Op 1..N setup plan with `From Preceding Setup` stock carry-over, Op 2 `softjaws.step` fixture attachment, and a hard **`READY_FOR_CAM_REVIEW`** safety gate whenever 5-axis simultaneous toolpaths or `ERROR` holder collisions are detected.
- **Multi-Machine Quoting v2:** Compares 3-axis, 3+2, 5-axis, and Turn-Mill machine rates (`data/config/quoting_rates_v2.json`), auto-upgrades estimates to `cam_verified` once CAM cycle time is known, and feeds straight into ERP exports.

### Parametric 3D Product Families & Local Headless FEM Pre-Check (v5.0)
- **Deterministic Product Families (`/families`):** Built-in engineering families compiled with `build123d` — `precision_flange_hub` (ISO/DIN flange hubs), `monoblock_wheel` (ETRTO bead-seat rim + spokes + PCD), and `open_impeller` (swept logarithmic/3D blades + hub/shroud) — via Zero-AI-CAD intake (`POST /api/families/{id}/intake`).
- **Invariants First & Watertight B-Rep Gate:** Physically invalid parameters are rejected with structured HTTP `422` invariant errors before CAD runs; compiled solids pass watertightness, single-solid, and XCAF checks.
- **Local Headless FEM Pre-Check:** Optional local `Gmsh` tetrahedral meshing + `CalculiX ccx` static von Mises stress & safety-factor solver outputting a vertex-coloured `fem_stress.glb` 3D overlay — with automatic `< 10 ms` analytical fallback when Gmsh/ccx are not installed, and mandatory engineering-disclaimer gating (pre-check only, not a certified FEA approval).

### Standardized 7-Step CAM SOP Engine (v5.5)
- **Deterministic Shop-Floor SOPs:** Editable JSON Standard Operating Procedures (`data/cam_sops/standard_milling_alu.json`, `standard_milling_steel.json`) enforcing the exact 7-step machining sequence:
  1. `face_mill` (vlakfrezen) → 2. `rough_adaptive` (ruwen, radial/axial step + stock-to-leave) → 3. `finish_contour` (nafrezen wanden/bodem op maat) → 4. `spot_drill` (centerboren) → 5. `peck_drill` (boren met spaanbreken) → 6. `rigid_tap` (synchroon tappen) → 7. `chamfer_deburr` (afbramen).
- **4 Hard CNC Safety Rules (Server-Side Gate):**
  1. Rigid-tap feed locked deterministically to `F = S × pitch_mm` (overriding any manual/template feed mismatch).
  2. Core drill diameter verified against ISO metric tap table (`M3`–`M20`, e.g. `Ø6.8 mm` for `M8 × 1.25`).
  3. Roughing stock-to-leave (`≥ 0.20 mm` radial, `≥ 0.10 mm` axial) strictly positive whenever a finishing step follows.
  4. Spot-drill depth & chamfer `Z` offset clamped safely to prevent tool collisions.
- **Dual-Tier Execution:** Executes natively in **Tier 2 FreeCAD 1.1.4** (`mode="sop_7step"` with separate rough/finish `ToolController` feeds, `Path.Op.Custom` rigid-tap `CYCL DEF 207`/`M29+G84` injection, and `Path.Op.Deburr`) and **Tier 3 Fusion 360 Bridge** (`execute_sop_operations`), with a dedicated **"7-Staps CAM SOP (v5.5)"** tab inside `CamOrchestratorPanel`.

### v6.1 — Vector-First Drawings, Machine-Ready Fusion CAM, NC Check & 3+2 Free-Form Parts
- **Vector-first drawing reading:** CAD-exported PDFs are read from their vector paths (exact lines and arcs, snapped to
  the drawing grid, polar patterns and bolt circles); the LLM only *labels* the loops it is shown, a deterministic
  builder makes the PartSpec, and a geometry lock keeps AI corrections from moving measured geometry.
- **Reference exercises end-to-end:** all 7 reference workshop exercises run drawing → PartSpec → STEP → 7-step SOP → Fusion `.f3d`
  → Heidenhain NC with every operation generated (face, perimeter rough/finish, contours, pockets, islands, steps,
  spot / drill / countersink / tap, chamfers on every rim).
- **Z-map NC check** (`app/services/cam/nc_verify.py`): every posted Heidenhain program is replayed against the CAD
  model (RL/RR contour programming, drilling/tapping cycles) — gouges, leftover, rapids through material, taps deeper
  than the drilled hole. Result in the NC header, the task warnings and `nc_verify.json/.png`. It found (and the
  pipeline now avoids): pocket / island / step finishes on the wrong side of their contour, countersinks 0.2 mm too
  deep, Heidenhain `wear` compensation offsetting twice, and operations the Fusion post silently skipped.
- **3+2 CAM for free-form STEP parts** (`app/services/cam_5ax/fusion_3plus2.py` + add-in `execute_3plus2`): the
  multi-setup plan becomes real toolpaths — Op 1 in the vise on clamping stock, Op 2 flipped with stock from Op 1;
  per indexed direction 3D adaptive roughing, rest machining and steep & shallow finishing, holes centred and drilled
  along their own axes (incl. tilted ports), `PLANE SPATIAL` in the Heidenhain output. Verified on an air-cooled
  model-engine block (468 faces, 18 fins, 34/34 operations) and its cylinder head (33/33). NC stays behind the
  5-axis review gate.
- **Free-form STEP intake:** polygonal hidden-line projection for heavy parts (seconds instead of minutes per view).
- **Shop tool library** synced to Fusion ("Chamfer shop"); CAM runs and `.f3d` downloads carry a timestamp.

## Documentation (`docs/`)

| Document | Audience & Contents |
|---|---|
| [docs/HANDLEIDING_IN_GEWONE_TAAL.md](docs/HANDLEIDING_IN_GEWONE_TAAL.md) | **Start here (Dutch, plain language):** clear, jargon-free walkthrough of the entire platform |
| [docs/CLOUDFLARE_REMOTE_ACCESS.md](docs/CLOUDFLARE_REMOTE_ACCESS.md) | **Remote access (`https://cad.example.com`):** Cloudflare Worker + Tunnel, Proton Authenticator 2FA QR, watchdog & troubleshooting |
| [docs/README.md](docs/README.md) | Documentation index organized by role (Operator, CAM Programmer, Engineer/Quoting, Admin) |
| [docs/CNC_CAM_AND_SOP_GUIDE.md](docs/CNC_CAM_AND_SOP_GUIDE.md) | v3.0 NC Skeletons, v3.5 3-Tier CAM, v5.5 7-Step CAM SOP, FreeCAD 1.1.4 setup & Fusion 360 Bridge guide |
| [docs/DUAL_INPUT_TURNMILL_5AX.md](docs/DUAL_INPUT_TURNMILL_5AX.md) | v4.0 STEP+PDF Dual-Input & 3D-DFM v3, v4.5 Turn-Mill (RADIUS/DIAMETER, `G50`/`G96`), v4.8 5-Axis & Quoting v2 |
| [docs/PARAMETRIC_FAMILIES_AND_FEM.md](docs/PARAMETRIC_FAMILIES_AND_FEM.md) | v5.0 Parametric Product Families (`flange_hub`, `monoblock_wheel`, `open_impeller`) & Local Headless FEM Pre-Check |
| [docs/WORKSHOP_QC_ERP_OPERATIONS.md](docs/WORKSHOP_QC_ERP_OPERATIONS.md) | v3.0 EN ISO 286 QC, Shopfloor Kiosk (`/kiosk`), Watch-Folder, Webhooks, ERP Export, Machineprofielen & Tailscale |
| [fusion_addin/PdfToStepCamBridge/README.md](fusion_addin/PdfToStepCamBridge/README.md) | Quick install & config reference for the Autodesk Fusion 360 Bridge Add-In |
| [HANDOFF_STATUS.md](docs/archive/HANDOFF_STATUS_V3_0-V5_5.md) & [ROADMAP.md](ROADMAP.md) | Historical milestone log and roadmap |

## Requirements

### Core (Required)
- **Python 3.12** (`build123d` / `OCP` wheels), [uv](https://docs.astral.sh/uv/) recommended
- **Node.js 20+**
- Optional: [DeepSeek](https://platform.deepseek.com) API key (without one, the app runs with an offline mock and all deterministic workflows — DXF, STEP, Dual-Input, Turn-Mill, Templates, Product Families, CAM, QC — work 100% offline)

### Optional Local Engineering & Shopfloor Integrations
- **[FreeCAD 1.1+](https://www.freecad.org/)** (tested with **FreeCAD 1.1.4** on Windows at `C:\Program Files\FreeCAD 1.1\bin\FreeCADCmd.exe`) — enables Tier 2 Headless CAM & 7-Step CAM SOP toolpaths
- **Autodesk Fusion 360** + local `PdfToStepCamBridge` Add-In — enables Tier 3 CAM templates, Multi-Setup 85%-Handoff, and 7-Step SOP execution in Fusion
- **[Gmsh](https://gmsh.info/)** + **[CalculiX `ccx`](http://www.calculix.de/)** — enables full 3D tetrahedral FEA in v5.0 (falls back cleanly to `< 10 ms` analytical pre-check when absent)
- **[Tailscale](https://tailscale.com)** — remote HTTPS access over tailnet (`tailscale serve`) and operator identity headers

## Quick Start

```bash
git clone <repository-url> chamfer && cd chamfer

cd backend
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e ".[dev]"      # Windows: .venv\Scripts\python.exe
cd ../frontend && npm install && npm run build && cd ..

cp .env.example .env                                     # optionally set DEEPSEEK_API_KEY
```

Run it:

| Platform | Command | Result |
|---|---|---|
| Windows | `.\scripts\service.ps1` | API + UI on `127.0.0.1:8620`, published with `tailscale serve` on `:8445` |
| Windows (autostart) | `.\scripts\service.ps1 install` | Same + scheduled task (sign-in + every 5 min) keeping API & tailnet alive |
| Linux / macOS | `scripts/start_tailscale.sh` | API + UI on `127.0.0.1:8620`, published on the tailnet |
| Any (dev) | `scripts/dev.sh` / `.\scripts\dev.ps1` | FastAPI with reload + Vite on `127.0.0.1:5620` |
| Docker | `docker compose up -d --build` | Multi-stage container on `127.0.0.1:8620`, persistent `./data` volume ([docs/DOCKER.md](docs/DOCKER.md)) |

Open `http://127.0.0.1:8620` locally or `https://<machine>.<tailnet>.ts.net:8445` on your tailnet.
Manage the Windows service with `.\scripts\service.ps1 status | stop | restart | uninstall` (logs in `logs/`).

## Configuration

All settings live in `.env` (loaded from project root or `backend/.env`; see [.env.example](.env.example)):

| Variable | Default | Purpose |
|---|---|---|
| `DEEPSEEK_API_KEY` | – | Server-side only, never sent to the browser |
| `DEEPSEEK_VISION_MODEL` / `DEEPSEEK_CODE_MODEL` | `deepseek-flash` / `deepseek-v4-pro` | Extraction + critic / complex-3D fallback |
| `DEEPSEEK_THINKING` / `DEEPSEEK_MOCK` | `enabled` / `false` | Reasoning mode / force offline mock |
| `HOST` / `PORT` | `127.0.0.1` / `8000` (`8620` via scripts) | Strictly loopback-only (`HOST` validated) |
| `MAX_HEAL_RETRIES` / `SANDBOX_TIMEOUT_S` | `3` / `15.0` | Self-healing budget & sandbox limit |
| `STEP_SCHEMA` / `ENABLE_XCAF_CAM_COLORS` | `AP214` / `true` | `AP214` or `AP242`, XCAF CAM face colours |
| `DFM_*` | §8 defaults | Corner radius 1.5 mm, hole depth 5×D, pocket 4×R, wall 1.5 mm, bbox ±0.01 mm |
| `PUBLIC_TAILSCALE_URL` | – | Base URL encoded in drawing & setup-sheet QR codes |
| `MAX_CONCURRENT_JOBS` | `2` | Parallel batch child jobs (RAM/CPU guard) |
| `ENABLE_FEW_SHOT_HINTS` / `FEW_SHOT_MAX_TOKENS` | `true` / `1200` | Golden-dataset corrections injected into extraction prompt |
| `WATCHFOLDER_ENABLED` / `WATCHFOLDER_POLL_S` | `true` / `1.0` | Auto-ingest `data/inbox/incoming/` (`WATCHFOLDER_STABILITY_S=1.5`) |
| `WEBHOOK_WORKER_ENABLED` / `WEBHOOK_POLL_S` | `true` / `2.0` | SQLite HMAC-SHA256 webhook outbox worker |
| `ERP_CSV_DELIMITER` | `;` | Default CSV separator (`;` or `,`) for ERP exports |
| `FREECAD_CMD` / `FREECAD_TIMEOUT_S` | auto-detect / `180` | Path to `FreeCADCmd.exe` / `freecadcmd` & timeout |
| `FUSION_HEARTBEAT_TTL_S` | `15` | Seconds before Fusion 360 Bridge is shown offline |
| `GMSH_CMD` / `CCX_CMD` | auto-detect | Optional `gmsh` & CalculiX `ccx` paths (`FEM_GMSH_TIMEOUT_S=30`, `FEM_CCX_TIMEOUT_S=120`) |
| `BRIDGE_SHARED_SECRET` / `PUBLIC_BRIDGE_URL` / `CLOUDFLARE_TUNNEL_NAME` | – | Optional Cloudflare Worker + `cloudflared` authenticated remote bridge (`https://cad.example.com`) |

## UI Routes

| Route | View |
|---|---|
| `/` | Main Chamfer workspace (PDF/3D split view, Spec Editor, Sketchpad, CAM/SOP, 5-Ax, Dual-Input, Turn-Mill, FEM) |
| `/families` | Parametric 3D Product Families Configurator (`precision_flange_hub`, `monoblock_wheel`, `open_impeller`) |
| `/kiosk` | Shopfloor Kiosk (touchscreen queue + live camera QR scanner) |
| `/shopfloor/:jobId` | Read-only tablet viewer (section planes, CAM colour filter, tap-a-face tolerances & tooling) |
| `/jobs/:jobId/qc` | EN ISO 286 QC Tablet Inspection & printable PDF reports |
| `/batches` · `/batches/:id` | Multi-page RFQ batch dashboard & ZIP download |
| `/templates` · `/templates/:id` | Parametric 2.5D part templates |
| `/tools` | Shop tool library (Fusion 360 / CSV import + FreeCAD/Fusion sync) |
| `/quote/:jobId` · `/compare/:oldId/:newId` | Quoting calculator & Rev A vs Rev B 3D boolean diff |
| `/accuracy` | Self-learning accuracy dashboard, golden dataset & prompt registry |
| `/settings/machines` · `vises` · `rates` · `integrations` | Machine profiles (milling CRUD + lathes), vises, shop rates, watch-folder & webhooks |

## API Reference

### Intake, Jobs, Drawings & Core Engineering (v1.0 – v2.5)
| Method | Endpoint | Purpose |
|---|---|---|
| `POST` | `/api/jobs` · `/from-dxf` · `/from-step` · `/from-sketch` · `/blank` | Create job from PDF, DXF, STEP, A4 sketch photo, or blank sketchpad |
| `GET` | `/api/jobs` · `/api/jobs/{id}` · `/api/jobs/{id}/events` | List, detail, and SSE live pipeline status |
| `PATCH` | `/api/jobs/{id}/spec` · `POST …/reextract` · `…/verify` | Instant deterministic rebuild (~1 s), AI re-extract, sign-off |
| `POST` | `/api/jobs/{id}/drawing` · `…/setup-sheet` | Generate EN ISO drawing (PDF/SVG/DXF) & A4 setup sheet |
| `GET` | `/api/jobs/{id}/artifacts/{name}` · `…/shopfloor` | Download STEP/GLB/PDF/DFM artifacts (`?version=n`) & tablet payload |
| `POST` | `/api/batches` · `GET /api/batches/{id}/download-zip` | Multi-page RFQ batch split & ZIP export |
| `GET` · `PUT` | `/api/config/tools` · `/stock` · `/vises` · `/shop-rates` | Tool library, raw stock, vises & shop rates |
| `GET` · `POST` | `/api/jobs/{id}/setup-plan` · `…/softjaws` · `…/quote` · `/api/revisions/diff` | 3+2 setups, Op 2 softjaws, quoting v1, B-Rep Rev diff |
| `GET` · `POST` | `/api/templates` · `/api/feedback/dashboard` · `/api/prompts` · `/api/health?deep=true` | Templates, self-learning telemetry, prompts & health |

### CNC NC Skeletons, EN ISO 286 QC, Kiosk & ERP (v3.0)
| Method | Endpoint | Purpose |
|---|---|---|
| `GET` · `PUT` | `/api/machines` | List & save CNC milling machine profiles (`data/config/machines.json`) |
| `POST` · `GET` | `/api/jobs/{id}/nc/generate` · `/api/jobs/{id}/nc` · `…/{aid}/download` | Generate & download Heidenhain Klartext / ISO G-code skeletons |
| `GET` · `POST` · `PATCH` | `/api/iso286/lookup` · `/api/jobs/{id}/qc/plan[.pdf]` · `…/qc/sessions` · `/api/qc/sessions/{sid}/measurements` · `…/report.pdf` | ISO 286 lookup, QC plans, measurement sessions & PDF reports |
| `GET` · `POST` · `PUT` | `/api/integrations/watchfolder/{status,scan}` · `…/webhooks[/{deliveries,test}]` | Watch-folder control & HMAC-SHA256 webhook outbox |
| `GET` | `/api/jobs/{id}/export/erp.{json,csv,xml}` · `/api/batches/{id}/export/erp.csv` | ERP exports (auto-enriched with Quote v2 when present) |
| `GET` | `/api/auth/me` · `/api/kiosk/jobs` | Tailscale user/role identity & kiosk job queue |

### 3-Tier Hybrid CAM & 7-Step CAM SOP (v3.5 & v5.5)
| Method | Endpoint | Purpose |
|---|---|---|
| `GET` · `PUT` | `/api/cam/health` · `/api/cam/config` | Live status of Tier 1/2/3 engines & CAM configuration |
| `GET` · `POST` | `/api/jobs/{id}/cam/recommend` · `…/cam/run` · `…/cam/tasks` | Recommend tier, execute CAM job & download CAM artifacts |
| `GET` · `POST` | `/api/cam/fusion/{templates,heartbeat,queue/next,queue/{tid}/complete,queue/{tid}/fail}` | Fusion 360 Bridge pull-queue & template endpoints |
| `GET` · `POST` | `/api/tools/export/fusion.json` · `/api/tools/sync-freecad` | Sync `tools.json` to Fusion 360 & FreeCAD ToolBits |
| `GET` · `PUT` | `/api/cam/sops` · `/api/cam/sops/{sop_id}` | List & edit 7-Step CAM SOP definitions (Alu / Steel) |
| `POST` · `GET` | `/api/jobs/{id}/cam/sop/{preview,run,runs}` | Validate 4 CNC safety rules, execute 7-step SOP & inspect history |

### Dual-Input, Turn-Mill, 5-Axis & Product Families / FEM (v4.0 – v5.0)
| Method | Endpoint | Purpose |
|---|---|---|
| `POST` · `GET` · `PATCH` | `/api/jobs/dual-input` · `…/{id}/attach-step` · `…/force-2-5d` · `…/dual-input/{inventory,bindings,export-xcaf}` · `…/dfm-3d` | STEP+PDF Dual-Input, Face Binder, XCAF export & 3D-DFM v3 |
| `GET` · `POST` | `/api/lathes` · `/api/turn-mill/validate-profile` · `/api/jobs/turn-mill` · `…/from-turn-mill-pdf` · `…/{id}/turn-mill/{state,compile,nc}` | Lathe profiles, rotational CAD compile & ISO turning NC (`G50`/`G96`) |
| `GET` · `POST` | `/api/quoting-rates-v2` · `/api/jobs/{id}/accessibility` · `…/multi-setup/{plan,send-to-fusion,{hid}/approve}` · `…/quote-v2` | 5-Axis `(A,C)` accessibility, Multi-Setup Fusion 85%-Handoff & Quoting v2 |
| `GET` · `POST` | `/api/families` · `/api/families/{fid}/{intake,validate,build}` · `/api/jobs/{id}/fem-precheck` | Parametric Product Families (Zero-AI-CAD) & Local Headless FEM Pre-Check |

## Tests

```bash
# Run the full backend test suite (250+ test functions; offline with mocked LLM)
cd backend && .venv/bin/python -m pytest -q

# Run live FreeCAD 1.1.4 + CAM + SOP tests (when FreeCAD 1.1+ is installed locally)
cd backend && .venv/bin/python -m pytest tests/test_v35_hybrid_cam.py tests/test_v55_cam_sop.py -v

# Frontend TypeScript check + production bundle
cd frontend && npm run build

# Round-trip extraction benchmark (synthetic ISO drawings -> pipeline -> diff)
cd backend && .venv/bin/python -m app.services.roundtrip_bench --llm oracle --n 5
```

## Project Layout

```text
pdf-to-step/
├── backend/app/
│   ├── api/                    REST + SSE routers (jobs, nc, qc, cam, cam_sop, dual_input, turn_mill, cam_5ax, families, ...)
│   ├── schemas/                PartSpec v1/v2/v3, frames, DFM, CAM, SOP, Dual-Input, 5-Ax & Family contracts
│   └── services/
│       ├── cad_compiler.py     Deterministic build123d compiler + XCAF AP214/AP242 exporter
│       ├── drawing_engine.py   EN ISO 2D drawing engine (PDF / SVG / DXF) + iso_template.py
│       ├── verifier.py         Geometry gate, DFM v1/v2, GLB & ortho renders
│       ├── nc_generator.py     Heidenhain TNC & ISO G-code skeleton generator (v3.0)
│       ├── qc_engine.py        EN ISO 286 lookup, QC plans, sessions & PDF reports (v3.0)
│       ├── watchfolder.py / webhooks.py / erp_exporter.py  Workshop integrations (v3.0)
│       ├── cam/                3-Tier CAM orchestrator, FreeCAD 1.1.4 worker, Fusion queue, tools_sync (v3.5)
│       ├── cam_sop/            7-Step CAM SOP planner, 4 CNC safety rules & FreeCAD/Fusion executors (v5.5)
│       ├── dual_input/         Complexity gatekeeper, B-Rep Face Binder, 3D-DFM v3 & XCAF annotator (v4.0)
│       ├── turn_mill/          Rotational PartSpec v3.0 compiler, ISO turning NC & rotational QC (v4.5)
│       ├── cam_5ax/            5-Axis accessibility, Multi-Setup 85%-Handoff & Multi-Machine Quoting v2 (v4.8)
│       └── families/           Parametric Product Families (Flange Hub, Wheel, Impeller) & FEM runner (v5.0)
├── backend/tests/              Comprehensive pytest suite (v1.0–v5.5 + live @pytest.mark.freecad tests)
├── cloudflare-gateway/         Cloudflare Worker auth + reverse-proxy gateway (PBKDF2, TOTP 2FA, DO rate limiter, HMAC bridge)
├── data/
│   ├── cam_sops/               Editable 7-Step CAM SOP templates (standard_milling_alu.json, standard_milling_steel.json)
│   └── config/                 machines.json, lathes.json, tools.json, vises.json, stock_catalog.json, quoting_rates_v2.json
├── docs/                       User & engineering documentation guides (v3.0–v5.5)
├── frontend/src/               React 19 + TypeScript + Tailwind SPA (3D viewer, Sketchpad, CAM/SOP, Kiosk, QC, Families)
├── fusion_addin/               PdfToStepCamBridge — local Autodesk Fusion 360 Add-In (Tier 3 + v4.8 + v5.5)
└── scripts/                    service.ps1, start_tailscale.{sh,ps1}, dev.{sh,ps1}
```

## Security & Safety Notes

- **Loopback-Only Binding:** The FastAPI server enforces loopback binding (`127.0.0.1`); remote workshop access goes through `tailscale serve` (tailnet-only HTTPS with Tailscale identity headers & ACLs).
- **CNC & FEM Safety Gates:** Every generated NC program carries a mandatory verification banner (`PROGRAMMA NIET GEVOLGD IN SIMULATIE`), 5-axis simultaneous or collision-flagged multi-setup handoffs lock in `READY_FOR_CAM_REVIEW`, rigid-tap feeds are mathematically locked to `S × pitch`, and FEM pre-checks carry a mandatory non-certification engineering disclaimer.
- **Sandboxed Fallback Code:** LLM-generated `build123d` code (only for complex 3D fallback) executes in an isolated subprocess with an AST allow-list, restricted builtins, and timeout.
- **External Vision API:** Only PDF/sketch vision extraction sends images to DeepSeek; DXF, STEP, Dual-Input, Turn-Mill, Templates, Parametric Families, FEM, CAM, and QC run 100% locally.

## Status

Fully implemented and verified end-to-end through **v6.1** (vector-first drawings, machine-ready Fusion CAM for the
reference exercises, Z-map NC check, 3+2 CAM for free-form STEP parts) on top of **v5.5**: prismatic 2.5D & multi-sided 3+2 CAD, EN ISO drawings, shopfloor CAM package, self-learning loop, NC skeletons, EN ISO 286 QC, Kiosk & ERP integrations, 3-Tier Hybrid CAM (live-verified with **FreeCAD 1.1.4** and **Autodesk Fusion 360 Bridge**), STEP+PDF Dual-Input & 3D-DFM v3, Turn-Mill rotational CAD/CAM, 5-Axis Accessibility & Multi-Setup 85%-Handoff, Parametric Product Families & Local Headless FEM Pre-Check, and the Standardized 7-Step CAM SOP Engine.

No license has been chosen yet; until then all rights are reserved by the author.
