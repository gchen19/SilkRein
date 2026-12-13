"""Is a LINE of same-net anchors actually a PILE? (SR-1429)

``boundary_score._escalate_stacked_annotations`` raises a HARD
``dense_anchor_cluster`` when N same-net glyphs chain-cluster on one edge. Its
only discriminator used to be the cluster's ASPECT RATIO — one axis under
:data:`_STACKED_NARROW_AXIS_MM` reads as "a line of anchors" rather than "spread
over an area" — with no term for spacing anywhere in the path. The response was
therefore flat: it fired identically on glyphs overlapping by 2 mm and on glyphs
with 4 mm of clear air between them.

This module holds the missing term. It is a sibling rather than more lines in
``boundary_score.py`` because that module is over the SR-1665 size ratchet's
1,500-line threshold, and a new discriminator is a feature, not a bug fix.
"""
from __future__ import annotations

from itertools import pairwise

# Narrower axis of a cluster bbox at or below this reads as "a line of anchors"
# rather than "spread over an area".
_STACKED_NARROW_AXIS_MM = 2.0

# Smallest air gap between neighbouring glyphs on such a line that still reads as
# separated. Below it (including any overlap) the line is a pile.
#
# Calibrated 2026-09-05 (SR-1429) against every real cluster in both corpora, and
# re-measured 2026-09-20 on main@24e4ad27 from inside the detector, on the exact
# cluster each corpus violation names:
#
#     lt8640     3 'VIN' labels, 21.6 x 0.0 mm    min adjacent gap  +4.382 mm
#     tps546c25  3 'GND' glyphs,  0.0 x 17.8 mm   min adjacent gap  +1.080 mm
#     tps65263   4 'VIN' labels,  0.0 x 10.2 mm   min adjacent gap  +0.711 mm
#
# tps65263 is the tightest legitimate cluster in either corpus — four VIN
# labels, one per pin at the symbol's own pin pitch — and it renders with clear
# white space between the rows. A pile, by contrast, has a NEGATIVE gap. There
# is deliberately a margin rather than a bare ``< 0``, because the pass exists
# precisely because a bbox underestimates rendered extent.
_STACKED_MIN_GAP_MM = 0.5


def line_cluster_min_gap(cluster, cluster_w: float, cluster_h: float) -> float:
    """Smallest air gap between adjacent glyphs along a LINE cluster's long axis.

    Negative ⇒ neighbouring glyphs overlap. Callers only use this once the
    cluster is known to be a line (one axis within
    :data:`_STACKED_NARROW_AXIS_MM`), so ordering along the long axis is the
    reading order.

    ``inf`` when the cluster has fewer than two members, so a degenerate group
    can never be reported as stacked.
    """
    along_x = cluster_w >= cluster_h
    # Along x the gap is (next.left - prev.right); along y (next.top - prev.bottom).
    lo, hi = (0, 2) if along_x else (1, 3)
    ordered = sorted(cluster, key=lambda o: o.anchor[lo])
    gap = float("inf")
    for a, b in pairwise(ordered):
        gap = min(gap, b.bbox[lo] - a.bbox[hi])
    return gap
