# Antigravity Agent Handoff Specification — Mid-v2.5 Continuation

> **Handoff Context:** Previous development (v1.0 → v2.0 + roughly half of v2.5) was completed by Claude. We are transitioning to a fresh **Antigravity** agent for a **2-day sprint** inside the existing repository.
> **Primary Mission:** Audit the exact current state of the repo first, complete and verify all remaining **v2.5** deliverables without breaking v1.0–v2.0, pass the v2.5 release gate, and—only if v2.5 is 100% green—start **v3.0** cleanly.

## 0. Copy-Paste Kickoff Prompt for Antigravity

Paste this directly as your first message to the fresh Antigravity agent:

```
You are taking over an active CNC PDF-to-STEP web application repository mid-milestone (roughly halfway through v2.5).

Before modifying ANY code, read HANDOFF_ANTIGRAVITY_V2_5.md and SPEC_V2_5_SELFLEARNING_TEMPLATES.md in full, and execute Phase 0 (Repo Reconnaissance & Gap Audit) from HANDOFF_ANTIGRAVITY_V2_5.md.

Your first response MUST be a concise Gap Audit Table showing every v2.5 backend service, API router, test file, data config, and frontend page/component marked as DONE / PARTIAL / MISSING / BROKEN based on actual files and test results—NOT assumptions.

Strict non-negotiable rules:
1. Do NOT rewrite or break working v1.0–v2.0 functionality. Keep all existing pytest suites green.
2. All 3D CAD geometry is native B-Rep via build123d (Open CASCADE). Never introduce mesh-to-STEP shortcuts.
3. PartSpec v2.0 is the single source of truth across backend and frontend.
4. Parametric template formulas MUST use a whitelist-only Python AST evaluator (safe_expr.py) — NEVER Python eval() or exec().
5. Local-first only: FastAPI binds to 127.0.0.1:8000 behind Tailscale; SQLite + local disk only (no Redis, Docker, or external vector DBs).
6. Make small, clean, well-tested git commits and update HANDOFF_STATUS.md at the end of each completed stream so we can smoothly hand back after 2 days.

Begin Phase 0 audit now.

```

## 1. Repository Architecture Context (What Is Already Built)

This is a local-first Python + React/TypeScript web application running behind **Tailscale VPN** (`tailscale serve --bg 8000`) that converts technical PDFs, paper sketches, DXFs, or templates into CNC-ready B-Rep `.step` files and EN ISO 2D drawings.

### Authoritative Spec Documents in Repo (Read as Needed)

| File | Scope | Expected Status | 
| ----- | ----- | ----- | 
| `ARCHITECTURE.md` | v1.0 core pipeline: FastAPI, SQLite, `PyMuPDF`, DeepSeek (`deepseek-flash` vision + `deepseek-v4-pro` fallback), `build123d` compiler, Three.js viewer, Tailscale | **Shipped** | 
| `DRAWING_ENGINE_SPEC.md` | v1.1 EN ISO 2D vector drawing engine (`build123d` HLR + SVG composer -> PDF), ArUco A4 sketch template, DXF/STEP fast paths, round-trip benchmark | **Shipped** | 
| `SPEC_V1_5_CAM_SHOPFLOOR.md` | v1.5 tool library (`tools.json` + DFM v2), OCCT XCAF AP214 STEP face colors, raw stock advisor, Setup Sheet PDF, QR shopfloor tablet route, batch splitter, silent `spec_corrections` telemetry | **Shipped** | 
| `SPEC_V2_0_MULTISIDE_FIXTURING.md` | v2.0 `PartSpec v2.0` (6 faces + 3+2 `tilted_planes`), `SetupPlan`, Op 2 Softjaw STEP generator, B-Rep 3D Revision Diff, deterministic Quoting Engine | **Shipped** | 
| `SPEC_V2_5_SELFLEARNING_TEMPLATES.md` | **v2.5 ACTIVE TARGET:** Feedback analytics + Golden Dataset + Few-Shot hint retriever, safe AST Parametric Templates (5 built-ins), interactive 2D SVG Sketchpad (`Sketchpad2D.tsx`), Templates & Accuracy UI | **\~50% Done (Finish First)** | 
| `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` | v3.0 Heidenhain/ISO deterministic NC skeletons, EN ISO 286 QC reports + tablet view, watch-folder/webhooks/ERP export, Kiosk mode | **Stretch Goal (Day 2 only if v2.5 is 100% green)** | 

### Core Technical Invariants (Never Violate)

* **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic v2, `aiosqlite`, `build123d` (OCCT/OCP), `PyMuPDF`, OpenAI SDK pointed at `https://api.deepseek.com` (`deepseek-flash` for vision; `deepseek-v4-pro` for text-only complex fallback—legacy `deepseek-chat`/`deepseek-reasoner` are retired).

* **Frontend:** React 19, TypeScript, Vite, Tailwind CSS, `@react-three/fiber`, `@react-three/drei`, `pdfjs-dist`.

* **Zero-AI Fast Paths:** Parametric template instantiation, 2D Sketchpad edits, `PATCH /api/jobs/{job_id}/spec`, and DXF/STEP uploads MUST compile deterministically in `< 2 s` with zero LLM calls.

* **Single UI State Tree:** `Sketchpad2D.tsx` and `FeatureEditor.tsx` MUST share the same `PartSpec v2.0` React state and Undo/Redo stack—no forked canvas state.

## 2. Phase 0 — Mandatory Repo Reconnaissance & Gap Audit

**Run these checks before writing a single line of code:**

1. **Inspect Git State & Unfinished Work:**

   ```
   git status
   git log -n 15 --oneline
   git diff --stat
   
   ```

   *(Check for uncommitted or half-finished Claude edits before starting new changes. If working tree is dirty and half-broken, snapshot or inspect diffs carefully—do not blindly discard useful work.)*

2. **Run Existing Backend Tests:**

   ```
   cd backend && pytest -q
   
   ```

   Record exact pass/fail counts and any import/migration errors.

3. **Run Frontend Typecheck & Build:**

   ```
   cd frontend && npm run build
   
   ```

   Record any TypeScript contract mismatches against `PartSpec v2.0` or missing imports.

4. **Check Router & UI Wiring (Common Halfway-Handoff Failure Point):**

   * Verify which routers are actually registered in `backend/app/main.py` (`feedback.py`, `templates.py`, `/api/jobs/blank`).

   * Verify which routes/navigation tabs are actually mounted in `frontend/src/App.tsx` (or router config).

   * Verify whether `deepseek_client.py` and `roundtrip_bench.py` already have the v2.5 few-shot / `--include-golden` hooks wired up.

5. **Produce the Gap Audit Table:**
   Output a table covering every item in Section 3 below with status `DONE` (implemented + wired + tests passing), `PARTIAL` (file exists but unwired, stubbed, or missing tests), `MISSING`, or `BROKEN`.

## 3. v2.5 Completion Checklist (Exact Deliverables to Verify & Finish)

Cross-reference every item below against `SPEC_V2_5_SELFLEARNING_TEMPLATES.md` and complete anything marked `PARTIAL`, `MISSING`, or `BROKEN`:

### Stream A — Feedback Analytics, Golden Dataset & Few-Shot Retriever

* \[ \] `backend/app/schemas/feedback.py` (`AccuracyDashboard`, `GoldenCase`, `PromptVersion`)

* \[ \] `data/config/prompt_versions.json` (versioned extraction prompts + active version pointer)

* \[ \] `backend/app/services/feedback_analytics.py` (untouched pass rate, per-feature precision/recall/MAE in mm, top failure modes from SQLite `spec_corrections`)

* \[ \] `backend/app/services/golden_dataset.py` (promote correction → copies PDF/sketch + mistaken spec + verified spec + `operator_lesson` to `data/golden_dataset/<case_id>/` and updates `index.json`)

* \[ \] `backend/app/services/few_shot_retriever.py` (tag/Jaccard + SQLite FTS5 matching, strictly capped by `FEW_SHOT_MAX_EXAMPLES=2` and `FEW_SHOT_MAX_TOKENS=1200`, text-only compact diffs—no extra images)

* \[ \] `backend/app/api/feedback.py` mounted in `main.py` (`GET /api/feedback/dashboard`, `GET /api/feedback/corrections`, `POST /api/feedback/{correction_id}/promote`, `GET /api/prompts`, `POST /api/prompts/{version}/activate`, `POST /api/benchmarks/run-golden`)

* \[ \] Integration hooks in `deepseek_client.py` (`ENABLE_FEW_SHOT_HINTS`) and `roundtrip_bench.py` (`--include-golden`, `--few-shot on|off`)

* \[ \] Tests: `backend/tests/test_feedback_analytics.py` and `backend/tests/test_few_shot.py` passing

### Stream B — Safe AST Evaluator & Parametric Workshop Templates

* \[ \] `backend/app/services/safe_expr.py` — **CRITICAL SECURITY CHECK:** Verify whitelist-only Python AST evaluator (`+`, `-`, `*`, `/`, comparisons, `min`, `max`, `round`, `sin`, `cos`, `pi`, `sqrt`, `int`, `str`, conditional expressions). If any `eval()` or `exec()` exists anywhere in template code, replace it immediately.

* \[ \] `backend/app/schemas/template.py` (`TemplateDefinition`, `TemplateInstantiateRequest`)

* \[ \] `backend/app/services/template_engine.py` (constraint validation with EN/NL error messages, `polar_pattern`, `grid_pattern`, `mirror_pattern` expansion → deterministic `PartSpec v2.0`)

* \[ \] All 5 built-in templates present and valid in `data/templates/builtin/`:

  1. `adapter_plate_rect.json`

  2. `flange_bolt_circle.json`

  3. `bearing_pillow_block.json` (multi-sided v2.0)

  4. `spacer_bushing.json`

  5. `fixture_subplate.json`

* \[ \] `backend/app/api/templates.py` mounted in `main.py` (`GET /api/templates`, `GET /api/templates/{id}`, `POST /api/templates/{id}/preview`, `POST /api/templates/{id}/instantiate`, `POST /api/templates/from-job/{job_id}`)

* \[ \] `POST /api/jobs/blank` endpoint creating an empty starter `PartSpec v2.0` job

* \[ \] Tests: `backend/tests/test_safe_expr.py` (blocks `__import__`, attribute access, lambdas, DoS expressions) and `backend/tests/test_template_engine.py` (all 5 built-in templates compile to valid manifold AP214 `.step` + EN ISO `drawing.pdf` with zero AI calls)

### Stream C — Interactive 2D SVG Sketchpad (`Sketchpad2D.tsx`)

* \[ \] `frontend/src/components/Sketchpad2D.tsx` — pan/zoom SVG board, mm grid + ruler ticks, datum `(0,0)` crosshair, bidirectional selection with `FeatureEditor.tsx`

* \[ \] `frontend/src/components/SketchpadToolbar.tsx` — 6-face + `tilted_plane` switcher (opposing-face features rendered as dashed hidden outlines), snap grid (`0.5 / 1.0 / 5.0 mm` + centerline snap), quick-add palette (`+ Hole`, `+ Bolt Circle`, `+ Rect Pocket`, `+ Circular Pocket`, `+ Slot`, `+ Boss`), Undo/Redo (`Ctrl+Z` / `Ctrl+Shift+Z`, 50 snapshots)

* \[ \] `frontend/src/components/BoltCircleModal.tsx` — quick polar pattern modal inside Sketchpad

* \[ \] Direct manipulation: drag center handles with live datum dimension callouts, resize pockets/slots/stock, double-click label to type exact mm

* \[ \] Live diagnostics overlay: amber halo for `confidence < 0.85`, red warning badges for DFM v2/v3 issues

* \[ \] Debounced (`600 ms`) Auto-Rebuild toggle + manual `"Herbereken STEP"` button calling `PATCH /api/jobs/{job_id}/spec`

### Stream D — Templates Gallery & Accuracy Dashboard UI

* \[ \] `frontend/src/pages/TemplatesPage.tsx` — gallery of built-in & custom templates, typed parameter form with live constraint error feedback, live 2D preview (`/preview`), one-click `"Genereer STEP & Tekening"` (`/instantiate`)

* \[ \] `"Save as Template"` modal wired into the Job view (`POST /api/templates/from-job/{job_id}`)

* \[ \] `frontend/src/pages/AccuracyDashboardPage.tsx` — per-feature accuracy breakdown, untouched-pass rate, prompt version switcher, one-click `"Promote to Golden Dataset"` with `operator_lesson` input

* \[ \] `"Nieuw leeg onderdeel (2D Schetsbord)"` entry point calling `POST /api/jobs/blank`

* \[ \] All routes properly linked in main navigation and compiling cleanly with `npm run build`

## 4. Recommended 2-Day Sprint Execution Plan

### Day 1 — Audit, Complete Backend + Frontend v2.5

1. Run Phase 0 audit and fix any half-wired files or broken tests left from the previous session.

2. Finish remaining Backend items (Streams A & B) and ensure `pytest` is 100% green across v1.0–v2.5.

3. Finish remaining Frontend items (Streams C & D) and ensure `npm run build` + `tsc --noEmit` succeed with zero errors.

### Day 2 — End-to-End v2.5 Gate + Optional v3.0 Kickoff

1. Run the **v2.5 Release Acceptance Gate** (verify all 5 items in Section 5 below end-to-end against a running local server on `127.0.0.1:8000`).

2. Tag/commit a clean milestone commit: `feat(v2.5): complete self-learning feedback, parametric templates, and 2D sketchpad`.

3. **Only if v2.5 is 100% verified and green**, begin **v3.0** (`SPEC_V3_0_CNC_BRIDGE_QC_ERP.md`) in order of highest standalone value:

   * **Priority 1:** `backend/app/services/iso286.py` + `tests/test_iso286.py` (pure Python EN ISO 286-1/-2 calculator — completely self-contained and easy to verify).

   * **Priority 2:** `data/machine_profiles.json` + `nc_planner.py` + `nc_generator.py` + `heidenhain_tnc.h.j2` / `iso_gcode.nc.j2` + `tests/test_nc_*.py` (100% deterministic Jinja2 NC skeletons—zero LLM).

   * Do **not** leave half-built v3.0 UI or broken DB migrations uncommitted at the end of Day 2.

## 5. v2.5 Release Acceptance Gate (Must All Pass Before Touching v3.0)

* \[ \] `pytest` passes 100% (including `test_safe_expr.py`, `test_template_engine.py`, `test_few_shot.py`, `test_feedback_analytics.py`, and all v1.0–v2.0 regressions).

* \[ \] `cd frontend && npm run build` completes with zero TypeScript or bundler errors.

* \[ \] All 5 built-in parametric templates instantiate into valid AP214 `.step`, `.glb`, `drawing.pdf`, and `setup_sheet.pdf` with zero DeepSeek API calls.

* \[ \] Drafting a `150 × 80 × 20 mm` plate with 1 rectangular pocket and a 6-hole bolt circle from `POST /api/jobs/blank` in `Sketchpad2D.tsx` syncs bidirectionally with `FeatureEditor.tsx`, supports Undo/Redo, switches faces cleanly, and builds a valid STEP + ISO PDF.

* \[ \] Promoting a correction from `AccuracyDashboardPage` creates a valid entry in `data/golden_dataset/` recognized by `roundtrip_bench.py --include-golden`.

## 6. Clean Handback Protocol (End of Day 2)

Before finishing your 2-day session, create or update `HANDOFF_STATUS.md` in the repository root containing:

1. Exact git commit hashes completed during the sprint.

2. Final `pytest` and `npm run build` results.

3. Exact status of v2.5 (100% complete vs. any remaining edge cases) and any v3.0 modules started/completed.

4. Any new `.env` keys or config files added so the next agent (Claude) can resume immediately with zero friction.