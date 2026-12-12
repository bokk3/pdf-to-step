# Changelog

All notable changes to **Chamfer** are documented in this file.

This project adheres to [Semantic Versioning 2.0.0](https://semver.org/) and follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
While Chamfer is below `1.0.0`, **`0.MINOR.PATCH`** is used strictly:
- `PATCH` (`0.7.x`): bug fixes, CI/docs polish, non-breaking refinements.
- `MINOR` (`0.x.0`): new capabilities, templates, CAM/3D-print workflows, or schema additions.
- `1.0.0`: first frozen production API & schema milestone.

> **Historical note:** Earlier internal design milestones (`v1.0`–`v7.0` in `docs/specs/` and `ROADMAP.md`) have been normalized to pre-1.0 SemVer `0.1.0`–`0.7.0` below so every release follows one consistent version line.

---

## [Unreleased]

---

## [0.8.0] - 2026-12-12

### Added
- **Trusted Internal Reverse-Proxy Allowlist (`CHAMFER_TRUSTED_HOSTS`, #14):** Allow self-hosted Tailscale or LAN reverse proxies (Caddy, nginx, Traefik) to bypass Cloudflare HMAC without disabling fail-closed protection — Cloudflare (`CF-*`) and `X-Bridge-*` headers still always enforce HMAC.
- **Cancel Running Pipeline Jobs (`POST /api/jobs/{id}/cancel`, #16):** Cleanly cancels in-flight AI extraction / CAD compilation tasks without deleting the job, introduces a distinct `cancelled` terminal state across backend & UI, and adds **Annuleren** / **■ Stop** controls in the desktop header, sidebar `JobList`, and mobile view.
- **Collapsible Job Page Headers (`#15`):** Independent `localStorage`-persisted collapse toggles (`chamfer.ui.collapseStepper`, `chamfer.ui.collapsePipeline`, `chamfer.ui.collapseUpload`) shrink `ProcessFlow` into a 1-line breadcrumb bar, `PipelineProgress` into a compact 1-line status bar, and the sidebar upload dropzone so the 3D viewer, Spec Editor, and logs get maximum vertical height.
- **LiteLLM `thinking` Passthrough & Degraded Health Visibility (`#18`):** Automatically retries `extra_body.thinking` with LiteLLM's `allowed_openai_params: ["thinking"]` before falling back; when a gateway still rejects `thinking`, logs a single warning, emits a warning event into the job's pipeline log, and marks `services.optional.deepseek_ai` as `degraded` with `thinking_effective` and `thinking_dropped_reason` in `/api/health` and `/health`.
- **Platform Architecture Documentation (`#17`):** Documented `linux/amd64` vs experimental `linux/arm64` (`aarch64` OCCT/OCP wheel) support in `README.md` and `docs/DOCKER.md`.

### Security
- **Loopback-Only `Tailscale-User-*` Header Trust (`#14`):** `get_current_user` now honors `Tailscale-User-Login` / `Tailscale-User-Name` identity headers only when requests arrive from loopback (`127.0.0.1` / `::1`, e.g. `tailscale serve`), preventing identity spoofing from direct tailnet peers.

### Fixed
- **Fail-Fast Native CAD Worker Crashes (`BrokenProcessPool`, #17):** Captures dead worker exit codes / POSIX signals (e.g. `SIGSEGV`) and host architecture before recreating the process pool, retries the compile once on a fresh pool, and aborts cleanly with `native_crash=True` instead of wasting multi-minute LLM self-heal (`correct_spec`) retries on an OCCT native crash.
- **Dynamic Health Version Test:** `test_health_api.py` now reads `get_version()` from `VERSION` instead of hardcoding a release string.

---

## [0.7.0] - 2026-12-12

### Added
- **Automatic Drawing Photo Preprocessing (`photo_preprocess.py`):** EXIF rotation, CamScanner-style sheet quadrilateral detection & perspective deskew (with 2.5% safety margin), and color-preserving illumination normalization for handheld workshop photos — while clean digital CAD screenshots pass through untouched.
- **Existing Blank / Rework Mode (`rework_blank_mode` + `existing_in_blank`):** Keeps full 3D CAD geometry on pre-cut blanks (e.g. DIN flanges) while 7-step CAM SOP, DFM tool checks, and EN ISO 286 QC skip facing, outer perimeter, and `REF` features to target only new rework operations.
- **`24°` Trapezoid Seal Groove (`ProfileGroove` `section_type="trapezoid"`):** Downward-narrowing O-ring/seal groove with `wall_angle_deg`, `SEAL_TRAP_24` preset in Spec Editor, zero false undercut errors, and `SEAL GROOVE` 2D drawing callout.
- **Heavy Metric Tooling (`tools.json`):** Added `M14` (`T18`/`T44`), `M16` (`T19`/`T45`), `M20` (`T38`/`T46`) spiral taps & core drills plus `VHM 4-Flute Staal Ø16` (`T47`), synced to Fusion & FreeCAD.
- **DIN / EN 1092-1 Flat Flange Parametric Template (`din_flange_en1092`):** Built-in `DN50`–`DN200` (`PN10`/`PN16`) template with optional rework-blank mode and extra tapped bolt-circle holes.
- **Expanded `/api/health` Diagnostics:** Structured breakdown of all `required` (`database`, `storage`, `cad_kernel`) and `optional` (`deepseek_ai`, `frontend_spa`, `fusion_bridge`, `freecad_headless`, `fem_solver`, `slicer_cli`, `printer_fleet`, `watchfolder`, `webhooks`, `remote_bridge`) services, plus a live **Systeem & Versie** panel in `/settings`.
- **Docker-First GitHub CI, GHCR & Release Automation:** Multi-job `.github/workflows/ci.yml` (`pytest`, `frontend`, `website`, Docker `/api/health` smoke test), `docker-publish.yml` (`ghcr.io/bokk3/chamfer`), `release.yml`, `CONTRIBUTING.md`, `SECURITY.md`, Dependabot, and Mermaid workflow diagrams across `README.md`, `ARCHITECTURE.md`, and `docs/DOCKER.md`.
- **Single-Source SemVer Tooling:** Root `VERSION` file, `backend/app/version.py`, and `scripts/bump-version.ps1`.

### Changed
- **Full Repository & Codebase Rebrand to `Chamfer`:** Renamed GitHub repository to `bokk3/Chamfer`, packages to `chamfer-backend` / `chamfer-frontend` / `chamfer-gateway`, Fusion add-in to `fusion_addin/ChamferCamBridge` (with `install_addin.ps1`), Windows service to `Chamfer service`, and `localStorage` keys to `chamfer.*` (with `pts.*` fallback).
- **Shipped Config Fallbacks:** `quoting_v2.py`, `invariants.py`, and `sop_compiler.py` automatically fall back to `backend/app/defaults/` on clean clones and fresh Docker containers.

### Fixed
- **Mobile `MissingDimensionsModal`:** Cleanly handles `through_all` boolean/depth toggles (`Doorlopend` vs `Blind + mm`) and composite whole-feature questions (optional free-text AI hint or direct build with current estimate) without crashing on array paths.
- **Cross-Platform ISO Title Block:** Tuned cell widths and Dutch ISO abbreviations (`ALG. TOL.`, `GECONTR.`) so EN/EN_NL title blocks stay strictly inside borders on both Windows (`Segoe UI Symbol`) and Linux/Docker (`DejaVuSans.ttf`).

---

## [0.6.0] - 2026-12-11 *(internal v6.0–v6.5)*

### Added
- **Chamfer Brand & Public Docs Website:** New Chamfer visual identity (`brand/`) and bilingual NL/EN Astro + Starlight site (`website/`).
- **Vector-First PDF Reading:** Exact line/arc/bolt-circle vector extraction with geometry lock.
- **Layer-0 PMI (`ProcessAttribute`), Generic `ProfileGroove` & `involute_gear_spline`:** Grinding/heat-treat/EDM face-binding, DIN 650/6885/dovetail/O-ring grooves, exact OCCT B-spline gears + DIN 5480 splines + Lewis FEM + `M_dk`/`W_k` QC.
- **3+2 / 5-Axis Voxel NC Verification & Live Browser Simulator:** Heidenhain (`PLANE SPATIAL` / `M128`) and ISO (`G68.2` / `G43.4`) voxel verification, Op 1 3D vise fixture (`fixture_vise.step`), ball end mills, and live WebGL voxel carving (`voxelCarver.ts`).
- **Closed-Loop Shopfloor Calibration:** Cycle-time logging + EN ISO 286 Cpk drift analysis feeding back into Quoting v2 and 7-step SOP recipes.
- **Dual-Process 3D Printing & `/printers` Fleet Manager:** Vendor-agnostic CLI slicing (OrcaSlicer / PrusaSlicer / CuraEngine) + Klipper/Moonraker, OctoPrint, PrusaLink, and Bambu Lab LAN-mode control with mandatory *"Bed clear?"* gate (`HTTP 409`).
- **Docker Containerization:** Multi-stage `Dockerfile`, loopback-only `docker-compose.yml`, optional `INSTALL_FEM`/`INSTALL_SLICER`/`INSTALL_FREECAD` args, and `cloudflared` tunnel profile.

---

## [0.5.0] - 2026-11-28 *(internal v5.0–v5.5)*

### Added
- **Parametric 3D Product Families (`/families`) & Local Headless FEM Pre-Check:** Deterministic `build123d` families (`precision_flange_hub`, `monoblock_wheel`, `open_impeller`) with Invariants First and optional `Gmsh` + `CalculiX ccx` static von Mises stress overlay (+ analytical fallback).
- **Standardized 7-Step CAM SOP Engine:** Editable Alu/Steel JSON SOPs with 4 server-enforced CNC safety rules (`F = S × pitch`, core drill verification, positive roughing stock-to-leave, safe chamfer offset) executing in FreeCAD 1.1 and Fusion 360.

---

## [0.4.0] - 2026-11-28 *(internal v4.0–v4.8)*

### Added
- **STEP + PDF Dual-Input & 3D-DFM v3:** Complexity Gatekeeper, interactive B-Rep Face Binder preserving native customer STEP geometry, and raycast wall-thickness/fillet 3D-DFM.
- **Turn-Mill Rotational CAD & CAM (`PartSpec v3.0`):** Strict `RADIUS → DIAMETER (2×r)` ISO turning NC with mandatory `G50 Smax` before `G96`.
- **5-Axis Accessibility, Multi-Setup 85%-Handoff & Quoting v2:** `(A, C)` / `PLANE SPATIAL` accessibility analysis, linked Op 1..N setups with `READY_FOR_CAM_REVIEW` gate, and multi-machine cost comparison.

---

## [0.3.0] - 2026-11-27 *(internal v3.0–v3.5)*

### Added
- **Deterministic NC Skeletons, EN ISO 286 QC, Kiosk & Integrations:** Heidenhain TNC 640/620 & ISO G-code skeletons, tablet QC with ISO 286-2 tolerance lookup & PDF reports, touchscreen `/kiosk`, watch-folder, HMAC-SHA256 webhooks, and ERP exports.
- **3-Tier Hybrid CAM Engine:** Tier 1 NC skeleton, Tier 2 headless FreeCAD 1.1, Tier 3 resident Fusion 360 Bridge, and single-source tool sync.

---

## [0.2.0] - 2026-11-27 *(internal v1.5–v2.5)*

### Added
- **CAM-Ready Shopfloor Package:** XCAF AP214/AP242 face colours, tool-library DFM v2, raw blank stock advisor, A4 setup sheets with QR codes, and multi-page RFQ batch splitter.
- **Multi-Sided 3+2, Op 2 Softjaws, Revision Diff & Self-Learning:** 6-face + `SPATIAL_XYZ` planes, undercut-safe softjaw generator, boolean Rev A vs Rev B diff, AST-safe parametric templates, interactive 2D sketchpad, and golden-dataset few-shot feedback loop.

---

## [0.1.0] - 2026-11-26 *(internal v1.0–v1.1)*

### Added
- **Core Pipeline:** PDF → DeepSeek Vision → typed `PartSpec` → deterministic `build123d` / OCCT watertight B-Rep STEP (`±0.01 mm` gate) with 3-iteration self-healing, Three.js 3D viewer, and Tailscale loopback security.
- **EN ISO 2D Drawing Engine & Fast Intakes:** First-angle orthographic/isometric PDF/SVG/DXF drawings, round-trip benchmark, ArUco A4 hand-sketch intake, layered DXF parser, and STEP import.
