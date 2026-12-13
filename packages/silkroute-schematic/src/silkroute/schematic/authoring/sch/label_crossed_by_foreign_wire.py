"""SR-2461 — a plain net label whose TEXT a foreign net's wire crosses the short way.

On the shipped ``tps546c23`` sheet ``SMB_ALERT`` and U1's ``PMB_DATA`` stand
vertical across ADDR0's horizontal run, and ``AVIN`` across a foreign run at C8:
the wire passes straight through the word, perpendicular to the way it reads. To
the eye the label sits ON that wire — the shape the blind judge named on the
pre-SR-2530 sheet ("PMB_DATA label is laid horizontally across R4's VIN lead").

No scorer kind reports it. ``pair_classify._wire_x_label`` prices a foreign wire
under a label by shared AREA (SOFT ``label_over_foreign_wire`` at 0.5 mm²), and a
wire box is 0.1 mm thick: across a 1.27 mm font it shares ~0.15 mm², a
``sub_threshold_graze``. SR-2210 added the wire that runs ALONG the text (a
collinear run inside the ink band); SR-2036's ``wire_across_label_flag`` covers a
global / hierarchical FLAG crossed the short way, and deliberately not a plain
label, whose pool box is its text plus an invisible connection pad. This module
is the plain-label twin of SR-2036, measured on the label's INK rather than its
box:

* the label is a plain ``label`` (``Kind.LABEL``);
* its ink box is the one SR-2177 measured against ``kicad-cli sch export svg``:
  along the reading axis the text zone (``_label_text_zone``, the bbox minus the
  connection pad) less :data:`SIDE_BEARING_MM` at each end, across it the ink
  band (``label_struck_by_own_wire._ink_band``: ``[-0.82, +0.18]·font`` about the
  anchor line);
* the wire is FOREIGN, by ``wire_across_flag``'s test: nothing names it with the
  label's net and it is not on the wire run the label's anchor sits on;
* it runs PERPENDICULAR to the reading axis, its centre line inside the ink
  box's reading-axis span, and it covers at least :data:`CROSS_MIN_FRACTION` of
  the ink band's height — a wire that merely ends at the baseline or the cap
  line touches the word, it does not cross it.

A parallel wire is never this kind (``label_over_foreign_wire``, SR-2210), nor is
a wire through the label's anchor (``label_anchor_on_foreign_wire``, LETHAL: it
is a side bearing short of the ink), so the three cannot report one wire twice.

One ``label_crossed_by_foreign_wire`` per (label, foreign wire run), located
where the wire's centre line meets the anchor line.

TIER — SOFT. The neighbours: ``wire_across_label_flag`` (the same crossing on a
flag) and ``label_over_foreign_wire`` (the lengthwise overlap) are SOFT;
``label_struck_by_own_wire`` is HARD because a wire ALONG the text strikes the
whole word through. A perpendicular wire strikes one glyph column: the word
still reads, what suffers is which net it appears to name. It is a defect
signal, not a drawing idiom: none of the 18 ``hand_wired`` references carries
it, against 19 of the 101 emit goldens (41 crossings); the generated
``good_placement`` scaffolds carry it on 5 of 43 (12). The census and its
ratchet are ``tests/test_label_crossed_by_foreign_wire_2461.py``.

ACCURACY, against the oracle over the 101 goldens (757 plain labels): the band
across the text is the SVG's to 0.01 mm; the reading-axis span is the pool's
fixed-advance text length, which runs up to 1.9 mm short of the drawn ink on a
long name. All 41 modelled crossings are crossings of drawn ink, and the oracle
finds 2 more at the far end of a word (lt8640s ``SW``, opamp_difference
``V-``): the kind under-reports there and never invents one.

REPORTER-ONLY, the ``wire_detour`` / ``wire_across_label_flag`` shape:
``score_schematic(detect_label_crossed_by_foreign_wire=True)`` runs it, which
the eyeball lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and
``corpus_render.diagnose``'s default ink frame). It is OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` frame, absent from ``score_pool`` (so no refine frame can
ask for it), and in neither the legibility floor's nor the rescue's kind set.
Two readers of the ink lens decide emission, and neither can move on it:

* the SR-126 ship guard's ink clause (``ship_guard._worse_on_ink``) compares the
  ``(lethal, hard)`` slice only — a SOFT kind is outside it by construction;
* ``one_global_label`` sums the WHOLE eyeball lex to place its flag, so it pins
  this kind OFF (:data:`one_global_label.REPORT_ONLY_KWARGS`). Left on, promoting
  a crossed plain label to a flag would trade this SOFT for
  ``wire_across_label_flag`` and read as free, moving which label is promoted.

What the refine pass prices (``wire_across_flag.plain_label_crossings``, the
pool-box form, ``power_glyph_refine.LABEL_TEXT_CROSSING_COST``) is unchanged;
making the emitter avoid the crossing is a later lane.
"""
from __future__ import annotations

from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .connection_points import COINCIDENCE_TOL_MM
from .obstacle_pool import Kind, ObstaclePool

#: Blank run between the text zone's ends and the first / last glyph's ink
#: (kicad-cli 10.0.0 SVG, SR-2177: ``VSENSE`` anchored at x = 113.03 inks from
#: 113.25). A wire inside it passes beside the word.
SIDE_BEARING_MM = 0.22

#: Fraction of the ink band's height a perpendicular wire must cover to CROSS
#: the word. One that ends on the anchor line coming from the baseline side
#: covers 0.23 of 1.27 mm (18 %): it touches the word's foot.
CROSS_MIN_FRACTION = 0.5


def ink_box(lab) -> tuple[tuple[float, float], tuple[float, float], bool] | None:
    """``(span, band, horizontal)`` of a plain label's glyph ink: ``span`` the
    reading-axis interval, ``band`` the interval across it. None when the label
    has no text extent."""
    from .boundary_score import _label_text_zone
    from .label_struck_by_own_wire import _horizontal, _ink_band

    zone = _label_text_zone(lab)
    horiz = _horizontal(lab)
    lo, hi = (zone[0], zone[2]) if horiz else (zone[1], zone[3])
    lo, hi = lo + SIDE_BEARING_MM, hi - SIDE_BEARING_MM
    if hi <= lo:
        return None
    return (lo, hi), _ink_band(lab, zone), horiz


def _crossing(box, a, b) -> tuple[float, float] | None:
    """``(along, covered)`` when segment ``a``→``b`` runs perpendicular to the
    label and through its ink ``box``: its reading-axis coordinate, and the
    height of the ink band it covers. None otherwise."""
    (lo, hi), (b0, b1), horiz = box
    ax_r, ax_p = (0, 1) if horiz else (1, 0)        # reading axis, perpendicular
    if abs(a[ax_r] - b[ax_r]) > COINCIDENCE_TOL_MM:  # not perpendicular
        return None
    along = (a[ax_r] + b[ax_r]) / 2.0
    if not (lo < along < hi):
        return None
    covered = min(b1, max(a[ax_p], b[ax_p])) - max(b0, min(a[ax_p], b[ax_p]))
    if covered < CROSS_MIN_FRACTION * (b1 - b0):
        return None
    return along, covered


def crossings(pool: ObstaclePool) -> list:
    """``(label, wire, names, along, covered)`` per (plain label, foreign wire
    run) whose wire crosses the label's ink perpendicular to its text; ``names``
    is the sorted nets that colour the wire (empty: nothing names it). Pool
    insertion order of the labels, then of the wires."""
    from .boundary_score import _build_wire_connectivity, _infer_wire_nets
    from .wire_across_flag import _on_segment

    labels = list(pool.iter_kind(Kind.LABEL))
    if not labels:
        return []
    conn = _build_wire_connectivity(pool)
    _parent, find, wires = conn
    named = _infer_wire_nets(pool, conn)
    segs = [(w, find(ka), ep) for w, ka, _kb in wires
            if (ep := _wire_endpoints(w)) is not None]
    out = []
    for lab in labels:
        box = ink_box(lab)
        if box is None:
            continue
        own = {root for _w, root, seg in segs if _on_segment(lab.anchor, *seg)}
        seen: set = set()
        for w, root, seg in segs:
            if root in own or root in seen:
                continue
            if lab.name in named.get(w.uuid, frozenset()):
                continue
            hit = _crossing(box, *seg)
            if hit is None:
                continue
            seen.add(root)
            out.append((lab, w, sorted(named.get(w.uuid, ())), *hit))
    return out


def detect_labels_crossed_by_foreign_wire(pool: ObstaclePool) -> list[Violation]:
    """SOFT ``label_crossed_by_foreign_wire``, one per (plain label, foreign wire
    run) — see the module docstring. Pure function of the pool."""
    out: list[Violation] = []
    for lab, w, names, along, covered in crossings(pool):
        horiz = lab.rotation_deg % 180 == 0
        at = (along, lab.anchor[1]) if horiz else (lab.anchor[0], along)
        out.append(Violation(
            tier=Tier.SOFT,
            kind=ViolationKind.LABEL_CROSSED_BY_FOREIGN_WIRE,
            items=(lab.uuid, w.uuid),
            overlap_area_mm2=0.0,
            location=at,
            description=(
                f"label '{lab.name}' text is crossed by a wire of "
                f"{'/'.join(names) or 'an unnamed net'} perpendicular to its "
                f"reading direction ({covered:.2f} mm of the glyph height): the "
                f"label reads as sitting on that net"),
        ))
    return out
