"""SR-1357 — the `smoke` tier was not smoke for a placement change.

CLAUDE.md defines smoke as the fast tier: "LOW-RISK changes only: port_labels +
golden-harness canaries + diff-affected files via `.github/ci_affected.py`".
`ci_affected` maps any change under `authoring/pcb/` onto every importer with no
notion of runtime, so a placement PR inherited

    tests/test_pad_short_guard.py::test_overcrowded_multirail_boards_place_short_free

whose `_best_seed` is a seed SEARCH — many full `build_project` placements per
part. MEASURED per parameter, in isolation on the CI box:

    tps65263    ~47 s
    tps59124    ~25 min

One such `smoke` job ran **60m30s** before being cancelled, holding the
single-slot self-hosted runner ahead of two other PRs — one of which was the fix
for an undeclared main red that every PR inherited.

⚠ The narrowest thing that is slow is marked: the PARAMETER, not the test. Had
the whole test been marked, the pad-short guard would have lost its per-PR
coverage entirely, which is the protection SR-997 asked for. tps65263 still runs
on every PR at ~47 s.

Those times are from when every seed also drew its schematic. Since #1066 the
search builds boards only, and either parameter takes under a minute on a desktop.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).parent.parent
_NODE = "tests/test_pad_short_guard.py::test_overcrowded_multirail_boards_place_short_free"


def _collect(*marker_args: str) -> str:
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_pad_short_guard.py",
         "--collect-only", "-q", *marker_args],
        cwd=_ROOT, capture_output=True, text=True, timeout=300, check=False)
    return out.stdout


def test_the_expensive_parameter_is_out_of_the_default_tiers():
    """The fix. `slow` is deselected by `addopts`, so the slower parameter no
    longer lands in `smoke` / `test` on every PR."""
    got = _collect()
    assert f"{_NODE}[tps59124]" not in got, (
        "the pathological parameter is back in the default suite — a placement "
        "PR's smoke job pays for both again")


def test_the_CHEAP_parameter_still_runs_on_every_PR():
    """⚠ The half that matters most, and the reason the marker is on the
    parameter rather than the test. Without this, 'fixing' the tier cost would
    silently delete the pad-short guard's per-PR coverage (SR-997)."""
    got = _collect()
    assert f"{_NODE}[tps65263]" in got, (
        "the CHEAP parameter was deselected too — the pad-short guard now has "
        "no per-PR coverage at all, which is worse than the slow job")


def test_the_expensive_parameter_still_runs_in_the_full_tier():
    """It is deferred, not deleted: `pytest -m slow` and `-m ''` still collect
    it, so the nightly/full regression keeps the coverage."""
    for args in (("-m", "slow"), ("-m", "")):
        got = _collect(*args)
        assert f"{_NODE}[tps59124]" in got, (
            f"pytest {' '.join(args)} no longer collects the deferred "
            f"parameter — it has been dropped, not deferred")


def test_the_macos_off_PR_step_overrides_the_marker_for_its_named_node():
    """⚠ The trap this change nearly walked into.

    `ci-macos.yml` runs the tps59124 node by NAME in an off-PR step (the SR-594
    residual probe). Naming a nodeid on the command line does NOT override a
    marker expression — `addopts` still deselects `slow` — so after SR-1357 that
    step would have collected ZERO tests, exited 5, and reported

        ::warning::SR-594 residual CONFIRMED on macOS (pytest rc=5)

    i.e. announced a placement bug on the strength of an empty run. The step
    needs an explicit `-m ""`, and must treat rc=5 as a broken selector rather
    than a verdict.
    """
    wf = (_ROOT.parent / ".github/workflows/ci-macos.yml")
    if not wf.exists():
        pytest.skip("ci-macos.yml not present")
    text = wf.read_text()
    if "SR-594" not in text:
        pytest.skip("this ci-macos.yml carries no SR-594 residual step")
    idx = text.find("test_overcrowded_multirail_boards_place_short_free[tps59124]")
    assert idx != -1, "the SR-594 residual step no longer names the node"
    step = text[max(0, idx - 1200):idx]
    assert '-m ""' in step, (
        'the macOS SR-594 residual step names a `slow`-marked node without '
        '`-m ""` — it will collect 0 tests and report the residual CONFIRMED '
        'on an empty run')
    assert 'rc" -eq 5' in text[max(0, idx - 1200):idx + 1200], (
        "the step does not distinguish 'collected nothing' from 'the residual "
        "reproduced'")
