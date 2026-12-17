"""SR-940 — the ``sch_gd_heavy`` ledger: slow-tier tests that run WEEKLY, not nightly.

Option 3 of SR-940, chosen 2026-09-28: the heavy corpus fixtures move out of
``nightly-heavy.yml``'s ``slow-regression`` shards into
``.github/workflows/weekly-heavy.yml``, so the nightly shards finish again and
nightly coverage of these rows is stated plainly as WEEKLY. The cost fix itself
stays with SR-1062.

``tests/conftest.py`` applies ``@pytest.mark.sch_gd_heavy`` to exactly the node
ids below at collection time. One list, three readers:

* ``nightly-heavy.yml`` drops them with ``and not sch_gd_heavy`` in
  ``SLOW_MARKERS``;
* ``weekly-heavy.yml`` selects them with ``sch_gd_heavy and …`` and shards them
  by the ``shard`` column (``python -m tests._sch_gd_heavy --shard NAME``);
* ``tests/test_sch_gd_heavy_lane_940.py`` proves every id still collects, carries
  the marker, is also ``slow`` (so the default ``addopts`` never runs it), and
  that nightly ⊔ weekly is exactly the slow tier it was carved out of.

It is a node-id ledger rather than ``pytest.param(..., marks=…)`` in six test
files on purpose: the heavy set is chosen by MEASURED wall time, which is a CI
fact and not a property of the test, and a rename must turn into a loud red here
(an id that no longer collects) instead of a row that silently rejoins nightly.

HOW THE SET WAS CHOSEN. Every ``slow`` parametrization whose measured wall is
above ~1500 s on the nights since the 09-22 cost step (ltm4644 went 820 s ->
~2050 s there), from nightly-heavy runs 35615217915 (09-21, the last
``corpus-sweeps`` shard that COMPLETED — its ``--durations`` is authoritative)
and 35866820717 / 36004736906 / 36140126118 / 36242740857 / 36322837616
(09-23..09-27). Sources, per the SR-810 note in nightly-heavy.yml:

* ``c`` — ``--durations`` call seconds (completing shards only; authoritative);
* ``d`` — the delta between consecutive verdicts on one ``gwN`` (the only
  timing a CANCELLED shard emits; an upper bound under ``--dist=load``,
  because a worker holds its last queued item back until it knows
  ``nextitem`` — ``test_selection_golden_slow[tps56a37]`` reads d ~1800 s
  against c 170 s for exactly that reason, so a ``d`` alone never promoted a
  row here unless a ``c`` on the same fixture's sibling sweep backs it).

The fixtures are the four SR-940's 09-28 decision names — tps546c25,
mcu_decoupling_congestion, tps59124, tps7h4012 — plus ltm4644, the one other
fixture over the line (its registry sweep is c 2045-2177 s every night since
09-22, and its two corpus sweeps read d 2035-2283 s on the same nights).

Near misses, deliberately left NIGHTLY (re-measure before promoting):
``tps546c23`` (registry c 1411-1526 s, golden c 1596 s once, netlist c 1481 s)
and ``transimpedance_amp`` (golden d ~1430 s, which is the ``nextitem``
artefact above — its registry sweep is 5 s).

SR-2622 adds a third shard, ``heavy-large-tier``: the three ``_tier: large``
fixtures' default ``build_project`` (``tests/test_large_tier_default_build.py``),
~2 h each. Only ``solar_charger_full`` has a measured wall. The ``_pd`` and
``_mcu_display`` rows are the one exception to "chosen by measured wall": each is
a whole-board build of 47-68 parts, a ``slow`` row that is not in this ledger runs
NIGHTLY, and an unmeasured 2 h row in nightly is the SR-940 failure again. They
carry ``UNMEASURED`` instead of a wall until the first measured run replaces it.

To promote or demote a row: edit ``HEAVY`` from a measured run, never to make a
lane fit. ``weekly-heavy.yml`` reads the shard names from here.
"""
from __future__ import annotations

import argparse
import sys

MARKER = "sch_gd_heavy"

#: Three weekly shards. ``tps546c25`` alone is ~3 x 7500-11600 s — one test is
#: longer than every other shard's whole budget — so it gets its own job and
#: the rest of the corpus shares the second. The third (SR-2622) is the large
#: tier's default build, ~2 h a fixture, sized like the first for the same
#: reason. Sized in weekly-heavy.yml's matrix.
SHARDS = ("heavy-tps546c25", "heavy-corpus", "heavy-large-tier")

_A, _B, _C = SHARDS

#: Measurement string for a row added before its wall was measured (SR-2622).
UNMEASURED = "UNMEASURED — needs a baseline build on the self-hosted box (SR-2622)"

#: node id (relative to ``kicad_mcp/``) -> (weekly shard, measured wall).
#: The measurement string is documentation for the next person; the tests read
#: only the shard column.
HEAVY: dict[str, tuple[str, str]] = {
    # --- tps546c25: the new worst (SR-940 triage 09-27). Watchdog fired >7200 s
    # on the two corpus sweeps on all five nights 09-23..09-27.
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[tps546c25]":
        (_A, "c 7902-11577 s (09-21..09-27), 9528 s on 09-27"),
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[tps546c25]":
        (_A, "c 6805 s (09-21); d 7482-9201 s, >9866 s at the 09-23 cap"),
    "tests/test_golden_harness.py::test_selection_golden_slow[tps546c25]":
        (_A, "c 6577 s (09-21); d 7833-9127 s, >9256 s at the 09-23 cap"),
    # --- mcu_decoupling_congestion
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[mcu_decoupling_congestion]":
        (_B, "c 2541-2741 s (4742 s on the contended 09-23)"),
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[mcu_decoupling_congestion]":
        (_B, "c 2764 s (09-21); d 2644-2893 s"),
    "tests/test_golden_harness.py::test_selection_golden_slow[mcu_decoupling_congestion]":
        (_B, "c 2857 s (09-21); d 2670-3046 s"),
    "tests/test_golden_selection_invariant.py::test_emit_fixed_under_recorded_combo_reproduces_emit_auto[mcu_decoupling_congestion]":
        (_B, "c 2419-2590 s"),
    # --- tps59124
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[tps59124]":
        (_B, "c 2284-2518 s (3208 s on 09-21)"),
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[tps59124]":
        (_B, "c 2331 s (09-21); d 2203-2393 s"),
    "tests/test_golden_harness.py::test_selection_golden_slow[tps59124]":
        (_B, "c 2309 s (09-21); d 2410-2801 s"),
    "tests/test_rescue_fb_divider.py::test_the_declining_carriers_are_never_made_worse[tps59124]":
        (_B, "c 2133-2281 s"),
    "tests/test_pad_short_guard.py::test_overcrowded_multirail_boards_place_short_free[tps59124]":
        (_B, "c 2310-2450 s (slow since SR-1357: a seed search)"),
    # --- tps7h4012
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[tps7h4012]":
        (_B, "c 1992-2130 s (2642 s on 09-21)"),
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[tps7h4012]":
        (_B, "c 1849 s (09-21); never reached before the cap 09-23..09-27"),
    "tests/test_golden_harness.py::test_selection_golden_slow[tps7h4012]":
        (_B, "c 2549 s (09-21); d 2550-3026 s"),
    # SR-3133 / SR-3138: was `..._reaches_zero_through_the_rescue`, then
    # `..._declines_fb_divider_at_the_caption_guard`; the body is the same
    # selection + ladder walk, so the row and its wall stay.
    "tests/test_rescue_fb_divider.py::test_tps7h4012_rescue_adds_fb_divider":
        (_B, "c 1797-1889 s (as ..._reaches_zero_through_the_rescue)"),
    # --- ltm4644 (over the line since the 09-22 cost step)
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[ltm4644]":
        (_B, "c 2045-2177 s since 09-22 (820 s on 09-21)"),
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[ltm4644]":
        (_B, "d 2035-2255 s since 09-22 (c 617 s on 09-21)"),
    "tests/test_golden_harness.py::test_selection_golden_slow[ltm4644]":
        (_B, "d 2099-2283 s since 09-22 (c 663 s on 09-21)"),
    # --- SR-2622: the large tier's DEFAULT build (SR-2534's second ask). One
    # build_project per fixture; the ERC ceilings live in the test file.
    "tests/test_large_tier_default_build.py::test_default_build_is_not_refused[solar_charger_full]":
        (_C, "6907 s (SR-2745 branch, 11-15); 7543 s busy box, ~14000 s busier (SR-2621)"),
    # The next two are NOT measured walls. Neither fixture has been built on the
    # current default; they are listed so they run weekly rather than drift into
    # nightly's slow tier. Replace these strings from the first measured run.
    "tests/test_large_tier_default_build.py::test_default_build_is_not_refused[solar_charger_pd]":
        (_C, UNMEASURED),
    "tests/test_large_tier_default_build.py::test_default_build_is_not_refused[solar_mcu_display]":
        (_C, UNMEASURED),
    # --- SR-3576 / SR-3463: the sch_gd pipeline-pass ceiling on two paid-panel chains.
    # A work count, so it is weekly by design rather than by a measured overrun.
    # respin #0's ceiling re-recorded 68 -> 139 by #205 (the drawn-line crossing
    # count, SR-3535); its reason is beside the number in the test module.
    "tests/test_build_pass_ceiling_3463.py::test_panel_build_pipeline_passes_stay_under_ceiling[respin_change_request]":
        (_B, "4948-4995 s wall, ~4.9 CPU ks, load 9-60 (SR-3576, 12-11)"),
    "tests/test_build_pass_ceiling_3463.py::test_panel_build_pipeline_passes_stay_under_ceiling[buck_5v_2a]":
        (_B, "423-991 s wall, load 9-60 (SR-3576, 12-11)"),
}

#: Ledger rows whose wall is not measured yet (SR-2622). Listed by name so the gap
#: stays visible: ``python -m tests._sch_gd_heavy --unmeasured``.
UNMEASURED_NODEIDS: frozenset[str] = frozenset(n for n, (_, m) in HEAVY.items()
                                               if m == UNMEASURED)

HEAVY_NODEIDS: frozenset[str] = frozenset(HEAVY)


class UnknownShardError(KeyError):
    def __init__(self, shard: str) -> None:
        super().__init__(f"unknown sch_gd_heavy shard {shard!r}; known: {SHARDS}")


def shard_nodeids(shard: str) -> list[str]:
    if shard not in SHARDS:
        raise UnknownShardError(shard)
    return sorted(n for n, (s, _) in HEAVY.items() if s == shard)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--shard", help="print this weekly shard's node ids, one per line")
    g.add_argument("--all", action="store_true", help="print every heavy node id")
    g.add_argument("--shards", action="store_true", help="print the shard names")
    g.add_argument("--unmeasured", action="store_true",
                   help="print the rows whose wall is not measured yet (SR-2622)")
    args = ap.parse_args(argv)
    if args.shards:
        print("\n".join(SHARDS))
    elif args.unmeasured:
        print("\n".join(sorted(UNMEASURED_NODEIDS)))
    elif args.all:
        print("\n".join(sorted(HEAVY_NODEIDS)))
    else:
        try:
            print("\n".join(shard_nodeids(args.shard)))
        except KeyError as exc:
            print(f"::error::{exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
