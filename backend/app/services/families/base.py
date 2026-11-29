"""Plugin base class and registry for deterministic 3D product families (v5.0)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

from app.schemas.product_families import (
    FamilyBuildResult,
    FamilyId,
    InvariantCheckResult,
)

ParamsT = TypeVar("ParamsT", bound=BaseModel)


class ProductFamily(ABC, Generic[ParamsT]):
    """Abstract base class implemented by every deterministic build123d family."""

    family_id: FamilyId
    display_name: str
    description: str
    params_model: type[ParamsT]
    is_dynamic_safety_part: bool = False

    def parse_params(self, raw: dict[str, Any]) -> ParamsT:
        return self.params_model.model_validate(raw)

    @abstractmethod
    def validate_invariants(self, params: ParamsT) -> InvariantCheckResult:
        """Check all physical, ETRTO, and machinability invariants BEFORE calling OCCT."""

    @abstractmethod
    def build_step(
        self,
        params: ParamsT,
        job_id: str,
        output_dir: Path,
    ) -> FamilyBuildResult:
        """Deterministically compile watertight STEP + XCAF + GLB + downstream metadata."""


class FamilyRegistry:
    """In-memory registry for registered ProductFamily plugins."""

    def __init__(self) -> None:
        self._families: dict[FamilyId, ProductFamily[Any]] = {}

    def register(self, family: ProductFamily[Any]) -> None:
        self._families[family.family_id] = family

    def get(self, family_id: FamilyId | str) -> ProductFamily[Any]:
        fid = FamilyId(family_id)
        if fid not in self._families:
            raise KeyError(f"Product family '{fid.value}' is not registered.")
        return self._families[fid]

    def list_metadata(self) -> list[dict[str, Any]]:
        return [
            {
                "family_id": fam.family_id.value,
                "display_name": fam.display_name,
                "description": fam.description,
                "is_dynamic_safety_part": fam.is_dynamic_safety_part,
                "json_schema": fam.params_model.model_json_schema(),
            }
            for fam in self._families.values()
        ]
