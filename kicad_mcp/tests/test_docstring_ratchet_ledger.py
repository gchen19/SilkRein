"""SR-2196 — the docstring ratchet holds on this tree, and each of its rules bites.

The client truncates tool descriptions at 2048 characters; the ratchet in
``.github/docstring_ratchet.py`` freezes today's over-budget tools and lets
the list only shrink. CI runs the script; this test runs the same check
in-process so a PR sees it before pushing, and pins the rules on a fake
surface so the ledger cannot drift into a no-op.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "docstring_ratchet.py"
_spec = importlib.util.spec_from_file_location("docstring_ratchet", _SCRIPT)
ratchet = importlib.util.module_from_spec(_spec)
sys.modules["docstring_ratchet"] = ratchet
_spec.loader.exec_module(ratchet)

W = ratchet.WARNING
B = ratchet.BUDGET


#: A ledgered tool that also carries a late warning. The live debt list is empty since
#: #874, so the rules about it are pinned on this one entry.
DEBTOR, LATE = "autoroute", B + 500


@pytest.fixture(autouse=True)
def _one_debtor(monkeypatch, request):
    if request.function is not test_the_ratchet_holds_on_this_tree:
        monkeypatch.setitem(ratchet.LATE_WARNING_DEBT, DEBTOR, LATE)


def test_the_ratchet_holds_on_this_tree():
    problems = ratchet.check(ratchet.tool_descriptions())
    assert problems == [], "\n".join(problems)


def _surface(**over) -> dict[str, str]:
    """A fake registered surface: every ledger tool at its frozen length (so the
    ledger is satisfied), every debt tool with one late warning, overridden
    by ``over``."""
    descs = {name: "x" * n for name, n in ratchet.OVER_BUDGET.items()}
    for name, pos in ratchet.LATE_WARNING_DEBT.items():
        d = descs[name]
        descs[name] = d[:pos] + W + d[pos + 1:]
    descs.update(over)
    return descs


def test_a_new_tool_over_budget_is_refused():
    expected = (f"brand_new: {B + 1} chars exceeds the {B}-char budget and is not "
                f"in the ledger — the client will truncate it")
    assert ratchet.check(_surface(brand_new="y" * (B + 1))) == [expected]
    assert ratchet.check(_surface(brand_new="y" * B)) == []


def test_a_ledgered_tool_may_shrink_but_not_grow():
    name = DEBTOR
    frozen, late = ratchet.OVER_BUDGET[name], ratchet.LATE_WARNING_DEBT[name]
    grown = "x" * late + W + "x" * (frozen - late)           # frozen + 1
    [p] = ratchet.check(_surface(**{name: grown}))
    assert p.startswith(f"{name}: grew {frozen} -> {frozen + 1}")
    shrunk = "x" * late + W + "x" * (frozen - late - 100)
    assert ratchet.check(_surface(**{name: shrunk})) == []


SMALLEST = min(ratchet.OVER_BUDGET, key=ratchet.OVER_BUDGET.get)   # a ledgered, non-debt tool


def test_a_ledgered_tool_that_drops_under_budget_must_leave_the_ledger():
    assert SMALLEST not in ratchet.LATE_WARNING_DEBT
    [p] = ratchet.check(_surface(**{SMALLEST: "x" * B}))
    assert "remove it from OVER_BUDGET" in p


def test_a_late_warning_is_refused_unless_ledgered_and_debt_must_shrink():
    desc = "x" * (B + 10) + W + "x" * 5
    [p] = ratchet.check(_surface(build_project=desc))
    assert p == (f"build_project: a {W} warning at char {B + 10} is past the {B}-char "
                 f"fold — move it into the first {B}")
    # The same warning inside the fold is fine.
    assert ratchet.check(_surface(build_project=W + "x" * (B + 20))) == []
    # A debt tool that no longer has a late warning must leave the debt list.
    frozen = ratchet.OVER_BUDGET[DEBTOR]
    [q] = ratchet.check(_surface(**{DEBTOR: W + "x" * (frozen - 1)}))
    assert "remove it from LATE_WARNING_DEBT" in q


def test_an_unregistered_ledger_entry_is_a_violation():
    descs = _surface()
    del descs[SMALLEST]
    assert any("not registered" in p for p in ratchet.check(descs))


def test_every_debt_entry_is_also_ledgered():
    assert set(ratchet.LATE_WARNING_DEBT) <= set(ratchet.OVER_BUDGET)
