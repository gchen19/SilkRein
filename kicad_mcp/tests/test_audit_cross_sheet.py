"""Audit suite — Cross-sheet / hierarchical (Suite E from
``design/phase_4_suite_e_cross_sheet_scope.md``).

For each toy fixture under ``tests/datasets/cross_sheet/``:

  1. ``build_project`` with ``use_trace_solver=True`` over a multi-
     sheet spec (parts carry a ``"sheet"`` field).
  2. Render each sub-sheet's PNG under
     ``renders/phase_4_toy_fixtures/cross_sheet/<datetimed_label>/
     <fixture>/<sheet>.png``.
  3. Build an ``ObstaclePool`` per sub-sheet, assert per-sheet bars
     plus aggregate cross-sheet invariants (ERC clean across the
     whole project, PWR_FLAG count == one per power net).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.render_dir import datetimed_label, render_dir

from .util.fixture_pool import build_and_pool_multi
from .util.pool_audit import (
    count_hard_erc_violations,
    count_overlaps_by_pair,
    format_overlap_report,
)

_FIXTURE_DIR = Path(__file__).parent / "datasets" / "cross_sheet"
_PHASE_RENDER_SLUG = "phase_4_toy_fixtures/cross_sheet"


@pytest.fixture(scope="module")
def render_root() -> Path:
    return render_dir(_PHASE_RENDER_SLUG, datetimed_label("suite"))


def _sorted_pair(a: Kind, b: Kind) -> tuple[Kind, Kind]:
    return tuple(sorted((a, b), key=lambda k: k.value))


# Per-sheet hard bars. Same Kind × Kind shape as Suite A — wires
# don't cross bodies, labels don't sit in bodies, etc. — extended
# with cross-sheet label glyph bars (global_label, hier_label).
# BODY × PIN_TEXT is omitted (KiCad renders pin names inside the
# chip outline by design); see test_audit_trace_vs_body for the
# canonical hard-bar list.
_HARD_OVERLAP_BARS: list[tuple[tuple[Kind, Kind], int]] = [
    ((Kind.BODY, Kind.WIRE_SEGMENT),         0),
    ((Kind.BODY, Kind.LABEL),                0),
    ((Kind.BODY, Kind.POWER_SYMBOL),         0),
    ((Kind.BODY, Kind.GLOBAL_LABEL),         0),
    ((Kind.BODY, Kind.HIER_LABEL),           0),
    ((Kind.LABEL, Kind.LABEL),               0),
    ((Kind.LABEL, Kind.PIN_TEXT),            0),
    ((Kind.PIN_TEXT, Kind.POWER_SYMBOL),     0),
    ((Kind.POWER_SYMBOL, Kind.POWER_SYMBOL), 0),
    ((Kind.GLOBAL_LABEL, Kind.PIN_TEXT),     0),
    ((Kind.GLOBAL_LABEL, Kind.GLOBAL_LABEL), 0),
]


# Aggregate invariants per fixture. Keyed by fixture_name; missing
# entries skip the check. PWR_FLAG count is checked when set: total
# count across all sub-sheets must equal the expected number (one per
# elected power net) — a duplicate would UUID-collide because the
# PWR_FLAG seed keys on net name alone, but the structural test alone
# wouldn't catch a missing election.
_EXPECTED_PWR_FLAG_COUNT: dict[str, int] = {
    "multi_sheet_power_rail": 2,  # one each for +3V3 and GND
}


# Per-fixture structural label classification asserts. Each entry is
# (fixture_name → {net_name: expected_kind}) where kind ∈
# {"global_label", "label"}. The audit checks the aggregate kind
# across all sub-sheet pools matches — a cross-sheet net should
# resolve to global_label on every participating sheet, a sheet-
# local net should resolve to plain label and never global_label.
_EXPECTED_LABEL_KIND: dict[str, dict[str, str]] = {
    "mixed_local_and_global": {
        "SIG_AB":      "global_label",  # cross-sheet
        "SIG_LOCAL_A": "label",         # sheet-local
        "SIG_LOCAL_B": "label",         # sheet-local
    },
    "cross_sheet_with_local_routing": {
        "SIG_BUS": "global_label",      # cross-sheet w/ multi consumers per side
    },
}


@pytest.mark.parametrize(
    "fixture_name",
    [
        "two_sheet_signal_clean",
        "multi_sheet_power_rail",
        "mixed_local_and_global",
        "cross_sheet_with_local_routing",
    ],
)
def test_cross_sheet_emission_clean(
    fixture_name: str, tmp_path: Path, render_root: Path,
) -> None:
    """Multi-sheet build must produce a clean per-sheet schematic and
    pass ERC across the whole project.

    Per-sheet bars match Suite A's hard-bar list (with cross-sheet
    label kinds added). Aggregate invariants — total ERC across all
    sheets, cross-sheet PWR_FLAG count — are computed at this layer.
    """
    spec_path = _FIXTURE_DIR / f"{fixture_name}.spec.json"
    fixture_render_dir = render_root / fixture_name
    fixture_render_dir.mkdir(parents=True, exist_ok=True)

    root_sch, pools = build_and_pool_multi(
        spec_path,
        project_name=fixture_name,
        out_dir=tmp_path,
        render_to_dir=fixture_render_dir,
    )

    failures: list[str] = []

    # 1. Per-sheet overlap bars.
    for sheet_name, pool in sorted(pools.items()):
        overlaps = count_overlaps_by_pair(pool)
        for (a, b), target in _HARD_OVERLAP_BARS:
            actual = overlaps.get(_sorted_pair(a, b), 0)
            if actual > target:
                failures.append(
                    f"  [{sheet_name}] {a.value} × {b.value}: {actual} "
                    f"(target ≤ {target})"
                )

    # 2. Aggregate PWR_FLAG election. The pool stores PWR_FLAGs as
    # POWER_SYMBOL obstacles named after the CONNECTED NET (e.g. a
    # PWR_FLAG bonded to +3V3 shows up as name="+3V3"), indistinguishable
    # from the rail symbol itself by Kind+name. Count them at the .kicad_sch
    # source level via the lib_id instead — the only place "PWR_FLAG"
    # appears as a stable identifier. Total across all sub-sheets must
    # equal the expected count (one per power net); missing entry skips.
    if fixture_name in _EXPECTED_PWR_FLAG_COUNT:
        import re
        expected = _EXPECTED_PWR_FLAG_COUNT[fixture_name]
        actual = 0
        for sub in root_sch.parent.glob("*.kicad_sch"):
            actual += len(re.findall(
                r'\(lib_id\s+"power:PWR_FLAG"', sub.read_text()
            ))
        if actual != expected:
            failures.append(
                f"  PWR_FLAG count across all sheets: {actual} "
                f"(expected {expected} — one per power net, all on the "
                f"alphabetically-first sheet)"
            )

    # 3. Per-net label-kind classification. Cross-sheet nets resolve to
    # global_label on every participating sheet; sheet-local nets resolve
    # to plain label and never global_label. Catches accidental
    # auto-promote-everything OR auto-demote-everything regressions in
    # _cross_sheet_nets().
    if fixture_name in _EXPECTED_LABEL_KIND:
        for net_name, expected_kind in _EXPECTED_LABEL_KIND[fixture_name].items():
            global_count = sum(
                1
                for pool in pools.values()
                for ob in pool.iter_kind(Kind.GLOBAL_LABEL)
                if ob.name == net_name
            )
            label_count = sum(
                1
                for pool in pools.values()
                for ob in pool.iter_kind(Kind.LABEL)
                if ob.name == net_name
            )
            if expected_kind == "global_label":
                if global_count == 0:
                    failures.append(
                        f"  net '{net_name}' expected global_label on each "
                        f"sheet but found 0 across all sheets"
                    )
                if label_count > 0:
                    failures.append(
                        f"  net '{net_name}' expected global_label only but "
                        f"also found {label_count} plain (label …) emit(s)"
                    )
            elif expected_kind == "label":
                # SR-545 changed the DEFAULT here: a sheet-local net is now
                # emitted as a global_label so KiCad doesn't qualify its
                # name with the sheet path (``/buzzer/BUZZ_DRV``) while the
                # PCB pad carries the bare spec name — every such pad was a
                # ``net_conflict`` under ``--schematic-parity``, 35 and 41 of
                # them on the two asset-tag variants.
                #
                # So the label KIND is no longer the regression signal. What
                # this check was actually protecting — that
                # ``_cross_sheet_nets()`` doesn't misclassify a sheet-local
                # net as spanning sheets — is unchanged and is asserted
                # directly: the net must appear on exactly ONE sheet. That is
                # a strictly stronger statement than "it's a plain label",
                # and it fails on the auto-promote-everything bug the
                # original comment names.
                sheets_touching = {
                    sheet
                    for sheet, pool in pools.items()
                    for kind in (Kind.LABEL, Kind.GLOBAL_LABEL)
                    for ob in pool.iter_kind(kind)
                    if ob.name == net_name
                }
                if len(sheets_touching) > 1:
                    failures.append(
                        f"  net '{net_name}' is sheet-local but was emitted "
                        f"on {len(sheets_touching)} sheets "
                        f"({sorted(sheets_touching)}) — the cross-sheet "
                        f"classifier leaked it"
                    )

    # 4. Aggregate ERC across the whole project (root + sub-sheets).
    erc = count_hard_erc_violations(root_sch)
    # Suite E expects isolated_pin_label-style structural artifacts to
    # be benign — `count_hard_erc_violations` already filters them at
    # the helper layer (same as Suite A/B/C).
    if erc:
        failures.append(f"  {len(erc)} hard ERC violation(s) across project:")
        for vtype, desc in erc[:5]:
            failures.append(f"    [{vtype}] {desc}")
        if len(erc) > 5:
            failures.append(f"    … and {len(erc) - 5} more")

    if failures:
        per_sheet_reports = "\n".join(
            f"--- {name} ---\n{format_overlap_report(count_overlaps_by_pair(p))}"
            for name, p in sorted(pools.items())
        )
        pytest.fail(
            f"{fixture_name}: cross-sheet audit failed.\n"
            + "\n".join(failures)
            + f"\nRenders for review: {fixture_render_dir}\n"
            + f"Per-sheet overlap reports:\n{per_sheet_reports}"
        )
