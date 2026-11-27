"""3-Tier Hybrid CAM Router, config loader & orchestrator (SPEC_V3_5 §1)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.db import JobStore
from app.schemas.part_spec import (
    AngledFaceCut,
    Complex3D,
    PartSpec,
    PocketPolygon,
    StepCut,
)
from app.services.cam.base import CAMBackend, CAMBackendId, CAMHealthStatus, CAMRequest, CAMResult
from app.services.setup_planner import needs_softjaws
from app.services.shop_config import DEFAULTS_DIR

CAM_CONFIG_FILE = "cam_config.json"


class CAMConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.0"
    freecad_cmd: str = ""
    freecad_timeout_sec: int = Field(default=180, ge=15, le=1800)
    freecad_post_processors: dict[str, str] = Field(
        default_factory=lambda: {"heidenhain_klartext": "heidenhain", "iso_gcode": "fanuc"}
    )
    fusion_templates_dir: str = "fusion_templates"
    freecad_toolbits_dir: str = "freecad_toolbits"
    fusion_heartbeat_ttl_sec: int = Field(default=15, ge=5, le=300)


class CAMRecommendation(BaseModel):
    recommended_backend: CAMBackendId
    ideal_backend: CAMBackendId
    fallback_applied: bool = False
    strategy_preset: str = "standard"
    reason: str
    available_backends: list[CAMBackendId] = Field(default_factory=list)


def cam_config_path(settings: Settings) -> Path:
    direct = settings.data_dir / CAM_CONFIG_FILE
    if direct.exists():
        return direct
    cfg = settings.data_dir / "config" / CAM_CONFIG_FILE
    if cfg.exists():
        return cfg
    direct.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DEFAULTS_DIR / CAM_CONFIG_FILE, direct)
    return direct


def load_cam_config(settings: Settings) -> CAMConfig:
    path = cam_config_path(settings)
    cfg = CAMConfig.model_validate_json(path.read_text(encoding="utf-8"))
    if settings.freecad_cmd and not cfg.freecad_cmd:
        cfg.freecad_cmd = settings.freecad_cmd
    return cfg


def save_cam_config(settings: Settings, cfg: CAMConfig) -> Path:
    path = settings.data_dir / CAM_CONFIG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(cfg.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def recommend_cam_tier(
    spec: PartSpec,
    health: dict[CAMBackendId, CAMHealthStatus],
    *,
    setup_index: int = 1,
) -> CAMRecommendation:
    """Deterministic 3-Tier routing matrix with automatic fallback (SPEC_V3_5 §1)."""
    has_polygon_pocket = any(isinstance(f, PocketPolygon) for f in spec.features)
    has_step_cut = any(isinstance(f, StepCut) for f in spec.features)
    has_complex_3d = bool(spec.requires_complex_3d_fallback) or any(isinstance(f, Complex3D) for f in spec.features)
    has_angled_face = any(isinstance(f, AngledFaceCut) for f in spec.features)
    has_multi_tilted = len(spec.tilted_planes) >= 2
    softjaws_op2 = setup_index >= 2 and needs_softjaws(spec)

    # Ideal tier per §1 Routing Matrix
    if softjaws_op2 or has_angled_face or (has_complex_3d and bool(spec.tilted_planes)) or has_multi_tilted:
        ideal = CAMBackendId.FUSION_BRIDGE
        preset = "surface_3d" if has_complex_3d else "adaptive_rough_finish"
        if softjaws_op2:
            reason = "Op 2 met zachte bekken en houder-botsingscontrole: Tier 3 (Fusion Bridge) aanbevolen."
        elif has_angled_face or has_multi_tilted:
            reason = "Complexe 3+2 / 5-assige geometrie: Tier 3 (Fusion Bridge) aanbevolen."
        else:
            reason = "3D-oppervlak met schuine vlakken: Tier 3 (Fusion Bridge) aanbevolen."
        fallback_order = [CAMBackendId.FUSION_BRIDGE, CAMBackendId.FREECAD_HEADLESS, CAMBackendId.CYCLE_TEMPLATE]
    elif has_polygon_pocket or has_step_cut or has_complex_3d:
        ideal = CAMBackendId.FREECAD_HEADLESS
        preset = "surface_3d" if has_complex_3d else "adaptive_rough_finish"
        if has_complex_3d:
            reason = "Bevat 3D-oppervlak (complex_3d): Tier 2 (FreeCAD Headless + OpenCAMLib) aanbevolen."
        elif has_polygon_pocket:
            reason = "Bevat vrije 2D-contour (pocket_polygon): Tier 2 (FreeCAD Adaptive Clearing) aanbevolen."
        else:
            reason = "Bevat open schouder (step_cut): Tier 2 (FreeCAD Adaptive Clearing) aanbevolen."
        fallback_order = [CAMBackendId.FREECAD_HEADLESS, CAMBackendId.FUSION_BRIDGE, CAMBackendId.CYCLE_TEMPLATE]
    else:
        ideal = CAMBackendId.CYCLE_TEMPLATE
        preset = "standard"
        reason = "Zuiver prismatisch 2.5D / standaard 3+2: Tier 1 (Cyclus-Templates) is snelst en meest leesbaar."
        fallback_order = [CAMBackendId.CYCLE_TEMPLATE]

    available = [bid for bid, st in health.items() if st.available]
    chosen = next((b for b in fallback_order if health.get(b) and health[b].available), CAMBackendId.CYCLE_TEMPLATE)
    fallback_applied = chosen != ideal

    if fallback_applied:
        reason = f"{reason} ({ideal.value} offline -> automatische fallback naar {chosen.value}.)"

    return CAMRecommendation(
        recommended_backend=chosen,
        ideal_backend=ideal,
        fallback_applied=fallback_applied,
        strategy_preset=preset,
        reason=reason,
        available_backends=available,
    )


class CAMOrchestrator:
    """Unified dispatcher owning Tier 1, Tier 2, and Tier 3 ``CAMBackend`` instances."""

    def __init__(self, settings: Settings, store: JobStore, pipeline: Any):
        from app.services.cam.tier1_cycle_adapter import Tier1CycleAdapter
        from app.services.cam.tier2_freecad_adapter import Tier2FreeCADAdapter
        from app.services.cam.tier3_fusion_adapter import Tier3FusionAdapter

        self.settings = settings
        self.store = store
        self.pipeline = pipeline
        self.backends: dict[CAMBackendId, CAMBackend] = {
            CAMBackendId.CYCLE_TEMPLATE: Tier1CycleAdapter(settings, store, pipeline),
            CAMBackendId.FREECAD_HEADLESS: Tier2FreeCADAdapter(settings, store, pipeline),
            CAMBackendId.FUSION_BRIDGE: Tier3FusionAdapter(settings, store, pipeline),
        }

    def get_backend(self, backend_id: CAMBackendId) -> CAMBackend:
        return self.backends[backend_id]

    async def health_all(self) -> dict[CAMBackendId, CAMHealthStatus]:
        return {bid: await backend.healthcheck() for bid, backend in self.backends.items()}

    async def recommend(self, spec: PartSpec, *, setup_index: int = 1) -> CAMRecommendation:
        health = await self.health_all()
        return recommend_cam_tier(spec, health, setup_index=setup_index)

    async def run(self, request: CAMRequest, created_by: str) -> CAMResult:
        return await self.backends[request.backend].run(request, created_by=created_by)
