# Handoff Status — v2.5 Completion Sprint

## 1. Completed Git Commits (`feat/v2.5-learning-templates-sketchpad`)

| Commit | Stream / Scope | Description |
|---|---|---|
| `85ffca3` | v2.5 Stream B (prior session) | Whitelist-only AST evaluator (`safe_expr.py`), parametric template engine (`template_engine.py`), 5 built-in templates |
| `f2f86e1` | v2.5 Stream A (prior session) | Feedback analytics (`feedback_analytics.py`), Golden Dataset curator (`golden_dataset.py`), bounded few-shot retriever (`few_shot_retriever.py`), prompt registry |
| `8ad8a5b` | v2.5 Streams A & B fixes | Fix `GET /api/templates/sketch-a4.pdf` router shadowing in `main.py`, seed `data/templates/builtin/` on startup/load, track `tilted_planes` diffs in `telemetry.py` |
| `5c816ac` | v2.5 Stream C | Interactive 2D SVG Sketchpad (`Sketchpad2D.tsx`, `SketchpadToolbar.tsx`, `BoltCircleModal.tsx`, `useSpecHistory.ts`) with `.sk-halo` amber pulse, exact double-click dimensions, and cross-face selection sync |
| `ee594a8` | v2.5 Stream D | Templates gallery (`/templates`), Accuracy dashboard (`/accuracy`), Save-as-Template modal (`SaveTemplateModal.tsx`), main-workspace `"Nieuw leeg onderdeel (2D Schetsbord)"` entry, docs |
| `9232ae5` | Pipeline stability | Atomic `.tmp` replacement for versioned JSON artifacts in `pipeline.py` + resilient reads in `jobs.py` to prevent concurrent poll `JSONDecodeError` races on Windows |
| *(HEAD)* | v2.5 Milestone | `feat(v2.5): complete self-learning feedback, parametric templates, and 2D sketchpad` (adds `HANDOFF_STATUS.md` and `HANDOFF_ANTIGRAVITY_V2_5.md`) |

---

## 2. Final Test & Build Results

* **Backend `pytest` (`cd backend && .\.venv\Scripts\pytest.exe -q`):**
  * **`241 passed in 939.13s` (`0` failures, `100%` pass rate)** across all v1.0, v1.1, v1.5, v2.0, and v2.5 test suites (`test_safe_expr.py`, `test_template_engine.py`, `test_feedback_analytics.py`, `test_few_shot.py`, `test_intake.py`, etc.).
* **Frontend TypeScript + Production Bundle (`cd frontend && npm run build`):**
  * **`tsc -p tsconfig.json && vite build` exited `0`** (`628` modules transformed, `0` TypeScript or bundler errors).

---

## 3. v2.5 Release Acceptance Gate Status (`100%` Complete)

- [x] `pytest` passes 100% (`241/241` passing).
- [x] `cd frontend && npm run build` completes with zero TypeScript or bundler errors.
- [x] All 5 built-in parametric templates (`adapter_plate_rect`, `flange_bolt_circle`, `bearing_pillow_block`, `spacer_bushing`, `fixture_subplate`) instantiate into manifold AP214 `.step` (`AUTOMOTIVE_DESIGN` / `MANIFOLD_SOLID_BREP`), `preview.glb`, `drawing.pdf`, and `setup_sheet.pdf` with **zero DeepSeek API calls**.
- [x] Blank `150 × 80 × 20 mm` plate (`POST /api/jobs/blank`) with 1 rectangular pocket + 6-hole circular bolt pattern rebuilds deterministically in **`0.64 s`** (`PATCH /api/jobs/{job_id}/spec`) on live `127.0.0.1:8000` into a valid 1-solid B-Rep `model.step` + EN ISO `drawing.pdf` + `setup_sheet.pdf`; `Sketchpad2D.tsx` shares state & 50-step Undo/Redo with `FeatureEditor.tsx`, supports exact-mm double-click callouts, `.sk-halo` low-confidence amber pulse, DFM badges, and dashed opposing-face outlines.
- [x] Promoting an operator-corrected job (`POST /api/feedback/{correction_id}/promote`) writes `source.pdf`, `ai_spec.json`, `verified_spec.json`, and `meta.json` into `data/golden_dataset/<case_id>/`, updates `index.json` + SQLite FTS5 `index.sqlite`, and is automatically picked up and scored by `python -m app.services.roundtrip_bench --include-golden --few-shot on,off`.

### v3.0 Stretch Goal Status
* **Not started (`0` files touched):** `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` is not present in the repository root. Per Section 4 Day 2 rules, no speculative or half-built v3.0 code/migrations were introduced. Drop `SPEC_V3_0_CNC_BRIDGE_QC_ERP.md` into the repo root to kick off v3.0 cleanly on the next sprint.

---

## 4. Environment Keys & Runtime Data Layout

### New `.env` Keys (documented in `.env.example`, defaults in `backend/app/config.py`)
```dotenv
ENABLE_FEW_SHOT_HINTS=true
FEW_SHOT_MAX_EXAMPLES=2
FEW_SHOT_MAX_TOKENS=1200
```

### Runtime Files under `data/` (git-ignored, auto-seeded from `backend/app/defaults/`)
* `data/config/prompt_versions.json` — Versioned extraction prompt registry (`v2.0` active, `v2.1` candidate) + `last_benchmark_score`.
* `data/templates/builtin/*.json` — 5 built-in parametric templates seeded automatically from `backend/app/defaults/templates/builtin/`.
* `data/templates/custom/*.json` — Operator-saved custom templates created via `POST /api/templates/from-job/{job_id}` (`"Als sjabloon"`).
* `data/golden_dataset/index.json` & `data/golden_dataset/index.sqlite` — Promoted real workshop corrections + SQLite FTS5 side index for bounded few-shot retrieval.

### Host Environment Note (Windows)
* `backend/.venv` uses Astral CPython `3.12.16` (`%APPDATA%\uv\python\cpython-3.12.16-windows-x86_64-none\python.exe`), restored during Phase 0 via `C:\Python314\python.exe -m uv python install 3.12.16`.
