"""Single-source SemVer loader for Chamfer (reads repo-root VERSION file)."""

from __future__ import annotations

from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parents[2] / "VERSION"


@lru_cache(maxsize=1)
def get_version() -> str:
    if _VERSION_FILE.is_file():
        text = _VERSION_FILE.read_text(encoding="utf-8").strip()
        if text:
            return text
    try:
        return pkg_version("chamfer-backend")
    except PackageNotFoundError:
        return "0.7.0"
