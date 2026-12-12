# Contributing to Chamfer

Thank you for helping improve **Chamfer**! This repository is **Docker-first** and follows strict engineering invariants so workshop geometry and CNC code remain deterministic and safe.

---

## 1. Quick Start (Docker-First)

```bash
cp .env.example .env
# Set DEEPSEEK_MOCK=true for offline testing, or add DEEPSEEK_API_KEY
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build
```

The app runs on **http://127.0.0.1:8620** with live backend reload and persistent storage in `./data`.

### Optional Bare-Metal Dev Setup
- **Backend (Python 3.12 + `uv`):**
  ```bash
  cd backend
  uv venv .venv
  # Install dependencies from pyproject.toml + [dev], then:
  .venv/bin/pytest -q
  ```
- **Frontend (Node 22):**
  ```bash
  cd frontend
  npm ci
  npm run typecheck && npm run build
  ```
  > **Important:** Never run `npm run build` concurrently with `pytest` — Vite empties `frontend/dist/` during a build, which breaks FastAPI SPA tests. Always run `pytest` first, then `npm run build`.

---

## 2. Architecture Compass

Before adding a new CAD feature, CAM operation, or UI panel, read:
1. [ARCHITECTURE.md](ARCHITECTURE.md) — Core B-Rep, schema-first, and security contracts.
2. [docs/ARCHITECTUUR_FILOSOFIE_V6.md](docs/ARCHITECTUUR_FILOSOFIE_V6.md) — The 8 design principles and 5-Layer decision tree (Layer 0 PMI → Layer 1 primitives → Layer 2 `ProfileGroove` → Layer 3 product families → Layer 4 Dual-Input).

### Non-Negotiable Rules
- **No mesh-to-STEP shortcuts:** All subtractive CAD output must be native `build123d` / OCCT B-Rep.
- **Deterministic first, AI second:** Vision/LLM proposes `PartSpec`; deterministic Python compiles geometry, enforces DFM, and generates NC/SOPs.
- **Hard CNC safety gates:** Never bypass `F = S × pitch` rigid-tap locking, `G50 Smax` before `G96`, `READY_FOR_CAM_REVIEW`, or the mandatory NC safety header.
- **Never commit secrets or workshop drawings:** Keep `.env`, `data/`, `wrangler.local.toml`, and `docs/Examples/` out of git.

---

## 3. Versioning & Releases (Strict SemVer 2.0.0)

Chamfer follows **Semantic Versioning 2.0.0** and is currently in pre-1.0 (`0.MINOR.PATCH`) while converging toward `1.0.0`:
- **`PATCH` (`0.7.x`):** bug fixes, CI/docs fixes, minor non-breaking tweaks.
- **`MINOR` (`0.x.0`):** new features, templates, CAM/3D-print capabilities, or schema additions.
- **`MAJOR` (`1.0.0`):** reserved for the first frozen production API & schema milestone.

The single source of truth is the root `VERSION` file. Use the bump helper so all manifests stay in sync:

```powershell
.\scripts\bump-version.ps1 patch    # or: minor | major | 0.7.1
```

Pushing a `v*.*.*` tag automatically publishes a **GitHub Release** (`.github/workflows/release.yml`) and versioned Docker images on **GHCR** (`ghcr.io/bokk3/chamfer:0.7.0`, `:0.7`, `:latest`).

---

## 4. Pull Request Workflow

1. Create a topic branch from `main` (`feat/<topic>` or `fix/<topic>`).
2. Add focused unit/integration tests under `backend/tests/`.
3. Verify `pytest`, `frontend` build, and (if docs changed) `website` build.
4. Open a PR using the repository PR template — GitHub Actions CI will run backend, frontend, website, and Docker smoke tests automatically.
