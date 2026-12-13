"""SR-1357 option (3): the smoke tier's selector is cost-aware.

`ci_affected.py` answers a DEPENDENCY question — "which test files import this
module?" — and the smoke tier needs a SCHEDULING one. The two come apart badly:
a low-risk change to a widely-imported module correctly selects the whole slow
tier, so the tier CLAUDE.md calls "the fast one" produced an hour-plus signal,
which in practice is no signal at all because the job gets cancelled.

Measured instances: PR SR-1354 ran 60m30s before being cancelled; PR SR-1378 (a
`port_label` change) selected 119 test files.

⚠ Deferral deliberately UNDER-selects, which is the unsafe direction for a
smoke selector — `test_ci_affected.py`'s opening note says so explicitly, and
every test there asserts "at least these files are selected". So the tests here
carry the opposite burden: they must pin what may NEVER be dropped. Those are
the ones to read first — `test_a_directly_edited_expensive_file_still_runs`,
`test_a_changed_modules_own_test_file_is_never_deferred`,
`test_a_fixture_change_still_runs_the_tests_that_name_it`, and
`test_the_ledger_never_narrows_the_FULL_fallback`.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_PROJECT_DIR = Path(__file__).resolve().parent.parent          # …/kicad_mcp
_GH = _PROJECT_DIR.parent / ".github"
_SELECTOR = _GH / "ci_affected.py"
_LEDGER = _GH / "ci_expensive.py"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    # Register BEFORE exec. A module with `from __future__ import annotations`
    # + `@dataclass` makes dataclasses resolve a string annotation through
    # `sys.modules[cls.__module__].__dict__`; off-registry that is `None` and
    # the load dies in AttributeError inside dataclasses.
    sys.modules[name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(name, None)
        raise
    return mod


@pytest.fixture(scope="module")
def sel():
    if not _SELECTOR.exists():
        pytest.skip(f"selector not present at {_SELECTOR}")
    return _load(_SELECTOR, "_ci_affected_1357")


@pytest.fixture(scope="module")
def ledger():
    if not _LEDGER.exists():
        pytest.skip(f"ledger not present at {_LEDGER}")
    return _load(_LEDGER, "ci_expensive")


def _select(sel, monkeypatch, changed: list[str], no_defer: bool = False):
    """Run the selector over a synthetic diff; return (targets, stderr report)."""
    if no_defer:
        monkeypatch.setenv("CI_AFFECTED_NO_DEFER", "1")
    else:
        monkeypatch.delenv("CI_AFFECTED_NO_DEFER", raising=False)
    monkeypatch.setattr(sel, "changed_files", lambda base, head: changed)
    monkeypatch.chdir(_PROJECT_DIR)
    out: list[str] = []
    err: list[str] = []
    def w(sink):
        return type("W", (), {"write": sink.append, "flush": lambda self: None})()

    monkeypatch.setattr(sel.sys, "stdout", w(out))
    monkeypatch.setattr(sel.sys, "stderr", w(err))
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "BASE", "HEAD"])
    assert sel.main() == 0
    return "".join(out).split(), "".join(err)


# --- the ledger itself -------------------------------------------------------

def test_every_ledger_entry_still_names_a_file_that_exists(ledger):
    """A stale entry is a SILENT no-op — the file rejoins the smoke tier and the
    ledger keeps reading as live debt. Same shape as ci_deselect's SR-1116."""
    assert ledger.EXPENSIVE, "an empty ledger makes every test here vacuous"
    assert ledger.verify() == [], "stale ledger entries (delete them)"


def test_every_entry_is_at_or_above_the_floor_it_claims(ledger):
    """The floor is the ledger's whole justification; an entry below it is an
    opinion, not a measurement."""
    below = {p: s for p, s in ledger.EXPENSIVE.items() if s < ledger.DEFER_FLOOR_S}
    assert not below, below


# --- what deferral drops -----------------------------------------------------

_MOTIVATING = [
    # PR SR-1378's diff — a `port_label` change, exactly the "LOW-RISK" shape
    # CLAUDE.md says this tier is for. It selected 119 test files.
    "kicad_mcp/kicad_mcp/authoring/sch_gd/glue.py",
    "kicad_mcp/kicad_mcp/authoring/sch_gd/layer1_geometry/port_label.py",
]


def test_the_motivating_diff_defers_something(sel, ledger, monkeypatch):
    """Non-vacuity gate for everything below.

    If the real diff that produced the 119-file selection defers nothing, the
    ledger is not describing this repo and the rest of this file proves nothing.
    """
    before, _ = _select(sel, monkeypatch, _MOTIVATING, no_defer=True)
    after, report = _select(sel, monkeypatch, _MOTIVATING)
    dropped = set(before) - set(after)
    assert dropped, (
        f"the SR-1378 diff selects {len(before)} files and the ledger defers none "
        f"of them — re-measure, the ledger has drifted off this repo")
    assert "SR-1357" in report


def test_deferral_only_ever_drops_ledger_entries(sel, ledger, monkeypatch):
    """The mechanism may not invent exclusions of its own."""
    before, _ = _select(sel, monkeypatch, _MOTIVATING, no_defer=True)
    after, _ = _select(sel, monkeypatch, _MOTIVATING)
    dropped = set(before) - set(after)
    assert dropped <= set(ledger.EXPENSIVE), dropped - set(ledger.EXPENSIVE)
    assert set(after) <= set(before), "deferral ADDED targets"


def test_every_dropped_file_is_named_in_the_report(sel, monkeypatch):
    """A silent narrowing of the gate is the failure this whole issue is about
    — a job that runs less than you think and says nothing."""
    before, _ = _select(sel, monkeypatch, _MOTIVATING, no_defer=True)
    after, report = _select(sel, monkeypatch, _MOTIVATING)
    for path in sorted(set(before) - set(after)):
        assert path in report, f"{path} was dropped without being reported"


# --- what deferral must NEVER drop -------------------------------------------

def _live_entry(ledger) -> str:
    live = [p for p in sorted(ledger.EXPENSIVE) if (_PROJECT_DIR / p).exists()]
    if not live:
        pytest.skip("ledger is empty")
    return live[0]


def test_a_directly_edited_expensive_file_still_runs(sel, ledger, monkeypatch):
    """⚠ The SR-997 shape, and the half that matters most: 'fixing' the tier cost
    must not silently delete the per-PR coverage of the test being edited."""
    target = _live_entry(ledger)
    got, _ = _select(sel, monkeypatch, [f"kicad_mcp/{target}"])
    assert target in got, f"{target} was EDITED by the diff and dropped anyway"


def test_a_changed_modules_own_test_file_is_never_deferred(sel, ledger, monkeypatch):
    """`test_<stem>.py` is the changed module's OWNER, not a transitive
    dependant, so it runs however expensive it is.

    Synthetic rather than skipped: no ledger entry happens to be a
    `test_<stem>.py` today, and a guard that silently skips is a guard that
    asserts nothing. Injecting the pair exercises the `tname` arm directly, and
    it keeps working when the measured ledger changes.
    """
    module = "kicad_mcp/kicad_mcp/analysis/ac_pdn.py"
    own = "tests/test_ac_pdn.py"
    assert (_PROJECT_DIR.parent / module).exists(), module
    assert (_PROJECT_DIR / own).exists(), own

    # Control: unlisted, it is selected normally.
    got, _ = _select(sel, monkeypatch, [module])
    assert own in got, "the fixture pair no longer selects — pick another"

    monkeypatch.setitem(ledger.EXPENSIVE, own, 99_999.0)
    got, report = _select(sel, monkeypatch, [module])
    assert own in got, (
        f"{own} is the own test file of {module} and was cost-deferred anyway "
        f"— the module's owner must run however expensive it is")
    assert own not in report


def test_the_owner_rule_is_what_keeps_it_and_not_luck(sel, ledger, monkeypatch):
    """Control for the test above.

    Same diff, same injected cost — but on a file selected only by an IMPORT,
    which is deferred. Without this pairing the owner test would still pass if
    deferral were broken outright and nothing were ever dropped.
    """
    module = "kicad_mcp/kicad_mcp/analysis/ac_pdn.py"
    own = "tests/test_ac_pdn.py"
    plain, _ = _select(sel, monkeypatch, [module])
    # SR-2647: "selected only by an import" excludes the OWN test file of a
    # façade that re-exports what the change reaches (SR-1664) — the selector
    # keeps that one as an owner too, by design. Since SR-2615 `analysis/
    # checks.py` imports `ac_pdn.parse_capacitance`, so `analysis/__init__`
    # hands this module's code to `tests/test_analysis.py`, which sorts first.
    facade_owned = {f"tests/{tname}"
                    for _, tname, _ in sel._facade_needles(module)}
    victims = [p for p in plain if p != own and p not in facade_owned]
    assert victims, (
        f"{module} selects only its own and its façades' test files — pick a "
        f"module with transitive dependants so this control means something")
    victim = victims[0]

    monkeypatch.setitem(ledger.EXPENSIVE, victim, 99_999.0)
    got, report = _select(sel, monkeypatch, [module])
    assert victim not in got, (
        f"{victim} is selected only by an import and was NOT deferred — "
        f"deferral is doing nothing")
    assert victim in report
    assert own in got, "the owner was collateral damage"


def test_a_facades_own_test_file_is_an_owner_too(sel, ledger, monkeypatch):
    """The other half of the control's premise (SR-2647): a façade's
    `test_<stem>.py` that names what the change reaches through the façade is
    kept however expensive it is (SR-1664 — before a split it WAS the changed
    file's own test), and one that names none of it is not selected by the
    façade at all. The control above went red when SR-2615 made
    `tests/test_analysis.py` one of these and it was priced as a dependant."""
    module = "kicad_mcp/kicad_mcp/analysis/ac_pdn.py"
    plain, _ = _select(sel, monkeypatch, [module])
    owners = []
    for _, tname, names in sel._facade_needles(module):
        tf = _PROJECT_DIR / "tests" / tname
        if tf.exists() and names.search(tf.read_text(encoding="utf-8")):
            owners.append(f"tests/{tname}")
    if not owners:
        pytest.skip(f"no façade of {module} has its own test file any more")
    assert set(owners) <= set(plain), sorted(set(owners) - set(plain))
    for owner in owners:
        monkeypatch.setitem(ledger.EXPENSIVE, owner, 99_999.0)
    got, report = _select(sel, monkeypatch, [module])
    for owner in owners:
        assert owner in got, f"{owner} owns a façade of {module} and was deferred"
        assert owner not in report


def test_the_ledger_never_narrows_the_FULL_fallback(sel, monkeypatch):
    """A BROAD change means selection cannot be trusted at all, so nothing —
    least of all a cost ledger — may carve tests out of it."""
    got, report = _select(sel, monkeypatch, ["kicad_mcp/pyproject.toml"])
    assert got == ["FULL"], got
    assert report == ""


def test_the_escape_hatch_restores_the_pre_1357_selection(sel, monkeypatch):
    """`CI_AFFECTED_NO_DEFER=1` — the same shape as the train's
    `GATE_TRAIN_NO_DESELECT=1`. Without it there is no way to ask "what would
    this have selected before?" when a deferral is suspected of hiding a red."""
    plain, plain_report = _select(sel, monkeypatch, _MOTIVATING)
    full, full_report = _select(sel, monkeypatch, _MOTIVATING, no_defer=True)
    assert set(plain) < set(full)
    assert full_report == ""
    assert plain_report != ""


# --- the premise the whole bargain rests on ----------------------------------

