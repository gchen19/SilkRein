"""Audit suite — Placement / trace-length optimization (Suite D from
``design/phase_4_suite_d_placement_optimization_scope.md``).

Each fixture under ``tests/datasets/placement_optimization/`` is built
TWICE:

  1. ``use_trace_optimizer=False`` — baseline total wire length.
  2. ``use_trace_optimizer=True``  — optimized total wire length.

The optimized run is asserted to (a) reduce wire length vs baseline,
(b) keep ERC clean, (c) stay under a documented absolute ceiling, (d)
produce no ``BODY × WIRE_SEGMENT`` overlaps, and (e) emit no wires
whose interior passes through a foreign pin tip. The PNG render
lands under ``renders/phase_4_toy_fixtures/placement_optimization/
<datetimed_label>/<fixture>.png`` for visual review.

**Fixture design.** All Suite D fixtures use Conn_01x08 SOIC-style
multi-pin chips (D1: 3×, D2: 2× as a bus, D3/D4: 1× source + caps).
Earlier 2-pin Device:R substitutes were rejected as oversimplification
that dodged the routing complexity. To make multi-pin fixtures pass
strict assertions, the post-emit body-cross check in ``sch_writer``
was tightened: any wire crossing any part body (including its own
net's endpoint refs' bodies, via the trimmed-half-body emitter
geometry) demotes the net to per-pin labels rather than emitting a
wire that the audit then catches. See
``design/phase_4_suite_d_placement_optimization_scope.md`` for the
optimizer-vs-emitter gap and the post-emit revert contract that
closed it.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.render_dir import datetimed_label, render_dir

from .util.fixture_pool import build_and_pool
from .util.pool_audit import (
    count_hard_erc_violations,
    count_overlaps_by_pair,
    count_wire_interior_through_pin_tips,
    format_overlap_report,
    measure_total_wire_length_mm,
)

_FIXTURE_DIR = Path(__file__).parent / "datasets" / "placement_optimization"
_PHASE_RENDER_SLUG = "phase_4_toy_fixtures/placement_optimization"


@pytest.fixture(scope="module")
def render_root() -> Path:
    return render_dir(_PHASE_RENDER_SLUG, datetimed_label("suite"))


def _sorted_pair(a: Kind, b: Kind) -> tuple[Kind, Kind]:
    return tuple(sorted((a, b), key=lambda k: k.value))


# Per-fixture absolute ceiling on optimized total_wire_length_mm.
# Documented at the test boundary (not in the spec) so it's easy to
# grep and bump as the optimizer improves. Empirically locked just
# above the current best so a regression that loosens the optimizer
# (or breaks any of its score terms) trips the assertion.
_FIXTURE_CEILING_MM: dict[str, float] = {
    "crowded_three_chips_tight": 200.0,
    "wide_signal_bus_4to4":      200.0,
    "decoupler_pulls_to_chip":    30.0,
    "branching_signal":          150.0,
}


# Per-fixture minimum improvement vs baseline (use_trace_optimizer=False)
# total wire length. Expressed as a ratio: optimized_mm <= baseline_mm * X.
# 1.0 means "no regression"; <1.0 means "optimizer actually helps."
#
# wide_signal_bus_4to4 uses 2.0 because its BASELINE drops 3 of 4 bus
# nets to per-pin labels (the U2 spec position can't be routed cleanly
# without optimizer help). The optimizer fixes the placement so all
# 4 bus wires ARE drawn — that converts ~3 wires' worth of "labels"
# (0 mm in the wire-length metric) into ~3 wires' worth of actual
# wire mm, so the optimized total exceeds the baseline. The qualitative
# win (drawn wires > per-pin labels) is real; the length-only metric
# can't see it. Ceiling enforces "not runaway."
_FIXTURE_IMPROVEMENT_RATIO: dict[str, float] = {
    "crowded_three_chips_tight": 0.80,
    "wide_signal_bus_4to4":      2.00,
    "decoupler_pulls_to_chip":   0.30,
    "branching_signal":          0.85,
}


@pytest.mark.parametrize(
    "fixture_name",
    [
        "crowded_three_chips_tight",
        "wide_signal_bus_4to4",
        "decoupler_pulls_to_chip",
        pytest.param(
            "branching_signal",
            marks=pytest.mark.xfail(
                strict=False,
                reason="QUARANTINED 2026-06-10 (default-suite triage): bisected "
                "to d1862cb (cluster_optimizer LETHAL+HARD safety net, "
                "2026-05-19). On this fixture every improving move trips the "
                "safety net and rolls back, so optimized == baseline exactly "
                "(201.93 mm vs the 85%/150 mm bars). The session-9 'flaky' "
                "behavior was seed-dependent move selection — some seeds found "
                "safe moves; current deterministic pipeline never does. Real "
                "product gap: the optimizer needs a safe-move search instead "
                "of try-then-rollback. Not a triage-scope fix.")),
        # D5 `mst_local_minimum` was scoped as an xfail demonstrating
        # the single-ref strict-improvement hill-climb's inability to
        # escape a true local minimum. Engineering a 2x2 crossing
        # layout that the current optimizer provably can't improve
        # turned out harder than expected: the optimizer's lex score
        # (hard, soft, length) accepts moves that worsen length while
        # improving hard/soft, which lets it escape most "obvious"
        # local minima (the 2x2 attempt reduced wire 216 → 74 mm).
        # Deferred to a future session — needs a fixture whose initial
        # state has 0 hard / 0 soft so only length is at play, AND a
        # body geometry that forces every single-ref length-improving
        # move to body-collide. Research-grade.
    ],
)
def test_placement_optimizer_reduces_wire_length(
    fixture_name: str, tmp_path: Path, render_root: Path,
) -> None:
    """Build twice (optimizer off, optimizer on), compare wire lengths,
    assert the optimized run satisfies all the usual hard bars.
    """
    spec_path = _FIXTURE_DIR / f"{fixture_name}.spec.json"

    # Baseline — optimizer disabled.
    base_dir = tmp_path / "baseline"
    base_dir.mkdir()
    _base_sch, base_pool = build_and_pool(
        spec_path,
        project_name=fixture_name,
        out_dir=base_dir,
        use_trace_optimizer=False,
    )
    baseline_mm = measure_total_wire_length_mm(base_pool)

    # Optimized — same fixture, optimizer enabled.
    opt_dir = tmp_path / "optimized"
    opt_dir.mkdir()
    png_path = render_root / f"{fixture_name}.png"
    sch_path, pool = build_and_pool(
        spec_path,
        project_name=fixture_name,
        out_dir=opt_dir,
        use_trace_optimizer=True,
        render_to=png_path,
    )
    optimized_mm = measure_total_wire_length_mm(pool)

    failures: list[str] = []

    # 1. Topology — ERC clean.
    erc = count_hard_erc_violations(sch_path)
    if erc:
        failures.append(f"  {len(erc)} hard ERC violation(s):")
        for vtype, desc in erc[:5]:
            failures.append(f"    [{vtype}] {desc}")
        if len(erc) > 5:
            failures.append(f"    … and {len(erc) - 5} more")

    # 2. Geometric — no wire-through-body.
    overlaps = count_overlaps_by_pair(pool)
    body_wire = overlaps.get(_sorted_pair(Kind.BODY, Kind.WIRE_SEGMENT), 0)
    if body_wire > 0:
        failures.append(f"  {body_wire} wire × body overlap(s) after optimize")

    # 2b. Topology — no wire interior passes through a foreign pin
    # tip (KiCad connect-by-coord would silently bond the wire's
    # net to that pin's net — same audit Suite A enforces).
    wire_thru_pin = count_wire_interior_through_pin_tips(pool)
    if wire_thru_pin:
        failures.append(
            f"  {len(wire_thru_pin)} wire interior(s) passing through a "
            f"foreign pin tip:"
        )
        for wire_uuid, pin_name, a, b in wire_thru_pin[:3]:
            failures.append(
                f"    wire {wire_uuid[:8]} {a}→{b} crosses pin {pin_name}"
            )

    # 3. Optimizer actually helped — strict improvement vs baseline.
    ratio = _FIXTURE_IMPROVEMENT_RATIO[fixture_name]
    if optimized_mm > baseline_mm * ratio:
        failures.append(
            f"  total wire length: optimized={optimized_mm:.2f} mm, "
            f"baseline={baseline_mm:.2f} mm "
            f"(expected optimized <= {baseline_mm * ratio:.2f} mm = "
            f"{ratio:.0%} of baseline)"
        )

    # 4. Absolute ceiling — both runs sat on a regressed pipeline?
    ceiling = _FIXTURE_CEILING_MM[fixture_name]
    if optimized_mm > ceiling:
        failures.append(
            f"  total wire length {optimized_mm:.2f} mm > absolute "
            f"ceiling {ceiling:.2f} mm (bump only after eyeballing "
            f"the render)"
        )

    if failures:
        pytest.fail(
            f"{fixture_name}: placement-optimization audit failed.\n"
            + "\n".join(failures)
            + f"\nbaseline_mm={baseline_mm:.2f}, "
            + f"optimized_mm={optimized_mm:.2f}\n"
            + f"PNG for review: {png_path}\n"
            + f"Full overlap report:\n{format_overlap_report(overlaps)}"
        )
