# Version 2.5 Specification — Self-Learning Feedback Loop, Parametric Workshop Templates & Interactive 2D Sketchpad

> **Prerequisite specs:** `ARCHITECTURE.md` (v1.0), `DRAWING_ENGINE_SPEC.md` (v1.1), `SPEC_V1_5_CAM_SHOPFLOOR.md` (v1.5), and `SPEC_V2_0_MULTISIDE_FIXTURING.md` (v2.0)
>
> **Release Goal:** Compound extraction accuracy over time using real operator corrections collected since v1.5, eliminate repetitive drafting for recurring workshop part families via a safe parametric template library, and upgrade the Spec Editor with a bidirectional interactive 2D SVG Sketchpad for rapid zero-AI part creation.

## Agent Kickoff Prompt (Copy-Paste to Start v2.5 Implementation)

```text
Read ARCHITECTURE.md, DRAWING_ENGINE_SPEC.md, SPEC_V1_5_CAM_SHOPFLOOR.md, SPEC_V2_0_MULTISIDE_FIXTURING.md, and SPEC_V2_5_SELFLEARNING_TEMPLATES.md in full before writing code.
Implement Version 2.5 strictly respecting local-first execution (no external vector databases or cloud fine-tuning pipelines), strict safety boundaries (AST-only math evaluation for parametric templates — NEVER Python eval()), and full compatibility with PartSpec v2.0.
Work in the parallel streams defined in Section 6. Every backend module MUST include deterministic pytest coverage and every frontend interaction MUST preserve fast (< 1 s) deterministic STEP rebuilds.
```

---

## 1. Non-Negotiable v2.5 Principles

1. **No Black-Box Fine-Tuning — Measurable Prompt & Few-Shot Iteration:** Never introduce opaque model fine-tuning pipelines. Accuracy improvements MUST happen through versioned prompts, deterministic Golden Dataset regression testing, and bounded few-shot hint retrieval whose impact is proven via A/B benchmark scores.
2. **Zero External Infra Overhead:** Keep the workstation stack lightweight. Few-shot retrieval uses SQLite metadata + FTS5 scoring—never introduce Qdrant, Milvus, Pinecone, or Redis.
3. **Strict Expression Sandboxing for Templates:** Parametric template formulas MUST be evaluated with a whitelist-only Python AST evaluator supporting basic arithmetic and trigonometry (`+`, `-`, `*`, `/`, `min`, `max`, `round`, `sin`, `cos`, `pi`, `sqrt`). **NEVER** call Python `eval()` or `exec()` on template expressions.
4. **Zero-AI Fast Path for Templates & Sketchpad:** Instantiating a parametric template or editing geometry in the 2D Sketchpad compiles `PartSpec v2.0` $\to$ `model.step` + `preview.glb` + `drawing.pdf` purely deterministically with zero DeepSeek API calls.
5. **Single Source of Truth in UI:** The 2D SVG Sketchpad (`Sketchpad2D.tsx`) and tabular `FeatureEditor.tsx` MUST bind to the exact same React state tree (`PartSpec v2.0`) with a shared Undo/Redo history stack—never maintain a separate duplicate CAD state in the canvas.

---

## 2. Feature Specifications

### 2.1 Operator Feedback Loop, Accuracy Dashboard & Golden Dataset (`feedback_analytics.py` + `golden_dataset.py`)

Turns the silent `spec_corrections` table introduced in v1.5 into an actionable accuracy engine.

* **Correction Analytics (`feedback_analytics.py`):**
  * Aggregates all verified jobs in SQLite across selectable date windows and `prompt_version` tags.
  * Computes per-feature-type reliability metrics:
    * **Untouched Pass Rate:** Percentage of verified jobs requiring zero dimension edits.
    * **Feature Precision / Recall & Mean Absolute Error (MAE in mm):** Broken down by `stock`, `hole`, `pocket_rect`, `pocket_circle`, `slot`, `thread`, `tolerance`, and `tilted_planes`.
    * **Top Recurring Failure Modes:** Automatically clusters frequent operator fixes (e.g., *"Counterbore depth missed on 24% of `hole` features"*, *"H7 fit dropped when callout sits on angled leader"*).
* **Golden Dataset Curator (`golden_dataset.py`):**
  * One-click **"Promote to Golden Dataset"** action (`POST /api/feedback/{correction_id}/promote`) copies the job's `original.pdf` (or rectified sketch image), the AI's initial mistaken spec, the operator-verified ground-truth `PartSpec`, and an optional short operator lesson note (e.g., *"DIN 74 counterbore callout is below the main hole diameter"*) into `data/golden_dataset/<case_id>/`.
  * **Seamless Phase 2 Benchmark Integration:** Update `roundtrip_bench.py` with a `--include-golden` flag so every prompt change or DeepSeek model update is automatically scored against **all real workshop mistakes** alongside synthetic fixtures.
* **Prompt Registry (`data/config/prompt_versions.json`):**
  * Stores versioned extraction system prompts (`v1.0`, `v1.1`, `v2.0`, etc.) with metadata (`created_at`, `notes`, `is_active`, `last_benchmark_score`).
  * Every job records the exact `prompt_version` and `few_shot_ids` used during extraction so regressions are immediately traceable.

### 2.2 Adaptive Few-Shot Hint Retriever (`few_shot_retriever.py`)

Improves `deepseek-flash` extraction accuracy on tricky workshop drawings without retraining.

* **Retrieval Strategy (Zero Vector DB):**
  1. After Stage 1 (`pdf_parser.py`) extracts PyMuPDF text spans and drawing metadata (e.g., detected symbols `M6`/`M8`, `H7`, `⌴`, `45°`, `ISO 2768`, `input_source`), compute a lightweight feature-tag signature (`tags: set[str]`).
  2. Query `data/golden_dataset/index.json` (and SQLite FTS5) for promoted golden cases sharing the highest Jaccard tag overlap and having a verified `operator_lesson` + compact JSON diff (`ai_mistake` $\to$ `verified_fix`).
  3. Select top $k$ examples ($k \le 3$, configurable via `FEW_SHOT_MAX_EXAMPLES=2`) strictly capped at `FEW_SHOT_MAX_TOKENS=1200` (text-only compact diff snippets — never attach extra golden images that would waste vision resolution).
* **Prompt Injection Format:** Append a structured `## Known Workshop Pitfalls (Verified Corrections)` block showing concrete `(Wrong AI Reading -> Verified Operator Reading + Reason)` pairs.
* **Safe A/B Toggle:** Controlled via `.env` (`ENABLE_FEW_SHOT_HINTS=true`) and per-benchmark CLI flag (`--few-shot on|off`) so `roundtrip_bench.py` proves net accuracy gain before enabling globally.

### 2.3 Parametric Workshop Template Library (`template_engine.py`)

Allows machinists and engineers to generate recurring CNC parts in 15 seconds by filling 4–8 parameters—no PDF, no sketch, no AI latency.

* **Template Storage (`data/templates/*.json`):** Each template is a versioned JSON file declaring:
  * Typed input parameters (`number`, `integer`, `enum`, `boolean`) with `min`, `max`, `step`, `default`, and `unit`.
  * Cross-parameter validation constraints (e.g., `outer_diameter >= bolt_circle_diameter + 2.5 * bolt_diameter`) evaluated before compilation with clear Dutch/English error messages.
  * Deterministic `part_spec_blueprint` supporting:
    * Safe AST expression strings (`"{{ outer_length / 2 }}"`).
    * **Pattern Generators:**
      * `polar_pattern`: Generates $N$ features evenly spaced on radius $R = D_{\text{bc}} / 2$ starting at `start_angle_deg`:
        $$x_i = c_x + R \cos\!\left(\theta_0 + \frac{2\pi i}{N}\right), \qquad y_i = c_y + R \sin\!\left(\theta_0 + \frac{2\pi i}{N}\right)$$
      * `grid_pattern`: Generates $N_x \times N_y$ features centered at $(c_x, c_y)$ with pitch $(p_x, p_y)$.
      * `mirror_pattern`: Mirrors features across X and/or Y symmetry axes.
* **5 Built-In Starter Templates (shipped in `data/templates/builtin/`):**
  1. `adapter_plate_rect.json` — Rectangular adapter plate with corner mounting grid, central circular bore (`H7` optional), and edge chamfers.
  2. `flange_bolt_circle.json` — Circular or square flange with center bore, boss/step, and $N$-hole polar bolt circle (through or counterbored).
  3. `bearing_pillow_block.json` — Bearing housing block with precision `H7` bore, split/base mounting holes (multi-sided v2.0 `bottom` + `front`), and relief pockets.
  4. `spacer_bushing.json` — Cylindrical or hex-flat spacer bushing with center bore and chamfered ends.
  5. `fixture_subplate.json` — Modular workshop fixture subplate with configurable M8/M10 tapped grid + dowel pin (`H7`) pattern.
* **"Save Current Job as Template" Flow:** Operators can convert any completed job into a reusable user template (`POST /api/templates/from-job/{job_id}`), exposing selected `stock` and `feature` dimensions as editable parameters.

### 2.4 Interactive 2D SVG Sketchpad inside the Spec Editor (`Sketchpad2D.tsx`)

Turns the web application itself into a fast, snap-assisted 2.5D drafting tool synchronized live with `PartSpec v2.0` and the 3D Three.js preview.

* **Workspace Layout (Split 3-Pane / Toggleable Tabs):**
  * **Left / Main Canvas:** Interactive pan & zoom SVG drafting board (`1 px` crisp hairline grid, millimeter ruler ticks, datum `(0, 0)` origin crosshair in bottom-left).
  * **Right / Bottom Synced Panels:** Existing `FeatureEditor.tsx` table + live 3D `Step3DViewer.tsx` preview.
* **Core Drafting Interactions:**
  1. **Face Switcher:** Switch active editing plane between `top`, `bottom`, `front`, `back`, `left`, `right`, or any `plane:<id>` defined in `PartSpec v2.0` (features on opposing faces render faintly as dashed hidden outlines for spatial awareness).
  2. **Snap Engine:** Toggleable grid snap (`0.5 mm`, `1.0 mm`, `5.0 mm`), stock centerline snap (`X = L_x / 2`, `Y = W_y / 2`), and alignment guides to existing hole/pocket centers.
  3. **Direct Manipulation:**
     * Click any feature in the 2D canvas to select and scroll to its row in `FeatureEditor.tsx` (bidirectional highlight).
     * Drag center handle to reposition `(center_x, center_y)` with live floating dimension callouts relative to datum `(0, 0)`.
     * Drag corner/edge handles on `pocket_rect` / `slot` / `stock` to resize, or double-click any dimension label to type an exact millimeter value.
  4. **Quick-Add Feature Palette:** One-click tools to drop `+ Hole`, `+ Bolt Circle` (auto-expands polar pattern), `+ Rect Pocket`, `+ Circular Pocket`, `+ Slot`, and `+ Boss` onto the active face.
  5. **Live Visual Diagnostics Overlay:**
     * Amber pulsing halo around any feature with `confidence < 0.85`.
     * Red warning badge / dashed clearance circle on features flagged by DFM v2/v3 (missing tool reach, thin wall `< 1.5 mm`, sharp internal corner).
  6. **Undo / Redo & Debounced Live 3D Rebuild:**
     * Client-side `Ctrl+Z` / `Ctrl+Shift+Z` history stack (up to 50 snapshots of `PartSpec`).
     * Optional **"Auto-Rebuild 3D"** toggle (debounced `600 ms` after pointer-up calling `PATCH /api/jobs/{job_id}/spec`) or manual **"Herbereken STEP"** button for instantaneous deterministic updates.

---

## 3. Data Contracts & Configuration Schemas

### 3.1 Parametric Template Definition (`data/templates/builtin/flange_bolt_circle.json`)

```json
{
  "schema_version": "1.0",
  "template_id": "flange_bolt_circle",
  "name": "Bolt-Circle Flange",
  "category": "flanges",
  "description": "Circular or square mounting flange with precision center bore and polar bolt pattern.",
  "parameters": [
    { "key": "outer_size", "label": "Outer Width/Dia (mm)", "type": "number", "default": 120.0, "min": 30.0, "max": 500.0, "step": 1.0 },
    { "key": "thickness", "label": "Plate Thickness Z (mm)", "type": "number", "default": 20.0, "min": 4.0, "max": 120.0, "step": 1.0 },
    { "key": "center_bore_dia", "label": "Center Bore Ø (mm)", "type": "number", "default": 40.0, "min": 6.0, "max": 400.0, "step": 0.5 },
    { "key": "center_bore_fit", "label": "Center Bore Tolerance", "type": "enum", "options": ["NONE", "H7", "H8"], "default": "H7" },
    { "key": "bolt_circle_dia", "label": "Bolt Circle Ø (mm)", "type": "number", "default": 85.0, "min": 20.0, "max": 450.0, "step": 1.0 },
    { "key": "bolt_count", "label": "Number of Bolts", "type": "integer", "default": 6, "min": 3, "max": 24, "step": 1 },
    { "key": "bolt_dia", "label": "Bolt Hole Ø (mm)", "type": "number", "default": 9.0, "min": 2.5, "max": 30.0, "step": 0.1 },
    { "key": "material", "label": "Material", "type": "enum", "options": ["AlMgSi1 (6082-T6)", "S355J2 / C45", "RVS 304", "POM-C"], "default": "AlMgSi1 (6082-T6)" }
  ],
  "constraints": [
    {
      "expr": "bolt_circle_dia > center_bore_dia + bolt_dia + 6.0",
      "error_en": "Bolt circle is too close to the center bore (minimum 3 mm wall required).",
      "error_nl": "Steekcirkel ligt te dicht bij het middengat (minimaal 3 mm wanddikte vereist)."
    },
    {
      "expr": "outer_size >= bolt_circle_dia + bolt_dia + 8.0",
      "error_en": "Outer size is too small for the selected bolt circle and hole diameter.",
      "error_nl": "Buitenmaat is te klein voor de gekozen steekcirkel en gatdiameter."
    }
  ],
  "part_spec_blueprint": {
    "schema_version": "2.0",
    "part_name": "{{ 'Flens_BC' + str(int(bolt_circle_dia)) + '_' + str(bolt_count) + 'x' }}",
    "material": "{{ material }}",
    "general_tolerance": "ISO 2768-mK",
    "stock": {
      "length_x": "{{ outer_size }}",
      "width_y": "{{ outer_size }}",
      "thickness_z": "{{ thickness }}",
      "confidence": 1.0
    },
    "outer_profile": {
      "type": "rounded_rectangle",
      "corner_radius": "{{ outer_size / 2.0 - 0.01 }}",
      "confidence": 1.0
    },
    "features": [
      {
        "id": "center_bore",
        "type": "hole",
        "face": "top",
        "center_x": "{{ outer_size / 2.0 }}",
        "center_y": "{{ outer_size / 2.0 }}",
        "diameter": "{{ center_bore_dia }}",
        "through_all": true,
        "tolerance": "{{ null if center_bore_fit == 'NONE' else center_bore_fit }}",
        "confidence": 1.0
      }
    ],
    "patterns": [
      {
        "kind": "polar_pattern",
        "id_prefix": "bolt",
        "count": "{{ bolt_count }}",
        "center_x": "{{ outer_size / 2.0 }}",
        "center_y": "{{ outer_size / 2.0 }}",
        "radius": "{{ bolt_circle_dia / 2.0 }}",
        "start_angle_deg": 0.0,
        "feature_template": {
          "type": "hole",
          "face": "top",
          "diameter": "{{ bolt_dia }}",
          "through_all": true,
          "confidence": 1.0
        }
      }
    ]
  }
}
```

### 3.2 Golden Case & Accuracy Dashboard Payload

```json
{
  "window_days": 90,
  "active_prompt_version": "v2.1",
  "total_verified_jobs": 142,
  "untouched_pass_rate": 0.71,
  "golden_cases_count": 28,
  "by_feature_type": [
    { "feature_type": "stock", "verified_count": 142, "exact_match_rate": 0.96, "mae_mm": 0.08 },
    { "feature_type": "hole", "verified_count": 612, "exact_match_rate": 0.89, "mae_mm": 0.14 },
    { "feature_type": "pocket_rect", "verified_count": 184, "exact_match_rate": 0.86, "mae_mm": 0.21 },
    { "feature_type": "counterbore", "verified_count": 96, "exact_match_rate": 0.74, "mae_mm": 0.45 }
  ],
  "top_failure_modes": [
    { "tag": "counterbore_depth_missed", "occurrences": 19, "promoted_to_golden": 6 }
  ]
}
```

---

## 4. Repository Structure Additions

```text
pdf-to-step/
├── data/
│   ├── config/
│   │   └── prompt_versions.json            # Versioned extraction prompts + benchmark scores
│   ├── golden_dataset/
│   │   ├── index.json                      # Metadata tags + operator lessons for retrieval
│   │   └── <case_id>/                      # Archived PDF, mistaken spec, verified spec
│   └── templates/
│       ├── builtin/                        # 5 starter parametric CNC templates
│       └── custom/                         # Workshop-saved user templates
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   ├── feedback.py                 # Accuracy dashboard, golden promotion, prompt registry
│   │   │   └── templates.py                # Template CRUD, preview compile, create job
│   │   ├── schemas/
│   │   │   ├── feedback.py                 # AccuracyDashboard, GoldenCase, PromptVersion
│   │   │   └── template.py                 # TemplateDefinition, TemplateInstantiateRequest
│   │   └── services/
│   │       ├── feedback_analytics.py       # Feature-type metrics & failure mode clustering
│   │       ├── golden_dataset.py           # Promote verified corrections & benchmark hook
│   │       ├── few_shot_retriever.py       # Tag + SQLite FTS5 bounded hint retriever
│   │       ├── safe_expr.py                # Whitelist-only Python AST math evaluator
│   │       └── template_engine.py          # Pattern expander & PartSpec v2.0 compiler
│   └── tests/
│       ├── test_safe_expr.py               # Security tests blocking dunder/import/exec injection
│       ├── test_template_engine.py         # All 5 starter templates compile to valid STEP
│       ├── test_few_shot.py                # Tag matching, token cap & golden promotion tests
│       └── test_feedback_analytics.py      # Aggregation & untouched-pass-rate math tests
└── frontend/
    └── src/
        ├── pages/
        │   ├── TemplatesPage.tsx           # Template gallery, live parameter form & preview
        │   └── AccuracyDashboardPage.tsx   # Per-feature accuracy charts & Golden promotion UI
        └── components/
            ├── Sketchpad2D.tsx             # Interactive pan/zoom/snap SVG drafting canvas
            ├── SketchpadToolbar.tsx        # Add-feature buttons, snap grid, face switcher, Undo/Redo
            └── BoltCircleModal.tsx         # Quick polar-pattern generator inside Sketchpad2D
```

---

## 5. New REST API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/feedback/dashboard` | Returns `AccuracyDashboard` metrics filterable by `days` and `prompt_version`. |
| `GET` | `/api/feedback/corrections` | Paginated list of operator-edited jobs with structured diffs and promotion status. |
| `POST` | `/api/feedback/{correction_id}/promote` | Promotes a corrected job into `data/golden_dataset/` with an optional `operator_lesson` and tags. |
| `GET` | `/api/prompts` | Lists all prompt versions and their latest Golden Dataset benchmark scores. |
| `POST` | `/api/prompts/{version}/activate` | Sets the active extraction prompt version in `prompt_versions.json`. |
| `POST` | `/api/benchmarks/run-golden` | Triggers an async `roundtrip_bench.py --include-golden` comparison run (e.g., few-shot ON vs. OFF). |
| `GET` | `/api/templates` | Lists built-in and custom workshop parametric templates. |
| `GET` | `/api/templates/{template_id}` | Fetches full `TemplateDefinition` including parameter schema and constraints. |
| `POST` | `/api/templates/{template_id}/preview` | Evaluates parameters + constraints and returns compiled `PartSpec v2.0` (fast validation, no disk job yet). |
| `POST` | `/api/templates/{template_id}/instantiate` | Creates a real job from the template and immediately compiles `model.step`, `preview.glb`, `drawing.pdf`, and `setup_sheet.pdf` (zero AI calls). |
| `POST` | `/api/templates/from-job/{job_id}` | Saves a verified job as a custom workshop template in `data/templates/custom/`. |
| `POST` | `/api/jobs/blank` | Creates an empty starter `PartSpec v2.0` job directly opened in the 2D Sketchpad (drafting from scratch without PDF/sketch). |

### New `.env` Variables

```dotenv
ENABLE_FEW_SHOT_HINTS=true
FEW_SHOT_MAX_EXAMPLES=2
FEW_SHOT_MAX_TOKENS=1200
```

---

## 6. Parallel Work Breakdown for Coding Agents (v2.5)

### Agent A — Feedback Analytics, Golden Dataset & Few-Shot Retriever
* **Scope:** `schemas/feedback.py`, `services/feedback_analytics.py`, `services/golden_dataset.py`, `services/few_shot_retriever.py`, `api/feedback.py`, `deepseek_client.py` few-shot hook, `roundtrip_bench.py` (`--include-golden` & `--few-shot`), `tests/test_feedback_analytics.py`, `tests/test_few_shot.py`.
* **Definition of Done:** Aggregates seeded `spec_corrections` into accurate per-feature metrics, promotes a correction cleanly into `data/golden_dataset/`, retrieves bounded few-shot hints matching detected tags without exceeding `FEW_SHOT_MAX_TOKENS`, and runs an A/B Golden Dataset benchmark comparing few-shot ON vs. OFF.

### Agent B — Safe AST Evaluator & Parametric Template Library
* **Scope:** `services/safe_expr.py`, `services/template_engine.py`, `schemas/template.py`, `api/templates.py`, all 5 starter templates in `data/templates/builtin/`, `tests/test_safe_expr.py`, `tests/test_template_engine.py`.
* **Definition of Done:** `safe_expr.py` passes injection security tests (rejects `__import__`, attribute access, lambdas, oversized loops). All 5 built-in templates evaluate constraints, expand polar/grid patterns, and compile deterministically into valid manifold AP214 `.step` + EN ISO `drawing.pdf` files in under 2 seconds with zero LLM calls.

### Agent C — Interactive 2D SVG Sketchpad (`Sketchpad2D.tsx`)
* **Scope:** `frontend/src/components/Sketchpad2D.tsx`, `SketchpadToolbar.tsx`, `BoltCircleModal.tsx`, `POST /api/jobs/blank` wiring, bidirectional selection with `FeatureEditor.tsx`, Undo/Redo state store.
* **Definition of Done:** Operators can start a blank part, switch between 6 faces, add holes/pockets/slots/bolt-circles, snap-drag coordinates on a 1 mm grid, undo/redo edits, see live DFM/confidence halos, and trigger debounced `< 1 s` 3D STEP/GLB rebuilds seamlessly.

### Agent D — Templates Gallery & Accuracy Dashboard UI
* **Scope:** `frontend/src/pages/TemplatesPage.tsx`, `frontend/src/pages/AccuracyDashboardPage.tsx`, `"Save as Template"` modal in Job view.
* **Definition of Done:** Users can browse templates, adjust parameters with real-time constraint error feedback and live 2D preview before instantiating a full STEP/ISO-drawing job. Supervisors can inspect per-feature AI accuracy trends, switch active prompt versions, and promote operator corrections to the Golden Dataset in 1 click.

---

## 7. Release Acceptance Checklist (v2.5 Gate)

- [ ] `test_safe_expr.py` confirms malicious expressions cannot execute arbitrary Python; all 5 built-in templates produce valid manifold STEPs and EN ISO PDFs with zero AI calls.
- [ ] Promoting a real operator correction from `AccuracyDashboardPage` creates a valid case in `data/golden_dataset/` and is automatically picked up by `roundtrip_bench.py --include-golden`.
- [ ] A/B benchmark report demonstrates measurable latency/accuracy telemetry for `ENABLE_FEW_SHOT_HINTS=true` vs. `false` within the 1200-token hint budget.
- [ ] Drafting a 150 × 80 × 20 mm plate with 1 pocket and a 6-hole bolt circle from scratch in `Sketchpad2D.tsx` takes under 60 seconds, syncs bidirectionally with `FeatureEditor.tsx`, supports Undo/Redo, and builds a valid STEP + ISO PDF on the first try.
- [ ] Switching faces in `Sketchpad2D.tsx` cleanly renders opposing-face features as dashed hidden outlines and writes valid v2.0 `face` coordinates.