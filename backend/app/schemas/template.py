"""Parametric workshop template contracts (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.3, §3.1)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TemplateParameter(_M):
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    label: str
    label_nl: str | None = None
    type: Literal["number", "integer", "enum", "boolean"]
    default: Any
    min: float | None = None
    max: float | None = None
    step: float | None = None
    unit: str | None = None
    options: list[Any] | None = None

    @model_validator(mode="after")
    def _check(self) -> "TemplateParameter":
        if self.type == "enum" and not self.options:
            raise ValueError(f"{self.key}: enum needs options")
        if self.type == "enum" and self.default not in (self.options or []):
            raise ValueError(f"{self.key}: default not in options")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"{self.key}: min > max")
        return self


class TemplateConstraint(_M):
    expr: str
    error_en: str
    error_nl: str


class TemplateDefinition(_M):
    schema_version: Literal["1.0"] = "1.0"
    template_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    name: str
    name_nl: str | None = None
    category: str = "general"
    description: str = ""
    parameters: list[TemplateParameter]
    constraints: list[TemplateConstraint] = Field(default_factory=list)
    part_spec_blueprint: dict[str, Any]
    origin: Literal["builtin", "custom"] = "builtin"
    source_job_id: str | None = None

    @model_validator(mode="after")
    def _unique(self) -> "TemplateDefinition":
        keys = [p.key for p in self.parameters]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate parameter keys")
        return self


class TemplateSummary(_M):
    template_id: str
    name: str
    name_nl: str | None = None
    category: str
    description: str
    origin: str
    parameter_count: int


class TemplateInstantiateRequest(_M):
    params: dict[str, Any] = Field(default_factory=dict)
    part_name: str | None = None


class TemplateError(_M):
    key: str | None = None
    message_en: str
    message_nl: str


class TemplatePreview(_M):
    template_id: str
    ok: bool
    params: dict[str, Any]
    errors: list[TemplateError] = Field(default_factory=list)
    part_spec: dict[str, Any] | None = None


class ExposedParameter(_M):
    """One value of a job's PartSpec turned into a template parameter (``path`` like ``features.H1.diameter``)."""

    path: str
    key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    label: str | None = None
    min: float | None = None
    max: float | None = None


class TemplateFromJobRequest(_M):
    template_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{1,63}$")
    name: str
    category: str = "custom"
    description: str = ""
    version: int | None = None
    parameters: list[ExposedParameter] = Field(default_factory=list,
                                                description="empty: stock length / width / thickness")
