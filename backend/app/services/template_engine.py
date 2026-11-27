"""Parametric template engine (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §2.3): parameters -> constraints -> PartSpec 2.0.

Rendering rules for ``part_spec_blueprint`` (all evaluation through app.services.safe_expr, never eval / exec):

* a string that is exactly ``"{{ expr }}"`` becomes the typed value of the expression (number, bool, null, list ...);
* a string with ``{{ expr }}`` inside other text is interpolated as text;
* list items may carry ``"when": "{{ cond }}"``; the item is dropped when the condition is false;
* ``patterns`` (removed from the output) expand into explicit, editable features:
    polar_pattern  N features on radius R around (cx, cy) from start_angle_deg (x_i = cx + R cos(t0 + 2 pi i / N))
    grid_pattern   count_x x count_y features centred on (cx, cy) with pitch (pitch_x, pitch_y)
    mirror_pattern copies of ``source_ids`` mirrored across x = about_x and / or y = about_y (axis "x", "y", "xy")
"""

from __future__ import annotations

import json
import math
import re
import shutil
from copy import deepcopy
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.schemas.part_spec import PartSpec
from app.schemas.template import (
    TemplateDefinition,
    TemplateError,
    TemplateFromJobRequest,
    TemplatePreview,
    TemplateSummary,
)
from app.services.safe_expr import ExprError, evaluate

BUILTIN_DIR = Path(__file__).resolve().parent.parent / "defaults" / "templates" / "builtin"
MAX_PATTERN_FEATURES = 500
FULL = re.compile(r"^\s*\{\{(.+)\}\}\s*$", re.DOTALL)
PART = re.compile(r"\{\{(.+?)\}\}", re.DOTALL)


class TemplateFailure(ValueError):
    def __init__(self, errors: list[TemplateError]):
        super().__init__("; ".join(e.message_en for e in errors))
        self.errors = errors


# --------------------------------------------------------------------------- storage


def builtin_dir(s) -> Path:
    return s.data_dir / "templates" / "builtin"


def custom_dir(s) -> Path:
    return s.data_dir / "templates" / "custom"


def ensure_builtins(s) -> Path:
    """Seed data/templates/builtin/ from shipped defaults (mirrors shop_config.py)."""
    bdir = builtin_dir(s)
    bdir.mkdir(parents=True, exist_ok=True)
    for src in sorted(BUILTIN_DIR.glob("*.json")):
        dst = bdir / src.name
        if not dst.exists():
            shutil.copyfile(src, dst)
    return bdir


def _load(p: Path, origin: str) -> TemplateDefinition | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        d["origin"] = origin
        return TemplateDefinition.model_validate(d)
    except (ValueError, ValidationError):
        return None


def list_templates(s) -> list[TemplateDefinition]:
    bdir = ensure_builtins(s)
    out: list[TemplateDefinition] = []
    for src in sorted(BUILTIN_DIR.glob("*.json")):
        dst = bdir / src.name
        t = (_load(dst, "builtin") if dst.exists() else None) or _load(src, "builtin")
        if t is not None:
            out.append(t)
    ids = {t.template_id for t in out}
    cdir = custom_dir(s)
    if cdir.exists():
        out += [t for p in sorted(cdir.glob("*.json")) if (t := _load(p, "custom")) and t.template_id not in ids]
    return out


def get_template(s, template_id: str) -> TemplateDefinition:
    for t in list_templates(s):
        if t.template_id == template_id:
            return t
    raise KeyError(template_id)


def summary(t: TemplateDefinition) -> TemplateSummary:
    return TemplateSummary(template_id=t.template_id, name=t.name, name_nl=t.name_nl, category=t.category,
                           description=t.description, origin=t.origin, parameter_count=len(t.parameters))


# --------------------------------------------------------------------------- parameters + constraints


def resolve_params(t: TemplateDefinition, given: dict[str, Any]) -> tuple[dict[str, Any], list[TemplateError]]:
    params: dict[str, Any] = {}
    errors: list[TemplateError] = []
    unknown = sorted(set(given) - {p.key for p in t.parameters})
    for k in unknown:
        errors.append(TemplateError(key=k, message_en=f"Unknown parameter '{k}'.", message_nl=f"Onbekende parameter '{k}'."))
    for p in t.parameters:
        v = given.get(p.key, p.default)
        try:
            if p.type == "number":
                v = float(v)
                if not math.isfinite(v):
                    raise ValueError
            elif p.type == "integer":
                if isinstance(v, float) and not v.is_integer():
                    raise ValueError
                v = int(v)
            elif p.type == "boolean":
                if isinstance(v, str):
                    v = v.strip().lower() in ("1", "true", "yes", "ja")
                v = bool(v)
            elif v not in (p.options or []):
                errors.append(TemplateError(key=p.key, message_en=f"{p.label}: choose one of {p.options}.",
                                            message_nl=f"{p.label_nl or p.label}: kies uit {p.options}."))
                continue
        except (TypeError, ValueError):
            errors.append(TemplateError(key=p.key, message_en=f"{p.label}: not a valid {p.type}.",
                                        message_nl=f"{p.label_nl or p.label}: geen geldige waarde."))
            continue
        if p.type in ("number", "integer"):
            if p.min is not None and v < p.min - 1e-9:
                errors.append(TemplateError(key=p.key, message_en=f"{p.label}: minimum {p.min:g}.",
                                            message_nl=f"{p.label_nl or p.label}: minimaal {p.min:g}."))
            if p.max is not None and v > p.max + 1e-9:
                errors.append(TemplateError(key=p.key, message_en=f"{p.label}: maximum {p.max:g}.",
                                            message_nl=f"{p.label_nl or p.label}: maximaal {p.max:g}."))
        params[p.key] = v
    return params, errors


def check_constraints(t: TemplateDefinition, params: dict[str, Any]) -> list[TemplateError]:
    errors = []
    for c in t.constraints:
        try:
            ok = evaluate(c.expr, params)
        except ExprError as exc:
            errors.append(TemplateError(message_en=f"Constraint '{c.expr}' failed: {exc}",
                                        message_nl=f"Voorwaarde '{c.expr}' fout: {exc}"))
            continue
        if not ok:
            errors.append(TemplateError(message_en=c.error_en, message_nl=c.error_nl))
    return errors


# --------------------------------------------------------------------------- rendering


def render(value: Any, names: dict[str, Any]) -> Any:
    if isinstance(value, str):
        m = FULL.match(value)
        if m and "{{" not in m.group(1):
            return evaluate(m.group(1), names)
        if "{{" in value:
            return PART.sub(lambda mm: _text(evaluate(mm.group(1), names)), value)
        return value
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, dict) and "when" in item:
                if not render(item["when"], names):
                    continue
                item = {k: v for k, v in item.items() if k != "when"}
            out.append(render(item, names))
        return out
    if isinstance(value, dict):
        return {k: render(v, names) for k, v in value.items()}
    return value


def _text(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return "" if v is None else str(v)


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TemplateFailure([TemplateError(message_en=f"pattern {what} must be a number",
                                             message_nl=f"patroon {what} moet een getal zijn")])
    return float(v)


def expand_patterns(spec: dict[str, Any], patterns: list[dict[str, Any]]) -> None:
    feats: list[dict] = spec.setdefault("features", [])
    for pat in patterns:
        kind = pat.get("kind")
        prefix = pat.get("id_prefix") or kind
        new: list[dict] = []
        if kind == "polar_pattern":
            n = int(_num(pat["count"], "count"))
            cx, cy, r = _num(pat["center_x"], "center_x"), _num(pat["center_y"], "center_y"), _num(pat["radius"], "radius")
            t0 = math.radians(_num(pat.get("start_angle_deg", 0.0), "start_angle_deg"))
            for i in range(n):
                a = t0 + 2 * math.pi * i / n
                new.append({**deepcopy(pat["feature_template"]), "id": f"{prefix}_{i + 1}",
                            "center_x": round(cx + r * math.cos(a), 6), "center_y": round(cy + r * math.sin(a), 6)})
        elif kind == "grid_pattern":
            nx, ny = int(_num(pat.get("count_x", 1), "count_x")), int(_num(pat.get("count_y", 1), "count_y"))
            px, py = _num(pat.get("pitch_x", 0), "pitch_x"), _num(pat.get("pitch_y", 0), "pitch_y")
            cx, cy = _num(pat["center_x"], "center_x"), _num(pat["center_y"], "center_y")
            k = 0
            for j in range(ny):
                for i in range(nx):
                    k += 1
                    new.append({**deepcopy(pat["feature_template"]), "id": f"{prefix}_{k}",
                                "center_x": round(cx + (i - (nx - 1) / 2) * px, 6),
                                "center_y": round(cy + (j - (ny - 1) / 2) * py, 6)})
        elif kind == "mirror_pattern":
            axis = pat.get("axis", "x")
            ax, ay = pat.get("about_x"), pat.get("about_y")
            srcs = [f for f in feats if f.get("id") in set(pat.get("source_ids") or [])]
            for f in srcs:
                flips = [("x",)] if axis == "x" else [("y",)] if axis == "y" else [("x",), ("y",), ("x", "y")]
                for fl in flips:
                    g = deepcopy(f)
                    if "x" in fl and "center_x" in g:
                        g["center_x"] = round(2 * _num(ax, "about_x") - g["center_x"], 6)
                    if "y" in fl and "center_y" in g:
                        g["center_y"] = round(2 * _num(ay, "about_y") - g["center_y"], 6)
                    g["id"] = f"{f['id']}_m{''.join(fl)}"
                    new.append(g)
        else:
            raise TemplateFailure([TemplateError(message_en=f"unknown pattern kind '{kind}'",
                                                 message_nl=f"onbekend patroon '{kind}'")])
        if len(feats) + len(new) > MAX_PATTERN_FEATURES:
            raise TemplateFailure([TemplateError(message_en=f"too many features (> {MAX_PATTERN_FEATURES})",
                                                 message_nl=f"te veel features (> {MAX_PATTERN_FEATURES})")])
        feats.extend(new)


def instantiate(t: TemplateDefinition, given: dict[str, Any], part_name: str | None = None) -> PartSpec:
    """Validate parameters + constraints and build the PartSpec 2.0. Raises TemplateFailure with operator messages."""
    params, errors = resolve_params(t, given)
    if not errors:
        errors = check_constraints(t, params)
    if errors:
        raise TemplateFailure(errors)
    bp = deepcopy(t.part_spec_blueprint)
    patterns = bp.pop("patterns", [])
    try:
        spec = render(bp, params)
        expand_patterns(spec, render(patterns, params))
    except ExprError as exc:
        raise TemplateFailure([TemplateError(message_en=f"Template expression error: {exc}",
                                             message_nl=f"Fout in een sjabloonformule: {exc}")]) from exc
    spec["schema_version"] = "2.0"
    spec.setdefault("input_source", "manual")
    if part_name:
        spec["part_name"] = part_name
    spec = _drop_nulls_in_optional(spec)
    try:
        return PartSpec.model_validate(spec)
    except ValidationError as exc:
        msgs = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])
        raise TemplateFailure([TemplateError(message_en=f"Generated PartSpec is invalid: {msgs}",
                                             message_nl=f"Gegenereerde PartSpec ongeldig: {msgs}")]) from exc


def _drop_nulls_in_optional(spec: dict) -> dict:
    for f in spec.get("features", []):
        for k in [k for k, v in f.items() if v is None and k in ("tolerance", "thread", "counterbore", "countersink",
                                                                  "thread_depth", "depth", "pattern")]:
            del f[k]
    return spec


def preview(t: TemplateDefinition, given: dict[str, Any]) -> TemplatePreview:
    params, errors = resolve_params(t, given)
    if errors:
        return TemplatePreview(template_id=t.template_id, ok=False, params=params, errors=errors)
    try:
        spec = instantiate(t, given)
    except TemplateFailure as exc:
        return TemplatePreview(template_id=t.template_id, ok=False, params=params, errors=exc.errors)
    return TemplatePreview(template_id=t.template_id, ok=True, params=params, part_spec=spec.model_dump(mode="json"))


# --------------------------------------------------------------------------- job -> template


def _get(d: Any, parts: list[str]) -> Any:
    for p in parts:
        if isinstance(d, list):
            d = next((x for x in d if isinstance(x, dict) and x.get("id") == p), None)
        elif isinstance(d, dict):
            d = d.get(p)
        else:
            return None
    return d


def _set(d: Any, parts: list[str], value: Any) -> None:
    for p in parts[:-1]:
        d = next(x for x in d if x.get("id") == p) if isinstance(d, list) else d[p]
    d[parts[-1]] = value


def template_from_spec(spec: PartSpec, req: TemplateFromJobRequest, job_id: str) -> TemplateDefinition:
    from app.schemas.part_spec import to_v2_coordinates

    bp = to_v2_coordinates(spec).model_dump(mode="json", exclude_none=True)
    for k in ("ambiguities", "missing_dimensions", "requires_complex_3d_fallback"):
        bp.pop(k, None)
    exposed = req.parameters or [
        {"path": "stock.length_x", "key": "length_x", "label": "Length X (mm)"},
        {"path": "stock.width_y", "key": "width_y", "label": "Width Y (mm)"},
        {"path": "stock.thickness_z", "key": "thickness_z", "label": "Thickness Z (mm)"},
    ]
    params = []
    for e in exposed:
        e = e if isinstance(e, dict) else e.model_dump()
        parts = e["path"].split(".")
        cur = _get(bp, parts)
        if isinstance(cur, bool) or not isinstance(cur, (int, float)):
            raise TemplateFailure([TemplateError(key=e["key"], message_en=f"{e['path']} is not a number in this job",
                                                 message_nl=f"{e['path']} is geen getal in deze job")])
        _set(bp, parts, "{{ " + e["key"] + " }}")
        params.append({"key": e["key"], "label": e.get("label") or e["path"], "type": "number", "default": float(cur),
                       "min": e.get("min") if e.get("min") is not None else round(max(cur * 0.1, 0.01), 3),
                       "max": e.get("max") if e.get("max") is not None else round(max(cur * 10, 1.0), 3), "step": 0.1,
                       "unit": "mm"})
    return TemplateDefinition(template_id=req.template_id, name=req.name, category=req.category,
                              description=req.description or f"Saved from job {job_id}", parameters=params,
                              part_spec_blueprint=bp, origin="custom", source_job_id=job_id)


def save_custom(s, t: TemplateDefinition) -> Path:
    reserved = {p.stem for p in BUILTIN_DIR.glob("*.json")} | {p.stem for p in ensure_builtins(s).glob("*.json")}
    if t.template_id in reserved:
        raise TemplateFailure([TemplateError(message_en="a built-in template has this id",
                                             message_nl="er bestaat al een standaardsjabloon met deze naam")])
    d = custom_dir(s)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{t.template_id}.json"
    p.write_text(t.model_dump_json(indent=1, exclude={"origin"}), encoding="utf-8")
    return p
