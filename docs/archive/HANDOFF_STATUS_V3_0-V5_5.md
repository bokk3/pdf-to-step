# Handoff Status — v5.5 Standardized 7-Step CAM SOP Engine (FreeCAD 1.1 & Fusion 360)

## 0. v5.5 Milestone Commits (Standardized 7-Step CAM SOP Engine, FreeCAD 1.1.4 Live & Fusion Bridge)

| Commit | Scope | Description |
|---|---|---|
| `ad08ad8` | FreeCAD 1.1.4 Live Support | Live-verified FreeCAD 1.1.4 (`FreeCAD 1.1\bin\python.exe -c` avoiding `-c`/`--console` REPL hang, `ToolBit.from_file`/`from_shape_id` + `attach_to_doc`, `PostProcessorFactory.get_post_processor`, and deterministic Heidenhain Klartext exporter safeguarding upstream `heidenhain_post.py` bugs) |
| `34bd326` | Machineprofielen Settings Tab | Added dedicated editable `Machineprofielen` tab (`/settings/machines`) in `SettingsPage.tsx` (CNC milling CRUD via `PUT /api/machines` + lathe overview via `GET /api/lathes`) and surfaced `/api/machines` errors in `CamOrchestratorPanel`, `NcSkeletonPanel`, and `IntegrationsSettings` |
| `50f5cd0` | v5.5 Backend, FreeCAD & Fusion SOP Executors | Preserved all 8 starter files (`data/cam_sops/standard_milling_alu.json`, `standard_milling_steel.json`, `cam_sop.py`, `sop_compiler.py`, `freecad_sop_translator.py`, `fusion_sop_translator.py`, `test_v5_5_starter.py`) and seeded `backend/app/defaults/cam_sops/`; added SQLite `cam_sop_runs` table & CRUD in `db.py`; added REST API `api/cam_sop.py` (`GET /api/cam/sops`, `PUT /api/cam/sops/{sop_id}`, `POST /api/jobs/{job_id}/cam/sop/preview`, `POST /api/jobs/{job_id}/cam/sop/run`, `GET /api/jobs/{job_id}/cam/sop/runs`) plumbed into `tier2_freecad_adapter.py` (`extra_manifest`) and `tier3_fusion_adapter.py` (`extra_payload` on claim); upgraded `freecad_cam_worker.py` with full `mode="sop_7step"` executor (separate rough/finish `ToolController` speed tiers, `Path.Op.MillFace` Line/Climb, `Path.Op.Profile` `OffsetExtra`/`UseComp`, `Path.Op.Adaptive` + `PocketShape`, `Path.Op.Drilling`, `Path.Op.Custom` rigid tap preserving `CYCL DEF 207`/`M29+G84`, `Path.Op.Deburr` with tip-offset & wall-clearance filter, plus FreeCAD 1.1.4 headless multi-tool `PathUtils.findToolController` safeguard); upgraded `fusion_addin/PdfToStepCamBridge/cam_executor.py` with main-thread `execute_sop_operations(...)` (zero modal dialogs); tests `test_sop_api.py`, `test_sop_freecad_worker.py` (incl. live FreeCAD 1.1.4 7-step SOP integration test) |
| *(HEAD)* | v5.5 Frontend + Handoff | Added v5.5 SOP TypeScript types & API methods in `frontend/src/api/client.ts`; built `CamSopPanel.tsx` (Alu/Staal SOP recipe selector, machine profile, Op 1/2/3 setup selector, adjustable `clamp_bite_mm` with live `Max Z` badge, visual 7-step checklist with per-step toggles, live rough vs. finish feed & tool breakdown, safety warnings, 1-click **"Genereer in FreeCAD (Headless)"** & **"Genereer in Fusion (.f3d)"** buttons, live run history + inline NC preview); integrated as `"7-Staps CAM SOP (v5.5)"` tab in `CamOrchestratorPanel.tsx`; updated `HANDOFF_STATUS.md` |

### v5.5 Verification Results
* **Cross-Version Backend Regression `pytest` (v3.0 + v3.5 + v4.0 + v4.5 + v4.8 + v5.0 + v5.5, incl. LIVE FreeCAD 1.1.4):** **`88 passed in 131.91s` (`0` failures, `0` skipped)** (`test_v5_5_starter.py` 2/2, `test_sop_api.py` 2/2, `test_sop_freecad_worker.py` 2/2 incl. live FreeCAD 1.1.4 `.FCStd` + `CYCL DEF 207` `.h`, plus `test_freecad_worker.py` 4/4 live and v3.0–v5.0 regression suites).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):** **`tsc -p tsconfig.json && vite build` exited `0`** (`645` modules transformed in `37.27s`, `0` errors).

---

## 0a. v5.0 Milestone Commits (Deterministic `build123d` Families, AI Intake & Local FEM Pre-Check)

| Commit | Scope | Description |
|---|---|---|
| `335bbb1` | v5.0 Backend, Families & FEM | Preserved all 7 starter files (`data/etrto_rim_profiles.json`, `product_families.py`, `base.py`, `invariants.py`, `fem_inp_builder.py`, `test_v5_0_starter.py`) and seeded `backend/app/defaults/etrto_rim_profiles.json`; implemented shared watertight B-Rep gate (`is_valid == True` & `len(solids()) == 1`), AP214/XCAF semantic face coloring & face-indexed GLB export (`_cad_helpers.py`); built all 3 deterministic `build123d` product family plugins registered in `DEFAULT_FAMILY_REGISTRY` (`flange_hub_family.py`, `monoblock_wheel_family.py` supporting ETRTO monoblock + `center_only` + `straight`/`concave_tapered`/`split_y` + Ø11.3 mm valve hole, `open_impeller_family.py` with backward-swept blades + DIN 6885 keyway), each enforcing **Invariants First** and generating EN ISO 286 QC plans; implemented strict Zero-AI-CAD `family_intake.py` (`deepseek-flash` + offline regex extractor outputting `FamilyIntakeResult` with `missing_params` & `applied_defaults`); implemented `fem_runner.py` (Gmsh + `fem_inp_builder.py` + CalculiX `ccx` + `.frd` parser + Three.js Y-up vertex-colored `fem_stress.glb`, with transparent graceful fallback to `analytical_precheck` when `gmsh`/`ccx` are absent and mandatory non-removable `FEM_MANDATORY_DISCLAIMER`); added SQLite tables (`family_builds`, `fem_reports`) in `db.py` & `gmsh_cmd`/`ccx_cmd` in `config.py`; added REST API `api/families.py` (`/api/families`, `/intake`, `/validate`, `/build` with HTTP 422 invariant guard before OCCT, `/jobs/{job_id}/fem-precheck`) wired into v3.0 QC (`qc.py`), v4.8 Multi-Setup/Quote v2 (`cam_5ax.py`) & ERP (`erp_export.py`); tests `test_family_builders.py`, `test_fem_runner.py` |
| `a46f05a` | v5.0 Frontend + Handoff | Added v5.0 types & API methods in `frontend/src/api/client.ts`; built `FemStressOverlay.tsx` (CalculiX vs. analytical badge, SF/Von Mises/displacement metrics, Blue→Red 80% Rp0.2 color legend, 3D `fem_stress.glb` heatmap toggle, and non-removable mandatory disclaimer banner); built `FamilyConfiguratorPage.tsx` (3-family selector, AI RFQ text/sketch intake with orange-highlighted `missing_params`, ETRTO bolt presets, live `<10 ms` invariant & analytical SF preview, 1-click deterministic STEP/XCAF/QC/Multi-Setup build & Three.js preview); added `/families` route (`main.tsx`), top-bar `"Productfamilies"` link (`BatchDashboard.tsx`) & `parametric_family` view mode in `App.tsx`; updated `HANDOFF_STATUS.md` |

### v5.0 Verification Results
* **Cross-Version Backend Regression `pytest` (v3.0 + v3.5 + v4.0 + v4.5 + v4.8 + v5.0):** **`88 passed in 44.19s` (`0` failures)** (`test_v5_0_starter.py` 4/4, `test_family_builders.py` 4/4, `test_fem_runner.py` 3/3, plus v3.0–v4.8 starter/API/QC/ERP/CAM/Turn-Mill/5-Ax suites).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):** **`tsc -p tsconfig.json && vite build` exited `0`** (`644` modules transformed in `11.90s`, `0` errors).

---

## 0a. v4.8 Milestone Commits (5-Axis Accessibility, Multi-Setup 85%-Handoff & Multi-Machine Quoting v2)

| Commit | Scope | Description |
|---|---|---|
| `f6ca154` | v4.8 Backend, Fusion Bridge v2 & Tests | Preserved all 6 starter files (`data/quoting_rates_v2.json`, `multi_setup_5ax.py`, `accessibility.py`, `quoting_v2.py`, `test_v4_8_starter.py`) and seeded `backend/app/defaults/quoting_rates_v2.json`; added idempotent SQLite tables (`accessibility_reports`, `multi_setup_handoffs`, `quotes_v2`) + CRUD & cascade delete in `db.py`; implemented `multi_setup_planner.py` (Pattern A Turning → 5-Ax/3-Ax Milling with `stock_from_preceding_setup=True`, Pattern B 3+2 → Softjaw Milling with `softjaws.step`, normalized `stock_removal_share` without double-counting) and `handoff_evaluator.py` (hard 85%-handoff gate blocking auto direct NC export to `READY_FOR_CAM_REVIEW` / `can_auto_release_nc=False` on `requires_5ax_simultaneous=True` or any `ERROR` holder collision, plus 5-minute `HandoffChecklist`); upgraded `fusion_addin/PdfToStepCamBridge/cam_executor.py` strictly on main UI thread (zero modal dialogs, multi-setup `fromPrecedingSetup` + `continueRestMachining=true`, per-setup fixture STEP import into sub-components, `extract_holder_collisions_from_setup` inspecting errors/warnings & `L/D` stickout ratios `>= 5.0`/`7.5`, `.f3d` export, and blocked NC post-process when human CAM review is required); wired `tier3_fusion_adapter.py` & `api/cam.py` (`holder_collisions_json` + `setup_cycle_times_json` auto-upgrading `quotes_v2` to `source="cam_verified"`); integrated `quotes_v2` as preferred single source of truth in `erp_export.py` (preserving v2.0 single-machine fallback); added REST API `api/cam_5ax.py` (`/api/quoting-rates-v2`, `/accessibility`, `/multi-setup/plan`, `/multi-setup/send-to-fusion`, `/multi-setup/{handoff_id}/approve`, `/quote-v2`); tests `test_v4_8_starter.py`, `test_multi_setup_planner.py`, `test_fusion_multisetup_api.py` |
| `5f00ff5` | v4.8 Frontend + Handoff | Added v4.8 TypeScript interfaces & API methods in `frontend/src/api/client.ts`; added `extraFaceColors` live highlight support to `StepFaceBinder.tsx`; built `Accessibility5AxPanel.tsx` (kinematic A-limits, route badge, 5-axis simultaneous magenta zone toggle, clickable `(A, C)` & `PLANE SPATIAL` orientations linked to 3D face highlights), `MultiSetupHandoffCard.tsx` (Op 1 → Op 2 linked chain with `From Preceding Setup` & fixture badges, Fusion `.f3d` build & download, collision alerts, interactive 5-minute checklist, CAM programmer Approve gate), and `QuoteV2Panel.tsx` (`MRR-schatting` vs. `✓ CAM-geverifieerd (Fusion)` badge, per-setup cost breakdown, 1..100 quantity breaks, direct ERP JSON/CSV exports); wired all three panels in `App.tsx`; updated `HANDOFF_STATUS.md` |

### v4.8 Verification Results
* **Full Backend `pytest` Suite (`cd backend && .\.venv\Scripts\pytest.exe -q` + re-verification after `cam_executor.py` `list.count` fix):** **`357 passed, 1 skipped` (`0` failures across v1.0–v4.8 + starter suites)** (`test_v4_8_starter.py` 3/3, `test_multi_setup_planner.py` 2/2, `test_fusion_multisetup_api.py` 2/2, targeted 29/29 cross-version regression in `23.48s`; `1` skip = `test_freecad_live_probe_if_installed` without host `FreeCADCmd`).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):** **`tsc -p tsconfig.json && vite build` exited `0`** (`642` modules transformed in `17.34s`, `0` errors).

---

## 0a. v4.5 Milestone Commits (Turn-Mill, `PartSpec v3.0`, ISO Turning NC & Rotational QC)

| Commit | Scope | Description |
|---|---|---|
| `6fdc76f` | v4.5 Backend, Fusion Turning & Tests | Preserved all 6 starter files (`data/lathe_profiles.json`, `part_spec_v3.py`, `profile_validator.py`, `iso_turning.nc.j2`, `test_v4_5_starter.py`) and seeded `backend/app/defaults/lathe_profiles.json`; implemented `turn_mill_compiler.py` (`validate_revolve_profile` first, `build123d.revolve(Axis.Z)` in strict RADIUS `(r_mm, z_mm)`, edge breaks, OD/ID grooves, axial/radial `polar_patterns`, `wrench_flats`/`hex`, AP214/XCAF face colors & GLB); `turn_mill_planner.py` (multi-process Route A Op 1 Lathe → Op 2 Mill vs. Route B C/Y-axis Turn-Mill + bar/tube saw-cut advisor); zero-LLM `turning_planner.py` (`X = 2.0 * r_mm` diameter conversion, Z0 front face, mandatory `G50 S<max_css_rpm>` before every `G96`, `G71`/`G70` OD & ID with negative `U-`, `G74`, `G75`, `G76` under `G97`, HTTP 422 swing/length/boring-bar safety gate); `rotational_qc.py` (EN ISO 286 shaft/bore fits `g6`/`h6`/`H7` + automatic circular runout `↗` + thread ring gauges + PCD/SW) wired into `api/qc.py`; Fusion Add-In `cam_executor.py` (`TurningOperation` + `relativecylinder` + chained Op 2 `fromprecedingsetup`) & `tier3_fusion_adapter.py`; `api/turn_mill.py` (`/api/lathes`, `/turn-mill/validate-profile`, `/jobs/turn-mill`, `/jobs/from-turn-mill-pdf`, `/turn-mill/compile`, `/turn-mill/nc`) + Op 2 milling NC synthesis wired into `api/nc.py` & `tier1_cycle_adapter.py`; tests `test_turn_mill_compiler.py`, `test_turn_mill_nc.py` |
| `02eac3e` | v4.5 Frontend + Handoff | Added `PartSpecV3` / `LatheProfile` / `TurnMillSetupPlan` / `TurningNCResult` types & API methods in `partSpec.ts` and `client.ts`; built live synchronized 2D `(R, Z)` half-section + 2D `(X, Y)` bolt-circle SVG `RevolveProfilePreview.tsx` (chuck jaws, raw stock outline, red `iso_fit`, blue threads, CAD `R` vs. lathe `X=2·R` vertex hover); built `TurnMillSetupPanel.tsx` (`TurnMillUploadCard` with 1-click Stepped Shaft / Wheel Hub presets + PDF upload, bar/tube saw-cut cards, Route A/B selector, inline `(R, Z)` vertex editor, Op 1 ISO Turning NC viewer with `G50` warning banner & Op 2 Heidenhain NC); wired into `App.tsx` and `MobileShell.tsx`; updated `HANDOFF_STATUS.md` |

### v4.5 Verification Results
* **Backend Regression `pytest` (v4.5 + v4.0 + v3.5 + v3.0 + `test_intake` + `test_api`):** **`116 passed, 1 skipped` in 229.27s (`0` failures)** (`test_v4_5_starter.py` 4/4, `test_turn_mill_compiler.py` 4/4, `test_turn_mill_nc.py` 4/4, plus all v1–v4.0 suites; `1` skip = `test_freecad_live_probe_if_installed` without host `FreeCADCmd`).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):** **`tsc -p tsconfig.json && vite build` exited `0`** (`639` modules transformed in `20.15s`, `0` errors).

---

## 0a. v4.0 Milestone Commits (STEP + PDF Dual-Input, B-Rep Face Binder & 3D-DFM v3)

| Commit | Scope | Description |
|---|---|---|
| `88d237a` | v4.0 Backend + Tests | Added `rtree>=1.2` (`pyproject.toml`) and `backend/app/defaults/dfm_3d_rules.json` (matching `data/dfm_3d_rules.json`); idempotent SQLite migrations (`dual_input_bindings`, `dfm_3d_reports`, `input_mode` job column, `awaiting_step` terminal state) in `db.py`; B-Rep `step_inspector.py` (`inspect_step_geometry` with outward normals, split-face logical cylinder merging, Kasa PCD bolt-circle detection, `rotational_hint`, `export_face_indexed_glb` producing selectable `face_<idx>` GLB + `face_map.json`); strict annotation-only `pdf_annotator.py` (never generates 3D CAD); preserved `brep_matcher.py` (`AMBIGUOUS` multi-candidate safety + core/nominal thread diameter rules); AP214/AP242 `xcaf_annotator.py`; OCCT + `trimesh` raycasting `dfm_3d.py` (6-axis visibility undercuts, inward-normal thin walls, `tools.json` reach/radius checks); `qc_bridge.py` (`PartSpec`-free EN ISO 286 QC plan); Complexity Gatekeeper integration in `pipeline.py` (`BLOCK_REQUIRES_STEP` -> `awaiting_step` + `/attach-step` + `/force-2-5d`); REST API `api/dual_input.py`; tests `test_v4_0_starter.py`, `test_step_inspector.py`, `test_dfm_3d.py`, `test_dual_input_api.py` |
| `403cd8c` | v4.0 Frontend + Handoff | Updated `partSpec.ts` (`awaiting_step`, `input_mode`, `complexity_report`), `PipelineProgress.tsx`, `JobList.tsx`, and `api/client.ts`; added `DualInputUpload.tsx` (`.step`+`.pdf` uploader + `ComplexityGatekeeperBanner` with STEP upgrade / Force 2.5D), `Dfm3DOverlayPanel.tsx` (3D-DFM summary, rotational/5-axis badges, category overlay toggles), and split-screen `StepFaceBinder.tsx` (interactive `face_<idx>` R3F click-picking immediately patching `USER_CONFIRMED`, EN ISO 286 min/max readout, XCAF STEP export & QC sync, collapsible PDF viewer); wired into `App.tsx`; updated `HANDOFF_STATUS.md` |
| `62d5b8a` | v4.0 Polish & Cross-Tier Fixes | Enabled `Dual-Input` (`PartSpec`-free) jobs in `cam_router.py` (`recommend_cam_tier_for_dual_input`), `api/cam.py`, `tier2_freecad_adapter.py` (synthesizes stock, material & vertical STEP holes from `step_inventory.json` + `pdf_annotations.json`), and clean failure in `tier1_cycle_adapter.py`; added `test_dual_input_cam_recommend_and_tier2_without_partspec`; brought `DualInputUpload`, `ComplexityGatekeeperBanner`, `StepFaceBinder`, `Dfm3DOverlayPanel`, `CamOrchestratorPanel` & `QcReportPanel` into `MobileShell.tsx`; added native `getUserMedia` + `BarcodeDetector` live camera QR scanning & Dual-Input CAM/3D support to `KioskHome.tsx` |

### v4.0 Verification Results
* **Backend Verification (`pytest`):**
  * Dual-Input + CAM + QC targeted suite (incl. new `test_dual_input_cam_recommend_and_tier2_without_partspec`): **`30 passed, 1 skipped` in 35.61s (`0` failures)** (`1` skip = `test_freecad_live_probe_if_installed` without host `FreeCADCmd`).
  * v2.5 suite (`test_safe_expr`, `test_template_engine`, `test_feedback_analytics`, `test_few_shot`): **`61 passed` (`0` failures)**.
  * v3.0–v4.0 + `test_intake` regression run: **`96 passed, 1 skipped` (`0` failures)** (`334` total tests in `backend/tests/`).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):** **`tsc -p tsconfig.json && vite build` exited `0`** (`637` modules transformed in `16.47s`, `0` errors).

---

## 0b. v3.5 Milestone Commits (3-Tier Hybrid CAM Engine)

| Commit | Scope | Description |
|---|---|---|
| `dd1ae09` | v3.5 Backend + Fusion Add-In | Unified `CAMBackend` ABC + `CAMRequest`/`CAMResult`/`CAMHealthStatus` (`services/cam/base.py`); `cam_tasks` & `worker_heartbeats` SQLite migrations + atomic `claim_next_cam_task` in `db.py`; single-source-of-truth `tools_sync.py` (`.fctb`/`.fctl` + Fusion `.json`); `safety_header.py` enforced across all 3 tiers; `Tier1CycleAdapter`, `Tier2FreeCADAdapter` (strict `FreeCADCmd -c "import ...; run_from_env()"` + `FC_CAM_JOB_JSON` + mandatory `job_manifest_out.json` check), `Tier3FusionAdapter` (pull-queue + heartbeat); `cam_router.py` 3-tier routing matrix + fallback; `api/cam.py`; `fusion_addin/PdfToStepCamBridge/*` (`daemon=True` poller + `app.fireCustomEvent` main-thread `CustomEventHandler`); `test_cam_starter.py`, `test_cam_router.py`, `test_tools_sync.py`, `test_freecad_worker.py`, `test_fusion_bridge_api.py` |
| `d38ad82` | v3.5 Frontend + Docs | `CamOrchestratorPanel.tsx` (3-engine live status bar, auto-recommendation card, 3 tier cards, comparison table with inline NC syntax preview + `.FCStd`/`.f3d`/`.h`/`.nc` downloads), `IntegrationsSettings.tsx` (`FREECAD_CMD` config + 1-click FreeCAD ToolBits sync & Fusion Tool Library `.json` export), `.env.example`, `HANDOFF_STATUS.md` |

### v3.5 Verification Results
* **v3.0 + v3.5 Backend `pytest`:** **`82 passed, 1 skipped` (`0` failures, `0` warnings)** (`test_freecad_live_probe_if_installed` skipped cleanly when `FreeCADCmd` is not installed on host; full v1.0–v3.0 baseline `307/307` passed immediately prior).
* **Frontend TypeScript + Production Bundle:** **`tsc -p tsconfig.json && vite build` exited `0`** (`634` modules transformed, `0` errors).

---

## 1. Completed Git Commits (`feat/v2.5-learning-templates-sketchpad`)

### v3.0 Milestone Commits
| Commit | Phase / Scope | Description |
|---|---|---|
| `b55cd5e` | v3.0 Phase 1 — Foundation | 5 idempotent SQLite v3.0 tables (`nc_artifacts`, `qc_sessions`, `qc_measurements`, `ingested_files`, `webhook_deliveries`) + `customer`/`order_ref` job columns in `db.py`; Tailscale identity + optional `data/roles.json` in `auth_tailscale.py`; Pydantic schemas (`machine_profile.py`, `nc_program.py`, `qc_report.py`, `erp_export.py`); `jinja2` + `httpx` in `pyproject.toml`; starter `iso286.py`, `test_iso286.py`, `heidenhain_tnc.h.j2`, `iso_gcode.nc.j2`, `defaults/machine_profiles.json` |
| `e1b397f` | v3.0 Phase 2 — Agent 17 (NC) | Deterministic cutting data (`cutting_data.py`), operation & shared-`LBL` planner (`nc_planner.py`), Jinja2 renderer + exact Heidenhain `CYCL DEF ... ~` block-numbering validator (`nc_generator.py`), pre-export safety gate (HTTP 422 on DFM `ERROR`, travel limits, tilted planes on 3-axis, or missing tools unless `allow_placeholder_tools=true`), `/api/machines` + `/api/jobs/{id}/nc/*` (`api/nc.py`), `test_nc_heidenhain.py`, `test_nc_iso.py` |
| `71c08ca` | v3.0 Phase 2 — Agents 18 & 19 (QC, Watch-Folder, Webhooks, ERP, Kiosk) | Ballooned EN ISO 286 / ISO 2768 QC planner (`qc_planner.py`), PyMuPDF vector blank & filled/signed QC PDF generator with QR (`qc_sheet_pdf.py`), `api/qc.py`; Windows/SMB-safe watch-folder with 1.5s stability wait & SHA-256 dedup (`watchfolder.py`); SQLite outbox HMAC-SHA256 webhooks with exponential backoff (`webhooks.py`); JSON/CSV(`;`/`,`)/XML ERP exporter (`erp_export.py`); `api/integrations.py`, `api/kiosk.py`, wired into `main.py`, `jobs.py`, `pipeline.py`, `quotes.py`; `test_qc_module.py`, `test_watchfolder.py`, `test_erp_webhooks.py` |
| `c699d7f` | v3.0 Phase 3 — Agent 20 (Frontend) | `NcSkeletonPanel.tsx` (red/amber simulator warning banner, syntax-highlighted `.h`/`.nc` viewer, 1-click download/copy), `QcReportPanel.tsx`, `QcInspectionPage.tsx` (`/jobs/:id/qc` tablet live green/red + µm deviation + GO/NO-GO + customer PDF), `KioskHome.tsx` (`/kiosk` high-contrast 4-tab tablet UI + QR/search), `IntegrationsSettings.tsx` (`/settings/integrations`), wired into `main.tsx`, `App.tsx`, `SettingsPage.tsx`, `BatchDashboard.tsx`, `V2Actions.tsx` |
| `6ed1147` | v3.0 Phase 4 — Verification & Sample `.h` | Exported Heidenhain TNC 640 3+2 sample (`backend/tests/fixtures/sample_tnc640_3plus2.h` + `data/sample_tnc640_3plus2.h`), updated `.env.example` & `HANDOFF_STATUS.md` |

### Prior v2.5 Milestone (Preserved 100%)
* `47edfe9` (`feat(v2.5): complete self-learning feedback, parametric templates, and 2D sketchpad`) and all v1.0–v2.5 suites remain untouched and passing.

---

## 2. Final Test & Build Results

* **Full Backend `pytest` Suite (`cd backend && .\.venv\Scripts\pytest.exe -q`):**
  * **`307 passed in 807.17s (0:13:27)` (`0` failures, `100%` pass rate)** across all v1.0, v1.1, v1.5, v2.0, v2.5, and v3.0 tests:
    * `test_iso286.py`: `38/38` passed (untouched starter lookup tables)
    * `test_v3_foundation.py`: `3/3` passed
    * `test_nc_heidenhain.py` + `test_nc_iso.py`: `12/12` passed
    * `test_qc_module.py`: `3/3` passed
    * `test_watchfolder.py`: `6/6` passed
    * `test_erp_webhooks.py`: `4/4` passed
    * All `241` existing v1.0–v2.5 tests: `241/241` passed
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):**
  * **`tsc -p tsconfig.json && vite build` exited `0`** (`633` modules transformed, `0` TypeScript or bundler errors).

---

## 3. Heidenhain TNC 640 Simulator Sample Export

* **Exported file:** `backend/tests/fixtures/sample_tnc640_3plus2.h` (also copied to `data/sample_tnc640_3plus2.h`).
* **Source fixture:** `backend/tests/fixtures/v3_demo_3plus2.part_spec.json` (`120 × 80 × 20 mm`, `AlMgSi1 (6082-T6)`).
* **Verified contents (265 lines, blocks `0`..`147`):**
  * Mandatory simulator warning header (`1`..`12`) + `BLK FORM 0.1` / `0.2` + global `Q1`/`Q2`/`Q3`.
  * `CYCL DEF 232` face milling (`T10` Ø50).
  * `CYCL DEF 251` rectangular pocket `P1` (`50 × 30 mm`, `R5`, depth `8 mm`) — roughing (`Q215=+1`, `+Q3`) + finishing (`Q215=+2`, `+0`).
  * Shared `LBL 10` (2× Ø10 H7: spot drill `T11` → pre-drill Ø9.8 `T34` → ream Ø10 H7 `T37`).
  * Shared `LBL 20` (4× M8 tap pattern: spot drill `T11` → core drill Ø6.8 `T24` → rigid tap `CYCL DEF 207` `Q239=+1.250` `T12`).
  * 3+2 tilted plane `P30`: `PLANE SPATIAL SPA+30.000 SPB+0.000 SPC+0.000 STAY SEQ- TABLE ROT` → spot drill & drill `LBL 30` → `PLANE RESET STAY`.
  * Zero block numbers on continuation lines inside `CYCL DEF ... ~` blocks.

---

## 4. Environment Keys & Runtime Data Layout (v3.0)

```dotenv
WATCHFOLDER_ENABLED=true
WATCHFOLDER_POLL_S=1.0
WATCHFOLDER_STABILITY_S=1.5
WEBHOOK_WORKER_ENABLED=true
WEBHOOK_POLL_S=2.0
ERP_CSV_DELIMITER=;
```

### Runtime Files under `data/` (git-ignored)
* `data/machine_profiles.json` — Active CNC machine profiles (falls back to `backend/app/defaults/machine_profiles.json` if absent).
* `data/roles.json` — Optional Tailscale login → role mapping (`operator` / `engineer` / `admin`); local dev without Tailscale headers defaults to `local-user` (`engineer`).
* `data/webhooks.json` — Configured HMAC-SHA256 webhook endpoints & subscribed events.
* `data/inbox/{incoming,processing,processed,failed}/` — Watch-folder pipeline directories.

---

## 5. Notes & Remaining Edge Cases

* **QC PDF rendering on Windows:** `qc_sheet_pdf.py` uses pure `pymupdf` (`fitz`) + `qrcode` vector rendering (matching `setup_sheet.py`) rather than WeasyPrint, avoiding missing GTK/Pango DLLs on Windows while producing crisp, multi-page, selectable-text A4 PDFs with embedded QR codes.
* **Camera QR scanning in Kiosk:** `KioskHome.tsx` provides both a high-contrast QR/barcode input bar (compatible with USB/Bluetooth handheld scanners and paste) and a native live **Camera QR** mode via `getUserMedia({ video: { facingMode: 'environment' } })` + `BarcodeDetector` (`qr_code`) on HTTPS/Tailscale Chrome/Edge tablets, with graceful fallback messaging on unsupported browsers.
* **Heidenhain simulator verification:** `sample_tnc640_3plus2.h` is strictly a deterministic draft skeleton; load-test in Heidenhain TNC 640 Programming Station to confirm controller-specific `PLANE SPATIAL` / `TOOL CALL` table entries (`T3`, `T10`, `T11`, `T12`, `T24`, `T34`, `T37`) match your virtual tool table.
