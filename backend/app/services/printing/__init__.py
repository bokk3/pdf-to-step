"""3D Printing (FDM / Prusa) services and persistent printer/filament catalogues."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from app.config import Settings
from app.schemas.printing import FilamentLibrary, FilamentProfile, PrinterLibrary, PrinterProfile

DEFAULTS_DIR = Path(__file__).resolve().parents[2] / "defaults"


def _printers_path(s: Settings) -> Path:
    return s.data_dir / "config" / "printers.json"


def _filaments_path(s: Settings) -> Path:
    return s.data_dir / "config" / "filaments.json"


def load_printers(s: Settings) -> PrinterLibrary:
    p = _printers_path(s)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        src = DEFAULTS_DIR / "printers.json"
        if src.exists():
            shutil.copy2(src, p)
        else:
            return PrinterLibrary()
    return PrinterLibrary.model_validate_json(p.read_text(encoding="utf-8"))


def save_printers(s: Settings, lib: PrinterLibrary) -> PrinterLibrary:
    p = _printers_path(s)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(lib.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return lib


def get_printer(s: Settings, printer_id: str) -> PrinterProfile:
    lib = load_printers(s)
    for pr in lib.profiles:
        if pr.id == printer_id:
            return pr
    if lib.profiles:
        return lib.profiles[0]
    return PrinterProfile(id="generic_fdm", name="Generic FDM", bed_x_mm=220, bed_y_mm=220, bed_z_mm=250)


def load_filaments(s: Settings) -> FilamentLibrary:
    p = _filaments_path(s)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        src = DEFAULTS_DIR / "filaments.json"
        if src.exists():
            shutil.copy2(src, p)
        else:
            return FilamentLibrary()
    return FilamentLibrary.model_validate_json(p.read_text(encoding="utf-8"))


def save_filaments(s: Settings, lib: FilamentLibrary) -> FilamentLibrary:
    p = _filaments_path(s)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(lib.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return lib


def get_filament(s: Settings, filament_id: str) -> FilamentProfile:
    lib = load_filaments(s)
    for fl in lib.filaments:
        if fl.id == filament_id:
            return fl
    # Also allow matching by polymer / name substring (e.g. legacy "prusament_petg" -> "petg")
    low = (filament_id or "").lower()
    for fl in lib.filaments:
        if low and (low in fl.name.lower() or fl.polymer.lower() in low or fl.id.lower() in low):
            return fl
    if lib.filaments:
        return lib.filaments[0]
    return FilamentProfile(id="petg", name="PETG", polymer="PETG", density_g_cm3=1.27, cost_eur_kg=24.0)
