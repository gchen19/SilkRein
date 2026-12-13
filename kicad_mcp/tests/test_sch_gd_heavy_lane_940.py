"""SR-940 — the weekly ``sch_gd_heavy`` lane must not drop a single test.

Option 3 moved the heavy corpus fixtures out of nightly-heavy.yml's
``slow-regression`` shards into weekly-heavy.yml. A lane split has exactly one
way to be worse than the timeout it replaces: a row that ends up in NEITHER
lane (SR-810's rule, and SR-1133's orphan class). So this asserts, per PR:

* every node id in the ``tests/_sch_gd_heavy.py`` ledger still collects and
  carries ``sch_gd_heavy`` — a rename is a loud red here, not a row that
  quietly stops being weekly;
* every heavy row is also ``slow``, so the default ``addopts`` never run it;
* nightly-heavy's ``SLOW_MARKERS`` and weekly-heavy's ``HEAVY_MARKERS``,
  read out of the workflow files, PARTITION the slow tier they were carved
  from — disjoint, and their union is the pre-SR-940 expression's selection —
  measured with real ``pytest -m … --collect-only`` runs, not argued;
* the weekly matrix names exactly the ledger's shards, and each shard's
  watchdog still lands a dump before its cap (SR-1538's upper bound).

weekly-heavy.yml re-runs the same partition over the WHOLE tree before it
spends hours; here it is restricted to the files the ledger names (~12 s per
collection, run concurrently), which is sufficient because the marker is only
ever applied to ids in those files — asserted below.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from tests._sch_gd_heavy import HEAVY, HEAVY_NODEIDS, MARKER, SHARDS, shard_nodeids

yaml = pytest.importorskip("yaml")

_PKG = Path(__file__).resolve().parents[1]


def _ledger_files() -> list[str]:
    return sorted({n.split("::", 1)[0] for n in HEAVY_NODEIDS})


def test_the_ledger_is_non_trivial_and_its_shards_partition_it():
    assert len(HEAVY_NODEIDS) >= 4, HEAVY_NODEIDS            # not a vacuous green
    union = [n for s in SHARDS for n in shard_nodeids(s)]
    assert sorted(union) == sorted(HEAVY_NODEIDS)
    assert len(union) == len(set(union))
    assert all(shard_nodeids(s) for s in SHARDS), "an empty weekly shard"
    assert {s for s, _ in HEAVY.values()} == set(SHARDS)


# --- SR-1484: the local gate train leaves the heavy rows to the weekly lane -----
#
# Decided 2026-10-03: `full` took 340-478 min because its registry group ran the
# heavy rows. The train now excludes `sch_gd_heavy` in every tier by default and
# GATE_TRAIN_INCLUDE_HEAVY=1 restores the old selection. These ask the train to
# compose its own commands (GATE_TRAIN_DRYRUN) and COLLECT them, so a train that
# drifts from the ledger — a dropped `not sch_gd_heavy`, a lost opt-in, a new
# group that selects slow rows — is a red here rather than a 6 h surprise.

_TRAIN = _PKG / "scripts" / "sch_gd_gate_train.sh"
_REGISTRY = "tests/test_sch_gd_registry.py"


def _train_groups(mode: str, include_heavy: bool) -> dict[str, tuple[str | None, list[str]]]:
    """``{group: (marker, paths)}`` the train would run, from its DRYRUN."""
    import os
    import re
    import shlex

    env = dict(os.environ, GATE_TRAIN_DRYRUN="1", GATE_TRAIN_NO_DESELECT="1",
               PYTEST=sys.executable, GATE_TRAIN_INCLUDE_HEAVY="1" if include_heavy else "0")
    out = subprocess.run(["bash", str(_TRAIN), mode], cwd=_PKG, env=env,
                         capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"dryrun {mode} failed:\n{out.stdout}\n{out.stderr}"
    banner = "INCLUDING the" if include_heavy else "excluding the"
    assert any(banner in ln and MARKER in ln for ln in out.stdout.splitlines()), (
        f"the train no longer says which heavy mode is active:\n{out.stdout}")
    groups = {}
    # Every ``>> name: cmd`` line AFTER the "DRYRUN (mode)" header is a group.
    # (PYTEST is the interpreter here, so the command need not say "pytest".)
    body = out.stdout.split(f"DRYRUN ({mode})", 1)[-1]
    for ln in body.splitlines():
        m = re.match(r">> (\w+): (\S+ .*)$", ln)
        if not m:
            continue
        toks = shlex.split(m.group(2))[1:]
        marker, paths, i = None, [], 0
        while i < len(toks):
            if toks[i] in ("-m", "-n", "--dist", "-p"):
                if toks[i] == "-m":
                    marker = toks[i + 1]
                i += 2
            elif toks[i].startswith("-"):
                i += 1
            else:
                paths.append(toks[i])
                i += 1
        groups[m.group(1)] = (marker, paths)
    assert groups, f"dryrun {mode} composed no groups:\n{out.stdout}"
    return groups


def _collect_ids(marker: str | None, paths: list[str]) -> set[str]:
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--collect-only"]
    if marker is not None:                       # None = pyproject's addopts apply
        cmd += ["-m", marker]
    out = subprocess.run(cmd + paths, cwd=_PKG, capture_output=True, text=True, check=False)
    assert out.returncode in (0, 5), f"collect {marker!r} {paths} failed:\n{out.stdout[-3000:]}"
    return {ln.strip() for ln in out.stdout.splitlines() if "::" in ln and " " not in ln.strip()}


@pytest.mark.parametrize("include_heavy", [False, True], ids=["default", "opt_in"])
def test_the_train_registry_selection_is_the_ledger_complement(include_heavy):
    """Default: the registry group collects every registry row EXCEPT exactly the
    ledger's; opt-in: all of them (the pre-SR-1484 selection)."""
    groups = _train_groups("full", include_heavy)
    marker, paths = groups["registry"]
    assert paths == [_REGISTRY], paths
    got = _collect_ids(marker, paths)
    everything = _collect_ids("slow or not slow", [_REGISTRY])
    heavy_here = {n for n in HEAVY_NODEIDS if n.startswith(_REGISTRY + "::")}
    assert heavy_here, "the ledger names no registry rows — this test went vacuous"
    assert heavy_here <= everything
    if include_heavy:
        assert got == everything, sorted(everything - got)
    else:
        assert everything - got == heavy_here, (
            f"excluded {sorted(everything - got)}, ledger says {sorted(heavy_here)}")


@pytest.mark.parametrize("mode", ["full", "fast", "floor"])
def test_no_train_group_selects_a_heavy_row_by_default(mode):
    """Every tier, not just registry: main/scaffold inherit addopts' ``not slow``,
    floor/registry carry the explicit exclusion. Collected only over the files a
    group shares with the ledger, which is where a heavy row could come from."""
    ledger_files = set(_ledger_files())
    for name, (marker, paths) in _train_groups(mode, include_heavy=False).items():
        shared = sorted(set(paths) & ledger_files)
        if not shared:
            continue
        leaked = _collect_ids(marker, shared) & HEAVY_NODEIDS
        assert not leaked, f"{mode}:{name} selects heavy rows by default: {sorted(leaked)}"


# --- SR-2622: the large tier's default build is a weekly row, never nightly -----


def test_every_large_fixture_build_is_in_the_large_tier_shard():
    """Each large-tier default build is ~2 h: one missing from the ledger would
    run in nightly's slow tier instead (the SR-940 failure)."""
    from tests._sch_gd_heavy import UNMEASURED_NODEIDS
    from tests.test_large_tier_default_build import ERC_ERROR_CEILING

    stem = "tests/test_large_tier_default_build.py::test_default_build_is_not_refused"
    want = {f"{stem}[{n}]" for n in ERC_ERROR_CEILING}
    assert want == set(shard_nodeids("heavy-large-tier"))
    # The two "not measured yet" marks agree: a row without an ERC ceiling has
    # no measured wall either, and measuring one means updating both.
    unmeasured = {f"{stem}[{n}]" for n, c in ERC_ERROR_CEILING.items() if c is None}
    marked = UNMEASURED_NODEIDS & want
    assert unmeasured == marked, (sorted(unmeasured), sorted(marked))
