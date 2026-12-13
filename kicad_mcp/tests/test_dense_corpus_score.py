"""Dense-fixture corpus — bridging the toy↔solar_charger density gap.

The four fixtures here (12-20 parts each) sit between the existing
placement_optimization toys (3-9 parts, score cleanly) and
solar_charger (60-80 parts/sheet, surfaces real bugs). The test
runs each fixture through ``build_project`` and the boundary scorer,
asserts the lex tuple stays under the documented ceiling, and emits
overlay PNGs to ``renders/boundary_score_baseline/dense_corpus/``
for visual review.

What the ceilings encode: the **current baseline** score from the
emitter as of 2026-05-19. The dense corpus REVEALS density-gap
failures (the user's "toys pass but solar_charger breaks" problem)
— so a successful refinement of the emitter pipeline should DECREASE
these numbers, not match them exactly. The ceilings prevent
*regression*; bumping them down is the goal.

**Known classifier limitations baked into the baseline:**

- ``WIRE_THROUGH_FOREIGN_PIN`` LETHALs are noisy on dense fixtures
  because :func:`_pin_tip_net_via_coincidence` only resolves a wire's
  net via direct label/power_symbol coincidence at endpoints. A wire
  bending through intermediate coords appears net-less to the
  classifier, and any pin tip in its path looks foreign even when
  it's the wire's own net via connect-by-coord. See
  [[task-improve-wire-net-inference]].
"""
from __future__ import annotations

import json
import warnings
from collections import Counter
from pathlib import Path
from typing import Optional

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    BoundaryScore,
    Tier,
    score_schematic,
)
from kicad_mcp.authoring.sch.boundary_score_overlay import (
    render_with_violation_overlay,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.render_dir import datetimed_label, render_dir
from kicad_mcp.rendering import render_schematic

from .util.fixture_pool import build_and_pool


_FIXTURE_DIR = Path(__file__).parent / "datasets" / "dense_corpus"
_PHASE_RENDER_SLUG = "boundary_score_baseline/dense_corpus"


# Lex-tuple ceilings — current baseline as measured 2026-05-19.
# Format: (lethal, hard, soft, cosmetic). Ceilings INCLUDE small
# slack so a 1-2 violation drift doesn't trip the assertion; a
# substantive regression (e.g. +5 HARD) will. **The right direction
# of change is DOWN** — every ceiling drop here represents an
# emitter improvement worth committing.
_CEILINGS: dict[str, tuple[int, int, int, int]] = {
    # RE-BASELINED 2026-09-05 (SR-1422). This row scored an EMPTY hierarchical
    # root — 1499 bytes, 0 parts — so `(1, 33, 22, 50)` was never a measurement
    # of anything; it described the fixture back when it still fit on one sheet.
    # First honest reading of its 29 parts across sheet_p1 + sheet_p2:
    #   (0, 16, 3, 23)  HARD = label_over_annotation 11,
    #                          annotation_over_foreign_body 4, wire_through_body 1
    # SR-1559 (2026-09-11): HARD 16 -> 17. detect_text_eclipse is a production
    # default now, and its structural-demotion revoke re-promotes ONE
    # power_symbol_inside_body on this fixture (a glyph inside a body whose
    # label also collides with text). Emission is byte-identical; the measured
    # lex is (0, 17, 3, 22) — SOFT/COSMETIC unchanged or lower. Confirmed green
    # on the pre-SR-1559 tree first.
    # SR-2156 (2026-10-21): HARD 17 -> 18. The new HARD unconnected_wire_endpoint
    # prices a wire end on sheet_p2 that touches nothing; kicad-cli sch erc reports
    # unconnected_wire_endpoint on the same wire. Emission is unchanged.
    "adjacent_subsystems_share_nets":   (0, 18, 3, 30),
    # RE-RECORDED 2026-09-05 (SR-1421). SR-1390 (`8e0fa01c`) ungated the stub elbow
    # that prevents a rail merge, and this row went red on the COSMETIC tier —
    # on an IMPROVEMENT. Bisected exactly (the row runs in ~2 s):
    #
    #                          LETHAL  HARD  SOFT  COSMETIC
    #   c20564f9  (parent)          0    42     3        35
    #   8e0fa01c  (SR-1390)           0    26     3        79
    #   old ceiling                 1    56    20        65
    #
    #     HARD      label_over_annotation  40 -> 24   (sixteen fewer)
    #     COSMETIC  sub_threshold_graze    23 -> 67
    #
    # SR-1390 traded 16 HARD `label_over_annotation` down into cosmetic
    # near-misses. Lexicographically (0,26,3,79) beats (0,42,3,35) decisively —
    # HARD dominates COSMETIC everywhere else in this repo. The per-tier
    # assertion below cannot express that trade, so it failed on good news.
    #
    # The three improved tiers are pinned AT the measurement so the win is
    # locked in and a slide back to 42 HARD fails; only COSMETIC is loosened,
    # with headroom because `sub_threshold_graze` counts near-misses and is the
    # noisiest tier. A re-record that only loosened would have thrown the win
    # away. Making the assertion lexicographic for the whole file is the real
    # fix and is tracked separately in SR-1421.
    # SR-2156 (2026-10-21): HARD 26 -> 28, two new HARD unconnected_wire_endpoint —
    # the same two wires kicad-cli sch erc flags. Emission is unchanged.
    "mcu_with_12_decouplers":           (0, 28, 3, 85),
    "wide_bus_across_4_chips":          (1, 3, 60, 50),
    # RE-BASELINED 2026-09-05 (SR-1422), same reason — this row also scored an
    # empty root while 52 parts sat on the sub-sheets. First honest reading:
    #   (0, 8, 3, 13)   HARD = body_overlap 2, body_over_foreign_pin 4,
    #                          label_over_annotation 2
    # HARD RISES 6 -> 8, and that is not the emitter getting worse: the old 6
    # described a single-sheet artifact that no longer exists. Everything else
    # ratchets DOWN (lethal 2 -> 0, soft 40 -> 3, cosmetic 20 -> 13+headroom),
    # so the first measurement is also the first floor.
    #
    # LETHAL pinned at 0 deliberately — see `_KNOWN_REAL_LETHAL_BUGS` below.
    "power_tree_3_ldos_8_consumers":    (0, 8, 3, 20),
    # D5: 3-chip bus, U2 rotated 90°. Exercises rotated-pin axis
    # discrimination for the body-pin-axis check, which determines
    # whether STRUCTURAL_PIN_LABEL downgrade fires for labels on
    # the vertical pin axes of the 90°-rotated chip.
    "rotated_chips_mixed_bus":          (1, 45, 70, 190),
    # D6: large IC + many tightly-packed neighbors. Exercises the
    # closest-body owning-body Chebyshev index on a layout with
    # multiple bodies competing for nearby pin tips. Also surfaces
    # heavy inter_net_wire_crossing pressure (26 in baseline) plus
    # dense_anchor_cluster on stacked decap +3V3/GND symbols plus
    # label_over_annotation (VBAT crashing into C8 reference text).
    "long_pin_ic_with_neighbors":       (2, 45, 55, 50),
}


# Documented genuine bugs the corpus has surfaced. Tracked so that
# future emitter improvements clear them; in the meantime the
# ceiling above leaves slack for one to keep showing.
#
# SR-1422 STATUS, 2026-09-05: the one entry below **no longer reproduces**, and
# its slack was doing harm rather than good. The row it belongs to was scoring
# an empty root sheet, so the bug had no observer at all — the lethal slack of 2
# could never have been spent. Re-measured on the real sub-sheets, on the gate's
# own detector surface AND on the full default surface (which is the one that
# has `detect_net_merge` ON — the very kind this bug is): **lethal 0, no
# net-merge violations either way.** The ceiling now pins lethal at 0, so a
# return of this bug fails the gate instead of fitting inside its allowance.
# The description is kept because it is the only record of what the failure
# looked like.
_KNOWN_REAL_LETHAL_BUGS: dict[str, list[str]] = {
    "power_tree_3_ldos_8_consumers": [
        # The emitter routes a VIN wire vertically through coord
        # (40.64, 91.44), which happens to be where the +3V3 PWR_FLAG
        # anchors. KiCad silently merges VIN and +3V3 via connect-by-
        # coord. Surfaces only when the trace solver's L-router picks
        # a column that aligns with a foreign power-flag pin — a real
        # routing bug, not a classifier artifact.
        "VIN wire (40.64, 81.28→119.38) crosses +3V3 PWR_FLAG pin "
        "at (40.64, 91.44)",
    ],
}


@pytest.fixture(scope="module")
def render_root() -> Path:
    return render_dir(_PHASE_RENDER_SLUG, datetimed_label("dense"))


def _assert_every_part_is_scored(
    fixture_name: str, spec_path: Path, sheets: list[Path],
) -> None:
    """Every ref the spec declares must appear on some sheet being scored.

    SR-1422's guard, and the durable half of that fix. Without it the gate
    re-vacates the moment another fixture crosses the auto-split threshold: the
    scored file becomes a hierarchical root with no parts, every tier reads 0,
    and a ceiling like `(1, 33, 22, 50)` is satisfied by an empty page. Two of
    these six rows were in exactly that state — `adjacent_subsystems_share_nets`
    (29 parts on the sub-sheets) and `power_tree_3_ldos_8_consumers` (52), the
    latter being the row that carries this file's one documented real LETHAL
    bug, which therefore had no observer at all.

    A part COUNT is not enough: power symbols and PWR_FLAGs contribute `lib_id`
    entries of their own, so a count check passes on the wrong set. Match the
    declared refs.
    """
    declared = {p["ref"] for p in json.loads(spec_path.read_text())["parts"]}
    text = "".join(s.read_text() for s in sheets)
    missing = sorted(r for r in declared
                     if f'(property "Reference" "{r}"' not in text)
    assert not missing, (
        f"{fixture_name}: {len(missing)} of {len(declared)} declared parts are "
        f"on no scored sheet ({missing[:8]}). Scored "
        f"{[s.name for s in sheets]}. A gate that scores a sheet its parts are "
        f"not on asserts nothing — see SR-1422."
    )


def _score_with_overlay(
    fixture_name: str,
    *,
    render_root: Path,
    out_dir: Path,
) -> BoundaryScore:
    """Build the fixture, score it, emit overlay PNGs + JSON.

    Returns the :class:`BoundaryScore` for the calling test to assert
    on. Side effects: writes
    ``<render_root>/<fixture>.png`` (base render),
    ``<render_root>/<fixture>_HARD.png`` (LETHAL+HARD overlay),
    ``<render_root>/<fixture>_ALL.png`` (all tiers),
    ``<render_root>/<fixture>_violations.json`` (per-violation detail).
    """
    spec = _FIXTURE_DIR / f"{fixture_name}.spec.json"
    root_sch, _ = build_and_pool(
        spec, project_name=fixture_name, out_dir=out_dir,
        use_trace_solver=True,
    )
    # SR-1422: `build_and_pool` hands back the project ROOT. Once a fixture grows
    # past the auto-split threshold the build emits a HIERARCHICAL project and
    # that root is 1499 bytes of sheet boxes with zero parts — so scoring it
    # measured nothing, and two of these six rows passed on an empty file for as
    # long as they had been splitting. Score every sheet the build wrote.
    sheets = sorted(Path(out_dir).rglob("*.kicad_sch"))
    _assert_every_part_is_scored(fixture_name, spec, sheets)
    # This corpus scores the LEGACY build_project / trace-solver emitter, whose
    # dense fixtures carry un-fixed pin-stub rakes + wire crossings that the
    # sch_gd path drives to 0 but this emitter does not. The _CEILINGS were
    # baselined on the PRE-Phase-4 detector surface (net_merge / wire_over_pin_stub
    # / wire_body_lethal OFF — rakes stay HARD, crossings SOFT). Phase 4 (2026-06-09)
    # made those three the canonical score_schematic DEFAULT (the sch_gd artifact-
    # lethal surface); promoting the legacy emitter's pre-existing rakes/crossings
    # to LETHAL would blow the lethal ceiling spuriously. Keep the legacy surface
    # explicit so this test measures the legacy emitter as it was baselined.
    # The ceilings are per-PROJECT, so summing across sheets is what keeps a
    # split fixture comparable to the single-sheet baseline it was recorded at.
    score = BoundaryScore()
    for sheet in sheets:
        part = score_schematic(sheet, detect_net_merge=False,
                               detect_wire_over_pin_stub=False,
                               detect_wire_body_lethal=False,
                               # SR-1534/SR-1535/SR-1536 (2026-09-08) made these two
                               # the canonical default as well; the same
                               # reasoning pins them OFF here — the legacy
                               # emitter's 4-7 wire_over_power_glyph per dense
                               # fixture predate the ceilings.
                               detect_overlay_short=False,
                               detect_ink_overlaps=False)
        score.lethal.extend(part.lethal)
        score.hard.extend(part.hard)
        score.soft.extend(part.soft)
        score.cosmetic.extend(part.cosmetic)

    for sheet in sheets:
        stem = (fixture_name if sheet == root_sch
                else f"{fixture_name}_{sheet.stem}")
        base_png = render_root / f"{stem}.png"
        try:
            render_schematic(sheet, base_png, dpi=200)
        except Exception as e:
            warnings.warn(
                f"render_schematic skipped for {stem}: {e}; overlays will be "
                f"missing. Install kicad-cli + pdftoppm to enable.",
                stacklevel=2,
            )
            continue
        if not base_png.exists():
            continue
        sheet_score = score_schematic(sheet, detect_net_merge=False,
                                      detect_wire_over_pin_stub=False,
                                      detect_wire_body_lethal=False)
        sheet_pool = build_pool_from_sch(sheet)
        render_with_violation_overlay(
            sheet_score, sheet_pool, base_png,
            render_root / f"{stem}_HARD.png",
            dpi=200, tiers={Tier.LETHAL, Tier.HARD},
        )
        render_with_violation_overlay(
            sheet_score, sheet_pool, base_png,
            render_root / f"{stem}_ALL.png", dpi=200,
        )
    score.write_json(render_root / f"{fixture_name}_violations.json")
    return score


def _format_breakdown(score: BoundaryScore) -> str:
    """Inline summary of which kinds populate each tier — useful in
    assertion failure messages."""
    parts = []
    for tier_name, items in (
        ("LETHAL", score.lethal), ("HARD", score.hard),
        ("SOFT", score.soft), ("COSMETIC", score.cosmetic),
    ):
        if items:
            kinds = Counter(v.kind.value for v in items)
            parts.append(f"{tier_name}={dict(kinds)}")
    return "; ".join(parts) if parts else "(no violations)"


@pytest.mark.parametrize("fixture_name", sorted(_CEILINGS.keys()))
def test_dense_fixture_score_under_ceiling(
    fixture_name: str, render_root: Path, tmp_path: Path,
):
    """Build the fixture, score it, assert each tier is at or below
    the documented baseline ceiling.

    A failure here usually means the emitter regressed (more
    violations than the baseline). Investigate via the emitted
    overlay PNG before bumping the ceiling — the dense corpus exists
    to catch density-induced regressions, not to be silently
    appeased."""
    score = _score_with_overlay(
        fixture_name, render_root=render_root, out_dir=tmp_path,
    )
    ceiling = _CEILINGS[fixture_name]
    got = score.lex_tuple()

    for tier_idx, tier_name in enumerate(
        ("lethal", "hard", "soft", "cosmetic"),
    ):
        assert got[tier_idx] <= ceiling[tier_idx], (
            f"{fixture_name}: {tier_name} count {got[tier_idx]} "
            f"exceeds ceiling {ceiling[tier_idx]}. Lex tuple = {got}, "
            f"ceiling = {ceiling}. Breakdown: "
            f"{_format_breakdown(score)}"
        )


def test_baseline_summary_lex_tuples(render_root: Path, tmp_path: Path):
    """Single-test that scores all 4 fixtures and prints the lex
    tuples to stdout. Reads cleanly in ``pytest -v -s`` output for
    a quick reference of where the corpus stands.

    Doesn't assert anything beyond "each fixture builds and scores
    without crashing." The per-fixture ceilings live in the
    parametrized test above."""
    lines: list[str] = []
    for fixture_name in sorted(_CEILINGS.keys()):
        score = _score_with_overlay(
            fixture_name, render_root=render_root, out_dir=tmp_path,
        )
        lines.append(
            f"  {fixture_name:40} lex={score.lex_tuple()} "
            f"({_format_breakdown(score)})"
        )
    print("\nDense corpus baseline:\n" + "\n".join(lines))
