# syntax=docker/dockerfile:1.7

# =============================================================================
# Stage 1 — Build React / Vite / Three.js Frontend SPA
# =============================================================================
FROM node:22-slim AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY frontend/ ./
COPY brand/ /build/brand/
RUN npm run build


# =============================================================================
# Stage 2 — Install Python 3.12 Backend Dependencies (build123d / OCCT / etc.)
# =============================================================================
FROM python:3.12-slim-bookworm AS backend-builder

COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /usr/local/bin/uv

WORKDIR /app/backend
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY backend/pyproject.toml ./
RUN uv venv /app/backend/.venv \
    && python3 -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" > /tmp/requirements.txt \
    && uv pip install --python /app/backend/.venv/bin/python -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt


# =============================================================================
# Stage 3 — Lean Production Runtime Image
# =============================================================================
FROM python:3.12-slim-bookworm AS runtime

ARG CHAMFER_VERSION=0.8.0

LABEL org.opencontainers.image.title="Chamfer" \
      org.opencontainers.image.version="${CHAMFER_VERSION}" \
      org.opencontainers.image.description="Local-first CAD, CAM, 3D-Print & Shopfloor QC platform — from drawing to first chip" \
      org.opencontainers.image.source="https://github.com/bokk3/Chamfer" \
      org.opencontainers.image.url="https://github.com/bokk3/Chamfer" \
      org.opencontainers.image.vendor="Chamfer"

# Optional open-source workshop CLI toolchains (set =1 at build time to bundle)
ARG INSTALL_FEM=0
ARG INSTALL_SLICER=0
ARG INSTALL_FREECAD=0

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      libexpat1 \
      libfontconfig1 \
      libfreetype6 \
      libgl1 \
      libglu1-mesa \
      libgomp1 \
      libsm6 \
      libspatialindex6 \
      libx11-6 \
      libxext6 \
      libxrender1 \
    && if [ "$INSTALL_FEM" = "1" ]; then \
         apt-get install -y --no-install-recommends gmsh calculix-ccx; \
       fi \
    && if [ "$INSTALL_SLICER" = "1" ]; then \
         apt-get install -y --no-install-recommends prusa-slicer; \
       fi \
    && if [ "$INSTALL_FREECAD" = "1" ]; then \
         apt-get install -y --no-install-recommends freecad-python3; \
       fi \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /bin/bash --uid 1000 chamfer

WORKDIR /app

# Copy isolated Python venv, backend source, and built SPA
COPY --from=backend-builder /app/backend/.venv /app/backend/.venv
COPY VERSION /app/VERSION
COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/app /app/backend/app
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist
COPY brand /app/brand

RUN mkdir -p /app/data && chown -R chamfer:chamfer /app

USER chamfer
WORKDIR /app/backend

ENV PATH="/app/backend/.venv/bin:${PATH}" \
    PYTHONPATH="/app/backend" \
    PYTHONUNBUFFERED=1 \
    CHAMFER_IN_CONTAINER=1 \
    HOST="0.0.0.0" \
    PORT="8000" \
    DATA_DIR="/app/data"

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
