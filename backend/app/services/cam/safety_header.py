"""Mandatory simulator safety header injector for all CAM tiers (v3.5).

Guarantees that Tier 1, Tier 2 (FreeCAD), and Tier 3 (Fusion) NC programs carry
the required simulator warning banner without breaking dialect syntax:
- Heidenhain Klartext (.h): preserves `0 BEGIN PGM <NAME> MM` on block 0,
  inserts `;` comment blocks right after, and re-numbers top-level blocks while
  keeping `~` continuation lines unnumbered.
- ISO G-code (.nc): preserves leading `%` and `Oxxxx` program header lines and
  inserts `(...)` comment lines immediately after.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, Optional

SENTINEL = "DRAFT SIMULATOR SKELETON"

_HH_BLOCK_PREFIX = re.compile(r"^\s*\d+\s+")
_ISO_PROG_LINE = re.compile(r"^\s*O\d+", re.IGNORECASE)


def _strip_hh_block_numbers(text: str) -> list[str]:
    """Strip leading numeric block numbers from Heidenhain lines."""
    lines: list[str] = []
    for raw in text.splitlines():
        stripped = raw.rstrip()
        if not stripped.strip():
            continue
        # Do not strip leading spaces from continuation Q-parameter lines
        if stripped.startswith("    ") and not _HH_BLOCK_PREFIX.match(stripped):
            lines.append(stripped)
        else:
            lines.append(_HH_BLOCK_PREFIX.sub("", stripped))
    return lines


def number_heidenhain_blocks(lines: Iterable[str]) -> str:
    """Apply authentic Heidenhain TNC block numbering starting at 0.

    Continuation lines following a line ending in `~` do NOT receive their own
    block number.
    """
    out: list[str] = []
    block_num = 0
    in_continuation = False
    for raw in lines:
        line = raw.rstrip()
        if not line.strip():
            continue
        if in_continuation:
            out.append(line)
        else:
            out.append(f"{block_num} {line}")
            block_num += 1
        in_continuation = line.endswith("~")
    return "\n".join(out) + "\n"


def _build_banner_lines(
    backend_label: str,
    part_name: str,
    setup_index: int,
    machine_profile_id: str,
    warnings: Optional[list[str]] = None,
) -> list[str]:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "======================================================================",
        f"*** {SENTINEL} - VERIFIEER IN SIMULATOR VOOR GEBRUIK ***",
        "NOOIT BLIND OP DE MACHINE STARTEN! CONTROLEER OPSPANNING, TOOL LENGTH,",
        "PRESET/WCS, HOUDERBOTSING EN KOELING VOOR BEWERKING.",
        "======================================================================",
        f"CAM ENGINE : {backend_label}",
        f"ONDERDEEL  : {part_name} (OP {setup_index})",
        f"MACHINE    : {machine_profile_id}",
        f"GEGENEREERD: {ts}",
    ]
    for w in warnings or []:
        safe_w = w.replace("(", "[").replace(")", "]").replace("\n", " ").strip()
        if safe_w:
            lines.append(f"WAARSCHUWING: {safe_w}")
    lines.append("======================================================================")
    return lines


def ensure_safety_header(
    nc_text: str,
    dialect: str,
    backend_label: str,
    part_name: str,
    setup_index: int,
    machine_profile_id: str,
    warnings: Optional[list[str]] = None,
) -> str:
    """Inject the mandatory safety header if not already present."""
    if SENTINEL in nc_text:
        return nc_text if nc_text.endswith("\n") else nc_text + "\n"

    banner = _build_banner_lines(
        backend_label=backend_label,
        part_name=part_name,
        setup_index=setup_index,
        machine_profile_id=machine_profile_id,
        warnings=warnings,
    )

    if dialect == "heidenhain_klartext":
        unnumbered = _strip_hh_block_numbers(nc_text)
        comment_lines = [f"; {ln}" for ln in banner]
        if unnumbered and unnumbered[0].upper().startswith("BEGIN PGM "):
            merged = [unnumbered[0], *comment_lines, *unnumbered[1:]]
        else:
            safe_pgm = re.sub(r"[^A-Z0-9_]", "_", part_name.upper())[:24] or "PART"
            merged = [f"BEGIN PGM {safe_pgm}_OP{setup_index} MM", *comment_lines, *unnumbered]
            if not merged[-1].upper().startswith("END PGM "):
                merged.append(f"END PGM {safe_pgm}_OP{setup_index} MM")
        return number_heidenhain_blocks(merged)

    # ISO G-code (.nc)
    iso_comments = [f"({ln})" for ln in banner]
    raw_lines = [ln.rstrip() for ln in nc_text.splitlines()]
    insert_idx = 0
    while insert_idx < len(raw_lines):
        probe = raw_lines[insert_idx].strip()
        if probe == "%" or _ISO_PROG_LINE.match(probe):
            insert_idx += 1
        else:
            break
    merged_iso = [*raw_lines[:insert_idx], *iso_comments, *raw_lines[insert_idx:]]
    return "\n".join(merged_iso) + "\n"


def add_header_note(nc_text: str, dialect: str, note: str) -> str:
    """Insert one comment line right after the banner's GEGENEREERD line (Heidenhain: re-numbered blocks)."""
    safe = note.replace("(", "[").replace(")", "]").replace("\n", " ").strip()
    if dialect == "heidenhain_klartext":
        lines = _strip_hh_block_numbers(nc_text)
        idx = next((i for i, ln in enumerate(lines) if "GEGENEREERD:" in ln), 0)
        lines.insert(idx + 1, f"; {safe}")
        return number_heidenhain_blocks(lines)
    lines = nc_text.splitlines()
    idx = next((i for i, ln in enumerate(lines) if "GEGENEREERD:" in ln), 0)
    lines.insert(idx + 1, f"({safe})")
    return "\n".join(lines) + "\n"
