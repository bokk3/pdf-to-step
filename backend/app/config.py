"""Application settings, loaded from environment / .env (project root or backend/)."""

from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent

Thinking = Literal["default", "enabled", "disabled"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- DeepSeek (server-side only; never sent to the browser) -------------
    deepseek_api_key: str | None = None
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_vision_model: str = "deepseek-flash"
    deepseek_code_model: str = "deepseek-v4-pro"
    deepseek_thinking: Thinking = Field("enabled", description="Thinking mode for extraction / spec correction")
    deepseek_critic_thinking: Thinking = Field("enabled", description="Thinking mode for the visual critic")
    # Reasoning tokens count against max_tokens; too small a budget yields empty completions.
    deepseek_max_tokens: int = 65536
    deepseek_timeout_s: float = 600.0
    deepseek_use_files_api: bool = Field(True, description="Upload drawing images once and reuse them by file_id")
    deepseek_mock: bool = Field(False, description="Force the offline mock client (tests / no key)")

    # --- Server: loopback only (exposure via `tailscale serve`) -------------
    host: str = "127.0.0.1"
    port: int = 8000

    # --- Storage --------------------------------------------------------------
    data_dir: Path = PROJECT_ROOT / "data"

    # --- Pipeline ---------------------------------------------------------------
    max_heal_retries: int = 3
    sandbox_timeout_s: float = 15.0
    critic_enabled: bool = True
    render_dpi: int = 300
    llm_image_max_pixels: int = 1300 * 1300
    cad_workers: int = 2
    step_schema: Literal["AP214", "AP242"] = "AP214"
    step_face_colors: bool = Field(True, description="§8.6 colour threaded (blue) / H7 (red) bores via XCAF")
    drawing_enabled: bool = Field(True, description="EN ISO detail drawing (drawing.pdf/.svg/.dxf) per version")
    drawing_owner: str = Field("", description="title block 'owner' field (company name)")
    extraction_prompt_appendix: str = Field("", description="extra extraction instructions (prompt A/B benchmarks)")
    sketch_ocr: Literal["off", "text_recognition", "rich_layout_recognition"] = Field(
        "off", description="DeepSeek Files API text layer for hand sketches (DRAWING_SPEC §3 route A experiment)")
    sketch_ocr_wait_s: float = Field(3.0, ge=0, description="recognition runs asynchronously after the upload")

    # --- DFM thresholds (§8) ------------------------------------------------------
    dfm_bbox_tolerance_mm: float = 0.01
    dfm_min_corner_radius_mm: float = 1.5
    dfm_max_hole_depth_ratio: float = 5.0
    dfm_max_pocket_depth_per_radius: float = 4.0
    dfm_min_wall_mm: float = 1.5

    # --- v1.5 shopfloor (SPEC_V1_5_CAM_SHOPFLOOR.md) ----------------------------------
    dfm_tool_checks: bool = Field(True, description="DFM v2: check features against data/config/tools.json")
    stock_advisor: bool = Field(True, description="raw blank + masses from data/config/stock_catalog.json")
    public_tailscale_url: str = Field("", description="QR codes point to <this>/shopfloor/<job_id>")
    max_concurrent_jobs: int = Field(2, ge=1, le=16, description="AI pipelines running at once (batches)")
    batch_part_number_regex: str = Field("", description="extra part-number regexes (group 1), '||'-separated; empty = built-in")
    batch_sheet_regex: str = Field("", description="sheet indicator regex (groups: index, count); empty = built-in")
    # v2.5 self-learning loop
    enable_few_shot_hints: bool = Field(True, description="append verified golden-dataset corrections to the extraction prompt")
    few_shot_max_examples: int = Field(2, ge=0, le=3)
    few_shot_max_tokens: int = Field(1200, ge=0, le=4000)
    enable_xcaf_cam_colors: bool = Field(True, description="AP214 face colours from data/config/cam_colors.json")
    # v3.0 CNC bridge, QC & workshop/ERP integrations
    watchfolder_enabled: bool = Field(True, description="watch data/inbox/incoming for drawings")
    watchfolder_poll_s: float = Field(1.0, ge=0.05, description="watch-folder poll interval (seconds)")
    watchfolder_stability_s: float = Field(1.5, ge=0.0, description="file size stability wait before move (seconds)")
    webhook_worker_enabled: bool = Field(True, description="background SQLite webhook outbox dispatcher")
    webhook_poll_s: float = Field(2.0, ge=0.1, description="webhook outbox poll interval (seconds)")
    erp_csv_delimiter: Literal[";", ","] = Field(";", description="default delimiter for ERP CSV exports")
    # v3.5 3-Tier Hybrid CAM Engine
    freecad_cmd: str = Field("", description="Optional path to FreeCADCmd executable (auto-detected if empty)")
    freecad_timeout_s: int = Field(180, ge=15, le=1800, description="Subprocess timeout for headless FreeCAD CAM")
    fusion_heartbeat_ttl_s: int = Field(15, ge=5, le=300, description="Seconds before Fusion bridge is considered offline")
    # v5.0 Local Headless FEM Pre-Check (optional; falls back cleanly to analytical pre-check)
    gmsh_cmd: str = Field("", description="Optional path to gmsh CLI executable (auto-detected if empty)")
    ccx_cmd: str = Field("", description="Optional path to CalculiX ccx executable (auto-detected if empty)")
    fem_gmsh_timeout_s: int = Field(30, ge=5, le=300, description="Subprocess timeout for Gmsh 3D meshing")
    fem_ccx_timeout_s: int = Field(120, ge=10, le=600, description="Subprocess timeout for CalculiX ccx solver")
    # Additive / 3D Printing optional free open-source headless slicer CLI (OrcaSlicer / PrusaSlicer / CuraEngine)
    slicer_cmd: str = Field("", description="Optional path to OrcaSlicer / PrusaSlicer / CuraEngine CLI (auto-detected if empty)")
    slicer_timeout_s: int = Field(120, ge=15, le=600, description="Subprocess timeout for headless CLI slicing")
    prusaslicer_cmd: str = Field("", description="Legacy alias for slicer_cmd")
    prusaslicer_timeout_s: int = Field(120, ge=15, le=600, description="Legacy alias for slicer_timeout_s")
    print_default_resolution: Literal["draft", "standard", "fine"] = Field("standard", description="Default B-Rep -> STL/3MF tessellation preset")
    # Public Cloudflare Bridge (Worker + cloudflared tunnel)
    bridge_shared_secret: str = Field(
        "", description="HMAC-SHA256 shared secret verified fail-closed on requests arriving via Cloudflare"
    )
    bridge_max_skew_s: int = Field(120, ge=10, le=600, description="Max clock skew (seconds) for X-Bridge-Ts")
    public_bridge_url: str = Field("", description="Public HTTPS URL served by the Cloudflare Worker gateway")
    # Internal reverse proxy opt-in (Caddy / Traefik on private LAN/tailnet; empty by default)
    chamfer_trusted_hosts: str = Field(
        "",
        description="Comma-separated exact hostnames trusted behind an internal reverse proxy (Cloudflare/X-Bridge headers still require HMAC)",
    )

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        if v == "localhost":
            return "127.0.0.1"
        if v in ("0.0.0.0", "::") and os.environ.get("CHAMFER_IN_CONTAINER") == "1":
            return v
        try:
            if ipaddress.ip_address(v).is_loopback:
                return v
        except ValueError:
            pass
        raise ValueError(f"HOST must be a loopback address (got {v!r}); expose via `tailscale serve`")

    @field_validator("data_dir")
    @classmethod
    def _abs_data_dir(cls, v: Path) -> Path:
        return v if v.is_absolute() else (PROJECT_ROOT / v).resolve()

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jobs.sqlite3"

    @property
    def llm_enabled(self) -> bool:
        return bool(self.deepseek_api_key) and not self.deepseek_mock

    @property
    def trusted_hosts_set(self) -> frozenset[str]:
        out: set[str] = set()
        for raw in (self.chamfer_trusted_hosts or "").split(","):
            h = raw.strip().lower()
            if not h:
                continue
            if h.startswith("["):
                end = h.find("]")
                h = h[1:end] if end > 0 else h
            else:
                h = h.split(":", 1)[0]
            if h:
                out.add(h)
        return frozenset(out)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.jobs_dir.mkdir(parents=True, exist_ok=True)
    return s
