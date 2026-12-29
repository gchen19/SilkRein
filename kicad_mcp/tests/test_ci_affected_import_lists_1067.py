"""#1067 — a test that imports a changed module is selected wherever in the import's
list of names that module stands.

``from silkrein.route.autorouter import engines, hybrid`` counted as a test of
``engines`` only, so a pull request that changed ``hybrid.py`` alone did not run it.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_GITHUB = _REPO / ".github"


def _load(name: str):
    if str(_GITHUB) not in sys.path:
        sys.path.insert(0, str(_GITHUB))
    spec = importlib.util.spec_from_file_location(f"_{name}_1067", _GITHUB / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sel():
    if not (_GITHUB / "ci_affected.py").exists():
        pytest.skip("this checkout has no .github/ci_affected.py")
    return _load("ci_affected")


@pytest.mark.parametrize("statement", [
    "from silkrein.route.autorouter import hybrid",
    "from silkrein.route.autorouter import engines, hybrid",
    "from silkrein.route.autorouter import engines, hybrid as h, krt",
    "    from silkrein.route.autorouter import engines, hybrid",
    "from silkrein.route.autorouter import (engines, hybrid)",
    "from silkrein.route.autorouter import (\n    engines,\n    hybrid,\n)",
    "from silkrein.route.autorouter import (  # the arms (all)\n    engines,  # a\n    hybrid,\n)",
    "from silkrein.route.autorouter import engines, \\\n    hybrid",
    "from kicad_mcp.autorouter import engines, hybrid",
])
def test_the_module_is_found_anywhere_in_the_list(sel, statement):
    needles, _ = sel._module_needles(
        "packages/silkrein-route/src/silkrein/route/autorouter/hybrid.py")
    assert any(sel._has(f"import os\n{statement}\nx = 1\n", n) for n in needles)


@pytest.mark.parametrize("text", [
    "from silkrein.route.autorouter import engines\nhybrid = 1\n",
    "from silkrein.route.autorouter import engines, hybrid_plan\n",
    "from silkrein.route.autorouter import (\n    engines,\n)\nhybrid = 1\n",
    "from silkrein.route.autorouter import (\n    engines,  # before hybrid\n)\n",
    "from silkrein.route.other import engines, hybrid\n",
])
def test_a_name_outside_the_list_does_not_count(sel, text):
    assert not sel._has(text, sel._From("autorouter import hybrid"))


def test_a_list_that_is_never_closed_costs_no_time(sel):
    """Each comment once multiplied the time by ten; 40 of them would never end."""
    text = "hybrid = 1\nfrom autorouter import (\n" + "    a,  # a note on a\n" * 40
    assert not sel._has(text, sel._From("autorouter import hybrid"))


@pytest.mark.parametrize("changed,test", [
    ("packages/silkrein-core/src/silkrein/core/zone_ids.py", "tests/test_zone_ids_661.py"),
    ("packages/silkrein-route/src/silkrein/route/autorouter/hybrid.py",
     "tests/test_hybrid_routers_3389.py"),
    ("packages/silkrein-firmware/src/silkrein/firmware/firmware/shared_pads.py",
     "tests/test_shared_pad_pin_map_505.py"),
])
def test_a_change_selects_the_test_that_names_it_second(sel, monkeypatch, capsys, changed, test):
    assert (_REPO / changed).is_file()
    monkeypatch.setattr(sel, "changed_files", lambda base, head: [changed])
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    assert test in capsys.readouterr().out.split()


def test_every_direct_import_in_the_suite_is_seen(sel):
    """The needles against a second reading of the same imports: the syntax trees that
    ``ci_pinned.ReachGraph`` parses. Every product module a test file imports by name
    must be found in that file's text."""
    graph = _load("ci_pinned").ReachGraph(_REPO)
    tree = _load("product_tree")
    needles, missed, seen = {}, [], 0
    for name, path in graph.modules().items():
        if not (name.startswith("tests.test_") and name.count(".") == 1):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for dep in graph.deps(name):
            module = graph.modules()[dep].relative_to(_REPO).as_posix()
            if not tree.is_product_path(module):
                continue
            if module not in needles:
                needles[module] = sel._module_needles(module)[0]
            seen += 1
            if not any(sel._has(text, n) for n in needles[module]):
                missed.append(f"{path.name} imports {module}")
    assert seen > 3000, f"only {seen} imports read: the graph is not seeing the suite"
    assert missed == []
