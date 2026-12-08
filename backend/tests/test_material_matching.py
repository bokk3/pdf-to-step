"""Offer material families: the most specific keyword wins, brass / bronze have their own family."""

from app.services.cam_5ax.quoting_v2 import load_quoting_rates, match_material_key


def test_material_names_map_to_the_right_rate_family():
    r = load_quoting_rates()
    cases = {
        "EN AW-6082 T6 (AlSi1MgMn)": "aluminum",
        "40CrMnMoS8-6 gereedschapsstaal (1.2312)": "alloy_steel",  # 'staal' alone would say plain steel
        "S355J2 (1.0570)": "steel",
        "RVS 1.4305 (303)": "stainless",
        "Messing CuZn39Pb3 (2.0401, Ms58)": "brass",
        "Brons CuSn8 (2.1030)": "brass",
        "POM-C (Delrin)": "plastic",
        "Titaan grade 2 (3.7035)": "titanium",
        "iets onbekends": "steel",
    }
    for name, fam in cases.items():
        assert match_material_key(name, r) == fam, name
