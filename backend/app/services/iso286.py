"""Deterministic EN ISO 286-1/-2 (1..500 mm) & ISO 2768-1 tolerance calculator.

Pure-Python lookup engine using published EN ISO 286-1/-2 table values (in µm)
to prevent floating-point rounding drift at step boundaries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Optional

# 13 standard nominal size steps in mm: (lower_exclusive, upper_inclusive)
# Note: step 0 covers 1.0 <= d <= 3.0 (and accepts > 0 up to 3.0)
MAIN_STEPS: tuple[tuple[float, float], ...] = (
    (0.0, 3.0),
    (3.0, 6.0),
    (6.0, 10.0),
    (10.0, 18.0),
    (18.0, 30.0),
    (30.0, 50.0),
    (50.0, 80.0),
    (80.0, 120.0),
    (120.0, 180.0),
    (180.0, 250.0),
    (250.0, 315.0),
    (315.0, 400.0),
    (400.0, 500.0),
)

# Sub-steps used by fundamental deviations r and s above 50 mm
SUB_STEPS: tuple[tuple[float, float], ...] = (
    (0.0, 3.0),
    (3.0, 6.0),
    (6.0, 10.0),
    (10.0, 18.0),
    (18.0, 30.0),
    (30.0, 50.0),
    (50.0, 65.0),
    (65.0, 80.0),
    (80.0, 100.0),
    (100.0, 120.0),
    (120.0, 140.0),
    (140.0, 160.0),
    (160.0, 180.0),
    (180.0, 200.0),
    (200.0, 225.0),
    (225.0, 250.0),
    (250.0, 280.0),
    (280.0, 315.0),
    (315.0, 355.0),
    (355.0, 400.0),
    (400.0, 450.0),
    (450.0, 500.0),
)

# Official EN ISO 286-1 Table 1: Standard Tolerance Grades IT4..IT12 (in µm)
# IT4 is included to compute Delta = IT5 - IT4 for K5/M5/N5/P5/R5/S5 holes.
IT_TABLE_UM: dict[int, tuple[int, ...]] = {
    4:  (3,   4,   4,   5,   6,   7,   8,   10,  12,  14,  16,  18,  20),
    5:  (4,   5,   6,   8,   9,   11,  13,  15,  18,  20,  23,  25,  27),
    6:  (6,   8,   9,   11,  13,  16,  19,  22,  25,  29,  32,  36,  40),
    7:  (10,  12,  15,  18,  21,  25,  30,  35,  40,  46,  52,  57,  63),
    8:  (14,  18,  22,  27,  33,  39,  46,  54,  63,  72,  81,  89,  97),
    9:  (25,  30,  36,  43,  52,  62,  74,  87,  100, 115, 130, 140, 155),
    10: (40,  48,  58,  70,  84,  100, 120, 140, 160, 185, 210, 230, 250),
    11: (60,  75,  90,  110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
}

# Shaft upper deviations `es` (negative or 0, in µm) on MAIN_STEPS
SHAFT_ES_UM: dict[str, tuple[int, ...]] = {
    "d": (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230),
    "e": (-14, -20, -25, -32, -40, -50, -60,  -72,  -85,  -100, -110, -125, -135),
    "f": (-6,  -10, -13, -16, -20, -25, -30,  -36,  -43,  -50,  -56,  -62,  -68),
    "g": (-2,  -4,  -5,  -6,  -7,  -9,  -10,  -12,  -14,  -15,  -17,  -18,  -20),
    "h": (0,   0,   0,   0,   0,   0,   0,    0,    0,    0,    0,    0,    0),
}

# Shaft lower deviations `ei` (positive or 0, in µm) on MAIN_STEPS
SHAFT_EI_MAIN_UM: dict[str, tuple[int, ...]] = {
    # Note: k uses these values for IT4..IT7; for IT8+ shaft ei = 0
    "k": (0, 1,  1,  1,  2,  2,  2,  3,  3,  4,  4,  4,  4),
    "m": (2, 4,  6,  7,  8,  9,  11, 13, 15, 17, 20, 21, 23),
    "n": (4, 8,  10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40),
    "p": (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68),
}

# Shaft lower deviations `ei` (positive, in µm) on SUB_STEPS
SHAFT_EI_SUB_UM: dict[str, tuple[int, ...]] = {
    "r": (10, 15, 19, 23, 28, 34, 41, 43, 51, 54, 63, 65, 68, 77, 80, 84, 94, 98, 108, 114, 126, 132),
    "s": (14, 19, 23, 28, 35, 43, 53, 59, 71, 79, 92, 100, 108, 122, 130, 140, 158, 170, 190, 208, 232, 252),
}

# ISO 2768-1 Table 1: General tolerances for linear dimensions (± mm)
ISO2768_LINEAR_STEPS: tuple[tuple[float, float], ...] = (
    (0.5, 3.0),
    (3.0, 6.0),
    (6.0, 30.0),
    (30.0, 120.0),
    (120.0, 400.0),
    (400.0, 1000.0),
    (1000.0, 2000.0),
    (2000.0, 4000.0),
)

ISO2768_LINEAR_MM: dict[str, tuple[Optional[float], ...]] = {
    "f": (0.05, 0.05, 0.1,  0.15, 0.2, 0.3, 0.5, None),
    "m": (0.1,  0.1,  0.2,  0.3,  0.5, 0.8, 1.2, 2.0),
    "c": (0.2,  0.3,  0.5,  0.8,  1.2, 2.0, 3.0, 4.0),
    "v": (None, 0.5,  1.0,  1.5,  2.5, 4.0, 6.0, 8.0),
}

FIT_PATTERN = re.compile(r"^\s*([A-Za-z]{1,2})(\d{1,2})\s*$")


@dataclass(frozen=True)
class ISO286Result:
    callout: str
    nominal_mm: float
    iso_class: str
    feature_kind: Literal["hole", "shaft"]
    upper_dev_um: float
    lower_dev_um: float
    min_mm: float
    max_mm: float
    tolerance_band_um: float
    suggested_instrument: str

    def to_dict(self) -> dict:
        return {
            "callout": self.callout,
            "nominal_mm": self.nominal_mm,
            "iso_class": self.iso_class,
            "feature_kind": self.feature_kind,
            "upper_dev_um": self.upper_dev_um,
            "lower_dev_um": self.lower_dev_um,
            "min_mm": self.min_mm,
            "max_mm": self.max_mm,
            "tolerance_band_um": self.tolerance_band_um,
            "suggested_instrument": self.suggested_instrument,
        }


@dataclass(frozen=True)
class GeneralToleranceResult:
    standard: str
    nominal_mm: float
    tolerance_class: str
    plus_minus_mm: float
    min_mm: float
    max_mm: float
    suggested_instrument: str


def _find_step_index(nominal_mm: float, steps: tuple[tuple[float, float], ...]) -> int:
    if nominal_mm <= 0.0 or nominal_mm > steps[-1][1]:
        raise ValueError(
            f"Nominal dimension {nominal_mm} mm is outside supported range (0, {steps[-1][1]}] mm."
        )
    for idx, (low, high) in enumerate(steps):
        if low < nominal_mm <= high:
            return idx
    raise ValueError(f"Could not map nominal dimension {nominal_mm} mm to an ISO step.")


def _suggest_instrument(nominal_mm: float, band_um: float, kind: Literal["hole", "shaft"]) -> str:
    if kind == "hole":
        if band_um <= 35.0:
            if nominal_mm <= 20.0:
                return f"Penkaliber (GO/NO-GO) of driepunts-binnenmicrometer ({nominal_mm:g} mm)"
            return f"Driepunts-binnenmicrometer of kaliber ({nominal_mm:g} mm)"
        if band_um <= 100.0:
            return "Binnenmicrometer of digitale schuifmaat (0,01 mm)"
        return "Digitale schuifmaat"
    else:
        if band_um <= 35.0:
            return f"Buitenmicrometer (0,001 mm) of bekkenkaliber ({nominal_mm:g} mm)"
        if band_um <= 100.0:
            return "Buitenmicrometer (0,01 mm)"
        return "Digitale schuifmaat"


def lookup_iso286(nominal_mm: float, fit: str) -> ISO286Result:
    """Compute exact EN ISO 286-1/-2 upper/lower deviations and min/max limits.

    Supports grades IT5..IT12 for nominal dimensions 1..500 mm and fundamental
    deviations D, E, F, G, H, JS, K, M, N, P, R, S (holes) and d, e, f, g, h,
    js, k, m, n, p, r, s (shafts).
    """
    match = FIT_PATTERN.match(fit)
    if not match:
        raise ValueError(f"Invalid ISO 286 fit specification: '{fit}' (expected e.g. 'H7', 'g6', 'JS7').")

    letter_raw, grade_str = match.group(1), match.group(2)
    grade = int(grade_str)
    if grade < 5 or grade > 12:
        raise ValueError(f"Unsupported IT grade IT{grade}. Supported grades: IT5..IT12.")

    is_hole = letter_raw.isupper()
    is_shaft = letter_raw.islower()
    if not (is_hole or is_shaft):
        raise ValueError(f"Mixed case tolerance letter '{letter_raw}' is invalid in ISO 286.")

    letter_lower = letter_raw.lower()
    main_idx = _find_step_index(nominal_mm, MAIN_STEPS)
    it_um = IT_TABLE_UM[grade][main_idx]
    delta_um = it_um - IT_TABLE_UM[grade - 1][main_idx]

    # Symmetric JS / js
    if letter_lower == "js":
        half = it_um / 2.0
        upper_um = half
        lower_um = -half
    elif is_shaft:
        if letter_lower in SHAFT_ES_UM:
            es = float(SHAFT_ES_UM[letter_lower][main_idx])
            upper_um = es
            lower_um = es - it_um
        elif letter_lower in SHAFT_EI_MAIN_UM:
            if letter_lower == "k" and grade >= 8:
                ei = 0.0
            else:
                ei = float(SHAFT_EI_MAIN_UM[letter_lower][main_idx])
            lower_um = ei
            upper_um = ei + it_um
        elif letter_lower in SHAFT_EI_SUB_UM:
            sub_idx = _find_step_index(nominal_mm, SUB_STEPS)
            ei = float(SHAFT_EI_SUB_UM[letter_lower][sub_idx])
            lower_um = ei
            upper_um = ei + it_um
        else:
            raise ValueError(
                f"Unsupported shaft deviation '{letter_raw}'. "
                "Supported: d, e, f, g, h, js, k, m, n, p, r, s."
            )
    else:
        # Hole (uppercase)
        if letter_lower in SHAFT_ES_UM:
            # D, E, F, G, H: EI = -es_shaft
            ei = float(-SHAFT_ES_UM[letter_lower][main_idx])
            lower_um = ei
            upper_um = ei + it_um
        elif letter_lower in SHAFT_EI_MAIN_UM or letter_lower in SHAFT_EI_SUB_UM:
            if letter_lower in SHAFT_EI_MAIN_UM:
                shaft_ei = float(SHAFT_EI_MAIN_UM[letter_lower][main_idx])
            else:
                sub_idx = _find_step_index(nominal_mm, SUB_STEPS)
                shaft_ei = float(SHAFT_EI_SUB_UM[letter_lower][sub_idx])

            # Apply exact EN ISO 286-1 Table 3 Delta rules for K, M, N, P, R, S holes
            if letter_lower == "k":
                if nominal_mm <= 3.0 or grade > 8:
                    es = 0.0
                else:
                    es = -shaft_ei + delta_um
            elif letter_lower == "m":
                if grade <= 8:
                    # ISO 286-1 Table 3 footnote: M6 in 250..315 mm has ES = -9 µm (instead of -11 µm)
                    if grade == 6 and 250.0 < nominal_mm <= 315.0:
                        es = -9.0
                    else:
                        es = -shaft_ei + delta_um
                else:
                    es = -shaft_ei
            elif letter_lower == "n":
                if grade <= 8:
                    es = -shaft_ei if nominal_mm <= 3.0 else (-shaft_ei + delta_um)
                else:
                    # ISO 286-1 Table 3: N9+ above 3 mm has ES = 0
                    es = -shaft_ei if nominal_mm <= 3.0 else 0.0
            else:
                # P, R, S: Delta applies for IT3..IT7 above 3 mm; no Delta for IT8+ or <= 3 mm
                if grade <= 7 and nominal_mm > 3.0:
                    es = -shaft_ei + delta_um
                else:
                    es = -shaft_ei

            upper_um = es
            lower_um = es - it_um
        else:
            raise ValueError(
                f"Unsupported hole deviation '{letter_raw}'. "
                "Supported: D, E, F, G, H, JS, K, M, N, P, R, S."
            )

    min_mm = round(nominal_mm + lower_um / 1000.0, 5)
    max_mm = round(nominal_mm + upper_um / 1000.0, 5)
    kind: Literal["hole", "shaft"] = "hole" if is_hole else "shaft"
    iso_class = f"{letter_raw}{grade}"
    callout = f"Ø{nominal_mm:g} {iso_class}"

    return ISO286Result(
        callout=callout,
        nominal_mm=nominal_mm,
        iso_class=iso_class,
        feature_kind=kind,
        upper_dev_um=upper_um,
        lower_dev_um=lower_um,
        min_mm=min_mm,
        max_mm=max_mm,
        tolerance_band_um=float(it_um),
        suggested_instrument=_suggest_instrument(nominal_mm, float(it_um), kind),
    )


def lookup_iso2768_linear(nominal_mm: float, tol_class: str = "m") -> GeneralToleranceResult:
    """Compute EN ISO 2768-1 general tolerance limits for linear dimensions."""
    cls = tol_class.strip().lower()
    # Accept strings like "ISO 2768-mK" -> extract linear class "m"
    m = re.search(r"2768-?([fmcv])", cls)
    if m:
        cls = m.group(1)
    if cls not in ISO2768_LINEAR_MM:
        raise ValueError(f"Unsupported ISO 2768-1 linear class '{tol_class}'. Expected f, m, c, or v.")
    if nominal_mm < 0.5 or nominal_mm > 4000.0:
        raise ValueError(f"Nominal dimension {nominal_mm} mm outside ISO 2768-1 range [0.5, 4000] mm.")

    idx = 0
    for i, (low, high) in enumerate(ISO2768_LINEAR_STEPS):
        if (i == 0 and low <= nominal_mm <= high) or (low < nominal_mm <= high):
            idx = i
            break

    pm = ISO2768_LINEAR_MM[cls][idx]
    if pm is None:
        raise ValueError(f"ISO 2768-{cls} does not define a linear tolerance for {nominal_mm} mm.")

    return GeneralToleranceResult(
        standard=f"ISO 2768-{cls}",
        nominal_mm=nominal_mm,
        tolerance_class=cls,
        plus_minus_mm=pm,
        min_mm=round(nominal_mm - pm, 4),
        max_mm=round(nominal_mm + pm, 4),
        suggested_instrument="Digitale schuifmaat" if pm >= 0.1 else "Micrometer (0,01 mm)",
    )
