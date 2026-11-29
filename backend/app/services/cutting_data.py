"""Deterministic cutting data (Vc, fz, RPM, feed, stepdown) per material group & tool type.

Zero LLM usage. Conservative workshop defaults clamped to the selected machine profile's
``max_rpm`` and ``max_feed_mm_min``.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.schemas.machine_profile import MachineProfile

# Material group -> (Vc m/min, fz mm/tooth or f mm/rev, stepdown_ratio_of_D)
_MILLING_TABLE: dict[str, tuple[float, float, float]] = {
    "aluminum": (250.0, 0.06, 0.50),
    "plastic": (220.0, 0.07, 0.60),
    "brass_copper": (180.0, 0.05, 0.40),
    "steel": (110.0, 0.04, 0.30),
    "stainless": (70.0, 0.03, 0.20),
    "unknown": (100.0, 0.04, 0.25),
}

_FACE_MILL_TABLE: dict[str, tuple[float, float, float]] = {
    "aluminum": (350.0, 0.10, 1.5),
    "plastic": (260.0, 0.10, 2.0),
    "brass_copper": (220.0, 0.08, 1.5),
    "steel": (140.0, 0.08, 1.0),
    "stainless": (90.0, 0.06, 0.8),
    "unknown": (120.0, 0.07, 1.0),
}

_DRILL_TABLE: dict[str, tuple[float, float, float]] = {
    "aluminum": (120.0, 0.12, 1.5),
    "plastic": (100.0, 0.12, 1.5),
    "brass_copper": (90.0, 0.10, 1.2),
    "steel": (65.0, 0.09, 1.0),
    "stainless": (40.0, 0.06, 0.8),
    "unknown": (60.0, 0.08, 1.0),
}

_REAM_TABLE: dict[str, tuple[float, float]] = {
    "aluminum": (25.0, 0.15),
    "plastic": (25.0, 0.15),
    "brass_copper": (20.0, 0.12),
    "steel": (12.0, 0.10),
    "stainless": (8.0, 0.08),
    "unknown": (12.0, 0.10),
}

_TAP_VC: dict[str, float] = {
    "aluminum": 14.0,
    "plastic": 12.0,
    "brass_copper": 12.0,
    "steel": 8.0,
    "stainless": 5.0,
    "unknown": 8.0,
}


@dataclass(frozen=True)
class CuttingParams:
    rpm: int
    feed: float
    plunge_feed: float
    finish_feed: float
    stepdown: float


def tool_number_from_id(tool_id: str) -> int:
    """Parse 'T12' -> 12, 'T01' -> 1, fallback 99."""
    m = re.search(r"(\d+)", tool_id or "")
    return int(m.group(1)) if m else 99


def _clamp_rpm(raw_rpm: float, profile: MachineProfile, max_cap: int | None = None) -> int:
    cap = min(profile.max_rpm, max_cap) if max_cap else profile.max_rpm
    return max(100, min(int(round(raw_rpm)), cap))


def _clamp_feed(raw_feed: float, profile: MachineProfile) -> float:
    return round(max(20.0, min(raw_feed, float(profile.max_feed_mm_min))), 1)


def compute_cutting_params(
    *,
    kind: str,
    material_group: str,
    diameter_mm: float,
    flutes: int,
    profile: MachineProfile,
    pitch: float | None = None,
) -> CuttingParams:
    """Compute deterministic RPM, feed, plunge feed, finish feed, and stepdown."""
    grp = material_group if material_group in _MILLING_TABLE else "unknown"
    dia = max(0.5, float(diameter_mm))
    z = max(1, int(flutes or 2))

    if kind == "face_mill":
        vc, fz, ap = _FACE_MILL_TABLE[grp]
        rpm = _clamp_rpm((1000.0 * vc) / (math.pi * dia), profile)
        feed = _clamp_feed(rpm * z * fz, profile)
        return CuttingParams(
            rpm=rpm,
            feed=feed,
            plunge_feed=_clamp_feed(feed * 0.4, profile),
            finish_feed=_clamp_feed(feed * 0.85, profile),
            stepdown=round(ap, 3),
        )

    if kind == "tap":
        vc = _TAP_VC[grp]
        p = float(pitch or 1.25)
        rpm = _clamp_rpm((1000.0 * vc) / (math.pi * dia), profile, max_cap=1200)
        feed = _clamp_feed(rpm * p, profile)
        return CuttingParams(rpm=rpm, feed=feed, plunge_feed=feed, finish_feed=feed, stepdown=round(p, 3))

    if kind == "ream":
        vc, f_rev = _REAM_TABLE[grp]
        rpm = _clamp_rpm((1000.0 * vc) / (math.pi * dia), profile, max_cap=2000)
        feed = _clamp_feed(rpm * f_rev, profile)
        return CuttingParams(rpm=rpm, feed=feed, plunge_feed=feed, finish_feed=feed, stepdown=round(dia * 2.0, 3))

    if kind in ("spot_drill", "drill", "peck_drill"):
        vc, f_rev, peck_ratio = _DRILL_TABLE[grp]
        scale = 0.8 if kind == "spot_drill" else 1.0
        rpm = _clamp_rpm((1000.0 * vc * scale) / (math.pi * dia), profile)
        # Scale feed slightly down for very small drills
        dia_factor = min(1.0, max(0.35, dia / 6.0))
        feed = _clamp_feed(rpm * f_rev * dia_factor, profile)
        stepdown = round(max(1.0, dia * peck_ratio), 3)
        return CuttingParams(rpm=rpm, feed=feed, plunge_feed=feed, finish_feed=feed, stepdown=stepdown)

    # Endmilling (pocket_rect, pocket_circle, slot, outer_contour, chamfer, counterbore, countersink)
    vc, fz, ap_ratio = _MILLING_TABLE[grp]
    rpm = _clamp_rpm((1000.0 * vc) / (math.pi * dia), profile)
    dia_factor = min(1.0, max(0.45, dia / 8.0))
    feed = _clamp_feed(rpm * z * fz * dia_factor, profile)
    plunge_feed = _clamp_feed(feed * 0.35, profile)
    finish_feed = _clamp_feed(feed * 0.80, profile)
    stepdown = round(max(0.5, dia * ap_ratio), 3)
    return CuttingParams(
        rpm=rpm,
        feed=feed,
        plunge_feed=plunge_feed,
        finish_feed=finish_feed,
        stepdown=stepdown,
    )
