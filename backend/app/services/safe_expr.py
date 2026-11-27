"""Whitelist-only expression evaluator for parametric templates (SPEC_V2_5_SELFLEARNING_TEMPLATES.md §1.3).

The expression is parsed with ``ast.parse(mode="eval")`` and walked node by node; only the node types below are
interpreted, everything else (attribute access, subscripts, lambdas, comprehensions, imports, f-strings, starred
arguments, keyword arguments, walrus, ...) is rejected before anything runs. ``eval`` / ``exec`` / ``compile`` are
never called. Resource limits: expression length, AST size, exponent size, number magnitude, string and list length.

Supported: numbers, strings, True / False / None (alias ``null``), names of template parameters, ``pi`` / ``e``,
+ - * / // % ** (numeric; ``+`` also joins strings), unary - + not, and / or, comparisons (incl. chained and ``in``
against list / tuple literals), ``a if cond else b``, list / tuple / dict literals (constant string keys) and the
functions min max round abs sin cos tan asin acos atan atan2 sqrt radians degrees floor ceil int float str bool.
"""

from __future__ import annotations

import ast
import math
import operator
from typing import Any

MAX_EXPR_CHARS = 2000
MAX_NODES = 400
MAX_EXPONENT = 64
MAX_ABS = 1e12
MAX_STR = 512
MAX_SEQ = 1000


class ExprError(ValueError):
    """Rejected or failing expression (message is safe to show to the operator)."""


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check(v: Any) -> Any:
    if _num(v):
        if isinstance(v, float) and not math.isfinite(v):
            raise ExprError("resultaat is geen eindig getal")
        if abs(v) > MAX_ABS:
            raise ExprError("getal te groot")
    elif isinstance(v, str) and len(v) > MAX_STR:
        raise ExprError("tekst te lang")
    elif isinstance(v, (list, tuple)) and len(v) > MAX_SEQ:
        raise ExprError("lijst te lang")
    return v


def _round(x, n=0):
    if not _num(x) or not isinstance(n, int) or isinstance(n, bool) or not 0 <= n <= 12:
        raise ExprError("round(x, n) verwacht een getal en 0 <= n <= 12")
    return round(x, n) if n else round(x)


def _str(x):
    if not isinstance(x, (str, int, float, bool)) and x is not None:
        raise ExprError("str() alleen voor getallen en tekst")
    return str(int(x)) if isinstance(x, float) and x.is_integer() and abs(x) < 1e15 else str(x)


def _int(x):
    if isinstance(x, str):
        raise ExprError("int() alleen voor getallen")
    return int(x)


def _float(x):
    if isinstance(x, str):
        raise ExprError("float() alleen voor getallen")
    return float(x)


def _numeric(fn):
    def wrapped(*args):
        if not args or not all(_num(a) for a in args):
            raise ExprError(f"{fn.__name__}() verwacht getallen")
        try:
            return fn(*args)
        except (ValueError, OverflowError) as exc:
            raise ExprError(f"{fn.__name__}(): {exc}") from exc

    wrapped.__name__ = fn.__name__
    return wrapped


def _minmax(fn):
    def wrapped(*args):
        vals = args[0] if len(args) == 1 and isinstance(args[0], (list, tuple)) else args
        if not vals or not all(_num(a) for a in vals):
            raise ExprError(f"{fn.__name__}() verwacht getallen")
        return fn(vals)

    wrapped.__name__ = fn.__name__
    return wrapped


FUNCTIONS = {
    "min": _minmax(min), "max": _minmax(max), "round": _round, "abs": _numeric(abs),
    "sin": _numeric(math.sin), "cos": _numeric(math.cos), "tan": _numeric(math.tan),
    "asin": _numeric(math.asin), "acos": _numeric(math.acos), "atan": _numeric(math.atan),
    "atan2": _numeric(math.atan2), "sqrt": _numeric(math.sqrt), "radians": _numeric(math.radians),
    "degrees": _numeric(math.degrees), "floor": _numeric(math.floor), "ceil": _numeric(math.ceil),
    "int": _int, "float": _float, "str": _str, "bool": bool,
}
CONSTANTS = {"pi": math.pi, "e": math.e, "null": None, "true": True, "false": False}

BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
          ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
CMPOPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
          ast.Gt: operator.gt, ast.GtE: operator.ge}


def _parse(expr: str) -> ast.Expression:
    if not isinstance(expr, str):
        raise ExprError("expressie moet tekst zijn")
    if len(expr) > MAX_EXPR_CHARS:
        raise ExprError("expressie te lang")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"syntaxfout: {exc.msg}") from exc
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise ExprError("expressie te complex")
    return tree


def evaluate(expr: str, names: dict[str, Any] | None = None) -> Any:
    """Evaluate one expression against ``names`` (template parameters). Raises ExprError on anything else."""
    return _Eval(names or {}).run(_parse(expr).body)


def validate(expr: str, names: set[str]) -> None:
    """Static check: only allowed syntax and known names (no evaluation)."""
    tree = _parse(expr)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id not in names and node.id not in CONSTANTS \
                and node.id not in FUNCTIONS and node.id not in ("True", "False", "None"):
            raise ExprError(f"onbekende naam '{node.id}'")
    _Eval({n: 1 for n in names}, dry=True).shape(tree.body)


class _Eval:
    def __init__(self, names: dict[str, Any], dry: bool = False):
        self.names = names
        self.dry = dry

    def shape(self, node: ast.AST) -> None:
        """Syntax whitelist without evaluating (used by validate)."""
        allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Constant,
                   ast.Name, ast.Call, ast.List, ast.Tuple, ast.Dict, ast.Load, ast.operator, ast.unaryop, ast.boolop,
                   ast.cmpop)
        for n in ast.walk(node):
            if not isinstance(n, allowed):
                raise ExprError(f"niet toegestaan: {type(n).__name__}")
            if isinstance(n, ast.Call) and (not isinstance(n.func, ast.Name) or n.func.id not in FUNCTIONS
                                            or n.keywords):
                raise ExprError("alleen toegestane functies, zonder trefwoordargumenten")

    def run(self, node: ast.AST) -> Any:
        m = getattr(self, f"_{type(node).__name__}", None)
        if m is None:
            raise ExprError(f"niet toegestaan: {type(node).__name__}")
        return _check(m(node))

    def _Constant(self, n: ast.Constant):
        if n.value is None or isinstance(n.value, (bool, int, float, str)):
            return n.value
        raise ExprError("constante niet toegestaan")

    def _Name(self, n: ast.Name):
        if n.id.startswith("_"):
            raise ExprError("namen met '_' aan het begin zijn niet toegestaan")
        if n.id in self.names:
            return self.names[n.id]
        if n.id in CONSTANTS:
            return CONSTANTS[n.id]
        if n.id in ("True", "False", "None"):
            return {"True": True, "False": False, "None": None}[n.id]
        raise ExprError(f"onbekende naam '{n.id}'")

    def _BinOp(self, n: ast.BinOp):
        op = BINOPS.get(type(n.op))
        if op is None:
            raise ExprError("operator niet toegestaan")
        a, b = self.run(n.left), self.run(n.right)
        if isinstance(n.op, ast.Add) and isinstance(a, str) and isinstance(b, str):
            if len(a) + len(b) > MAX_STR:
                raise ExprError("tekst te lang")
            return a + b
        if not (_num(a) and _num(b)):
            raise ExprError("rekenen alleen met getallen (tekst: alleen + tussen teksten)")
        if isinstance(n.op, ast.Pow) and (abs(b) > MAX_EXPONENT or abs(a) > MAX_ABS):
            raise ExprError("exponent te groot")
        try:
            return op(a, b)
        except ZeroDivisionError as exc:
            raise ExprError("deling door nul") from exc
        except OverflowError as exc:
            raise ExprError("getal te groot") from exc

    def _UnaryOp(self, n: ast.UnaryOp):
        v = self.run(n.operand)
        if isinstance(n.op, ast.Not):
            return not v
        if not _num(v):
            raise ExprError("+/- alleen voor getallen")
        if isinstance(n.op, ast.USub):
            return -v
        if isinstance(n.op, ast.UAdd):
            return +v
        raise ExprError("operator niet toegestaan")

    def _BoolOp(self, n: ast.BoolOp):
        if isinstance(n.op, ast.And):
            v: Any = True
            for x in n.values:
                v = self.run(x)
                if not v:
                    return v
            return v
        v = False
        for x in n.values:
            v = self.run(x)
            if v:
                return v
        return v

    def _Compare(self, n: ast.Compare):
        left = self.run(n.left)
        for op, rnode in zip(n.ops, n.comparators):
            right = self.run(rnode)
            if isinstance(op, (ast.In, ast.NotIn)):
                if not isinstance(right, (list, tuple, str)):
                    raise ExprError("'in' alleen met een lijst of tekst")
                ok = left in right
                ok = ok if isinstance(op, ast.In) else not ok
            else:
                f = CMPOPS.get(type(op))
                if f is None:
                    raise ExprError("vergelijking niet toegestaan")
                try:
                    ok = f(left, right)
                except TypeError as exc:
                    raise ExprError("onvergelijkbare waarden") from exc
            if not ok:
                return False
            left = right
        return True

    def _IfExp(self, n: ast.IfExp):
        return self.run(n.body) if self.run(n.test) else self.run(n.orelse)

    def _Call(self, n: ast.Call):
        if not isinstance(n.func, ast.Name) or n.func.id not in FUNCTIONS:
            raise ExprError("alleen min, max, round, abs, sin, cos, tan, sqrt, ... zijn toegestaan")
        if n.keywords or any(isinstance(a, ast.Starred) for a in n.args):
            raise ExprError("trefwoord- en *-argumenten zijn niet toegestaan")
        args = [self.run(a) for a in n.args]
        try:
            return FUNCTIONS[n.func.id](*args)
        except ExprError:
            raise
        except (TypeError, ValueError, OverflowError) as exc:
            raise ExprError(f"{n.func.id}(): {exc}") from exc

    def _List(self, n: ast.List):
        if len(n.elts) > MAX_SEQ:
            raise ExprError("lijst te lang")
        return [self.run(e) for e in n.elts]

    def _Tuple(self, n: ast.Tuple):
        return [self.run(e) for e in n.elts]

    def _Dict(self, n: ast.Dict):
        out = {}
        for k, v in zip(n.keys, n.values):
            if not isinstance(k, ast.Constant) or not isinstance(k.value, str):
                raise ExprError("dict-sleutels moeten vaste teksten zijn")
            out[k.value] = self.run(v)
        return out
