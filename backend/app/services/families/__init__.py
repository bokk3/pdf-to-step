"""v5.0 Parametric 3D Product Families & Local FEM Pre-Check services."""

from .base import FamilyRegistry, ProductFamily
from .flange_hub_family import FlangeHubFamily
from .invariants import run_analytical_stress_precheck, validate_family_invariants
from .involute_gear_spline_family import InvoluteGearSplineFamily
from .monoblock_wheel_family import MonoblockWheelFamily
from .open_impeller_family import OpenImpellerFamily


def create_default_family_registry() -> FamilyRegistry:
    """Create and populate the default `FamilyRegistry` with all deterministic product families."""
    reg = FamilyRegistry()
    reg.register(FlangeHubFamily())
    reg.register(MonoblockWheelFamily())
    reg.register(OpenImpellerFamily())
    reg.register(InvoluteGearSplineFamily())
    return reg


DEFAULT_FAMILY_REGISTRY = create_default_family_registry()

__all__ = [
    "DEFAULT_FAMILY_REGISTRY",
    "FamilyRegistry",
    "FlangeHubFamily",
    "InvoluteGearSplineFamily",
    "MonoblockWheelFamily",
    "OpenImpellerFamily",
    "ProductFamily",
    "create_default_family_registry",
    "run_analytical_stress_precheck",
    "validate_family_invariants",
]
