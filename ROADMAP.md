# Roadmap

Each version has its own contract document; this file tracks what is built. Status legend: ✅ done · 🚧 in progress · ⏳ planned.

| Version | Contract | Theme | Status |
|---|---|---|---|
| v1.0 | [ARCHITECTURE.md](ARCHITECTURE.md) | PDF → PartSpec → native B-Rep STEP, DFM gate, self-healing, operator UI, Tailscale | ✅ |
| v1.1 | [DRAWING_SPEC.md](docs/specs/DRAWING_SPEC.md) | EN ISO 2D drawings, round-trip benchmark, sketch / DXF / STEP intake | ✅ |
| v1.5 | [SPEC_V1_5_CAM_SHOPFLOOR.md](docs/specs/SPEC_V1_5_CAM_SHOPFLOOR.md) | CAM-ready packages: tool library DFM, XCAF colours, stock + setup sheet, QR shopfloor view, batch intake, telemetry | ✅ |
| v2.0 | [SPEC_V2_0_MULTISIDE_FIXTURING.md](docs/specs/SPEC_V2_0_MULTISIDE_FIXTURING.md) | multi-sided & 3+2 machining, setup planner, softjaws, 3D revision diff, quoting | ✅ |
| v2.5 | [SPEC_V2_5_SELFLEARNING_TEMPLATES.md](docs/specs/SPEC_V2_5_SELFLEARNING_TEMPLATES.md) | self-learning feedback loop, parametric workshop templates, interactive 2D sketchpad | ✅ |
| v3.0–v5.5 | [docs/specs/](docs/specs/) | NC skeletons, EN ISO 286 QC, 3-Tier CAM (FreeCAD + Fusion), Dual-Input, Turn-Mill, 5-axis Handoff, Families + FEM, 7-Step CAM SOP | ✅ |
| v6.0a–c | [ARCHITECTUUR_FILOSOFIE_V6.md](docs/ARCHITECTUUR_FILOSOFIE_V6.md) | Laag-0 PMI-procesattributen, generieke `ProfileGroove` + DIN-presets, `involute_gear_spline` + Lewis-FEM + `M_dk`/`W_k` QC | ✅ |
| v6.1–v6.3 | [README.md](README.md) · [DOCKER.md](docs/DOCKER.md) | Chamfer rebrand, vector-first, 3D-print + `/printers` Fleet Manager, balfrees + 3D vise fixture, 3+2/5-as Voxel NC & live browser-sim (Heidenhain + ISO), Docker | ✅ |
| v6.5 | [ARCHITECTUUR_FILOSOFIE_V6.md](docs/ARCHITECTUUR_FILOSOFIE_V6.md) | Closed-loop werkplaats-kalibratie: QC-drift/Cpk & echte machinetijden → SOP-recepten & Calculatie v2 | ✅ |
| v7.0 | [ROADMAP.md](ROADMAP.md) | Praktijk-productie: automatische foto-deskew & belichting, bestaand halffabricaat (rework), `24°` trapezium-groef, M14/M16/M20 gereedschap & DIN EN 1092-1 flenssjabloon | ✅ |

Versions are built in order: v1.1 is finished (all phases) before v1.5 starts, because v1.5 lists v1.1 as its
prerequisite. `SPEC_V1_5_CAM_SHOPFLOOR.md` and the v2.0 spec refer to the v1.1 contract as `DRAWING_ENGINE_SPEC.md`;
in this repository that file is `DRAWING_SPEC.md`.

## v1.1 — EN ISO drawings & intake fast paths (DRAWING_SPEC.md §7, strict phase order)

- ✅ **Spec audit (2026-11-27)**: every DRAWING_SPEC requirement checked against the build; added the ISO
  symbols ⌴ ⌵ in callouts, ≥ 2.5 mm lettering everywhere, EN ISO 6410 threads, the hatched section A–A (ISO 128-50),
  hole / counterbore depths in the front view, GD&T + surface + extra notes, the `DrawingEngine` protocol and the OCR
  experiment. Conscious deviations are listed in ARCHITECTURE §11.8.
- ✅ **Phase 1 — EN ISO drawing generator.** `iso_template.py` + `drawing_engine.py`: first-angle front/top/left +
  isometric view from build123d HLR, baseline dimensions per view with collision avoidance, ISO callouts,
  EN ISO 5457 frame, EN ISO 7200 title block (EN or EN/NL), ISO 2768-mK / 13715 / 21920-1 notes, `DRAFT` until
  signed. Vector PDF with selectable text, SVG and layered DXF for every built revision and on demand
  (`POST /api/jobs/{id}/drawing`). PartSpec v1.1 (`input_source`, `drawing_metadata`, `missing_dimensions`) with the
  `awaiting_dimensions` gate. UI: "ISO v<n>" button with sheet / scale / language options, Origineel/ISO toggle.
- ✅ **Phase 2 — round-trip benchmark.** `roundtrip_bench.py` + `test_roundtrip.py`: procedural PartSpecs →
  ground-truth STEP + synthetic ISO PDF → full pipeline → geometric and order-independent feature diff (valid
  solid, bbox ±0.05 mm, volume < 0.5 %, nearest-neighbour feature matching ±0.10 mm, precision/recall per type),
  thinking on/off and prompt A/B, real-fixture section, `data/benchmarks/<ts>/report.{md,json}`. First real run:
  ARCHITECTURE.md §11.9 (thinking on wins on the fixture PDF; equal on clean synthetic drawings).
- ✅ **Phase 3 — intake fast paths.** `sketch_template.py` (A4, 4 ArUco markers, first-angle boxes, datum, title
  fields, checklist; `GET /api/templates/sketch-a4.pdf`), `sketch_ingestor.py` (OpenCV homography warp + crops,
  sketch prompt, confidence ≤ 0.75, missing dimensions → `awaiting_dimensions`; `POST /api/jobs/from-sketch`),
  `dxf_parser.py` (layered DXF, zero AI; `from-dxf`), `step_ingestor.py` (direct B-Rep import, DFM, colours,
  drawing; `from-step`). UI: camera capture, "Download Schetssjabloon (A4)", `MissingDimensionsModal`.
  Files API `text_recognition` / `rich_layout_recognition`: verified, wired in (`SKETCH_OCR`), benchmarked on 5
  synthetic handwritten sketches: no gain once the scan keeps faint pencil, so off by default (ARCHITECTURE §11.10).
  To do with the workshop: re-run that comparison on real pencil sketches.
- ✅ **Phase 4 (optional) — live 2D preview.** `SpecPreview2D.tsx`: first-angle front + top view of the PartSpec
  being edited, drawn client-side in datum mm (patterns expanded like the backend, hidden / bottom features dashed,
  low-confidence features amber, datum marked). Follows every keystroke; clicking a shape selects its feature.
  Toggle "2D" in the editor header (remembered per browser).

## v1.5 — CAM-ready output & shopfloor (SPEC_V1_5_CAM_SHOPFLOOR.md §6)

| Stream | Scope | Status |
|---|---|---|
| A | `tooling.py` schemas, `tool_library.py` (tools.json + Fusion 360 .json/.tools / CSV import, merge by T-number), material groups, DFM v2 tool checks (pocket corners + reach, drills / taps / thread mills / reamers with pre-drill, bores, slots, seats, chamfers, fillets, face + contour) with `recommended_tools`, `stock_catalog.py` raw-blank solver (smallest standard flat bar, plate fallback, custom block; masses + chip %), `/api/config/tools` + `/api/config/stock`, UI page `/tools` | ✅ `test_tool_dfm.py`, `test_stock_setup.py` |
| B | `step_xcaf_exporter.py`: one watertight solid with `XCAFDoc_ColorSurf` face colours via `STEPCAFControl_Writer` (AP214, sRGB) from `data/config/cam_colors.json` (thread, tight fit IT ≤ 7 / band ≤ 0.04 mm, counterbore + countersink seats, fine finish Ra ≤ 1.6, datum face); the same colours as vertex colours in `preview.glb` | ✅ `test_xcaf_colors.py` (STEPCAFControl_Reader round trip) |
| C | `qr_helper.py` (vector QR → `PUBLIC_TAILSCALE_URL/shopfloor/<job>`, warning text when unset), QR cell in the EN ISO 7200 title block, A4 `setup_sheet.pdf` (iso view + G54 triad, raw stock, tooling table, critical inspection, colour legend; `POST /setup-sheet`), `spec_corrections` telemetry (AI snapshot, diff on `PATCH /spec` and "Markeer gecontroleerd" → `POST /verify`), `GET /api/metrics/accuracy` | ✅ `test_shopfloor_telemetry.py` (QR decoded from the rendered PDFs) |
| D | `pdf_splitter.py` (title-block zone text, configurable part / sheet regexes, continuation grouping, one batched flash call for scanned pages), `batch_runner.py` + `/api/batches` (202, status, SSE, ZIP) with `MAX_CONCURRENT_JOBS`, read-only `/shopfloor/:jobId` (X/Y/Z section, colour legend filter, tap-to-inspect drawer with tools + issues), `/batches` dashboard | ✅ `test_pdf_splitter.py` (synthetic 6-page / 3-part PDF → 3 jobs + ZIP) |

Open with the workshop: run a real multi-part RFQ PDF and a scanned batch through `/batches` (the scanned-page
fallback is only exercised offline), import the real Fusion 360 tool library, and check the coloured STEP in the CAM
system (face colours → machining strategies).
## v2.0 — multi-sided & 3+2 machining, fixturing, revisions, quoting (SPEC_V2_0_MULTISIDE_FIXTURING.md §7)

| Stream | Scope | Status |
|---|---|---|
| A | PartSpec 2.0 (`part_number`, `revision`, `tilted_planes`, `face = "plane:<id>"`, `angled_face_cut`, `intentional_intersection`); `schemas/frames.py` as the one source of face frames (v2.0 right-handed table, v1.x stored convention kept, SPATIAL_XYZ tilted planes); compiler, verifier, drawing engine, tool checks and XCAF colouring on all 6 faces + tilted planes; `setup_planner.py` (3-axis vs 5-axis 3+2, deck-off, softjaw advice, `GET /setup-plan`); DFM v3 cross-face web / breakthrough check (`BRepExtrema_DistShapeShape`); extraction prompt on the v2.0 frames | ✅ `test_multiside_3plus2.py` (Lagerblok_Schuin: bottom pocket + H7, right M10, 30° plane with angled face + H7 bore; 0.8 mm web) |
| B | `vises.json`, `softjaw_generator.py`: Op 2 pose, undercut-safe swept silhouette cavity, dogbones (< 135°), bolt counterbores, blocking safety checks (3 mm counterbore wall, 5 mm jaw wall, opening, protrusion), 2-body AP214 STEP (`Fixed_Jaw` / `Movable_Jaw`, emerald pockets), assembly GLB, recommended end mill; `/api/config/vises`, `POST /softjaws` | ✅ `test_softjaws.py` (incl. proof that a raw boolean of the part would lock it in) |
| C | Part lineage (normalized part number + revision), `revision_diff.py` (exact added / removed / unchanged booleans, 0.05 mm³ noise filter, 3-colour GLB, semantic diff BREAKING_CAM / GEOMETRY_CHANGE / METADATA_ONLY, 1-page PDF); `quoting_engine.py` (deterministic formulas on B-Rep volumes / areas, hole list, setup plan and `shop_rates.json`; 3-axis vs 5-axis price breaks; PDF / CSV) | ✅ `test_revision_diff.py` (deeper pocket + M6 -> M8 H7 exact to 1e-4), `test_quoting.py` (hand-checked formulas) |
| D | Setup plan panel, softjaw modal with orbitable assembly + layer toggles, `/compare/<old>/<new>` revision diff page (green / red / gray layers + change badges), `/quote/<job>` calculator (live quantities / margin / machine, PDF / CSV), `/settings` (vises, shop rates), plane-aware spec editor and 2D preview | ✅ checked in the browser |

Open with the workshop: import a coloured multi-side STEP and `softjaws.step` into the CAM package (tilted-plane
work offsets, emerald pocket faces), calibrate `shop_rates.json` (MRR, finishing rates) against real cycle times,
and extract a real drawing with an inclined face to check the vision model's plane origins / angles.

## v2.5 — self-learning loop, templates, 2D sketchpad (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §6)

| Stream | Scope | Status |
|---|---|---|
| A | `feedback_analytics.py` (per-feature precision / recall / exact match / MAE, untouched-pass rate, failure-mode tags), `golden_dataset.py` (promote a verified correction: source drawing, AI spec, verified spec, lesson, tags, `index.json` + FTS5 side index), `few_shot_retriever.py` (tag signature, Jaccard + bm25, leave-one-out, <= 2 cases, <= 1200 tokens, text only), `prompt_versions.json` registry (jobs record `prompt_version` + `few_shot_ids`), `roundtrip_bench --include-golden --few-shot on,off --record-score`, `/api/feedback/*`, `/api/prompts`, `/api/benchmarks/run-golden` | ✅ `test_feedback_analytics.py`, `test_few_shot.py` (incl. a golden A/B run) |
| B | `safe_expr.py` (whitelist-only AST evaluator, never eval / exec), `template_engine.py` (typed parameters, constraints NL / EN, `{{ }}` rendering, `when` items, polar / grid / mirror patterns, job -> custom template), 5 built-in templates, `/api/templates/*`, `POST /api/jobs/blank` | ✅ `test_safe_expr.py` (25 injection attempts), `test_template_engine.py` (all 5: valid STEP + ISO drawing < 2 s, zero AI) |
| C | `Sketchpad2D.tsx` + `SketchpadToolbar.tsx` + `BoltCircleModal.tsx`: face switcher (6 faces + tilted planes), grid / centre-line / alignment snap, drag + resize handles, live datum dimensions (double-click for an exact value), hidden opposite-face outlines, confidence halos and DFM badges, quick-add palette, shared 50-step undo / redo with the form (`useSpecHistory`), auto-rebuild 600 ms after pointer-up | ✅ checked in the browser: blank 150 x 80 x 20 plate + pocket + 6-hole bolt circle, rebuilt in 0.7 s |
| D | `/templates` gallery (live constraint errors + 2D preview, one-click job), `/accuracy` dashboard (per-type table, failure modes, corrections with golden promotion, prompt activation, golden benchmark), "Als sjabloon" dialog in the job view | ✅ |

Open with the workshop: promote real corrections, then run the golden benchmark with DeepSeek (few-shot on / off)
before activating a new prompt version; tune the built-in templates to the workshop's standard parts.

## v5.6 — consolidatie na de v2.5–v5.5 sprint (november 2026)

- Repo-root opgeruimd: versie-specs naar `docs/specs/`, agent-handoffs naar `docs/archive/`.
- Desktop-jobpagina in 4 werkstap-tabbladen (Tekening & 3D · PartSpec · CAM & NC · QC & offerte) i.p.v. één kolom van
  ~6000 px; NC-skelet nu ook op de desktop; acties gebundeld in menu's.
- ArUco-schetsinvoer: multi-scale detectie, 3 van 4 markers volstaan, zachte terugval naar de tekeningroute.
- Kompas `docs/ARCHITECTUUR_FILOSOFIE_V6.md`: 5-lagen beslisboom, laag-0 face-binding, ProfileGroove-robuustheid,
  harde invarianten, scope (schooloefeningen eerst) en bouwvolgorde v6.0a → v6.0b → v6.0c → v6.5.
- Geverifieerd: 387 backendtests groen; NC-pad op een echt testonderdeel (bracket): TNC 640 / TNC 620 / ISO,
  veiligheidsheader, tappen `F = S × spoed`, opspanningen volgens het opspanplan.
- Open: echte schooloefeningen door het volledige pad halen (tekening → STEP → SOP → NC in de simulator).

## v6.1 — van tekening tot machine-klaar CAM-pakket (november–december 2026)

- **Vector-first extractie:** CAD-PDF's worden uit hun vectorpaden gelezen (exacte lijnen/bogen, gesnapt op raster,
  steekcirkels en patronen); de AI benoemt alleen de lussen, een deterministische builder maakt de PartSpec,
  een geometrie-slot houdt gemeten maten vast. Alle 7 schooloefeningen komen exact uit de tekening.
- **Fusion CAM uit de 7-staps SOP:** vlakken, omtrek ruw/na, contouren, kamers, eilanden, stappen, centreren, boren,
  verzinken, tappen en afschuinen op alle randen — alle 7 oefeningen met elke bewerking gegenereerd en een
  Heidenhain-programma. Het werkplaatsgereedschap staat in de webtool én in Fusion ("PDF-to-STEP shop").
- **NC-controle (Z-map):** elk gepost programma wordt nagespeeld tegen het CAD-model. Gevonden en opgelost:
  nafreesbanen aan de verkeerde kant van kamer/eiland/stap, verzinkingen 0,2 mm te diep, dubbele radiuscorrectie bij
  `wear` (nu contourprogrammering RL/RR), bewerkingen die de Fusion-post stil oversloeg.
- **3+2 voor vrije-vormdelen (STEP):** twee opspanningen op de 5-asser met per richting 3D-adaptief ruwen,
  restmateriaal, steep & shallow nafrezen en boren langs de eigen gat-as (`PLANE SPATIAL`). Getest op een
  modelmotor: motorblok (34/34 bewerkingen) en cilinderkop (33/33).
- **Robuustheid:** vastgelopen of gecrashte Fusion-taken worden FAILED i.p.v. eeuwig RUNNING; generatie geeft op bij
  stilstand (open dialoog); vrije-vorm-STEP's blokkeren de CAD-worker niet meer.
- **Opgepakt in v6.3 (Spoor 1):** balfrezen in `tools.json` + Fusion 3+2 (`steep_and_shallow`), 3D opspan-fixture (`fixture_vise.step`) in Fusion voor botsingscontrole, en 3+2 voxel NC-controle (`PLANE SPATIAL` + opspan-botsingscheck). Open blijft fysieke machine-simulator verificatie.

## v6.2 — Chamfer: naam, huisstijl, website en publieke documentatie (december 2026)

- ✅ Naam **Chamfer** na marktonderzoek (tekening→CAD, tekening-extractie/offerte en CAM-automatisering bestaan
  apart; niemand levert het hele pad tot een gecontroleerd Heidenhain-programma). Positionering: *gemeten, gefreesd,
  gecontroleerd*; doelgroep kleine werkplaatsen, prototypebouw, technische scholen.
- ✅ Huisstijl in `brand/` (C-monogram met 45°-facet, monolijn-woordmerk, iconen, OG-beelden), gegenereerd door
  `website/scripts/make-brand.mjs`; kleuren = de Werkplaats/Grafiet-tokens van de app.
- ✅ App-rebrand (UI + documenten): header-logo, favicon/PWA-manifest, PDF-metadata, schetssjabloon, FEM-kop,
  webhook-test, Fusion-gereedschapsbibliotheek *Chamfer shop*, tekeningnummer `CHF-…`, gateway-inlogpagina en
  TOTP-issuer. Code-identifiers (mappen, packages, `PdfToStepCamBridge`, API-paden, `pts.*`) blijven.
- ✅ `website/`: Astro 7 + Starlight + Tailwind 4, NL/EN productpagina's en documentatie (17 NL-pagina's, 6 EN),
  Cloudflare Pages-klaar (`SITE_URL`/`CONTACT_EMAIL` als build-variabelen, nooit in git).

## v6.0a — Laag-0 PMI / Procesattributen, per-feature randen & bematingstaal (december 2026)

- ✅ **Laag-0 `ProcessAttribute` met face-binding contract** (`top_face`, `bottom_face`, `whole_part`, `feature:<id>:floor|wall|all`, `face_indices`): `surface_grinding`, `cylindrical_grinding`, `honing`, `heat_treatment` (verplichte 2-staps routing), `wire_edm`, `anodizing` en `engraving` in `PartSpec` + Spec Editor.
- ✅ **Volledige ketenkoppeling:** XCAF-vlakkleuren (`grinding` cyaan, `edm` magenta), automatische slijp-/hardingsovermaat in de **7-staps CAM SOP** (Stap 1, 4B en 5B), transparante procesregels in **Calculatie v2**, kritische meetpunten in **EN ISO 286 QC** (vlakheid/paralleliteit, `Ra`, `HRC`, EDM), en EDM-bewuste `R0` DFM-classificatie.
- ✅ **Per-feature `top_edge` (chamfer/fillet)** als geïsoleerde best-effort stap in `cad_compiler.py` (Beginsel 7.4: een mislukte rand breekt nooit de STEP-export).
- ✅ **`ui_dimension_mode` round-trip** behouden in de Sleuf-editor én op de EN ISO 2D-tekening (`SLOT WxL (CTC) CENTER (Cx,Cy) ANG α°`).

## v6.0b — Generieke `ProfileGroove` (alle staalgroeven uit één primitief, december 2026)

- ✅ **Eén canonieke `profile_groove`-primitief** (`rectangular`, `t_slot`, `dovetail`, `semicircle`, `v_groove` × pad `line`, `circle`, `polyline`) met verplicht `+0,5 mm` *proud top extension*, **`revolve()`** voor gesloten circulaire groeven (nul OCCT naad-crashes) en `extrude`/`sweep(is_frenet=False)` voor rechte/polyline paden.
- ✅ **DIN-normpresets in de Spec Editor:** `DIN 650` T-gleuf (`M8`/`M10`/`M12`), `DIN 6885` spiebaan, zwaluwstaart (`45°`/`60°`), O-ring vlakgroef, smeergroef halfrond en `DIN 509` vrijsteek.
- ✅ **DFM in-/uitloopcheck (`UNDERCUT_NO_ENTRY`):** blokkeert gesloten ondersneden T-gleuven/zwaluwstaarten zonder open rand of startgat `≥ D_frees` en geeft exact de vereiste startgat-diameter en positie aan; doorgekoppeld naar XCAF, 7-staps SOP, EN ISO 286 QC en 2D-tekening.

## v6.0c — Productfamilie `involute_gear_spline` (exacte evolvente & DIN 5480, december 2026)

- ✅ **Deterministische `build123d` productfamilie (`involute_gear_spline`, Zero-AI-CAD)** geregistreerd in `/families`: bouwt **exacte OCCT B-spline evolventeflanken** (geen cirkelboog-benadering) voor rechte tandwielen (`DIN 867` / `DIN 3960`) en `DIN 5480` uitwendige splines (`α=30°`), met optionele naaf, `H7`-asboring en `DIN 6885` spiebaan.
- ✅ **Invariants First & Lewis tandvoet-FEM:** controleert onder-snijding (`z < 17`), restwanddikte onder tandvoet incl. spiebaan en Lewis-tandvoetbuigspanning (`< 1 ms`) vóór OCCT-opbouw.
- ✅ **Verplichte tandwiel-QC (v3.0):** berekent exact via Newton-Raphson evolvente-inversie de **meetrolmaat `M_dk`** (over 2 rollen `Ød_M`) en **tandwijdte `W_k`** (Wildhaber over `k` tanden) en zet beide als kritische meetpunten in `qc_plan.json`.
## v6.3 — Spoor 1: Fusion CAM-versterking, 3+2 Voxel NC-controle & FreeCAD-pariteit (december 2026)

- ✅ **Balfrezen in de gereedschapsketen:** `T41` (Alu Ø6 R3), `T42` (Ø4 R2) en `T43` (Staal Ø6 R3) toegevoegd aan `tools.json`; `tools_sync.py` exporteert automatisch `RE = D/2` voor Fusion `"ball end mill"` en `ballend.fcstd` voor FreeCAD; `fusion_3plus2.py` kiest standaard de balfrees voor 3D `steep_and_shallow` nabewerking met zachte terugval op vingerfrees.
- ✅ **3D Opspanning-fixture in Fusion (`fixture_model.py`):** genereert deterministisch een 3D bankschroef-STEP (`fixture_vise.step` uit `vises.json` + ruwdeelmaten) voor Op 1-freestaken (3-assig, multi-setup én 3+2) en importeert deze geïsoleerd in `Fixture_OP{n}` (`fixtureEnabled = True`) zodat Fusion echte frees-/houder-vs-klem botsingscontrole uitvoert zonder het werkstuk aan te raken (Op 2 behoudt `softjaws.step`).
- ✅ **3+2 Geïndexeerde Voxel NC-controle (`nc_verify.py`):** ondersteunt zowel **Heidenhain Klartext** (`PLANE SPATIAL` / `PLANE RESET`) als **Fanuc / Haas / Generic ISO G-code** (`G00–G03`, `G81/G83/G84`, `G68.2`/`G69` 3+2 en `G43.4` 5-assig TCPM) via exacte 3D voxel-simulatie (gevectoriseerde Z-pariteit + `SPATIAL_XYZ`-rotatie) met detectie van insnijdingen, ijlgangen door materiaal, restmateriaal én klem-/opspanning-botsingen (`fixture_collisions`); 3-assige programma's behouden het snelle 2.5D Z-map pad.
- ✅ **Geïsoleerde FreeCAD 1.1 7-staps SOP-pariteit:** blinde boorgaten rekenen automatisch de 118°-boorpuntdiepte door (ruimers stoppen exact op cilinderdiepte) en Laag-0 slijp-/hardingsovermaten (`radial_stock_mm`/`axial_stock_mm`) worden doorgegeven in Stap 1/4B/5B — zonder enige impact op de Fusion 360 Bridge.
- ✅ **3+2 & 5-assige NC-simulatie + live materiaalafname in de browser (`NcBackplot.tsx` + `voxelCarver.ts`):** live afspelen van `PLANE SPATIAL` én `M128`/`TCPM` (`A/B/C`) met schakelbare *"Wiegtafel kantelt"* vs *"Spil kantelt"*-kinematica, live 3D voxel-materiaalafname op het ruwdeel (`Ruwdeel (live)` met `Verspaand %` en zilverkleurige verspaande vlakken), 3D bankschroef/softjaws GLB (`Klem`), balfrees-geometrie en 3D voxel-foutmarkeringen (`Fouten`).

## v6.5 — Spoor 3: Closed-Loop Werkplaats-Optimalisatie (december 2026)

- ✅ **Werkelijke cyclustijd- & omsteltijd-logging (`shopfloor_cycle_logs`):** operators loggen echte machinetijden en omsteltijden direct op het QC-tablet (`/jobs/:id/qc`) of op `/accuracy`, gegroepeerd per machineklasse × materiaalgroep.
- ✅ **Statistische kalibratie-engine (`shopfloor_calibration.py`):** berekent gedempte kalibratievoorstellen voor **Calculatie v2** (`cam_verified_shopfloor_buffer`, `machinability_time_factor` per materiaal, `setup_minutes` per machine) én analyseert **EN ISO 286 QC-metingen** op systematische maatafwijking (µm), spreiding (`σ`) en **procescapabiliteit (`Cpk`)** met concrete voorstellen voor **7-staps SOP-recepten** (`spring_pass`, nafreesvoeding, ruimtoeslag).
- ✅ **1-klik goedkeuring + auditlog (`/api/calibration/*` & `/accuracy`):** werkvoorbereiders keuren voorstellen per stuk goed met harde veiligheidsgrenzen, Pydantic-validatie en volledig `calibration_audit_log` spoor.

## 3D-Printen, Fleet Manager & Docker (december 2026)

- ✅ **Dual-process Subtractive / Additive workflow:** eigen 3D-print route (`STL`/`3MF`, overhang- & wanddikte-DFM, automatische print-oriëntatie, vendor-agnostische slicers OrcaSlicer / PrusaSlicer / CuraEngine).
- ✅ **Ingebouwde 3D-Printer Fleet Manager (`/printers`):** live polling & bediening voor **Moonraker/Klipper**, **OctoPrint**, **PrusaLink** en **Bambu Lab LAN-mode** (FTPS 990 + MQTT 8883), geproxiede webcam-snapshots en printwachtrij met verplichte *"Bed leeg?"*-veiligheidsgate (`HTTP 409`).
- ✅ **Docker-stack ([docs/DOCKER.md](docs/DOCKER.md)):** 3-stage `Dockerfile` + `docker-compose.yml` (loopback-only op `127.0.0.1:8620`, persistent `./data`, optionele `INSTALL_FEM`/`INSTALL_SLICER`/`INSTALL_FREECAD` en `cloudflared` tunnel-profiel).
- ✅ **Praktijkvalidatie op 3 echte productiefoto's (`1621 0593 00`, `1830 0912 14`, `1621 6331 00`):** circulaire `profile_groove` afdichtgroeven, NL-werkplaatstaal (`Brandplaat Xmm`, `STC Ø..`), en grote-boring DFM-interpolatie (`mill_reach`) geverifieerd.

## v7.0 — Praktijk-productie werkplaatsverbeteringen (december 2026)

- ✅ **Automatische foto-preprocessing (CamScanner-stijl, `photo_preprocess.py`):** detecteert automatisch telefoonfoto's t.o.v. digitale CAD-screenshots (digitale screenshots blijven onaangeroerd), voert EXIF-rotatie, vel-perspectiefcorrectie (met `2,5%` veiligheidsmarge) en kleurbehoudende schaduw-/belichtingsnormalisatie uit vóór Vision-extractie in `POST /api/jobs/from-image` (bewaart ruwe foto als `original_image_raw.*`).
- ✅ **Bestaand halffabricaat / bijbewerken-modus (`rework_blank_mode` + `existing_in_blank`):** `PartSpec` en Spec Editor ondersteunen bestaande halffabricaten (bv. standaard DIN-flenzen of voorgebrande platen): 3D CAD behoudt de volledige geometrie, terwijl de **7-staps CAM SOP**, **DFM gereedschapscheck** en **EN ISO 286 QC** het vlakfrezen, de buitencontour en alle `REF`-features overslaan en enkel de nieuwe bijbewerkingen (zoals `2× M16`) programmeren en meten.
- ✅ **`24°` Trapezium-afdichtgroef, zwaar metrisch gereedschap & DIN EN 1092-1 sjabloon:**
  - `ProfileGroove` ondersteunt `section_type="trapezoid"` + `wall_angle_deg` (naar beneden versmallende O-ring/afdichtgroef zonder ondersnijding, met `SEAL_TRAP_24` preset in Spec Editor en `SEAL GROOVE` callout op 2D-tekening).
  - `tools.json` uitgebreid met `M14` (`T18`/`T44`), `M16` (`T19`/`T45`), `M20` (`T38`/`T46`) spiraaltappen & kernboren + `VHM 4-Flute Staal Ø16` (`T47`).
  - Nieuw ingebouwd parametrisch sjabloon `din_flange_en1092` (`DN50–DN200`, `PN10/PN16`) met optionele halffabricaat-modus en extra draadgaten op de steekcirkel.
- ⏳ **ERP / Werkbon-koppeling** (bewust uitgesteld naar later).
