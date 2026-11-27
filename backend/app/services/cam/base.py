"""Unified abstract contract for all 3 CAM backends (v3.5)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


class CAMBackendId(str, Enum):
    CYCLE_TEMPLATE = "cycle_template"       # Tier 1 (v3.0 Jinja2)
    FREECAD_HEADLESS = "freecad_headless"   # Tier 2 (FreeCAD 1.1 CAM CLI)
    FUSION_BRIDGE = "fusion_bridge"         # Tier 3 (Local Fusion Add-In)


class CAMHealthStatus(BaseModel):
    backend: CAMBackendId
    available: bool
    version: Optional[str] = None
    detail: str
    last_heartbeat_at: Optional[str] = None
    capabilities: dict[str, Any] = Field(default_factory=dict)


class CAMRequest(BaseModel):
    job_id: str
    setup_index: int = Field(default=1, ge=1)
    backend: CAMBackendId
    machine_profile_id: str
    strategy_preset: str = Field(
        default="standard",
        pattern=r"^(standard|adaptive_rough_finish|surface_3d)$",
    )
    fusion_template_name: Optional[str] = None
    allow_placeholder_tools: bool = False


class CAMResult(BaseModel):
    task_id: str
    job_id: str
    setup_index: int
    backend: CAMBackendId
    status: str  # QUEUED | RUNNING | COMPLETED | FAILED
    nc_filename: Optional[str] = None
    project_filename: Optional[str] = None  # .FCStd (Tier 2) or .f3d (Tier 3)
    estimated_cycle_sec: Optional[float] = None
    tools_used: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_message: Optional[str] = None


class CAMBackend(ABC):
    """Common interface implemented by Tier 1, Tier 2, and Tier 3 adapters."""

    backend_id: CAMBackendId

    @abstractmethod
    async def healthcheck(self) -> CAMHealthStatus:
        """Return live availability, version, and engine-specific capabilities."""

    @abstractmethod
    async def run(self, request: CAMRequest, created_by: str) -> CAMResult:
        """Execute (Tier 1/2) or enqueue (Tier 3) a CAM generation task."""
