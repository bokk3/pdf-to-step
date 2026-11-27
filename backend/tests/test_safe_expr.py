"""v2.5: whitelist-only AST evaluator for template formulas (SPEC_V2_5 §1.3). Never eval / exec."""

from __future__ import annotations

import math

import pytest

from app.services.safe_expr import ExprError, evaluate, validate


@pytest.mark.parametrize("expr,expected", [
    ("outer_size / 2.0", 60.0),
    ("min(a, b) + max(a, b) * 2", 3 + 4 * 2),
    ("round(sqrt(2) * 100, 2)", 141.42),
    ("sin(pi / 2) + cos(0)", 2.0),
    ("2 ** 10", 1024),
    ("a if a > b else b", 4),
    ("null if fit == 'NONE' else fit", None),
    ("'Flens_BC' + str(int(85.0)) + '_' + str(6) + 'x'", "Flens_BC85_6x"),
    ("fit in ['H7', 'H8']", False),
    ("1 < a < 5", True),
    ("not (a > b) and a != 0", True),
    ("[a, b, a * b]", [3, 4, 12]),
    ("{'diameter': a * 2, 'depth': 1.5}", {"diameter": 6, "depth": 1.5}),
    ("atan2(1, 1) * 4", math.pi),
    ("abs(-3) + floor(2.7) + ceil(2.1)", 8),
])
def test_allowed_expressions(expr, expected):
    names = {"outer_size": 120.0, "a": 3, "b": 4, "fit": "NONE"}
    got = evaluate(expr, names)
    assert got == (pytest.approx(expected) if isinstance(expected, float) else expected)


@pytest.mark.parametrize("expr", [
    "__import__('os').system('echo pwned')",
    "().__class__.__bases__[0].__subclasses__()",
    "a.__class__",
    "eval('1+1')",
    "exec('x=1')",
    "open('C:/Windows/win.ini').read()",
    "(lambda: 1)()",
    "[x for x in range(10**9)]",
    "{x: 1 for x in [1]}",
    "globals()",
    "getattr(a, 'real')",
    "a[0]",
    "f'{a}'",
    "(y := 3)",
    "min(*[1, 2])",
    "round(a, ndigits=2)",
    "_secret",
    "'x' * 10**9",
    "9 ** 9 ** 9",
    "10 ** 100",
    "1 / 0",
    "sqrt(-1)",
    "import os",
    "a; b",
    "'a' + 1",
])
def test_rejected_expressions(expr):
    with pytest.raises(ExprError):
        evaluate(expr, {"a": 3, "b": 4})


def test_limits_and_static_validation():
    with pytest.raises(ExprError, match="te lang"):
        evaluate("1+" * 1500 + "1")
    with pytest.raises(ExprError, match="te complex"):
        evaluate("+".join(["a"] * 300), {"a": 1})
    with pytest.raises(ExprError, match="te lang"):
        evaluate("s + s", {"s": "x" * 400})
    validate("bolt_circle_dia > center_bore_dia + 6", {"bolt_circle_dia", "center_bore_dia"})
    with pytest.raises(ExprError, match="onbekende naam"):
        validate("unknown_param * 2", {"a"})
    with pytest.raises(ExprError):
        validate("a.real", {"a"})


def test_no_eval_or_exec_in_the_module():
    import ast as _ast
    import inspect

    import app.services.safe_expr as mod

    tree = _ast.parse(inspect.getsource(mod))
    calls = {n.func.id for n in _ast.walk(tree) if isinstance(n, _ast.Call) and isinstance(n.func, _ast.Name)}
    assert not {"eval", "exec", "compile", "__import__"} & calls
