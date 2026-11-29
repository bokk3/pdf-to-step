"""Feedback loop contracts (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1, §2.2, §3.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PromptVersion(_M):
    version: str = Field(pattern=r"^v[0-9][0-9A-Za-z.\-]{0,15}$")
    created_at: str
    notes: str = ""
    is_active: bool = False
    system_appendix: str = Field("", description="extra extraction instructions on top of the built-in v2.0 prompt")
    last_benchmark_score: dict[str, Any] | None = None


class PromptRegistry(_M):
    schema_version: Literal["1.0"] = "1.0"
    versions: list[PromptVersion]

    @property
    def active(self) -> PromptVersion:
        return next((v for v in self.versions if v.is_active), self.versions[0])


class FeatureTypeMetric(_M):
    feature_type: str
    verified_count: int
    ai_count: int
    matched: int
    exact_match_rate: float | None
    precision: float | None
    recall: float | None
    mae_mm: float | None


class FailureMode(_M):
    tag: str
    feature_type: str
    field: str | None = None
    kind: Literal["changed", "missed", "spurious", "feature_missed", "feature_hallucinated"]
    occurrences: int
    jobs: int
    rate: float | None = Field(None, description="occurrences / verified features of that type")
    message: str
    promoted_to_golden: int = 0


class AccuracyDashboard(_M):
    window_days: int
    prompt_version: str | None = None
    active_prompt_version: str
    total_verified_jobs: int
    untouched_verified_jobs: int
    untouched_pass_rate: float | None
    golden_cases_count: int
    by_feature_type: list[FeatureTypeMetric]
    top_failure_modes: list[FailureMode]
    by_prompt_version: dict[str, dict[str, Any]] = Field(default_factory=dict)


class PromoteRequest(_M):
    operator_lesson: str = Field("", max_length=600)
    tags: list[str] = Field(default_factory=list, max_length=30)


class GoldenCase(_M):
    case_id: str
    job_id: str
    correction_id: int
    version: int
    filename: str
    input_source: str | None = None
    source_file: str | None = None
    operator_lesson: str = ""
    tags: list[str] = Field(default_factory=list)
    diff_lines: list[str] = Field(default_factory=list, description="compact 'path: wrong -> right' lines")
    created_at: float
