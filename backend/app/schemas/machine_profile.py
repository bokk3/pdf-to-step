"""Pydantic schemas for CNC machine profiles (SPEC_V3_0 §2.2, data/machine_profiles.json)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TravelLimits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(gt=0)
    y: float = Field(gt=0)
    z: float = Field(gt=0)


class MachineProfile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    dialect: Literal["heidenhain_klartext", "iso_gcode"]
    file_extension: Literal[".h", ".nc", ".ngc", ".gcode"]
    axes: int = Field(ge=3, le=5)
    supports_tilted_planes: bool = False
    tilted_plane_syntax: str | None = None
    max_rpm: int = Field(gt=0)
    max_feed_mm_min: float = Field(gt=0)
    rapid_z_clearance_mm: float = Field(default=50.0, gt=0)
    setup_clearance_mm: float = Field(default=2.0, gt=0)
    default_preset_number: int = Field(default=1, ge=0)
    default_work_offset: str = Field(default="G54")
    travel_limits_mm: TravelLimits
    coolant_m_code: str = "M8"
    coolant_off_m_code: str = "M9"
    spindle_cw_m_code: str = "M3"
    program_end_m_code: str = "M30"


class MachineProfileLibrary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.0"
    profiles: list[MachineProfile] = Field(default_factory=list)
