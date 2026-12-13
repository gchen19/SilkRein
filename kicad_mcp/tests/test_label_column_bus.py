"""Fast unit tests for the L4 label-column detector ``collinear_label_runs`` — the
pure-geometry half of the same-net label-column → bus consolidation actor (glue, a
final geometry pass). No fixture build, so NOT slow-marked.

The actor itself (glue block, gated on the faithful dense_anchor_cluster count +
netlist-safety + tier-no-rise) is exercised by the corpus floor / netlist-equivalence
suites; here we lock the detector's contract: ≥3 contiguous collinear same-net per-pin
labels are one run; a large gap (foreign pin between) splits it; ports are excluded."""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.ir import LabelGlyph
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import collinear_label_runs


def _lab(x, y, net, *, is_port=False):
    return LabelGlyph(at=(x, y), net=net, is_port=is_port)


def test_vertical_column_of_four_is_one_run():
    labs = [_lab(146.05, y, "SW") for y in (113.03, 115.57, 118.11, 120.65)]
    runs = collinear_label_runs(labs)
    assert len(runs) == 1
    net, axis, run = runs[0]
    assert net == "SW" and axis == "v" and len(run) == 4
    # sorted along the span (y) axis
    assert [l.at[1] for l in run] == [113.03, 115.57, 118.11, 120.65]


def test_below_min_run_is_ignored():
    labs = [_lab(10.0, y, "SW") for y in (0.0, 2.54)]   # only 2
    assert collinear_label_runs(labs) == []


def test_large_gap_splits_into_contiguous_runs():
    # tps65263 VIN shape: a tight bottom run + scattered tips with foreign pins
    # (big gaps) between. Only the contiguous ≥3 run survives.
    ys = [111.76, 139.70, 142.24, 180.34, 182.88, 187.96, 190.50]
    labs = [_lab(257.81, y, "VIN") for y in ys]
    runs = collinear_label_runs(labs)
    # {139.70,142.24} = 2 (dropped); {180.34,182.88,187.96,190.50} gaps 2.54/5.08/2.54
    assert len(runs) == 1
    _, _, run = runs[0]
    assert [l.at[1] for l in run] == [180.34, 182.88, 187.96, 190.50]


def test_gap_just_over_threshold_breaks_run():
    labs = [_lab(0.0, 0.0, "N"), _lab(0.0, 2.54, "N"), _lab(0.0, 8.0, "N")]  # 8.0-2.54=5.46 > 5.1
    assert collinear_label_runs(labs) == []          # left run 2, right run 1


def test_horizontal_column_detected():
    labs = [_lab(x, 50.0, "GNDBUS") for x in (10.0, 12.54, 15.08)]
    runs = collinear_label_runs(labs)
    assert len(runs) == 1
    net, axis, run = runs[0]
    assert axis == "h" and len(run) == 3


def test_port_labels_excluded():
    labs = [_lab(5.0, y, "VOUT", is_port=True) for y in (0.0, 2.54, 5.08)]
    assert collinear_label_runs(labs) == []


def test_different_nets_do_not_merge():
    labs = [_lab(5.0, 0.0, "A"), _lab(5.0, 2.54, "B"), _lab(5.0, 5.08, "A")]
    # A has 2 tips (0.0, 5.08) but a foreign 'B' anchor sits between; still, the
    # detector groups by NET first, so A is {0.0, 5.08} — gap 5.08 ≤ 5.1 → one run
    # of 2 (< min) → nothing. Confirms nets never chain through each other.
    assert collinear_label_runs(labs) == []
