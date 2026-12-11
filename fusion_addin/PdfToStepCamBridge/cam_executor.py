"""Main-thread Fusion 360 CAM executor (Tier 3) — zero external dependencies.

Runs exclusively inside Fusion's CustomEventHandler on the UI thread:
1. Downloads `model.step` (and optional `softjaws.step` + `.f3dhsm-template`).
2. Imports STEP (preserving XCAF face colors from v1.5) into a temporary doc.
3. Switches to `CAMProductType`, creates Setup + Stock + WCS.
4. Applies `.f3dhsm-template` via `setup.createFromTemplate(...)`.
5. Generates toolpaths synchronously (`generateAllToolpaths(False)`).
6. Post-processes to `.h` / `.nc` using mapped `.cps` post-processor.
7. Exports editable `.f3d` via `createFusionArchiveExportOptions`.
8. Closes document without save prompt (`doc.close(False)`).
9. Uploads `.f3d`, NC file, cycle time & warnings to FastAPI `/complete`.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import shutil
import tempfile
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Optional


def post_json(url: str, payload: dict[str, Any], timeout: float = 15.0) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def download_file(url: str, dest: Path, timeout: float = 30.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        dest.write_bytes(resp.read())
    return dest


def build_multipart_body(
    fields: dict[str, str],
    files: dict[str, Path],
) -> tuple[bytes, str]:
    """Encode multipart/form-data using Python stdlib only (no `requests`)."""
    boundary = f"----PdfToStepBridge{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    for name, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")

    for field_name, file_path in files.items():
        if not file_path.exists():
            continue
        mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{file_path.name}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode("utf-8"))
        chunks.append(file_path.read_bytes())
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def extract_holder_collisions_from_setup(
    setup: Any,
    setup_index: int,
    *,
    max_ld_warn: float = 5.0,
    max_ld_err: float = 7.5,
) -> list[dict[str, Any]]:
    """Inspect Fusion setup operations for errors, warnings, holder collisions & excessive tool L/D stickout.

    Pure main-thread helper (strictly non-interactive; never shows modal UI dialogs).
    """
    findings: list[dict[str, Any]] = []
    ops = getattr(setup, "allOperations", None)
    if ops is None:
        return findings

    raw_count = getattr(ops, "count", None)
    count = raw_count if isinstance(raw_count, int) else (len(ops) if hasattr(ops, "__len__") else 0)
    for idx in range(count):
        op = ops.item(idx) if hasattr(ops, "item") else ops[idx]
        op_name = str(getattr(op, "name", f"Op_{idx + 1}"))
        has_err = bool(getattr(op, "hasError", False))
        has_warn = bool(getattr(op, "hasWarning", False))
        # Fusion's message properties also carry plain warnings: only hasError makes an ERROR
        err_msg = str(getattr(op, "error", "") or "").strip() if has_err else ""
        warn_msg = str(getattr(op, "warning", "") or "").strip()

        tool = getattr(op, "tool", None)
        t_num: Optional[int] = None
        t_diam: Optional[float] = None
        stickout_mm: Optional[float] = None
        ld_ratio: Optional[float] = None

        if tool is not None:
            t_params = getattr(tool, "parameters", None)
            if t_params is not None and hasattr(t_params, "itemByName"):
                p_num = t_params.itemByName("tool_number")
                p_dia = t_params.itemByName("tool_diameter")
                p_len = t_params.itemByName("tool_bodyLength") or t_params.itemByName("tool_shoulderLength")
                try:
                    if p_num and getattr(p_num, "value", None) is not None:
                        t_num = int(getattr(p_num.value, "value", p_num.value))
                except Exception:
                    pass
                try:
                    if p_dia and getattr(p_dia, "value", None) is not None:
                        # Fusion internal length units are cm; convert to mm if < 10 and value object has cm
                        raw_d = float(getattr(p_dia.value, "value", p_dia.value))
                        t_diam = round(raw_d * 10.0, 3) if hasattr(p_dia.value, "value") else round(raw_d, 3)
                except Exception:
                    pass
                try:
                    if p_len and getattr(p_len, "value", None) is not None:
                        raw_l = float(getattr(p_len.value, "value", p_len.value))
                        stickout_mm = round(raw_l * 10.0, 3) if hasattr(p_len.value, "value") else round(raw_l, 3)
                except Exception:
                    pass
            else:
                t_num = getattr(tool, "number", None)
                t_diam = getattr(tool, "diameter_mm", None)
                stickout_mm = getattr(tool, "body_length_mm", None)

            if t_diam and t_diam > 0.1 and stickout_mm and stickout_mm > 0.1:
                ld_ratio = round(stickout_mm / t_diam, 2)

        def _classify(msg: str) -> str:
            low = msg.lower()
            if "holder" in low or "collision" in low or "botsing" in low:
                return "holder_collision"
            if "shaft" in low or "schacht" in low or "rub" in low:
                return "shaft_rub"
            return "toolpath_error"

        if has_err:
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": "ERROR",
                "kind": _classify(err_msg),
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": err_msg or "Fusion rapporteerde een botsing of toolpath-fout.",
            })
        elif has_warn or warn_msg:
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": "WARNING",
                "kind": _classify(warn_msg),
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": warn_msg or "Fusion rapporteerde een toolpath-waarschuwing.",
            })

        strategy = str(getattr(op, "strategy", "") or "")
        if ld_ratio is not None and ld_ratio >= max_ld_warn and strategy not in ("drill",):
            # tools come without holder / real stick-out: an advisory, never a release blocker
            sev = "WARNING"
            findings.append({
                "setup_index": setup_index,
                "operation_name": op_name,
                "severity": sev,
                "kind": "excessive_stickout",
                "tool_number": t_num,
                "tool_diameter_mm": t_diam,
                "stickout_mm": stickout_mm,
                "ld_ratio": ld_ratio,
                "message": f"Grote uitsteeklengte L/D={ld_ratio:.1f} ({stickout_mm:.1f} mm / Ø{t_diam:.1f} mm) — risico op trillingen/afbuiging.",
            })

    return findings


def upload_task_completion(
    base_url: str,
    task_id: str,
    f3d_path: Optional[Path],
    nc_path: Optional[Path],
    estimated_cycle_sec: Optional[float],
    warnings: list[str],
    holder_collisions: Optional[list[dict[str, Any]]] = None,
    setup_cycle_times: Optional[dict[str, float]] = None,
    timeout: float = 60.0,
) -> None:
    fields: dict[str, str] = {
        "warnings_json": json.dumps(warnings, ensure_ascii=False),
        "holder_collisions_json": json.dumps(holder_collisions or [], ensure_ascii=False),
        "setup_cycle_times_json": json.dumps(setup_cycle_times or {}, ensure_ascii=False),
    }
    if estimated_cycle_sec is not None:
        fields["estimated_cycle_sec"] = f"{estimated_cycle_sec:.2f}"

    files: dict[str, Path] = {}
    if f3d_path and f3d_path.exists():
        files["project_file"] = f3d_path
    if nc_path and nc_path.exists():
        files["nc_file"] = nc_path

    body, content_type = build_multipart_body(fields, files)
    url = f"{base_url.rstrip('/')}/api/cam/fusion/queue/{task_id}/complete"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Completion upload returned HTTP {resp.status}")


_DIAG: list[str] = []  # parameter problems of the running task (uploaded as warnings, also in bridge.log)
_TRACE: list[str] = []  # selection/parameter traces of the running task (bridge.log only, never in the NC header)
_DUMPED: set[str] = set()
op_input_modelled: set[int] = set()  # chamfer inputs that follow a MODELLED chamfer (width / clearance stay 0)



# --------------------------------------------------------------------------------------------------------------- #
# v6.1 live progress for the web UI (stage + per-operation state, sent while Fusion works)
# --------------------------------------------------------------------------------------------------------------- #

STAGES = ["Gereedschap", "Model laden", "Bewerkingen opbouwen", "Freesbanen berekenen", "Controleren",
          "Postprocessor", "Uploaden"]


def _op_info(op: Any) -> dict[str, Any]:
    """Name, strategy, tool (T number, diameter mm, type), 3+2 flag and state of one operation (main thread)."""
    info: dict[str, Any] = {"name": op.name, "strategy": str(getattr(op, "strategy", "") or "")}
    try:
        tp = op.tool.parameters
        info["tool"] = int(tp.itemByName("tool_number").value.value)
        info["d"] = round(float(tp.itemByName("tool_diameter").value.value) * 10.0, 3)
        info["tool_type"] = str(tp.itemByName("tool_type").value.value)
        desc = tp.itemByName("tool_description")
        info["tool_name"] = str(desc.value.value) if desc is not None else ""
    except Exception:
        pass
    try:
        ov = op.parameters.itemByName("overrideToolView")
        info["tilted"] = bool(ov is not None and ov.value.value)
    except Exception:
        pass
    try:
        if getattr(op, "hasError", False):
            info["state"] = "fout"
            info["msg"] = str(op.error or "")[:160]
        elif op.hasToolpath and op.isToolpathValid:
            info["state"] = "waarschuwing" if getattr(op, "hasWarning", False) else "klaar"
            if info["state"] == "waarschuwing":
                info["msg"] = str(op.warning or "")[:160]
        elif getattr(op, "isGenerating", False):
            info["state"] = "rekent"
        else:
            info["state"] = "wacht"
    except Exception:
        info["state"] = "wacht"
    return info


class _Reporter:
    """Posts {stage, stage_index, message, done, total, setups:[{name, ops:[...]}]} to the backend; the HTTP call
    runs on a worker thread, the Fusion objects are read on the main thread."""

    def __init__(self, base_url: str, task_id: str):
        self.url = f"{base_url}/api/cam/fusion/queue/{task_id}/progress"
        self.stage = STAGES[0]
        self.message = ""
        self.setups: list = []
        self.last = 0.0
        self.started = None

    def _payload(self, done: Optional[int] = None, total: Optional[int] = None) -> dict[str, Any]:
        import time

        if self.started is None:
            self.started = time.time()
        out: dict[str, Any] = {"stage": self.stage, "stage_index": STAGES.index(self.stage), "stages": STAGES,
                               "message": self.message, "elapsed_s": round(time.time() - self.started, 1)}
        if done is not None:
            out["done"], out["total"] = done, total
        sets = []
        for _, st in self.setups:
            try:
                ops = [_op_info(st.allOperations.item(i)) for i in range(st.allOperations.count)]
                sets.append({"name": st.name, "ops": ops})
            except Exception:
                pass
        if sets:
            out["setups"] = sets
            if done is None:
                flat = [o for s_ in sets for o in s_["ops"]]
                out["done"] = sum(1 for o in flat if o["state"] in ("klaar", "waarschuwing", "fout"))
                out["total"] = len(flat)
        return out

    def _post(self, payload: dict[str, Any]) -> None:
        import threading

        data = json.dumps(payload).encode("utf-8")

        def go() -> None:
            try:
                req = urllib.request.Request(self.url, data=data, method="POST",
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3.0).close()
            except Exception:
                pass  # the live view is a bonus; never disturb the CAM task

        threading.Thread(target=go, daemon=True).start()

    def send(self, stage: str, message: str = "", done: Optional[int] = None, total: Optional[int] = None) -> None:
        import time

        self.stage, self.message = stage, message
        self.last = time.time()
        try:
            self._post(self._payload(done, total))
        except Exception:
            pass

    def tick(self, done: Optional[int] = None, total: Optional[int] = None) -> None:
        import time

        if time.time() - self.last >= 2.0:
            self.send(self.stage, self.message, done, total)


_REPORTER: Optional[_Reporter] = None


GENERATION_TIMEOUT_S = 600.0  # without any operation finishing (one 3D op on a finned block took > 2 min)
GENERATION_HARD_LIMIT_S = 7200.0  # a free-form part with ~50 3+2 operations takes well over 30 min
_LOG = logging.getLogger("PdfToStepCamBridge")  # the add-in's logger (bridge.log)


def wait_for_generation(future: Any, stall_s: float) -> bool:
    """Pump Fusion events until a toolpath generation finishes. Gives up (False, logged) when no operation
    finished for stall_s seconds (a modal dialog such as 'Recovered Documents' blocks generation) or after
    GENERATION_HARD_LIMIT_S in total, so the add-in and the task queue never hang forever."""
    import time

    import adsk  # type: ignore

    t0 = time.monotonic()
    last_log = last_change = t0
    last_done = -1
    while not future.isGenerationCompleted:
        adsk.doEvents()
        now = time.monotonic()
        try:
            done = int(future.numberOfCompleted)
        except Exception:
            done = last_done
        if done != last_done:
            last_done, last_change = done, now
        if _REPORTER is not None:
            try:
                _REPORTER.tick()
            except Exception:
                pass
        if now - last_log > 30:
            last_log = now
            try:
                _LOG.info("generatie: %d/%d bewerkingen klaar na %.0f s", done, future.numberOfOperations, now - t0)
            except Exception:
                _LOG.info("generatie loopt nog na %.0f s", now - t0)
            if now - last_change > 90:
                _LOG.warning("generatie staat stil sinds %.0f s - staat er een Fusion-dialoog open "
                             "(bv. 'Recovered Documents' na een crash)?", now - last_change)
        if now - last_change > stall_s or now - t0 > GENERATION_HARD_LIMIT_S:
            _LOG.warning("generatie opgegeven na %.0f s (%.0f s zonder voortgang)", now - t0, now - last_change)
            return False
        time.sleep(0.02)
    return True


def _op_state(op: Any) -> str:
    """'FOUT' / 'waarschuwing' / 'geen toolpath' / 'ok' for one generated operation."""
    if getattr(op, "hasError", False):
        return "FOUT"
    if getattr(op, "hasWarning", False):
        return "waarschuwing"
    try:
        if not op.hasToolpath or not op.isToolpathValid:
            return "geen geldige toolpath"
    except Exception:
        pass
    return "ok"


def _regenerate_invalid_toolpaths(cam: Any, created_setups: list, rounds: int = 2) -> None:
    """Regenerate every operation that has no valid toolpath after generateAllToolpaths (the post skips them)."""
    import adsk.core  # type: ignore

    for _ in range(rounds):
        stale = []
        for _, st_obj in created_setups:
            for i in range(st_obj.allOperations.count):
                op = st_obj.allOperations.item(i)
                try:
                    if getattr(op, "hasError", False) or getattr(op, "isSuppressed", False):
                        continue
                    if not op.hasToolpath or not op.isToolpathValid:
                        stale.append(op)
                except Exception:
                    continue
        if not stale:
            return
        _LOG.info("toolpath niet geldig na generatie, opnieuw: %s", [o.name for o in stale])
        coll = adsk.core.ObjectCollection.create()
        for op in stale:
            coll.add(op)
        if not wait_for_generation(cam.generateToolpath(coll), GENERATION_TIMEOUT_S / 2):
            return


def _is_empty(op: Any) -> bool:
    try:
        warn = str(getattr(op, "warning", "") or "").lower()
        return (not op.hasToolpath) or "empty" in warn
    except Exception:
        return False


def _flip_chains(op: Any) -> int:
    """Reverse every chain of an operation's contour selection (the machining side of an open chain)."""
    p = op.parameters.itemByName("contours")
    if p is None:
        return 0
    cs = p.value.getCurveSelections()
    n = 0
    for i in range(cs.count):
        sel = cs.item(i)
        if hasattr(sel, "isReverted"):
            sel.isReverted = not sel.isReverted
            n += 1
    if n:
        p.value.applyCurveSelections(cs)
    return n


def _retry_empty_chamfers(cam: Any, created_setups: list) -> None:
    """Retry each empty chamfer2d: (1) chains reversed, (2) additionally without lead-in / lead-out.
    Logs which variant produced a toolpath; an operation that stays empty keeps its warning."""
    import adsk.core  # type: ignore

    def empties() -> list:
        out = []
        for _, st_obj in created_setups:
            for i in range(st_obj.allOperations.count):
                op = st_obj.allOperations.item(i)
                if str(getattr(op, "strategy", "")) == "chamfer2d" and _is_empty(op):
                    out.append(op)
        return out

    def regen(ops: list) -> None:
        coll = adsk.core.ObjectCollection.create()
        for op in ops:
            coll.add(op)
        wait_for_generation(cam.generateToolpath(coll), GENERATION_TIMEOUT_S / 3)

    todo = empties()
    for variant in ("omgekeerd", "zonder leads"):
        if not todo:
            return
        for op in todo:
            try:
                if variant == "omgekeerd":
                    _flip_chains(op)
                else:
                    _flip_chains(op)  # back to the original side, now without leads
                    for name in ("doLeadIn", "doLeadOut"):
                        _set_fusion_param_expr(op.parameters, name, "false")
            except Exception as exc:
                _LOG.info("afschuin-retry %s (%s) niet toegepast: %s", op.name, variant, exc)
        regen(todo)
        still = {o.name for o in empties()}
        for op in todo:
            _LOG.info("afschuin-retry %s (%s): %s", op.name, variant, "leeg" if op.name in still else "OK")
        todo = [o for o in todo if o.name in still]
    if todo:  # last resort: reversed AND without leads
        for op in todo:
            try:
                _flip_chains(op)
            except Exception:
                pass
        regen(todo)
        still = {o.name for o in empties()}
        for op in todo:
            _LOG.info("afschuin-retry %s (omgekeerd + zonder leads): %s", op.name, "leeg" if op.name in still else "OK")


# --------------------------------------------------------------------------------------------------------------- #
# v6.1 3+2 indexed CAM for free-form parts
# --------------------------------------------------------------------------------------------------------------- #

def _unit(v) -> tuple:
    import math

    n = math.sqrt(sum(float(c) * float(c) for c in v)) or 1.0
    return tuple(float(c) / n for c in v)


def _deg(a, b) -> float:
    import math

    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(_unit(a), _unit(b)))))
    return math.degrees(math.acos(dot))


class _Axes:
    """Construction axes through the origin, one per direction (tool orientation / setup WCS Z). Needs a direct
    modelling design: ConstructionAxisInput.setByLine is refused in a parametric (timeline) design."""

    def __init__(self, root: Any):
        self.root = root
        self.cache: dict[tuple, Any] = {}

    def get(self, v) -> Any:
        import adsk.core  # type: ignore

        u = _unit(v)
        key = tuple(round(c, 5) for c in u)
        if key not in self.cache:
            line = adsk.core.InfiniteLine3D.create(adsk.core.Point3D.create(0, 0, 0),
                                                   adsk.core.Vector3D.create(*u))
            ai = self.root.constructionAxes.createInput()
            ai.setByLine(line)
            ax = self.root.constructionAxes.add(ai)
            ax.name = "AX_" + "_".join(f"{c:+.3f}" for c in u)
            ax.isLightBulbOn = False
            self.cache[key] = ax
        return self.cache[key]


def _hole_list(bodies: list[Any]) -> list[dict[str, Any]]:
    """Every drillable hole of the model: one cylindrical face per hole (axis line + radius), its diameter (mm),
    the open end(s) of the bore as unit vectors and whether it is through."""
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore

    out: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    outside = adsk.fusion.PointContainment.PointOutsidePointContainment
    for body in bodies:
        for f in body.faces:
            g = f.geometry
            if g.surfaceType != adsk.core.SurfaceTypes.CylinderSurfaceType:
                continue
            a = _unit((g.axis.x, g.axis.y, g.axis.z))
            o = g.origin
            # canonical axis line: direction up to sign, point closest to the origin
            sgn = -1.0 if (a[2] < -1e-9 or (abs(a[2]) < 1e-9 and (a[1] < -1e-9 or (abs(a[1]) < 1e-9 and a[0] < 0)))) else 1.0
            ac = tuple(sgn * c for c in a)
            t = o.x * ac[0] + o.y * ac[1] + o.z * ac[2]
            foot = (o.x - t * ac[0], o.y - t * ac[1], o.z - t * ac[2])
            key = tuple(round(c, 3) for c in ac) + tuple(round(c, 3) for c in foot) + (round(g.radius, 4),)
            if key in seen:
                continue
            ok, nrm = f.evaluator.getNormalAtPoint(f.pointOnFace)
            p = f.pointOnFace
            rel = (p.x - foot[0], p.y - foot[1], p.z - foot[2])
            along = sum(r * c for r, c in zip(rel, ac))
            radial = tuple(r - along * c for r, c in zip(rel, ac))
            if not ok or sum(n * r for n, r in zip((nrm.x, nrm.y, nrm.z), radial)) >= 0:
                continue  # convex: a boss / outer round, not a hole
            seen.add(key)
            rng = f.evaluator.parametricRange()  # BoundingBox2D of the (u, v) parameters
            ends = []
            for uu in (rng.minPoint.x, rng.maxPoint.x):
                for vv in (rng.minPoint.y, rng.maxPoint.y):
                    okp, q = f.evaluator.getPointAtParameter(adsk.core.Point2D.create(uu, vv))
                    if okp:
                        ends.append(sum((c - fc) * d for c, fc, d in zip((q.x, q.y, q.z), foot, ac)))
            if not ends:
                continue
            lo, hi = min(ends), max(ends)
            # an end is an entry only when the drill's whole diameter has free air from that end outwards
            # (a stepped bore that narrows above a Ø10 is not drillable from above: Fusion refuses that face)
            helper = (1.0, 0.0, 0.0) if abs(ac[0]) < 0.9 else (0.0, 1.0, 0.0)
            e1 = _unit((ac[1] * helper[2] - ac[2] * helper[1], ac[2] * helper[0] - ac[0] * helper[2],
                        ac[0] * helper[1] - ac[1] * helper[0]))
            e2 = (ac[1] * e1[2] - ac[2] * e1[1], ac[2] * e1[0] - ac[0] * e1[2], ac[0] * e1[1] - ac[1] * e1[0])
            rr = g.radius * 0.9
            opens = []
            for end, sign in ((hi, 1.0), (lo, -1.0)):
                free = True
                for dist in (0.05, 0.2, 0.5, 1.0, 2.0, 4.0, 8.0):  # cm past the end of the bore
                    for cu, cv in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1)):
                        s_ = end + sign * dist
                        pt = adsk.core.Point3D.create(*(fc + s_ * c + rr * (cu * a1 + cv * a2)
                                                        for fc, c, a1, a2 in zip(foot, ac, e1, e2)))
                        if body.pointContainment(pt) != outside:
                            free = False
                            break
                    if not free:
                        break
                if free:
                    opens.append(tuple(sign * c for c in ac))
            if not opens:
                continue  # internal bore: not drillable from outside
            out.append({"face": f, "d_mm": round(g.radius * 20.0, 3), "opens": opens, "through": len(opens) == 2,
                        "depth_mm": round((hi - lo) * 10.0, 2)})
    return out


def _set_view(params: Any, axes: _Axes, axis) -> None:
    _set_fusion_param_expr(params, "overrideToolView", "true")
    _set_fusion_param_expr(params, "view_orientation_mode", "'axesZX'")
    params.itemByName("view_orientation_axisZ").value.value = [axes.get(axis)]


def execute_3plus2(design: Any, root: Any, cam: Any, task: dict[str, Any], warnings: list[str],
                   fixture_loader: Any = None) -> list[tuple[int, Any]]:
    """Linked setups for a free-form part, each with 3+2 operations per indexed orientation (payload built by
    backend app/services/cam_5ax/fusion_3plus2.py). Returns [(setup_index, setup)]."""
    import adsk.cam  # type: ignore
    import adsk.fusion  # type: ignore

    if design.designType != adsk.fusion.DesignTypes.DirectDesignType:
        design.designType = adsk.fusion.DesignTypes.DirectDesignType  # throwaway import document: no history needed
    bodies = _all_bodies(root)
    axes = _Axes(root)
    holes = _hole_list(bodies)
    drills = task.get("drill_tools") or []
    match = float(task.get("drill_match_mm", 0.05))
    _TRACE.append("3+2 gaten: " + ", ".join(f"Ø{h['d_mm']:g}{' door' if h['through'] else ''}" for h in holes))
    warnings.extend(task.get("warnings") or [])
    created: list[tuple[int, Any]] = []
    drilled: set[int] = set()

    for spec in task["setups_3plus2"]:
        idx = int(spec.get("setup_index", len(created) + 1))
        si = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
        si.models = bodies
        st_fix_url = spec.get("fixture_download_url")
        if st_fix_url and callable(fixture_loader):
            try:
                st_fix_bodies = fixture_loader(st_fix_url, idx)
                if st_fix_bodies is not None and st_fix_bodies.count > 0:
                    si.fixtureEnabled = True
                    si.fixtures = st_fix_bodies
            except Exception as exc:
                warnings.append(f"Fixture Op {idx} overgeslagen: {exc}"[:250])
        st = cam.setups.add(si)
        st.name = str(spec.get("name") or f"OP{idx}")
        sp = st.parameters
        stock = spec.get("stock") or {}
        if stock.get("mode") == "previoussetup" and created:
            _set_fusion_param_expr(sp, "job_stockMode", "'previoussetup'")
        else:
            _set_fusion_param_expr(sp, "job_stockMode", "'default'")
            _set_fusion_param_expr(sp, "job_stockOffsetMode", "'simple'")
            _set_fusion_param_expr(sp, "job_stockOffsetSides", f"{float(stock.get('sides_mm', 1.0))} mm")
            _set_fusion_param_expr(sp, "job_stockOffsetTop", f"{float(stock.get('top_mm', 1.0))} mm")
            _set_fusion_param_expr(sp, "job_stockOffsetBottom", f"{float(stock.get('bottom_mm', 10.0))} mm")
        axis_z = tuple(spec.get("axis_z") or (0.0, 0.0, 1.0))
        if _deg(axis_z, (0, 0, 1)) > 1e-3:
            _set_fusion_param_expr(sp, "wcs_orientation_mode", "'axesZX'")
            sp.itemByName("wcs_orientation_axisZ").value.value = [axes.get(axis_z)]
        ops_coll = st.operations

        for op_spec in spec.get("operations") or []:
            name = str(op_spec.get("name"))
            strat = str(op_spec.get("strategy"))
            p_cfg = op_spec.get("parameters") or {}
            try:
                if strat == "holes_auto":
                    _holes_ops(ops_coll, holes, drilled, axes, axis_z, bool(p_cfg.get("first_setup")),
                               op_spec.get("fusion_tool"), drills, match, float(p_cfg.get("spot_depth_mm", 1.0)),
                               warnings)
                    continue
                oi = ops_coll.createInput(strat)
                if op_spec.get("fusion_tool"):
                    oi.tool = adsk.cam.Tool.createFromJson(json.dumps(op_spec["fusion_tool"]))
                params = oi.parameters
                if op_spec.get("tool_axis"):
                    _set_view(params, axes, op_spec["tool_axis"])
                if "stockToLeave_mm" in p_cfg:
                    r = float(p_cfg["stockToLeave_mm"])
                    a = float(p_cfg.get("verticalStockToLeave_mm", r))
                    _set_fusion_param_expr(params, "useStockToLeave", "true" if (r > 0 or a > 0) else "false")
                    _set_fusion_param_expr(params, "stockToLeave", f"{r:.3f} mm")
                    _set_fusion_param_expr(params, "verticalStockToLeave", f"{a:.3f} mm")
                if p_cfg.get("maximumStepdown_mm"):
                    _set_fusion_param_expr(params, "maximumStepdown", f"{float(p_cfg['maximumStepdown_mm']):.3f} mm")
                if p_cfg.get("restMachining"):
                    _set_fusion_param_expr(params, "useRestMachining", "true")
                    _set_fusion_param_expr(params, "restMaterialSource", "'previousOperations'")
                if params.itemByName("tool_rampSpindleSpeed") is not None and params.itemByName("tool_spindleSpeed"):
                    _set_fusion_param_expr(params, "tool_rampSpindleSpeed", "tool_spindleSpeed")
                created_op = ops_coll.add(oi)
                created_op.name = name
            except Exception as exc:
                warnings.append(f"{st.name} / {name} ({strat}) overgeslagen: {exc}"[:300])
        created.append((idx, st))
    left = [h for i, h in enumerate(holes) if i not in drilled and any(abs(float((t.get("geometry") or {}).get("DC", 0))
                                                                            - h["d_mm"]) <= match for t in drills)]
    if left:
        warnings.append(f"{len(left)} gat(en) met passende boor niet bereikbaar vanuit de opspanningen: "
                        + ", ".join(f"Ø{h['d_mm']:g}" for h in left[:8]))
    return created


def _holes_ops(ops_coll: Any, holes: list[dict], drilled: set[int], axes: _Axes, axis_z, first_setup: bool,
               spot_tool: Optional[dict], drills: list[dict], match: float, spot_depth: float,
               warnings: list[str]) -> None:
    """Spot + drill the holes this clamping reaches, grouped per open direction (tool axis) and diameter."""
    import adsk.cam  # type: ignore

    groups: dict[tuple, list[int]] = {}
    for i, h in enumerate(holes):
        if i in drilled:
            continue
        reach = [o for o in h["opens"] if _deg(o, axis_z) <= 110.0 + 1e-6]
        if not reach:
            continue
        # Op 1 drills what it can reach; Op 2 only what Op 1 could not
        entry = min(reach, key=lambda o: _deg(o, axis_z))
        drill = next((t for t in sorted(drills, key=lambda t: abs(float((t.get("geometry") or {}).get("DC", 0))
                                                                     - h["d_mm"]))
                      if abs(float((t.get("geometry") or {}).get("DC", 0)) - h["d_mm"]) <= match), None)
        if drill is None:
            continue  # no drill of this size: the 3D roughing / finishing mills it
        if abs(float(drill["geometry"]["DC"]) - h["d_mm"]) > 0.005:
            warnings.append(f"Gat Ø{h['d_mm']:g} geboord met Ø{float(drill['geometry']['DC']):g} "
                            "(dichtstbijzijnde boor).")
        key = tuple(round(c, 4) for c in entry)
        groups.setdefault(key, []).append(i)
        drilled.add(i)

    def _make(name: str, tool: dict, faces: list, axis, params_fn) -> None:
        oi = ops_coll.createInput("drill")
        oi.tool = adsk.cam.Tool.createFromJson(json.dumps(tool))
        p = oi.parameters
        if _deg(axis, axis_z) > 1e-3:
            _set_view(p, axes, axis)
        p.itemByName("holeFaces").value.value = faces
        params_fn(p)
        op = ops_coll.add(oi)
        op.name = name

    for gi, (axis, idxs) in enumerate(sorted(groups.items(), key=lambda kv: _deg(kv[0], axis_z)), 1):
        tag = f"{gi}"
        if spot_tool:
            def spot_params(p: Any) -> None:
                _set_first(p, "bottomHeight_mode", ["'from hole top'", "'from top'"])
                _set_fusion_param_expr(p, "bottomHeight_offset", f"{-abs(spot_depth):.3f} mm")
            _make(f"S{tag}_Centreren_as{gi}", spot_tool, [holes[i]["face"] for i in idxs], axis, spot_params)
        by_tool: dict[tuple, list[int]] = {}
        for i in idxs:
            h = holes[i]
            drill = min(drills, key=lambda t: abs(float((t.get("geometry") or {}).get("DC", 0)) - h["d_mm"]))
            by_tool.setdefault((drill["post-process"]["number"], h["through"]), []).append(i)
        for (num, through), ids in by_tool.items():
            drill = next(t for t in drills if t["post-process"]["number"] == num)
            d = float(drill["geometry"]["DC"])

            def drill_params(p: Any, through=through) -> None:
                if through:
                    _set_fusion_param_expr(p, "drillTipThroughBottom", "true")
                    _set_fusion_param_expr(p, "breakThroughDepth", "0.5 mm")

            _make(f"D{tag}_Boren_D{d:g}".replace(".", "p") + ("_door" if through else ""), drill,
                  [holes[i]["face"] for i in ids], axis, drill_params)


def _posted_op_names(setup: Any) -> list[str]:
    """Names of the operations that should appear in the NC: they have a non-empty, valid toolpath."""
    names = []
    for i in range(setup.allOperations.count):
        op = setup.allOperations.item(i)
        try:
            if getattr(op, "isSuppressed", False) or not op.hasToolpath:
                continue
            warn = str(getattr(op, "warning", "") or "")
            if "empty" in warn.lower() or "leeg" in warn.lower():
                continue
        except Exception:
            continue
        names.append(op.name)
    return names


def nc_missing_operations(nc_text: str, op_names: list[str]) -> list[str]:
    """Operations that should be in a posted program but are not (the posts write the op name as a comment)."""
    return [n for n in op_names if n and n not in nc_text]

def params_of(op_input: Any) -> Any:
    return getattr(op_input, "parameters", None)


def _choices(p: Any) -> str:
    """Allowed values of a choice parameter (for diagnostics)."""
    try:
        val = p.value
        if hasattr(val, "getChoices"):
            ok, names, values = val.getChoices()
            return ", ".join(f"{v}" for v in values) if ok else ""
    except Exception:
        pass
    return ""


def _set_fusion_param_expr(params: Any, name: str, expr: str) -> bool:
    """Safely set a Fusion CAM operation parameter expression on the main thread (failures are recorded)."""
    if params is None or not hasattr(params, "itemByName"):
        return False
    p = params.itemByName(name)
    if p is None:
        _DIAG.append(f"param '{name}' bestaat niet")
        return False
    try:
        p.expression = expr
        return True
    except Exception as exc:
        ch = _choices(p)
        _DIAG.append(f"param '{name}' = {expr} geweigerd ({exc})" + (f"; keuzes: {ch}" if ch else ""))
        return False


def _set_first(params: Any, name: str, candidates: list[str]) -> Optional[str]:
    """Try expressions in order (enum names differ between Fusion versions); log the choices when none fits."""
    p = params.itemByName(name) if params is not None else None
    if p is None:
        _DIAG.append(f"param '{name}' bestaat niet")
        return None
    for expr in candidates:
        try:
            p.expression = expr
            return expr
        except Exception:
            continue
    ch = _choices(p)
    try:
        cur = p.expression
    except Exception:
        cur = "?"
    _DIAG.append(f"param '{name}': geen van {candidates} geldig (huidig {cur})" + (f"; keuzes: {ch}" if ch else ""))
    return None


# --------------------------------------------------------------------------- #
# v6.1 geometry selectors (datum mm -> B-Rep entities; Fusion works in cm)
# --------------------------------------------------------------------------- #

CM = 0.1  # mm -> cm


def _all_bodies(root: Any) -> list[Any]:
    bodies = [root.bRepBodies.item(i) for i in range(root.bRepBodies.count)]
    occs = root.allOccurrences
    for i in range(occs.count):
        occ = occs.item(i)
        if occ.component.name.lower().startswith("fixture"):
            continue
        for j in range(occ.bRepBodies.count):
            bodies.append(occ.bRepBodies.item(j))
    return [b for b in bodies if b.isSolid]


def _faces(bodies: list[Any]) -> list[Any]:
    out = []
    for b in bodies:
        for i in range(b.faces.count):
            out.append(b.faces.item(i))
    return out


def _normal(face: Any) -> Any:
    ok, n = face.evaluator.getNormalAtPoint(face.pointOnFace)
    return n if ok else None


def _is_plane(face: Any) -> bool:
    import adsk.core  # type: ignore

    return face.geometry.surfaceType == adsk.core.SurfaceTypes.PlaneSurfaceType


def _planar_faces_at(bodies: list[Any], z_mm: float, up: bool = True) -> list[Any]:
    out = []
    for f in _faces(bodies):
        if not _is_plane(f):
            continue
        n = _normal(f)
        if n is None or (n.z < 0.999 if up else n.z > -0.999):
            continue
        if abs(f.pointOnFace.z / CM - z_mm) <= 0.02:
            out.append(f)
    return out


def _face_contains(face: Any, x_mm: float, y_mm: float) -> bool:
    import adsk.core  # type: ignore

    pt = adsk.core.Point3D.create(x_mm * CM, y_mm * CM, face.pointOnFace.z)
    ok, param = face.evaluator.getParameterAtPoint(pt)
    return bool(ok and face.evaluator.isParameterOnFace(param))


def _loop_box_contains(loop: Any, x_mm: float, y_mm: float) -> bool:
    bb = loop.boundingBox
    return bb.minPoint.x / CM - 0.01 <= x_mm <= bb.maxPoint.x / CM + 0.01 and bb.minPoint.y / CM - 0.01 <= y_mm <= bb.maxPoint.y / CM + 0.01


def _loop_area(loop: Any) -> float:
    bb = loop.boundingBox
    return (bb.maxPoint.x - bb.minPoint.x) * (bb.maxPoint.y - bb.minPoint.y)


def _edges(loop: Any) -> list[Any]:
    return [loop.edges.item(i) for i in range(loop.edges.count)]


def resolve_selector(bodies: list[Any], sel: dict[str, Any], part: dict[str, Any]) -> dict[str, Any]:
    """{'pockets': [faces], 'chains': [[edges]], 'silhouette': [bodies], 'holes': [faces]} for one selector."""
    kind = sel.get("kind")
    out: dict[str, Any] = {"pockets": [], "chains": [], "silhouette": [], "holes": [], "missing": []}
    if kind == "_edges":  # an already resolved chain (one operation per rim)
        out["chains"].append(list(sel["edges"]))
        out["modelled_chamfer"] = bool(sel.get("modelled"))
        return out
    if kind == "silhouette":
        out["silhouette"] = list(bodies)
    elif kind == "outline_loop":  # the outer edge loop of the bottom face = the part's outer contour as a chain
        T = float(part.get("thickness_z", 0))
        for f in _planar_faces_at(bodies, -T, up=False):
            for i in range(f.loops.count):
                lp = f.loops.item(i)
                if lp.isOuter:
                    out["chains"].append(_edges(lp))
        if not out["chains"]:
            out["missing"].append(f"geen ondervlak op Z{-T:g}")
    elif kind in ("pocket_floor", "floor_outer_loop", "floor_inner_loops", "floor_wall_edges"):
        x, y = sel["pt"]
        floors = [f for f in _planar_faces_at(bodies, float(sel["z"])) if _face_contains(f, x, y)]
        if not floors:
            out["missing"].append(f"geen vloer op Z{sel['z']:g} bij ({x:g}, {y:g})")
            return out
        floor = floors[0]
        loops = [floor.loops.item(i) for i in range(floor.loops.count)]
        if kind == "pocket_floor":
            out["pockets"].append(floor)
        elif kind == "floor_outer_loop":
            out["chains"] += [_edges(lp) for lp in loops if lp.isOuter]
        elif kind == "floor_inner_loops":
            out["chains"] += [_edges(lp) for lp in loops if not lp.isOuter]
        else:  # open step: only the wall edges, not the ones on the stock boundary
            L, W = float(part.get("length_x", 0)), float(part.get("width_y", 0))
            walls = []
            for lp in loops:
                for e in _edges(lp):
                    bb = e.boundingBox
                    x0, x1, y0, y1 = bb.minPoint.x / CM, bb.maxPoint.x / CM, bb.minPoint.y / CM, bb.maxPoint.y / CM
                    on_edge = (abs(x0) < 0.02 and abs(x1) < 0.02) or (abs(x0 - L) < 0.02 and abs(x1 - L) < 0.02) or \
                              (abs(y0) < 0.02 and abs(y1) < 0.02) or (abs(y0 - W) < 0.02 and abs(y1 - W) < 0.02)
                    if not on_edge:
                        walls.append(e)
            if walls:
                out["chains"].append(walls)
    elif kind == "through_loop":
        x, y = sel["pt"]
        T = float(part.get("thickness_z", 0))
        cands = []
        for f in _planar_faces_at(bodies, -T, up=False):
            for i in range(f.loops.count):
                lp = f.loops.item(i)
                if not lp.isOuter and _loop_box_contains(lp, x, y):
                    cands.append(lp)
        if cands:
            out["chains"].append(_edges(min(cands, key=_loop_area)))
        else:
            out["missing"].append(f"geen doorgaande lus bij ({x:g}, {y:g})")
    elif kind == "holes":
        cyl = []
        import adsk.core  # type: ignore

        for f in _faces(bodies):
            if f.geometry.surfaceType == adsk.core.SurfaceTypes.CylinderSurfaceType:
                g = f.geometry
                if abs(abs(g.axis.z) - 1.0) < 1e-3:
                    cyl.append((f, g.origin.x / CM, g.origin.y / CM, g.radius / CM, f.boundingBox.maxPoint.z / CM))
        for it in sel.get("items", []):
            hits = [c for c in cyl if abs(c[3] - it["d"] / 2) <= 0.03 and abs(c[1] - it["x"]) <= 0.05 and abs(c[2] - it["y"]) <= 0.05]
            if hits:
                out["holes"].append(max(hits, key=lambda c: c[4])[0])  # topmost face of the bore
            else:
                out["missing"].append(f"geen gat Ø{it['d']:g} op ({it['x']:g}, {it['y']:g})")
    elif kind == "top_face_loops":
        for f in _planar_faces_at(bodies, 0.0):
            for i in range(f.loops.count):
                out["chains"].append(_edges(f.loops.item(i)))
    elif kind == "convex_rims":
        # every convex rim of an up-facing planar face, at any height: top-face rims (outline, pockets, slots,
        # holes, island tops) and the outer edge of lowered floors - not the concave pocket / island feet
        for f in _faces(bodies):
            if not _is_plane(f):
                continue
            n = _normal(f)
            if n is None or n.z < 0.999:
                continue
            import adsk.core  # type: ignore

            for i in range(f.loops.count):
                rim = []
                for e in _edges(f.loops.item(i)):
                    others = [e.faces.item(j) for j in range(e.faces.count)
                              if e.faces.item(j).tempId != f.tempId]
                    # convex = the neighbouring wall continues DOWN at this edge (tested locally at the edge's mid
                    # point: a stepped side face can rise elsewhere)
                    ok, p0, p1 = e.evaluator.getEndPoints()
                    ok2, pm = e.evaluator.getPointAtParameter(sum(e.evaluator.getParameterExtents()[1:]) / 2)
                    below = adsk.core.Point3D.create(pm.x, pm.y, pm.z - 0.01)
                    down = False
                    for g in others:
                        okp, prm = g.evaluator.getParameterAtPoint(below)
                        if okp and g.evaluator.isParameterOnFace(prm):
                            okq, q = g.evaluator.getPointAtParameter(prm)
                            if okq and q.distanceTo(below) < 1e-3:
                                down = True
                    if others and down:
                        rim.append(e)
                if rim:
                    out["chains"].append(rim)
    elif kind == "chamfer_faces":
        # modelled 45 deg chamfers (inclined planes / cones whose top lies on an up-facing face): their LOWER edges
        lower: list[Any] = []

        def _meets_up_face(f: Any, e: Any) -> bool:  # the chamfer's top edge borders an up-facing face
            for j in range(e.faces.count):
                g = e.faces.item(j)
                if g != f:
                    m = _normal(g)
                    if m is not None and m.z > 0.99:
                        return True
            return False

        for f in _faces(bodies):
            n = _normal(f)
            if n is None or not (0.3 < n.z < 0.95):
                continue
            ztop = f.boundingBox.maxPoint.z
            edges = [f.edges.item(i) for i in range(f.edges.count)]
            # a drill point (118 deg cone at the bottom of a blind hole) is inclined too, but its top meets the hole
            # wall, not an up-facing face, and its lower "edge" is the apex: never a chamfer (v6.2)
            if not any(e.boundingBox.maxPoint.z >= ztop - 1e-4 and _meets_up_face(f, e) for e in edges):
                continue
            for e in edges:
                if e.boundingBox.maxPoint.z < ztop - 1e-4 and e.length > 1e-4:  # strictly below the chamfer's top
                    lower.append(e)
        # group connected lower edges into chains (one closed rim per pocket / hole / outline)
        groups: list[list[Any]] = []
        for e in lower:
            ends = {(round(e.startVertex.geometry.x, 5), round(e.startVertex.geometry.y, 5), round(e.startVertex.geometry.z, 5)),
                    (round(e.endVertex.geometry.x, 5), round(e.endVertex.geometry.y, 5), round(e.endVertex.geometry.z, 5))}
            hit = [g for g in groups if ends & g[0]]
            if hit:
                merged = [hit[0][0] | ends, hit[0][1] + [e]]
                for g in hit[1:]:
                    merged = [merged[0] | g[0], merged[1] + g[1]]
                groups = [g for g in groups if g not in hit] + [merged]
            else:
                groups.append([ends, [e]])
        out["chains"] += [g[1] for g in groups]
        out["modelled_chamfer"] = bool(groups)
    return out


def _chain_closed(chain: list[Any]) -> bool:
    """True when every vertex of the edge list is shared by two edges (a closed loop)."""
    count: dict[tuple, int] = {}
    for e in chain:
        for v in (e.startVertex, e.endVertex):
            g = v.geometry
            k = (round(g.x, 4), round(g.y, 4), round(g.z, 4))
            count[k] = count.get(k, 0) + 1
    return all(c % 2 == 0 for c in count.values())


def _apply_geometry(op_input: Any, strategy: str, sels: list[dict[str, Any]], bodies: list[Any], part: dict[str, Any],
                    warnings: list[str], op_name: str) -> bool:
    """Resolve the selectors and put them on the operation input. False -> nothing to machine."""
    got: dict[str, list] = {"pockets": [], "chains": [], "silhouette": [], "holes": [], "missing": []}
    for s in sels:
        r = resolve_selector(bodies, s, part)
        if s.get("kind") == "chamfer_faces" and not r.get("modelled_chamfer") and s.get("fallback"):
            r = resolve_selector(bodies, {"kind": s["fallback"]}, part)  # no modelled chamfer: sharp rims + width
        elif s.get("kind") in ("chamfer_faces", "_edges") and r.get("modelled_chamfer"):
            _set_fusion_param_expr(params_of(op_input), "chamferWidth", "0 mm")
            _set_fusion_param_expr(params_of(op_input), "chamferClearance", "0 mm")
            op_input_modelled.add(id(op_input))
        for k in got:
            got[k] += r[k]
    for m in got["missing"]:
        warnings.append(f"{op_name}: {m}")
    _TRACE.append(f"sel {op_name}: " + ", ".join(f"{s.get('kind')}" for s in sels) +
                 f" -> pockets {len(got['pockets'])}, chains {len(got['chains'])} "
                 f"({sum(len(c) for c in got['chains'])} randen), holes {len(got['holes'])}"
                 + (" [gemodelleerde afschuining]" if id(op_input) in op_input_modelled else ""))
    params = op_input.parameters
    if strategy == "drill":
        if not got["holes"]:
            return False
        p = params.itemByName("holeFaces")
        p.value.value = got["holes"]
        return True
    pname = "pockets" if strategy in ("adaptive2d", "pocket2d") else "contours"
    p = params.itemByName(pname)
    if p is None:
        warnings.append(f"{op_name}: parameter '{pname}' ontbreekt voor {strategy}")
        return False
    val = p.value
    cs = val.getCurveSelections()
    n = 0
    for face in got["pockets"]:
        ps = cs.createNewPocketSelection()
        ps.inputGeometry = [face]
        n += 1
    for chain in got["chains"]:
        if chain:
            ch = cs.createNewChainSelection()
            ch.inputGeometry = chain
            # NEVER set ch.isOpen: CadCurveChain::setOpen crashed Fusion natively (twice, NULPUNT open rims,
            # 2026-11-29 17:03 / 19:08). An open edge chain is open by itself; its side is fixed by the
            # empty-chamfer retry (chain reversed).
            if not _chain_closed(chain):
                _TRACE.append(f"{op_name}: open ketting ({len(chain)} randen)")
            n += 1
    for body in got["silhouette"]:
        ss = cs.createNewSilhouetteSelection()
        ss.inputGeometry = [body]
        n += 1
    val.applyCurveSelections(cs)
    return n > 0


def execute_sop_operations(
    setup: Any,
    fusion_sop_ops: list[dict[str, Any]],
    warnings: list[str],
    bodies: Optional[list[Any]] = None,
    part: Optional[dict[str, Any]] = None,
) -> list[str]:
    """Programmatically build the standardized 7-step CAM SOP on Fusion's main UI thread (SPEC_V5_5 §4.2).

    Strictly non-interactive (never opens modal dialogs). Creates cleanly named operations
    (`01_Vlakken_Z1_Z0_OneWay` .. `07_Chamfer_All_*`) via `setup.operations.createInput(strategy)`
    with all declarative SOP parameters applied.
    """
    created_names: list[str] = []
    ops_coll = getattr(setup, "operations", None)
    if ops_coll is None:
        warnings.append("Fusion setup heeft geen operations-collectie voor 7-staps SOP.")
        return created_names

    # v6.1: one chamfer operation per rim - a rim Fusion cannot follow (tiny inside radius) only drops itself
    expanded: list[dict[str, Any]] = []
    for op_spec in fusion_sop_ops:
        if op_spec.get("strategy") == "chamfer2d" and op_spec.get("selectors") and bodies:
            chains: list[list[Any]] = []
            modelled = False
            for s in op_spec["selectors"]:
                r = resolve_selector(bodies, s, part or {})
                if s.get("kind") == "chamfer_faces" and not r.get("modelled_chamfer") and s.get("fallback"):
                    r = resolve_selector(bodies, {"kind": s["fallback"]}, part or {})
                modelled = modelled or bool(r.get("modelled_chamfer"))
                chains += r["chains"]
            if len(chains) > 1:
                import adsk.core  # type: ignore

                def _round(ch: list[Any]) -> bool:  # hole rims: full circles, always chamferable -> grouped
                    try:
                        return all(e.geometry.curveType in (adsk.core.Curve3DTypes.Circle3DCurveType,
                                                            adsk.core.Curve3DTypes.Arc3DCurveType) for e in ch) and \
                            max(e.boundingBox.maxPoint.x - e.boundingBox.minPoint.x for e in ch) < 2.5  # < 25 mm
                    except Exception:
                        return False

                holes = [ch for ch in chains if _round(ch)]
                others = [ch for ch in chains if not _round(ch)]
                if holes:  # one operation, one chain per hole rim
                    expanded.append({**op_spec, "name": f"{op_spec.get('name')}_gaten",
                                     "selectors": [{"kind": "_edges", "edges": ch, "modelled": modelled} for ch in holes]})
                for k, ch in enumerate(others, 1):
                    expanded.append({**op_spec, "name": f"{op_spec.get('name')}_rand{k}",
                                     "selectors": [{"kind": "_edges", "edges": ch, "modelled": modelled}]})
                    xs = [v for e in ch for v in (e.boundingBox.minPoint.x / CM, e.boundingBox.maxPoint.x / CM)]
                    ys = [v for e in ch for v in (e.boundingBox.minPoint.y / CM, e.boundingBox.maxPoint.y / CM)]
                    zs = [e.boundingBox.maxPoint.z / CM for e in ch]
                    _TRACE.append(f"rand{k}: {len(ch)} randen, x {min(xs):.1f}..{max(xs):.1f} y {min(ys):.1f}..{max(ys):.1f} "
                                 f"z {min(zs):.1f}..{max(zs):.1f}")
                continue
        expanded.append(op_spec)
    fusion_sop_ops = expanded

    for op_spec in fusion_sop_ops:
        strategy = str(op_spec.get("strategy", "")).strip()
        op_name = str(op_spec.get("name", f"SOP_{op_spec.get('op_index', 1)}"))
        if not strategy:
            continue
        try:
            op_input = ops_coll.createInput(strategy)
            if hasattr(op_input, "displayName"):
                op_input.displayName = op_name
            params = getattr(op_input, "parameters", None)
            if strategy not in _DUMPED and params is not None:  # diagnostics: the real parameter names per strategy
                _DUMPED.add(strategy)
                keys = ("lead", "stock", "comp", "step", "height", "ramp", "direction", "pass", "load", "tool_",
                        "chamfer", "cycle", "drill", "finish", "multiple", "side", "peck", "tip")
                try:
                    names = [params.item(i).name for i in range(params.count)]
                    _TRACE.append(f"params[{strategy}]: " + ", ".join(n for n in names if any(k in n.lower() for k in keys)))
                except Exception:
                    pass  # diagnostics only
            p_cfg = op_spec.get("parameters") or {}
            tool_cfg = op_spec.get("tool") or {}
            heights = op_spec.get("heights") or {}
            phase = str(op_spec.get("sub_phase", ""))

            # v6.1: the tool from the shop library (Fusion needs one to generate anything)
            tool_json = op_spec.get("fusion_tool")
            if tool_json:
                import adsk.cam  # type: ignore

                try:
                    op_input.tool = adsk.cam.Tool.createFromJson(json.dumps(tool_json))
                except Exception as exc:
                    warnings.append(f"{op_name}: gereedschap niet aangemaakt ({exc})")

            # v6.1: the geometry to machine (resolved from the backend's datum-mm selectors)
            sels = op_spec.get("selectors")
            if sels is not None and strategy != "face":
                if not _apply_geometry(op_input, strategy, sels, bodies or [], part or {}, warnings, op_name):
                    warnings.append(f"{op_name}: geen geometrie gevonden - bewerking overgeslagen")
                    continue

            # Tool feeds & spindle speed
            if tool_cfg.get("rpm"):
                _set_fusion_param_expr(params, "tool_spindleSpeed", f"{int(tool_cfg['rpm'])} rpm")
                if params is not None and params.itemByName("tool_rampSpindleSpeed") is not None:
                    _set_fusion_param_expr(params, "tool_rampSpindleSpeed", f"{int(tool_cfg['rpm'])} rpm")
            if tool_cfg.get("feed_cutting_mm_min") and phase != "hole_tap":
                _set_fusion_param_expr(params, "tool_feedCutting", f"{float(tool_cfg['feed_cutting_mm_min']):.1f} mm/min")
            if tool_cfg.get("feed_plunge_mm_min") and phase != "hole_tap":
                _set_fusion_param_expr(params, "tool_feedPlunge", f"{float(tool_cfg['feed_plunge_mm_min']):.1f} mm/min")

            # Heights: the selected geometry defines them, except where the SOP limits the depth
            if phase in ("perimeter_rough", "perimeter_finish") and "bottom_mm" in heights:
                # WCS Z0 = finished top face: stop above the vise jaws
                if _set_first(params, "bottomHeight_mode", ["'from wcs'", "'from top'"]):
                    _set_fusion_param_expr(params, "bottomHeight_offset", f"{float(heights['bottom_mm']):.3f} mm")
            elif phase in ("hole_spot", "hole_countersink") and "bottom_mm" in heights:
                if _set_first(params, "bottomHeight_mode", ["'from hole top'", "'from top'", "'from wcs'"]):
                    _set_fusion_param_expr(params, "bottomHeight_offset", f"{float(heights['bottom_mm']):.3f} mm")
            elif phase in ("hole_drill", "hole_peck_drill", "hole_ream"):
                if op_spec.get("hole_depth_mode") == "blind":
                    # v6.2 (found by the NC check): in a blind hole the drill's tip ends at the modelled drill
                    # point and a (flat) reamer at the bottom of the cylinder - no 1 mm breakthrough
                    _set_fusion_param_expr(params, "drillTipThroughBottom", "false" if phase == "hole_ream" else "true")
                    _set_fusion_param_expr(params, "breakThroughDepth", "0 mm")
                else:
                    _set_fusion_param_expr(params, "drillTipThroughBottom", "true")
                    _set_fusion_param_expr(params, "breakThroughDepth", "1 mm")

            # Strategy-specific SOP parameters
            # (parameter names verified against Fusion 2706: see the params[...] dump in bridge.log)
            def _stock(r_stock: float, a_stock: float) -> None:
                _set_fusion_param_expr(params, "useStockToLeave", "true" if (r_stock > 0 or a_stock > 0) else "false")
                if r_stock > 0 or a_stock > 0:
                    _set_fusion_param_expr(params, "stockToLeave", f"{r_stock:.3f} mm")
                    _set_fusion_param_expr(params, "verticalStockToLeave", f"{a_stock:.3f} mm")

            stepdown = float(op_spec.get("stepdown_mm") or p_cfg.get("maximumRoughingStepdown_mm")
                             or p_cfg.get("maximumStepdown_mm") or 0)
            if strategy == "face":
                _set_first(params, "direction", ["'climb'"])
                if p_cfg.get("passExtension_mm") is not None:
                    _set_fusion_param_expr(params, "passExtension", f"{float(p_cfg['passExtension_mm']):.2f} mm")
                if p_cfg.get("maximumStepdown_mm"):
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumStepdown", f"{float(p_cfg['maximumStepdown_mm']):.3f} mm")

            elif strategy == "contour2d":
                _stock(float(p_cfg.get("stockToLeave_mm", 0.0)), float(p_cfg.get("verticalStockToLeave_mm", 0.0)))
                comp = str(p_cfg.get("compensationType", "computer"))
                _set_first(params, "compensationType", [f"'{comp}'", "'computer'"])
                if p_cfg.get("doSpringPass"):
                    _set_fusion_param_expr(params, "doMultipleFinishingPasses", "true")
                    _set_fusion_param_expr(params, "numberOfFinishingStepovers", "1")
                    _set_fusion_param_expr(params, "nullPass", "true")
                # short tangential leads: the default radius does not fit next to vise / neighbouring walls
                if "leadInRadius_mm" in p_cfg:
                    d_tool = float((op_spec.get("tool") or {}).get("diameter_mm") or 10.0)
                    lead = round(min(float(p_cfg["leadInRadius_mm"]), max(0.5, d_tool * 0.25)), 2)
                    _set_fusion_param_expr(params, "leadInRadius", f"{lead} mm")
                    _set_fusion_param_expr(params, "leadOutRadius", f"{lead} mm")
                if stepdown > 0:
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumStepdown", f"{stepdown:.3f} mm")

            elif strategy in ("adaptive2d", "pocket2d"):
                _stock(float(p_cfg.get("stockToLeave_mm", 0.0)), float(p_cfg.get("verticalStockToLeave_mm", 0.0)))
                if p_cfg.get("rampType"):
                    _set_first(params, "rampType", [f"'{p_cfg['rampType']}'", "'helix'"])
                if p_cfg.get("optimalLoad_mm") is not None and strategy == "adaptive2d":
                    _set_fusion_param_expr(params, "optimalLoad", f"{float(p_cfg['optimalLoad_mm']):.3f} mm")
                if p_cfg.get("finishWalls"):
                    # v6.1 pocket finish: a pocket clearing at final depth never leaves the pocket (a closed
                    # contour2d on the floor loop was machined on the OUTSIDE of the pocket); the walls get a
                    # finishing pass at the end
                    _set_first(params, "compensationType", ["'computer'"])
                    _set_fusion_param_expr(params, "doFinishingPasses", "true")
                    _set_fusion_param_expr(params, "numberOfFinishingStepovers", "1")
                    _set_fusion_param_expr(params, "finishingStepover",
                                           f"{float(p_cfg.get('finishingStepover_mm', 0.2)):.3f} mm")
                    _set_fusion_param_expr(params, "doMultipleDepths", "false")
                elif stepdown > 0:
                    _set_fusion_param_expr(params, "doMultipleDepths", "true")
                    _set_fusion_param_expr(params, "maximumStepdown", f"{stepdown:.3f} mm")

            elif strategy == "drill":
                cycle_type = str(p_cfg.get("cycleType", "drilling"))
                _set_first(params, "cycleType", [f"'{cycle_type}'"])
                if cycle_type == "deep-drilling" and p_cfg.get("peckDepth_mm") is not None:
                    _set_fusion_param_expr(params, "peckingDepth", f"{float(p_cfg['peckDepth_mm']):.3f} mm")

            elif strategy == "chamfer2d":
                _set_first(params, "compensationType", ["'computer'"])
                modelled = id(op_input) in op_input_modelled
                if p_cfg.get("chamferWidth_mm") is not None and not modelled:
                    _set_fusion_param_expr(params, "chamferWidth", f"{float(p_cfg['chamferWidth_mm']):.3f} mm")
                if p_cfg.get("chamferTipOffset_mm") is not None:
                    _set_fusion_param_expr(params, "chamferTipOffset", f"{float(p_cfg['chamferTipOffset_mm']):.3f} mm")
                if p_cfg.get("chamferClearance_mm") is not None and not modelled:
                    _set_fusion_param_expr(params, "chamferClearance", f"{float(p_cfg['chamferClearance_mm']):.3f} mm")

            # raw overrides last (experiments / per-op tuning): {"paramName": "expression"}
            for k, v in (op_spec.get("param_overrides") or {}).items():
                _set_fusion_param_expr(params, k, str(v))

            created_op = ops_coll.add(op_input)
            if created_op is not None and hasattr(created_op, "name"):
                try:
                    created_op.name = op_name
                except Exception:
                    pass
            created_names.append(op_name)
        except Exception as exc:
            warnings.append(f"Fusion SOP stap '{op_name}' ({strategy}) overgeslagen: {exc}")

    return created_names


SHOP_LIBRARY_NAME = "Chamfer shop"


def sync_shop_tool_library(base_url: str, logger: logging.Logger, timeout: float = 30.0) -> str:
    """Mirror the server's shop tool library (tools.json) into a local Fusion library 'Chamfer shop'."""
    import adsk.cam  # type: ignore
    import adsk.core  # type: ignore

    with urllib.request.urlopen(f"{base_url}/api/tools/export/fusion.json", timeout=timeout) as resp:
        lib_json = resp.read().decode("utf-8")
    lib = adsk.cam.ToolLibrary.createFromJson(lib_json)
    libs = adsk.cam.CAMManager.get().libraryManager.toolLibraries
    local = libs.urlByLocation(adsk.cam.LibraryLocations.LocalLibraryLocation)
    existing = None
    for u in libs.childAssetURLs(local):
        if u.leafName in (SHOP_LIBRARY_NAME, f"{SHOP_LIBRARY_NAME}.json", f"{SHOP_LIBRARY_NAME}.tools"):
            existing = u
            break
    if existing is not None:
        libs.updateToolLibrary(existing, lib)
        logger.info("Fusion tool library '%s' updated (%d tools)", SHOP_LIBRARY_NAME, lib.count)
        return "updated"
    libs.importToolLibrary(lib, local, SHOP_LIBRARY_NAME)
    logger.info("Fusion tool library '%s' created (%d tools)", SHOP_LIBRARY_NAME, lib.count)
    return "created"


def _resolve_post_path(cam: Any, post_filename: str, custom_post_dir: str) -> str:
    """custom dir -> Fusion's post cache -> the posts shipped with the installed build (path follows updates)."""
    import adsk.core  # type: ignore

    dirs = [custom_post_dir] if custom_post_dir else []
    dirs.append(cam.genericPostFolder)
    try:  # .../webdeploy/production/<build>/Api/Python/packages/adsk/core.py -> <build>/Applications/CAM360/Data/Posts
        build = Path(adsk.core.__file__).resolve().parents[4]
        dirs.append(str(build / "Applications" / "CAM360" / "Data" / "Posts"))
    except Exception as exc:
        _DIAG.append(f"post-map niet afgeleid: {exc}")
    _DIAG.append("post-mappen: " + " | ".join(dirs))
    for d in dirs:
        candidate = Path(d) / post_filename
        if candidate.exists():
            return str(candidate)
    return os.path.join(cam.genericPostFolder, post_filename)


def execute_cam_task_on_main_thread(
    app: Any,
    task: dict[str, Any],
    config: dict[str, Any],
    logger: logging.Logger,
) -> None:
    """Execute one Tier-3 Fusion CAM task on the main thread and upload outputs."""
    import adsk.cam  # type: ignore
    import adsk.core  # type: ignore
    import adsk.fusion  # type: ignore

    task_id = str(task["task_id"])
    setup_index = int(task.get("setup_index", 1))
    base_url = config["api_base_url"].rstrip("/")
    timeout = float(config.get("request_timeout_sec", 30.0))
    warnings: list[str] = []
    _DIAG.clear()
    _TRACE.clear()

    work_dir = Path(tempfile.mkdtemp(prefix=f"f360_cam_{task_id}_"))
    doc = None
    global _REPORTER
    _REPORTER = _Reporter(base_url, task_id)
    _REPORTER.send("Gereedschap", "Gereedschapsbibliotheek 'Chamfer shop' bijwerken")
    try:  # the shop tools are also wanted in Fusion's own library (manual CAM work)
        sync_shop_tool_library(base_url, logger, timeout=timeout)
    except Exception as exc:
        warnings.append(f"Fusion-gereedschapsbibliotheek niet gesynchroniseerd: {exc}")
    try:
        # 1. Download STEP (and optional template + softjaws)
        _REPORTER.send("Model laden", "STEP-model downloaden en in Fusion importeren")
        step_url = task["step_download_url"]
        if step_url.startswith("/"):
            step_url = f"{base_url}{step_url}"
        local_step = download_file(step_url, work_dir / "model.step", timeout=timeout)

        local_template: Optional[Path] = None
        template_url = task.get("template_download_url")
        if template_url:
            if template_url.startswith("/"):
                template_url = f"{base_url}{template_url}"
            tmpl_name = task.get("fusion_template_name") or "template.f3dhsm-template"
            local_template = download_file(template_url, work_dir / tmpl_name, timeout=timeout)

        # 2. Import STEP into a clean document
        import_mgr = app.importManager
        step_opts = import_mgr.createSTEPImportOptions(str(local_step))
        doc = import_mgr.importToNewDocument(step_opts)
        if doc is None:
            raise RuntimeError("Fusion STEP import returned None document.")

        design = adsk.fusion.Design.cast(doc.products.itemByProductType("DesignProductType"))
        root = design.rootComponent

        def _import_fixture_component(url: str, st_idx: int) -> Any:
            full_url = f"{base_url}{url}" if url.startswith("/") else url
            local_fix = download_file(full_url, work_dir / f"fixture_op{st_idx}.step", timeout=timeout)
            fix_occ = root.occurrences.addNewComponent(adsk.core.Matrix3D.create())
            fix_occ.component.name = f"Fixture_OP{st_idx}"
            fix_opts = import_mgr.createSTEPImportOptions(str(local_fix))
            import_mgr.importToTarget(fix_opts, fix_occ.component)
            coll = adsk.core.ObjectCollection.create()
            for b in fix_occ.bRepBodies:
                coll.add(b)
            # Also collect nested bodies if STEP import created sub-occurrences
            for sub_idx in range(fix_occ.childOccurrences.count):
                sub_occ = fix_occ.childOccurrences.item(sub_idx)
                for b in sub_occ.bRepBodies:
                    coll.add(b)
            return coll

        # Optional Op 1 vise / Op 2 softjaw fixture import into a dedicated Fixture_OP{n} component
        # (_all_bodies skips components whose name starts with "fixture", keeping model & fixture cleanly separated)
        fixture_bodies = adsk.core.ObjectCollection.create()
        single_fix_url = task.get("softjaws_download_url") or task.get("fixture_download_url")
        if single_fix_url and task.get("mode") != "3plus2" and not isinstance(task.get("setups"), list):
            try:
                fixture_bodies = _import_fixture_component(single_fix_url, setup_index)
            except Exception as exc:
                warnings.append(f"Opspanning-fixture niet geladen: {exc}"[:250])

        # 3. Switch to Manufacture / CAM product
        _REPORTER.send("Bewerkingen opbouwen", "Manufacture-werkruimte, opspanning(en), gereedschap en bewerkingen")
        cam_product = None
        try:
            cam_product = doc.products.itemByProductType("CAMProductType")
        except Exception:
            cam_product = None
        if cam_product is None:  # the CAM product only exists once the Manufacture workspace was opened
            ws = app.userInterface.workspaces.itemById("CAMEnvironment")
            if ws is not None:
                ws.activate()
            cam_product = doc.products.itemByProductType("CAMProductType")
        cam = adsk.cam.CAM.cast(cam_product)
        if cam is None:
            raise RuntimeError("Could not initialize Fusion CAMProductType.")

        # 4. Create Setup(s): v4.8 linked multi-setup array OR single setup
        multi_setups = task.get("setups")
        created_setups: list[tuple[int, Any]] = []
        all_collisions: list[dict[str, Any]] = []
        setup_cycle_times: dict[str, float] = {}

        if task.get("mode") == "3plus2" and task.get("setups_3plus2"):
            # v6.1: free-form parts - linked setups with per-orientation 3+2 toolpaths (see execute_3plus2)
            created_setups = execute_3plus2(design, root, cam, task, warnings,
                                            fixture_loader=_import_fixture_component)
            setup = created_setups[0][1]
        elif isinstance(multi_setups, list) and len(multi_setups) > 0:
            for st_spec in multi_setups:
                st_idx = int(st_spec.get("setup_index", len(created_setups) + 1))
                st_proc = str(st_spec.get("process", "milling_3ax")).lower()
                st_is_turning = st_proc == "turning"
                st_op_type = (
                    adsk.cam.OperationTypes.TurningOperation
                    if st_is_turning
                    else adsk.cam.OperationTypes.MillingOperation
                )
                st_input = cam.setups.createInput(st_op_type)
                st_input.name = str(st_spec.get("name") or f"OP{st_idx}_{task.get('part_name', 'PART')}")
                try:
                    st_input.models = _all_bodies(root)
                except Exception:
                    pass

                # Load setup-specific fixture STEP (fixture_vise.step / softjaws.step) into separate component
                st_fix_url = st_spec.get("fixture_download_url")
                if st_fix_url:
                    try:
                        st_fix_bodies = _import_fixture_component(st_fix_url, st_idx)
                        if st_fix_bodies.count > 0:
                            st_input.fixtureEnabled = True
                            st_input.fixtures = st_fix_bodies
                    except Exception as exc:
                        warnings.append(f"Fixture Op {st_idx} overgeslagen: {exc}"[:250])
                elif st_idx >= 2 and fixture_bodies.count > 0:
                    st_input.fixtureEnabled = True
                    st_input.fixtures = fixture_bodies

                st_obj = cam.setups.add(st_input)
                st_params = st_obj.parameters
                if bool(st_spec.get("stock_from_preceding_setup")) and st_idx >= 2:
                    if st_params.itemByName("job_stockMode"):
                        _set_first(st_params, "job_stockMode", ["'previoussetup'"])  # Fusion 2706 choice name
                    for rest_param in ("job_continueRestMachining", "continueRestMachining"):
                        if st_params.itemByName(rest_param):
                            st_params.itemByName(rest_param).expression = "true"
                elif st_is_turning:
                    if st_params.itemByName("job_stockMode"):
                        st_params.itemByName("job_stockMode").expression = "'relativecylinder'"
                    if st_params.itemByName("job_stockOffsetRadial"):
                        st_params.itemByName("job_stockOffsetRadial").expression = "2.0 mm"
                    if st_params.itemByName("job_stockOffsetFront"):
                        st_params.itemByName("job_stockOffsetFront").expression = "1.0 mm"
                    if st_params.itemByName("job_stockOffsetBack"):
                        st_params.itemByName("job_stockOffsetBack").expression = "25.0 mm"
                else:
                    if st_params.itemByName("job_stockMode"):
                        _set_first(st_params, "job_stockMode", ["'default'"])  # = relative size box

                st_tmpl_url = st_spec.get("template_download_url")
                if st_tmpl_url:
                    if st_tmpl_url.startswith("/"):
                        st_tmpl_url = f"{base_url}{st_tmpl_url}"
                    st_tmpl_name = st_spec.get("fusion_template_name") or f"op{st_idx}.f3dhsm-template"
                    st_tmpl_path = download_file(st_tmpl_url, work_dir / st_tmpl_name, timeout=timeout)
                    if st_tmpl_path.exists():
                        st_obj.createFromTemplate(str(st_tmpl_path))
                created_setups.append((st_idx, st_obj))

            setup = created_setups[0][1]
        else:
            setup_plan = task.get("setup_plan", {}) or {}
            process_kind = str(setup_plan.get("process", "milling")).lower()
            is_turning = process_kind in ("turning", "turn_mill")

            op_type = (
                adsk.cam.OperationTypes.TurningOperation
                if is_turning
                else adsk.cam.OperationTypes.MillingOperation
            )
            setup_input = cam.setups.createInput(op_type)
            setup_input.name = f"OP{setup_index}_{'TURN' if is_turning else 'MILL'}_{task.get('part_name', 'PART')}"
            try:  # the part body is the model (fixtures stay fixtures)
                setup_input.models = _all_bodies(root)
            except Exception as exc:
                _DIAG.append(f"setup models niet gezet: {exc}")
            if fixture_bodies.count > 0:
                setup_input.fixtureEnabled = True
                setup_input.fixtures = fixture_bodies
            setup = cam.setups.add(setup_input)

            # Apply relative stock allowances from SetupPlan (Fusion internal units = cm!)
            stock_cfg = setup_plan.get("stock_allowance_mm", {}) or {}
            params = setup.parameters
            if is_turning:
                if params.itemByName("job_stockMode"):
                    params.itemByName("job_stockMode").expression = "'relativecylinder'"
                if params.itemByName("job_stockOffsetRadial"):
                    rad_mm = float(stock_cfg.get("radial_mm", stock_cfg.get("x_each_side", 2.0)))
                    params.itemByName("job_stockOffsetRadial").expression = f"{rad_mm} mm"
                if params.itemByName("job_stockOffsetFront"):
                    front_mm = float(stock_cfg.get("z_front_mm", stock_cfg.get("z_top", 1.0)))
                    params.itemByName("job_stockOffsetFront").expression = f"{front_mm} mm"
                if params.itemByName("job_stockOffsetBack"):
                    back_mm = float(stock_cfg.get("chuck_grip_mm", stock_cfg.get("z_bottom", 25.0)))
                    params.itemByName("job_stockOffsetBack").expression = f"{back_mm} mm"
            else:
                _set_first(params, "job_stockMode", ["'default'"])
                _set_fusion_param_expr(params, "job_stockOffsetSides", f"{float(stock_cfg.get('x_each_side', 1.0))} mm")
                _set_fusion_param_expr(params, "job_stockOffsetTop", f"{float(stock_cfg.get('z_top', 1.0))} mm")
                _set_fusion_param_expr(params, "job_stockOffsetBottom", f"{float(stock_cfg.get('z_bottom', 2.0))} mm")

            # v6.1: work coordinate system = the PartSpec datum (model origin: X/Y lower-left, Z0 finished top face)
            if task.get("wcs"):
                _set_first(params, "wcs_origin_mode", ["'modelOrigin'", "'model origin'", "'origin'"])
                _set_first(params, "wcs_orientation_mode", ["'modelOrientation'", "'model orientation'", "'model'"])

            # 5. Apply v5.5 7-Step SOP operations OR .f3dhsm-template
            if task.get("mode") == "sop_7step" and isinstance(task.get("fusion_sop_operations"), list):
                built_sop_names = execute_sop_operations(setup, task["fusion_sop_operations"], warnings,
                                                         bodies=_all_bodies(root), part=task.get("part") or {})
                logger.info("v5.5 7-Step SOP built %d operations: %s", len(built_sop_names), built_sop_names)
            elif local_template and local_template.exists():
                setup.createFromTemplate(str(local_template))
            else:
                warnings.append(
                    "Geen .f3dhsm-template gekoppeld; lege CAM-setup met stock/opspanning opgeslagen in .f3d."
                )
            created_setups.append((setup_index, setup))

            # 5b. v4.5 Multi-Process chaining: add Op 2 MillingOperation with 'fromPrecedingSetup' stock
            if is_turning and bool(setup_plan.get("followup_milling")):
                mill_input = cam.setups.createInput(adsk.cam.OperationTypes.MillingOperation)
                mill_input.name = f"OP{setup_index + 1}_MILL_{task.get('part_name', 'PART')}"
                mill_setup = cam.setups.add(mill_input)
                m_params = mill_setup.parameters
                if m_params.itemByName("job_stockMode"):
                    _set_first(m_params, "job_stockMode", ["'previoussetup'"])
                if m_params.itemByName("job_continueRestMachining"):
                    m_params.itemByName("job_continueRestMachining").expression = "true"
                created_setups.append((setup_index + 1, mill_setup))

        # 6. Generate toolpaths synchronously & extract per-setup cycle times + holder collisions
        estimated_cycle_sec: Optional[float] = None
        any_ops = any(st.allOperations.count > 0 for _, st in created_setups)
        if any_ops:
            _REPORTER.setups = created_setups
            _REPORTER.send("Freesbanen berekenen", "Fusion berekent de freesbanen")
            if not wait_for_generation(cam.generateAllToolpaths(False), GENERATION_TIMEOUT_S):
                warnings.append("Toolpath-generatie gestopt (geen voortgang of te lang - open Fusion-dialoog?); "
                                "bewerkingen zonder geldige toolpath staan niet in de NC.")
            total_sec = 0.0
            for st_idx, st_obj in created_setups:
                all_collisions.extend(extract_holder_collisions_from_setup(st_obj, st_idx))
                if st_obj.allOperations.count > 0:
                    try:
                        machining_time = cam.getMachiningTime(st_obj, 100, 100, 100)
                        st_sec = float(machining_time.machiningTime)
                        setup_cycle_times[str(st_idx)] = round(st_sec, 2)
                        total_sec += st_sec
                    except Exception as exc:
                        warnings.append(f"Kon machinetijd niet uitlezen voor Op {st_idx}: {exc}")
            if total_sec > 0:
                estimated_cycle_sec = round(total_sec, 2)
            # v6.1: an operation whose toolpath is not (or no longer) valid is silently skipped by the
            # post, so regenerate those one by one before anything is reported or posted
            _REPORTER.send("Controleren", "Ongeldige freesbanen opnieuw, lege afschuinbanen herproberen")
            _regenerate_invalid_toolpaths(cam, created_setups)
            # v6.1: a 2D chamfer that came out empty: other chain side, then no leads (rims ending at a wall)
            _retry_empty_chamfers(cam, created_setups)
            # v6.1: per-operation status in the report (what generated, what Fusion complained about)
            for _, st_obj in created_setups:
                for i in range(st_obj.allOperations.count):
                    op = st_obj.allOperations.item(i)
                    state = _op_state(op)
                    msg = str(getattr(op, "error", "") or getattr(op, "warning", "") or "").strip()
                    logger.info("op %s: %s %s", op.name, state, msg)
                    if state != "ok":
                        warnings.append(f"{op.name}: {state} {msg}"[:300])
                    # v6.2: an operation without a valid toolpath (or one whose generation never finished) makes
                    # postProcess fail for the whole setup ("Initialization fails") - suppress it; the NC
                    # completeness check then reports it as missing from the program
                    try:
                        unfinished = not (op.hasToolpath and op.isToolpathValid)
                    except Exception:
                        unfinished = False
                    if unfinished and not getattr(op, "isSuppressed", False):
                        try:
                            op.isSuppressed = True
                            warnings.append(f"{op.name}: geen geldige freesbaan - onderdrukt, staat niet in de NC")
                        except Exception as exc:
                            logger.info("op %s onderdrukken mislukt: %s", op.name, exc)
        warnings.extend(f"diagnose: {d}" for d in dict.fromkeys(_DIAG))
        for d in dict.fromkeys(_DIAG):
            logger.info("diag: %s", d)
        for d in dict.fromkeys(_TRACE):
            logger.info("trace: %s", d)

        _REPORTER.send("Postprocessor", "Heidenhain-postprocessor (heidenhain.cps)")
        # 7. Post-process NC file ONLY if allowed (85%-Handoff Guard: never blind-post 5-ax / ERROR collisions!)
        out_nc_path: Optional[Path] = None
        has_collision_err = any(c.get("severity") == "ERROR" for c in all_collisions)
        block_auto_nc = bool(task.get("requires_cam_human_review")) or has_collision_err
        if block_auto_nc:
            warnings.append(
                "85%-Handoff veiligheidsgate: directe NC-export geblokkeerd wegens 5-assige review of houder-botsing. "
                "Simuleer en post-proces handmatig vanuit het .f3d bestand."
            )
        elif setup.allOperations.count > 0:
            dialect = task.get("machine_profile", {}).get("dialect", "heidenhain_klartext")
            ext = task.get("machine_profile", {}).get("file_extension", ".h")
            post_map = config.get("post_processors", {})
            post_file = post_map.get(dialect, "heidenhain.cps")
            post_config_path = _resolve_post_path(cam, post_file, config.get("custom_post_dir", ""))

            if Path(post_config_path).exists():
                nc_program_name = f"cam_op{setup_index}_fusion"
                post_input = adsk.cam.PostProcessInput.create(
                    nc_program_name,
                    post_config_path,
                    str(work_dir),
                    adsk.cam.PostOutputUnitOptions.MillimetersOutput,
                )
                post_input.isOpenInEditor = False
                cam.postProcess(setup, post_input)
                # Locate produced NC file (Fusion may append .h / .nc / .tap)
                candidates = [
                    p for p in work_dir.iterdir()
                    if p.is_file() and p.stem == nc_program_name
                ]
                if candidates:
                    out_nc_path = candidates[0]
                    if out_nc_path.suffix.lower() != ext.lower():
                        renamed = work_dir / f"{nc_program_name}{ext}"
                        out_nc_path.rename(renamed)
                        out_nc_path = renamed
                    # v6.1: every operation with a toolpath must be in the program - never ship a partial NC silently
                    missing = nc_missing_operations(out_nc_path.read_text(encoding="utf-8", errors="replace"),
                                                    _posted_op_names(setup))
                    for name in missing:
                        logger.warning("op %s ontbreekt in de NC", name)
                    if missing:
                        warnings.append(
                            "NC ONVOLLEDIG: deze bewerkingen staan niet in het NC-programma: " + ", ".join(missing)
                            + ". Niet op de machine gebruiken; post handmatig vanuit het .f3d na controle.")
                else:
                    warnings.append(f"Post-processor '{post_file}' leverde geen NC-bestand op.")
            else:
                warnings.append(f"Post-processor niet gevonden: {post_config_path}")

        # 8. Export editable .f3d archive
        f3d_name = "cam_multisetup.f3d" if (isinstance(multi_setups, list) and len(multi_setups) > 1) else f"cam_op{setup_index}_fusion.f3d"
        out_f3d_path = work_dir / f3d_name
        export_mgr = design.exportManager
        f3d_opts = export_mgr.createFusionArchiveExportOptions(str(out_f3d_path))
        export_mgr.execute(f3d_opts)

        # 9. Upload artifacts + collisions + per-setup cycle times back to FastAPI
        _REPORTER.send("Uploaden", ".f3d en NC-programma naar de server")
        upload_task_completion(
            base_url=base_url,
            task_id=task_id,
            f3d_path=out_f3d_path,
            nc_path=out_nc_path,
            estimated_cycle_sec=estimated_cycle_sec,
            warnings=warnings,
            holder_collisions=all_collisions,
            setup_cycle_times=setup_cycle_times,
            timeout=60.0,
        )
    finally:
        if doc is not None:
            try:
                doc.close(False)
            except Exception as close_exc:
                logger.warning("Failed closing temporary Fusion doc: %s", close_exc)
        shutil.rmtree(work_dir, ignore_errors=True)
