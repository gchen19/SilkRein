"""#1023 — every run that switches KRT's net rescue off switches the plan of all nets off.

KRT 0.25.1+ asks its boxed-in rescue (finer grid, narrower sizes) from the plan of all
nets, before the main pass and whatever ``KICAD_NET_RESCUE`` says. A run that needs "no
trace below the board's rules" therefore needs both switches. The 0.25.2 series has no
patch that makes the first switch cover the second, so each caller holds both.
"""
from __future__ import annotations

import ast
from pathlib import Path

import silkrein.route as route
from silkrein.route.autorouter.engines import KRT_FALLBACK_ENV
from silkrein.route.autorouter.pour_confirm import CONFIRM_ENV

OFF = {"KICAD_NET_RESCUE": "0", "KICAD_PLAN_TOGETHER": "0"}


def test_the_pour_confirmation_runs_with_neither():
    assert OFF.items() <= CONFIRM_ENV.items()


def test_the_fallback_run_runs_with_neither():
    assert OFF.items() <= KRT_FALLBACK_ENV.items()


def _rescue_off_sites() -> list[tuple[str, int, set[str]]]:
    """Each dict literal or ``dict(...)`` call in the package that sets the rescue to
    ``"0"``, with the names it sets to a constant."""
    found = []
    for path in sorted(Path(route.__file__).parent.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Dict):
                pairs = {k.value: v.value for k, v in zip(node.keys, node.values, strict=True)
                         if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)}
            elif isinstance(node, ast.Call):
                pairs = {k.arg: k.value.value for k in node.keywords
                         if k.arg and isinstance(k.value, ast.Constant)}
            else:
                continue
            if pairs.get("KICAD_NET_RESCUE") == "0":
                found.append((path.name, node.lineno, set(pairs)))
    return found


def test_no_caller_in_the_package_switches_the_rescue_off_alone():
    sites = _rescue_off_sites()
    assert {name for name, _l, _k in sites} >= {
        "pour_confirm.py", "engines.py", "routability_diagnose.py"}, sites
    alone = [(n, line) for n, line, keys in sites if "KICAD_PLAN_TOGETHER" not in keys]
    assert alone == []
