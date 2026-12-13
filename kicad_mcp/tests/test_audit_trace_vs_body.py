"""Audit suite — Trace-vs-body (Suite A from
``design/phase_4_toy_test_fixtures_scope.md``).

For each toy fixture under ``tests/datasets/trace_vs_body/``:

  1. ``build_project`` with ``use_trace_solver=True``.
  2. Render the emitted ``.kicad_sch`` to PNG under
     ``renders/phase_4_toy_fixtures/trace_vs_body/<datetimed_label>/``
     so the user can eyeball the layout.
  3. Parse the ``.kicad_sch`` into an ``ObstaclePool`` and assert
     ``WIRE_SEGMENT × BODY == 0`` — the keystone metric the user
     called out (*"the especial case is traces going over bodies"*).

The render step is best-effort: when ``kicad-cli`` / ``pdftoppm``
aren't installed the PNG is skipped with a warning and the audit
still runs.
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
    count_wire_interior_through_pin_tips,
    count_wire_through_power_symbol_bodies,
    format_overlap_report,
)

_FIXTURE_DIR = Path(__file__).parent / "datasets" / "trace_vs_body"
_PHASE_RENDER_SLUG = "phase_4_toy_fixtures/trace_vs_body"


@pytest.fixture(scope="module")
def render_root() -> Path:
    """One dated render folder per test session for grouped review."""
    return render_dir(_PHASE_RENDER_SLUG, datetimed_label("suite"))


# Pair → "should never happen" target. All four are visual bugs in a clean
# schematic. BODY × PIN_TEXT is omitted because KiCad renders pin names
# inside the chip outline by design (always non-zero on real parts).
# WIRE_SEGMENT × WIRE_SEGMENT is omitted for now because the bbox-overlap
# predicate fires on legitimate T-junctions; a wire-on-wire predicate
# that rejects shared endpoints is a separate slice.
_HARD_OVERLAP_BARS: list[tuple[tuple[Kind, Kind], int]] = [
    ((Kind.BODY, Kind.WIRE_SEGMENT),         0),  # wires cutting through chip body
    ((Kind.BODY, Kind.LABEL),                0),  # labels sitting inside chip body
    ((Kind.BODY, Kind.POWER_SYMBOL),         0),  # power symbol overlapping chip body
    ((Kind.LABEL, Kind.LABEL),               0),  # labels stacked on each other
    ((Kind.LABEL, Kind.PIN_TEXT),            0),  # label text merging into pin names
    ((Kind.PIN_TEXT, Kind.POWER_SYMBOL),     0),  # power symbol intruding pin zone
    ((Kind.POWER_SYMBOL, Kind.POWER_SYMBOL), 0),  # power symbols stacked
]


def _sorted_pair(a: Kind, b: Kind) -> tuple[Kind, Kind]:
    """Match the ordering used by ``count_overlaps_by_pair``."""
    return tuple(sorted((a, b), key=lambda k: k.value))


# Phase 4g step 2 closed two_ics_direct + two_ics_one_passive via
# the PWR_FLAG candidate-search
# (:func:`kicad_mcp.authoring.sch.power_symbols.find_pwr_flag_position`).
#
# Phase 4g step 3 added a bbox-aware rail stagger inside sch_writer's
# strat=="power" loop, capped at +1 grid past the cell-only choice so
# the rail can't be shoved past a neighbouring chip just to escape its
# OWN pin_text keepout (the decoupler_chain U1.14 vs C3 regression).
# The cap means decoupler_chain still xfails on a ~0.25 mm cosmetic
# pin_text overlap — the layout puts caps so close to U1 there's no
# room for the rail to escape both its own pin_text AND adjacent cap
# bodies. Loosening the cap fixes the audit but creates the visible
# regression (12.7 mm wire cutting between C3 and its GND connection).
# Closing this audit cleanly needs a layout-level change (more space
# between U1 and adjacent caps) — outside Phase 4g's scope.
#
# Both flags gated behind ``use_keepout_aware_power_placement=True``,
# enabled by default in :func:`tests.util.fixture_pool.build_and_pool`.
@pytest.mark.parametrize(
    "fixture_name",
    [
        "two_ics_direct",
        "two_ics_one_passive",
        "mcu_bus_crossing",
        pytest.param("decoupler_chain",
            marks=pytest.mark.xfail(reason="cap placement too close to U1; ~0.25mm cosmetic rail-vs-pin_text overlap — layout-level fix")),
        "bus_with_clearance",
        "mixed_orientations",
        # Suite A #5–#7 from design/phase_4_toy_test_fixtures_scope.md
        # — landed after the trace-vs-power-symbol cleanup. Each
        # surfaces a distinct failure mode of the trace solver +
        # placement pipeline on more complex topologies.
        "three_subsystems",
        "dense_decouplers",
        # Density-targeted fixture from the solar_charger comeback
        # findings — 4x4 SOIC grid with row/col/diag bus signals.
        # Reproduces solar_charger's cross-net wire interference
        # under density. Marked xfail with the density-gap rationale
        # documented at the fixture level until a future fix lands.
        pytest.param("density_grid_4x4",
            marks=pytest.mark.xfail(reason="Density gap from solar_charger comeback findings. 16-chip 4x4 grid with 10 cross-grid bus nets (4 row + 4 col + 2 diag) reproduces solar_charger's label-storm failure mode: the trace solver successfully AVOIDS wire×body by falling back to per-pin labels when variants are crowded (body × wire stays 0 ✓), but the resulting label density overwhelms the annotation_collisions resolver — labels graze foreign bodies (body × label: 8), overlap each other (label × label: 3), and intrude into pin_text zones (label × pin_text: 8). ROW_1 fares worst: all 3 edges fall back to labels, then `annotation-dedup` couldn't deconflict after 16 iterations, leaving 4 pin_not_connected + 1 label_dangling ERC errors — i.e., labels emitted at coords KiCad's connect-by-coord no longer binds to the pin tip. Fix path: extend resolver to model neighboring part bodies as keepout, AND fall back to longer label stubs when adjacent labels can't deconflict at the canonical PIN_STUB_LENGTH (5.08 mm). See design/phase_4_solar_charger_comeback_findings.md for the broader density plan."),
        ),
        # Clustered variant of density_grid_4x4. Validates the
        # cluster-local routing architecture (`use_cluster_local_routing`).
        # Default-off: same numbers as density_grid_4x4 (xfail, same
        # rationale). When the flag is on (validated standalone):
        # wire×wire 141→76, label×label 3→0, body×label 8→3, ERC 7→3.
        # See design/phase_4_cluster_local_routing_scope.md.
        pytest.param("density_grid_4x4_clustered",
            marks=pytest.mark.xfail(reason="Same density-gap failure mode as density_grid_4x4 when cluster-local routing is off (default). With use_cluster_local_routing=True, cross-cluster signals (COL + DIAG) become labels, intra-cluster ROW signals route as drawn wires within each row, and the audit numbers drop ~50%. The xfail is on the default-off path; the cluster-local path is validated in design/phase_4_cluster_local_routing_scope.md's measurement section."),
        ),
        pytest.param("usb_c_breakout",
            marks=pytest.mark.xfail(reason="Cleanup pipeline (_shift_parallel_overlaps + _cleanup_segments) reshapes USB_DP's clean A*-detoured wire into a 4-segment chain whose final vertical seg crosses D1.pin3 (GND) — KiCad's connect-by-coord would silently bond USB_DP to GND. A post-cleanup pin-tip check that demotes such nets to per-pin labels closes this fixture but over-fires on Suite D baseline wires (D1 SIG_AB's stub through its own pin column) and breaks ratio comparisons. Real fix needs the cleanup pipeline to respect non-endpoint pin tips when merging/reshaping, parallel to the existing pin_positions check that prevents co-linear merges through pins. Different bug class than the original xfail comment (which blamed the trace solver's variant chooser — that part actually works clean).")),
    ],
)
def test_trace_and_label_placement_clean(
    fixture_name: str, tmp_path: Path, render_root: Path,
) -> None:
    """Trace solver + annotation resolver must produce a legible schematic.

    Asserts on multiple ``Kind × Kind`` overlap counts at once so a single
    test run surfaces every visible-on-screen failure mode (not just the
    one that happens to fail first). The PNG path is included in the
    failure message so the user can correlate counts to the render.
    """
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
    # This suite audits TRACE vs BODY, so it needs geometry. Most of its
    # fixtures carry no label at all (`bus_with_clearance`: 0 labels, 20
    # wires), so requiring an annotation here would fail honest rows (SR-1410).
    assert_bars_are_answerable(
        pool, require_any={Kind.WIRE_SEGMENT, Kind.BODY}, fixture=fixture_name)
    overlaps = count_overlaps_by_pair(pool)
    failures: list[str] = []
    for (a, b), target in _HARD_OVERLAP_BARS:
        actual = overlaps.get(_sorted_pair(a, b), 0)
        if actual > target:
            failures.append(
                f"  {a.value} × {b.value}: {actual} (target ≤ {target})"
            )

    # Suite C follow-up — TOPOLOGY check via kicad-cli ERC. The
    # bbox-overlap metrics catch GEOMETRIC bugs (wires through
    # bodies, labels stacked on labels) but miss broken emit
    # topology (a label placed at the wrong coord so it doesn't
    # bond to its pin, a wire endpoint 0.01 mm off-grid). ERC is
    # the canonical check for that class. Skip-on-absent if
    # kicad-cli isn't installed.
    erc_violations = count_hard_erc_violations(sch_path)
    if erc_violations:
        failures.append(
            f"  {len(erc_violations)} hard ERC violation(s):"
        )
        for vtype, desc in erc_violations[:5]:
            failures.append(f"    [{vtype}] {desc}")
        if len(erc_violations) > 5:
            failures.append(f"    … and {len(erc_violations) - 5} more")

    # Phase 4g follow-up — wire interior passing through ANOTHER pin's
    # tip coord is always a bug (KiCad connect-by-coord silently bonds
    # the wire's net to that pin's net). The L-detour H-leg used to
    # run along the pin row on rotated chips and shorted half the
    # pins together. Now caught here regardless of bbox geometry.
    wire_thru_pin = count_wire_interior_through_pin_tips(pool)
    if wire_thru_pin:
        failures.append(
            f"  wire interior passes through {len(wire_thru_pin)} "
            f"pin tip(s) — unintended electrical bond(s):"
        )
        for wire_uuid, pin_name, a, b in wire_thru_pin[:5]:
            failures.append(
                f"    wire {wire_uuid[:8]} {a} → {b} crosses pin {pin_name}"
            )
        if len(wire_thru_pin) > 5:
            failures.append(f"    … and {len(wire_thru_pin) - 5} more")

    # Phase 4g-followup — wire interior INSIDE a power_symbol's body
    # bbox. Caught when the resolver rotates a rail symbol from rot=0
    # (body perpendicular to wire) to rot=90 (body parallel) — the
    # trace then visually bisects the power-symbol glyph. Locked at
    # the source by AnnotationItem.rotation_locked=True; this audit
    # codifies the invariant.
    wire_thru_pwr = count_wire_through_power_symbol_bodies(pool)
    if wire_thru_pwr:
        failures.append(
            f"  wire interior inside {len(wire_thru_pwr)} power_symbol "
            f"body bbox(es) — trace bisects power glyph:"
        )
        for wire_uuid, ps_name, a, b in wire_thru_pwr[:5]:
            failures.append(
                f"    wire {wire_uuid[:8]} {a} → {b} bisects {ps_name}"
            )
        if len(wire_thru_pwr) > 5:
            failures.append(f"    … and {len(wire_thru_pwr) - 5} more")

    if failures:
        pytest.fail(
            f"{fixture_name}: overlap bars exceeded.\n"
            + "\n".join(failures)
            + f"\nPNG for review: {png_path}\n"
            + f"Full overlap report:\n{format_overlap_report(overlaps)}"
        )
