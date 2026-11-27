"""Versioned extraction prompts (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.1): data/config/prompt_versions.json.

The built-in prompt (CONVENTIONS + schema + example in deepseek_client.py) is version "v2.0". A registered version adds
``system_appendix`` on top of it; exactly one version is active. Every extraction records the active version (and the
few-shot golden cases it used) on the job, so a regression can be traced to a prompt change.
"""

from __future__ import annotations

from app.schemas.feedback import PromptRegistry

PROMPTS_FILE = "prompt_versions.json"


def load_prompts(s) -> PromptRegistry:
    from app.services.shop_config import load_config

    return load_config(s, PROMPTS_FILE, PromptRegistry)


def save_prompts(s, reg: PromptRegistry) -> None:
    from app.services.shop_config import save_config

    save_config(s, PROMPTS_FILE, reg)


def activate(s, version: str) -> PromptRegistry:
    reg = load_prompts(s)
    if version not in {v.version for v in reg.versions}:
        raise KeyError(version)
    for v in reg.versions:
        v.is_active = v.version == version
    save_prompts(s, reg)
    return reg


def record_score(s, version: str, score: dict) -> None:
    reg = load_prompts(s)
    for v in reg.versions:
        if v.version == version:
            v.last_benchmark_score = score
    save_prompts(s, reg)
