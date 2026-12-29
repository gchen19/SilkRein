"""#1023 — every run that switches KRT's net rescue off switches the plan of all nets off.

KRT 0.25.1+ asks its boxed-in rescue (finer grid, narrower sizes) from the plan of all
nets, before the main pass and whatever ``KICAD_NET_RESCUE`` says. A run that needs "no
trace below the board's rules" therefore needs both switches. The 0.25.2 series has no
patch that makes the first switch cover the second, so each caller holds both.
"""
from __future__ import annotations

import ast

from silkrein.route.autorouter.engines import KRT_FALLBACK_ENV
from silkrein.route.autorouter.pour_confirm import CONFIRM_ENV

from tests.util.product_tree import product_files

OFF = {"KICAD_NET_RESCUE": "0", "KICAD_PLAN_TOGETHER": "0"}


def test_the_pour_confirmation_runs_with_neither():
    assert OFF.items() <= CONFIRM_ENV.items()


def test_the_fallback_run_runs_with_neither():
    assert OFF.items() <= KRT_FALLBACK_ENV.items()


def _sets(node: ast.AST) -> dict:
    """The names ``node`` sets to a constant: a dict literal, a call's keywords, or
    ``env["NAME"] = "0"``."""
    if isinstance(node, ast.Dict):
        return {k.value: v.value for k, v in zip(node.keys, node.values, strict=True)
                if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
    if isinstance(node, ast.Call):
        return {k.arg: k.value.value for k in node.keywords
                if k.arg and isinstance(k.value, ast.Constant)}
    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
        return {t.slice.value: node.value.value for t in node.targets
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant)}
    return {}


def _rescue_off_sites(files=None) -> list[tuple[str, int, set[str]]]:
    """Each place in the product tree that sets the rescue to ``"0"``, with the names
    set to ``"0"`` there. An item assignment counts with the others of its function."""
    found = []
    for path in files or sorted(product_files().values()):
        tree = ast.parse(path.read_text())
        scopes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.Module)]
        for node in ast.walk(tree):
            pairs = _sets(node)
            if pairs.get("KICAD_NET_RESCUE") != "0":
                continue
            keys = {k for k, v in pairs.items() if v == "0"}
            if isinstance(node, ast.Assign):        # its neighbours in the same function
                inner = min((s for s in scopes if node in ast.walk(s)),
                            key=lambda s: sum(1 for _ in ast.walk(s)))
                keys |= {k for n in ast.walk(inner) if isinstance(n, ast.Assign)
                         for k, v in _sets(n).items() if v == "0"}
            found.append((path.name, node.lineno, keys))
    return found


def test_the_scan_sees_each_way_to_switch_the_rescue_off(tmp_path):
    sample = tmp_path / "a.py"
    sample.write_text(
        'A = {"KICAD_NET_RESCUE": "0"}\n'
        'def f(env):\n    env["KICAD_NET_RESCUE"] = "0"\n'
        'def g(env):\n    env["KICAD_NET_RESCUE"] = "0"\n    env["KICAD_PLAN_TOGETHER"] = "0"\n'
        'B = dict(X, KICAD_NET_RESCUE="0", KICAD_PLAN_TOGETHER="0")\n'
        'C = {"KICAD_NET_RESCUE": "0", "KICAD_PLAN_TOGETHER": "1"}\n')
    alone = [line for _n, line, keys in _rescue_off_sites([sample])
             if "KICAD_PLAN_TOGETHER" not in keys]
    assert alone == [1, 3, 8]          # 8: the plan is named, and left on


def test_no_caller_in_any_package_switches_the_rescue_off_alone():
    sites = _rescue_off_sites()
    assert {name for name, _l, _k in sites} >= {
        "pour_confirm.py", "engines.py", "routability_diagnose.py"}, sites
    alone = [(n, line) for n, line, keys in sites if "KICAD_PLAN_TOGETHER" not in keys]
    assert alone == []
