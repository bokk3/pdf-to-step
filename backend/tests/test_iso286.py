"""Unit tests verifying EN ISO 286-1/-2 and ISO 2768-1 lookup accuracy."""

import pytest
from app.services.iso286 import lookup_iso286, lookup_iso2768_linear


@pytest.mark.parametrize(
    "nominal,fit,expected_upper_um,expected_lower_um",
    [
        (3.0, "H7", 10, 0),
        (6.0, "H7", 12, 0),
        (10.0, "H7", 15, 0),
        (12.0, "H7", 18, 0),
        (20.0, "H7", 21, 0),
        (40.0, "H8", 39, 0),
        (100.0, "H7", 35, 0),
        (200.0, "H7", 46, 0),
        (300.0, "H7", 52, 0),
        (500.0, "H7", 63, 0),
        (20.0, "G7", 28, 7),
        (20.0, "F7", 41, 20),
        (20.0, "E8", 73, 40),
        (20.0, "D9", 117, 65),
        (25.0, "JS7", 10.5, -10.5),
        (20.0, "K6", 2, -11),
        (20.0, "K7", 6, -15),
        (20.0, "M6", -4, -17),
        (20.0, "M7", 0, -21),
        (20.0, "N6", -11, -24),
        (20.0, "N7", -7, -28),
        (20.0, "N9", 0, -52),
        (20.0, "P6", -18, -31),
        (20.0, "P7", -14, -35),
        (20.0, "P8", -22, -55),
        (20.0, "g6", -7, -20),
        (30.0, "f7", -20, -41),
        (50.0, "k6", 18, 2),
        (50.0, "k8", 39, 0),
        (250.0, "h6", 0, -29),
        (20.0, "m6", 21, 8),
        (20.0, "p6", 35, 22),
        (60.0, "r6", 60, 41),
        (70.0, "r6", 62, 43),
        (100.0, "s6", 93, 71),
        (300.0, "M6", -9, -41),
    ],
)
def test_iso286_exact_handbook_values(nominal, fit, expected_upper_um, expected_lower_um):
    res = lookup_iso286(nominal, fit)
    assert res.upper_dev_um == expected_upper_um
    assert res.lower_dev_um == expected_lower_um
    assert res.min_mm == round(nominal + expected_lower_um / 1000.0, 5)
    assert res.max_mm == round(nominal + expected_upper_um / 1000.0, 5)


def test_iso286_rejects_invalid_inputs():
    with pytest.raises(ValueError):
        lookup_iso286(20.0, "H4")  # IT4 unsupported
    with pytest.raises(ValueError):
        lookup_iso286(600.0, "H7")  # > 500 mm
    with pytest.raises(ValueError):
        lookup_iso286(20.0, "Js7")  # mixed case


def test_iso2768_linear():
    r = lookup_iso2768_linear(100.0, "ISO 2768-mK")
    assert r.plus_minus_mm == 0.3
    assert r.min_mm == 99.7
    assert r.max_mm == 100.3
