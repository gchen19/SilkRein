"""#1311 — a change to any module the composer draws with selects the composer's tests.

#1230 changed ``block_sheets/at_pins.py`` and its CI never ran
``tests/test_block_sheets_719.py``: the selector maps a module to the tests that
import it, and that file reaches most of ``block_sheets`` only through
``compose_sheets -> project -> passes -> …``. 21 of 33 modules were missed, and
87 of the 95 modules of ``rule_layout``, which draws each block.

The packages are walked on disk, so a module added tomorrow is held here too.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from tests.util.product_tree import product_files

_REPO = Path(__file__).resolve().parents[2]
_MAIN = "tests/test_block_sheets_719.py"


@pytest.fixture(scope="module")
def sel():
    path = _REPO / ".github" / "ci_affected.py"
    spec = importlib.util.spec_from_file_location("_ci_affected_under_test_1311", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _modules(package: str) -> list[str]:
    """Repo-relative path of every module of ``package``, as git prints it."""
    files = product_files(f"authoring/{package}").values()
    return sorted(p.relative_to(_REPO).as_posix() for p in files)


@pytest.mark.parametrize("package,entry", [("block_sheets", "project.py"),
                                           ("rule_layout", "entry.py")])
def test_every_module_selects_the_composers_tests(sel, package, entry):
    modules = _modules(package)
    # an empty walk (the package moved) must not pass for a covered one
    assert any(m.endswith(f"/{package}/{entry}") for m in modules)
    assert [m for m in modules if _MAIN not in sel.composer_gates([m])] == []


def test_a_module_that_does_not_exist_yet_is_covered(sel):
    """New modules, and a deleted one: the rule is the directory, not a list."""
    new = str(Path(_modules("block_sheets")[0]).with_name("written_tomorrow.py"))
    assert _MAIN in sel.composer_gates([new])


def test_the_selection_of_the_1230_diff_holds_the_missed_file(sel, monkeypatch, capsys):
    """The whole selector, with the cost deferral on, as CI runs it."""
    (changed,) = [m for m in _modules("block_sheets") if m.endswith("/at_pins.py")]
    monkeypatch.delenv("CI_AFFECTED_NO_DEFER", raising=False)
    monkeypatch.setattr(sel, "changed_files", lambda base, head: [changed])
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    chosen = capsys.readouterr().out.split()
    assert _MAIN in chosen
    assert "tests/test_capacitor_at_tied_pins_1219.py" in chosen    # by its import, as before


@pytest.mark.parametrize("changed", [
    "packages/silkrein-schematic/src/silkrein/schematic/authoring/sch/hierarchy.py",
    "packages/silkrein-layout/src/silkrein/layout/authoring/pcb/default_placer.py",
    "packages/silkrein/src/silkrein/server/server.py",
    "kicad_mcp/tests/_two_sheets_719.py",
    "docs/agent_claims.md",
])
def test_a_change_elsewhere_adds_nothing(sel, changed):
    assert (_REPO / changed).is_file()
    assert sel.composer_gates([changed]) == set()


def test_only_the_tests_that_call_the_composer_are_added(sel):
    """A handful, each of which names the composer: not the forty files of the rule layout."""
    chosen = sel.composer_gates(_modules("rule_layout"))
    assert 1 < len(chosen) < 20
    for rel in chosen:
        text = (_REPO / "kicad_mcp" / rel).read_text(encoding="utf-8")
        assert "compose_sheets" in text, rel
