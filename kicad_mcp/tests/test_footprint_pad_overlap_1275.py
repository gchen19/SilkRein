"""SR-1275/SR-1463 — a catalog footprint whose own pads overlap is a short we ship.

`_lqfn40_rvf_pads()` laid the TPS546C23's 40 perimeter pads out as four
independent rows/columns, and the corner pads of adjacent sides physically
intersected — 0.075 x 0.075 mm of shared copper at pads 1/40, 12/13, 20/21 and
32/33. On a 35 A synchronous buck that is **SW tied to GND**, and it was in the
*footprint*, so every board resolving `LQFN-40_RVF` inherited it.

The catalog entry already said the template was not DRC-verified. That is the
point: **a comment is not a gate.** Nothing refused to build with it, nothing
warned at resolve time, and it took a corpus-wide DRC sweep (SR-1200) to notice.

## The overlap was a misread callout, and the drawing always said so

SR-1275 shipped a declared-broken footprint because the datasheet's own numbers
looked self-intersecting: p98's ``40X (0.6)`` pads on a ``36X (0.5)`` pitch
inside an "overall" ``(4.8) x (6.8)`` land leaves the corner pairs 0.075 mm of
shared copper, and no reading of those callouts clears it. Two sessions
concluded the land could not be built without TI's land-pattern table.

``(4.8)`` and ``(6.8)`` are not the outer envelope. They are the column and row
CENTRE-TO-CENTRE spans — the envelope measures 6.0 x 7.4 — so the columns sit at
+-2.40 and the rows at +-3.40, not +-2.10 and +-3.10. Every corner pair then
clears by 0.225 mm on each axis and the land is perfectly manufacturable.

What settled it was measuring the pads TI *drew* rather than the numbers TI
labelled: `scripts/extract_land_pattern.py` reconstructs each pad from the
closed loop of 4 edges + 4 ``R0.05`` corner arcs on the vector art of p98 and
reports it in mm at the sheet's ``SCALE:12X``. It recovers all 41 shapes,
including the ``(3.3) x (5.3)`` thermal pad, to four decimals.

`test_the_land_matches_the_drawn_geometry` pins that measurement, and the
Package Outline agrees independently: p97's terminals are ``40X 0.5/0.3`` long
inside a 5.0 x 7.0 body, so a terminal's inner edge is at 2.10 in x and 3.10 in
y — which is the land pad's inner EDGE (2.40 - 0.30), never its centre. That
confusion of an inner edge for a centre is the entire defect.
"""
from __future__ import annotations

import warnings
from itertools import pairwise

import pytest

from kicad_mcp.authoring.pcb.footprint_catalog import _lqfn40_rvf_pads
from kicad_mcp.authoring.pcb.footprint_registry import (
    pad_overlaps,
    register_footprint,
)
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG,
    STATIC_FOOTPRINT_FAMILIES,
)

PITCH = 0.5


def _perimeter():
    return [p for p in _lqfn40_rvf_pads() if p[0] != "41"]


# --- the generic gate -------------------------------------------------------

#: Families excused from the gate. **Empty, and it should stay that way.**
#: `LQFN-40_RVF` was the one entry here; SR-1463 measured the real land off the
#: datasheet's vector art and it does not overlap. An entry added back here is a
#: short this repo ships knowingly — `test_the_declared_overlaps_are_still_real`
#: makes a stale one fail rather than quietly excuse a fixed family.
_KNOWN_OVERLAPPING: set[str] = set()


def test_no_shipped_catalog_footprint_has_overlapping_pads():
    """THE gate. Every family this repo ships must have electrically distinct
    pads that do not share copper — checked over the whole static catalog, so
    the next entry with this defect fails on purpose instead of being described
    in a comment.

    `_KNOWN_OVERLAPPING` is empty since SR-1463 and there is no reason for it to
    grow again: the one family that was in it turned out to be a misread
    callout, not an unbuildable land.
    """
    offenders = {}
    for key in sorted(STATIC_FOOTPRINT_FAMILIES):
        if key in _KNOWN_OVERLAPPING:
            continue
        hits = pad_overlaps(FOOTPRINT_CATALOG[key].get("pads") or [])
        if hits:
            offenders[key] = hits
    assert not offenders, (
        "these footprints short every net that lands on the named pads: "
        + "; ".join(
            f"{k}: " + ", ".join(f"{a}/{b} by {dx:g}x{dy:g} mm"
                                 for a, b, dx, dy in v[:4])
            for k, v in offenders.items()))


def test_the_declared_overlaps_are_still_real():
    """Any family excused above must still actually overlap, or the excuse is
    stale — the "a comment is not a gate" failure SR-1275 is about, one level up.

    Vacuous today by design (`_KNOWN_OVERLAPPING` is empty). It stays because
    the set is what would grow if somebody declared their way past the gate
    instead of measuring, and SR-1463 is the evidence that measuring wins.
    """
    for key in sorted(_KNOWN_OVERLAPPING):
        assert pad_overlaps(FOOTPRINT_CATALOG[key].get("pads") or []), (
            f"{key} no longer overlaps — drop it from _KNOWN_OVERLAPPING")


def test_the_lqfn40_corners_clear_by_the_measured_margin():
    """SR-1463. The four corner pairs that used to share copper, named.

    `pad_overlaps` only answers yes/no, so it would still pass if a future edit
    left the corners touching by a hair. These are the pairs that were 0.075 mm
    INTO each other; assert the sign flipped and by how much, on both axes.

    0.225 mm is not a chosen number — it falls out of the drawn land: the column
    pad's inner edge is at 2.10 and the row pad's outer edge at 1.875, and the
    same on the other axis. It clears JLCPCB's 0.127 mm copper floor and the
    board's own 0.15 mm Default clearance rule, which is what makes the
    pre-route DRC on tps546c23 go to zero shorts.
    """
    pads = {n: (c, sz) for n, c, sz in FOOTPRINT_CATALOG["LQFN-40_RVF"]["pads"]}
    for a, b in (("1", "40"), ("12", "13"), ("20", "21"), ("32", "33")):
        (ax, ay), (aw, ah) = pads[a]
        (bx, by), (bw, bh) = pads[b]
        dx = abs(ax - bx) - (aw + bw) / 2
        dy = abs(ay - by) - (ah + bh) / 2
        assert dx == pytest.approx(0.225) and dy == pytest.approx(0.225), (
            f"corner {a}/{b}: dx={dx:.4f} dy={dy:.4f} — the land moved")


def test_the_land_matches_the_drawn_geometry():
    """SR-1463. The catalog must agree with what the datasheet DRAWS.

    Measured off the vector art of p98's LAND PATTERN EXAMPLE by
    `scripts/extract_land_pattern.py`, at the sheet's declared SCALE:12X. Every
    number here came back from that reconstruction to four decimals; the two
    the callouts state directly (`40X (0.6) x (0.25)`, `36X (0.5)`) agree, and
    the two that decide the corner do NOT match the old reading of `(4.8)` and
    `(6.8)` as an outer envelope.

    Pinned as data rather than prose because the previous version of this
    footprint was wrong for two sessions with an accurate description of how it
    was derived sitting right above it.
    """
    perim = _perimeter()
    assert len(perim) == 40
    for _n, _c, (w, h) in perim:
        assert sorted((w, h)) == [0.25, 0.60], (w, h)

    cols = sorted({c[0] for _n, c, sz in perim if sz[0] == 0.60})
    rows = sorted({c[1] for _n, c, sz in perim if sz[1] == 0.60})
    assert cols == [-2.40, 2.40], f"column centres moved: {cols}"
    assert rows == [-3.40, 3.40], f"row centres moved: {rows}"

    # ... and the spans the Package Outline states independently (p97).
    col_y = sorted({round(c[1], 3) for _n, c, sz in perim if sz[0] == 0.60})
    row_x = sorted({round(c[0], 3) for _n, c, sz in perim if sz[1] == 0.60})
    assert len(col_y) == 12 and col_y[-1] - col_y[0] == pytest.approx(5.5)
    assert len(row_x) == 8 and row_x[-1] - row_x[0] == pytest.approx(3.5)
    assert all(round(b - a, 6) == PITCH for a, b in pairwise(col_y))
    assert all(round(b - a, 6) == PITCH for a, b in pairwise(row_x))

    ep = [p for p in _lqfn40_rvf_pads() if p[0] == "41"]
    assert len(ep) == 1 and ep[0][2] == (3.3, 5.3)


def test_the_land_extends_past_the_body_by_a_toe_not_a_guess():
    """The cross-check that fails at the OLD centres, kept as a gate.

    The corrected land is only credible because two independent readings of the
    datasheet agree on it. p97 puts the terminals `40X 0.5/0.3` long inside a
    5.0 x 7.0 body, so a terminal's inner edge sits 0.4 mm in from the body edge
    — 2.10 in x, 3.10 in y. Those are exactly the land pads' INNER edges, and
    the land then runs 0.20 mm past the body edge as a toe fillet.

    At the old +-2.10 / +-3.10 pad CENTRES the land would stop 0.10 mm short of
    the body edge and cover only the inner half of every terminal, which is the
    tell that 2.10 was an edge misread as a centre.
    """
    perim = _perimeter()
    body_x, body_y, term_len = 5.0, 7.0, 0.4
    for _n, (cx, cy), (w, h) in perim:
        if w == 0.60:                      # left/right column pad
            inner, outer = abs(cx) - w / 2, abs(cx) + w / 2
            assert inner == pytest.approx(body_x / 2 - term_len)
            assert outer - body_x / 2 == pytest.approx(0.20)
        else:                              # top/bottom row pad
            inner, outer = abs(cy) - h / 2, abs(cy) + h / 2
            assert inner == pytest.approx(body_y / 2 - term_len)
            assert outer - body_y / 2 == pytest.approx(0.20)


def test_the_overlap_detector_actually_detects():
    """A gate that cannot fail is the bug it is preventing. Two pads sharing
    copper must be reported, with the overlap extent on each axis."""
    pads = [("1", (0.0, 0.0), (1.0, 1.0)), ("2", (0.8, 0.0), (1.0, 1.0))]
    hits = pad_overlaps(pads)
    assert len(hits) == 1
    a, b, dx, dy = hits[0]
    assert {a, b} == {"1", "2"}
    assert dx == pytest.approx(0.2) and dy == pytest.approx(1.0)


def test_touching_edges_are_not_an_overlap():
    """The control: abutting pads share a boundary, not copper. Without this
    the gate would flag every dense land pattern."""
    pads = [("1", (0.0, 0.0), (1.0, 1.0)), ("2", (1.0, 0.0), (1.0, 1.0))]
    assert pad_overlaps(pads) == []


def test_pads_sharing_a_NUMBER_may_overlap():
    """KiCad models one electrical pad split across several apertures (a
    paste-subdivided thermal pad) as same-numbered pads that are MEANT to
    touch. Flagging those would make the gate unusable."""
    pads = [("41", (0.0, 0.0), (1.0, 1.0)), ("41", (0.5, 0.0), (1.0, 1.0))]
    assert pad_overlaps(pads) == []


def test_registration_is_deliberately_silent_about_overlap():
    """Why the gate is a catalog test and NOT a check in `register_footprint`.

    A first cut warned at registration and immediately fired on a footprint
    that is perfectly correct: KiCad's own
    `Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal`
    overlaps A1/B12, A4/B9, A9/B4 and A12/B1 by 0.6 x 1.15 mm **on purpose** —
    the receptacle's A and B rows carry the same net there (GND, VBUS), so one
    physical pad serves both. Every `solar_charger` build warned.

    The lesson is about the predicate, not the noise: overlapping pads with
    different NUMBERS are a short only when those numbers carry different NETS,
    and `register_footprint` cannot see nets. So the check belongs where the
    numbering is ours and the corner nets are known distinct — the static
    catalog — and the dynamic path stays silent. Pinned so it is not re-added.
    """
    entry = {"pads": [("1", (0.0, 0.0), (1.0, 1.0)),
                      ("2", (0.5, 0.0), (1.0, 1.0))],
             "attr": "smd", "namespace": "test:OVERLAP_1275"}
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            register_footprint("_test_overlap_1275", entry)
        assert not [w for w in caught if "overlapping pads" in str(w.message)], (
            "register_footprint must not warn on pad overlap — a real KiCad "
            "library footprint (USB-C receptacle) overlaps same-net pads by "
            "design, and this path cannot tell that from a short")
    finally:
        FOOTPRINT_CATALOG.pop("_test_overlap_1275", None)


def test_the_usb_c_receptacle_is_why_pad_numbers_alone_cannot_decide():
    """The measurement itself, kept as a fixture rather than a war story: the
    same geometry predicate that catches SR-1275 flags this correct footprint, so
    any future net-blind refusal has a counterexample waiting."""
    from kicad_mcp.authoring import library_footprint  # noqa: F401
    pads = [("A1", (0.0, 0.0), (0.6, 1.15)), ("B12", (0.0, 0.0), (0.6, 1.15))]
    assert pad_overlaps(pads), (
        "two different-numbered pads at the same place must still be reported "
        "by the geometry helper — it is the CALLER's job to know they share a "
        "net")
