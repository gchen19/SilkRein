"""Audit suite — Label placement (Suite B from
``design/phase_4_toy_test_fixtures_scope.md``).

Same shape as ``test_audit_trace_vs_body.py`` — for each fixture under
``tests/datasets/label_placement/``: build, render to PNG, parse the
pool, assert on the 4 hard overlap bars (body×wire, body×label,
label×label, label×pin_text). Failure messages include the PNG path
so visual debugging is one click away.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.render_dir import datetimed_label, render_dir

from .util.fixture_pool import build_and_pool
from .util.pool_audit import (
    assert_bars_are_answerable,
    count_hard_erc_violations,
    count_overlaps_by_pair,
    format_overlap_report,
)

_FIXTURE_DIR = Path(__file__).parent / "datasets" / "label_placement"
_PHASE_RENDER_SLUG = "phase_4_toy_fixtures/label_placement"


_HARD_OVERLAP_BARS: list[tuple[tuple[Kind, Kind], int]] = [
    ((Kind.BODY, Kind.WIRE_SEGMENT),         0),
    ((Kind.BODY, Kind.LABEL),                0),
    ((Kind.BODY, Kind.GLOBAL_LABEL),         0),
    ((Kind.BODY, Kind.POWER_SYMBOL),         0),
    ((Kind.LABEL, Kind.LABEL),               0),
    ((Kind.LABEL, Kind.GLOBAL_LABEL),        0),
    ((Kind.LABEL, Kind.PIN_TEXT),            0),
    ((Kind.GLOBAL_LABEL, Kind.GLOBAL_LABEL), 0),
    ((Kind.GLOBAL_LABEL, Kind.PIN_TEXT),     0),
    ((Kind.PIN_TEXT, Kind.POWER_SYMBOL),     0),
    ((Kind.POWER_SYMBOL, Kind.POWER_SYMBOL), 0),
]


def _sorted_pair(a: Kind, b: Kind) -> tuple[Kind, Kind]:
    return tuple(sorted((a, b), key=lambda k: k.value))


@pytest.fixture(scope="module")
def render_root() -> Path:
    return render_dir(_PHASE_RENDER_SLUG, datetimed_label("suite"))


@pytest.mark.parametrize(
    "fixture_name",
    [
        "single_pin_label_4rot",
        "cluster_at_connector",
        "dangling_label_in_body",
        "power_symbol_dense",
        "mcu_left_side_bus",
        "label_at_wire_interior",
        "label_vs_global_label",
        pytest.param(
            "mcu_dense_left_bus",
            marks=pytest.mark.xfail(
                reason=(
                    "Solar_charger STM32-density failure mode — captured "
                    "as a known-failing fixture so the residual body × "
                    "label overlaps from the 2026-05-18 comeback can't "
                    "drift further. xfail clears once the structural fix "
                    "(per-pin label re-placement for wire-strat + Stage A "
                    "repair labels, beyond the local justify-flip already "
                    "shipped) lands."
                ),
                strict=False,
            ),
        ),
    ],
)
def test_labels_clean(
    fixture_name: str, tmp_path: Path, render_root: Path,
) -> None:
    """Annotation resolver must produce non-overlapping labels."""
    spec_path = _FIXTURE_DIR / f"{fixture_name}.spec.json"
    png_path = render_root / f"{fixture_name}.png"

    sch_path, pool = build_and_pool(
        spec_path,
        project_name=fixture_name,
        out_dir=tmp_path,
        render_to=png_path,
    )

    # SR-1410: a bars check on an empty / kind-less pool passes having
    # measured nothing. Refuse that before evaluating the bars.
    # This suite audits ANNOTATION placement, so it needs an annotation to
    # place. `power_symbol_dense` legitimately has 0 labels and 10 power
    # symbols, hence 'any of the three' rather than 'a label' (SR-1410).
    assert_bars_are_answerable(
        pool, require_any={Kind.LABEL, Kind.GLOBAL_LABEL, Kind.POWER_SYMBOL},
        fixture=fixture_name)
    overlaps = count_overlaps_by_pair(pool)
    failures: list[str] = []
    for (a, b), target in _HARD_OVERLAP_BARS:
        actual = overlaps.get(_sorted_pair(a, b), 0)
        if actual > target:
            failures.append(
                f"  {a.value} × {b.value}: {actual} (target ≤ {target})"
            )

    erc_violations = count_hard_erc_violations(sch_path)
    if erc_violations:
        failures.append(
            f"  {len(erc_violations)} hard ERC violation(s):"
        )
        for vtype, desc in erc_violations[:5]:
            failures.append(f"    [{vtype}] {desc}")
        if len(erc_violations) > 5:
            failures.append(f"    … and {len(erc_violations) - 5} more")

    if failures:
        pytest.fail(
            f"{fixture_name}: overlap bars exceeded.\n"
            + "\n".join(failures)
            + f"\nPNG for review: {png_path}\n"
            + f"Full overlap report:\n{format_overlap_report(overlaps)}"
        )
