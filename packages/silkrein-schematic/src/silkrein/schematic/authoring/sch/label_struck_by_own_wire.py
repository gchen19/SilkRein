"""SR-2177 — a net label whose TEXT is drawn along its own wire or pin stub.

A plain label at ``(at x y 180) (justify left)`` anchored at the free end of the
wire it names draws its glyphs back over that wire; the same pose at an IC pin
tip draws them over the pin line. KiCad strikes the text through: the wire is not
beside the glyphs, it is inside them. Measured with ``kicad-cli sch export svg``
(10.0.0, the ink oracle) on compensation_network's ``{}`` sheet:

* ``VSENSE`` at (113.03, 97.79): glyph ink x 113.25-120.02, y 96.75-98.02; its
  wire runs y = 97.79 from 113.03 to 120.65 — under 6.77 mm of 6.77 mm of text,
  0.23 mm above the glyph baseline;
* ``VIN`` at U1's VIN pin tip (149.86, 100.33): ink x 150.08-152.68; the pin line
  runs 149.86-153.67 — under all 2.60 mm of it.

Plain-label ink, in every rotation, sits in a band ``[-0.82, +0.18]·font`` across
the anchor line (``-`` = the glyph-top side: up at 0/180, left at 90/270 —
measured on the two sheets above and on bjt_current_mirror's 90° ``IREF``). A wire
ON the anchor line is therefore always inside the glyphs; one a 1.27 mm grid step
off it is always clear (0.23 mm below the baseline, 0.23 mm above the cap line).

Before SR-2177 no kind priced this. ``label_over_foreign_wire`` /
``label_anchor_on_foreign_wire`` skip a SAME-net wire by design (a label IS its
wire's annotation), and LABEL × PIN_STUB has no pair rule at all. So a lever that
traded a dangling stub (SR-2156's HARD) for two struck-through labels scored a strict
improvement.

The rule, per label (local, global or hierarchical):

* the label's TEXT zone (``_label_text_zone`` — the bbox minus the wire-side
  connection pad; its far edge is the scorer's own text-length model) gives the
  reading-axis span the glyphs occupy, starting at the anchor;
* an OWN conductor is a wire whose inferred net set carries the label's name
  (the exact complement of ``_wire_x_label``'s foreign test, so nothing is priced
  twice), or the pin stub whose tip IS the label's anchor (within the in-process
  netlist's ``COINCIDENCE_TOL_MM``). Pin stubs exist in the pool only for ≥3-pin
  symbols; a label over a 2-pin passive's pin runs into its body, which the
  label × body rules already price;
* an own conductor STRIKES the label when it runs parallel to the reading axis
  with its centre line inside the ink band, and the union of those runs covers at
  least ``STRUCK_MIN_MM`` (0.5 mm — past the 0.22 mm leading side bearing and float
  noise) AND ``STRUCK_MIN_FRACTION`` (25 %) of the text span.

The legitimate pose — the wire ENDS at the anchor and the text points away from
it (``label_outward_justify``) — covers zero length of the text span and is never
reported. A perpendicular own wire through the anchor crosses no glyph (the text
starts a side bearing past the anchor) and is not reported either.

One HARD ``label_struck_by_own_wire`` per label, located at the anchor. HARD, not
SOFT: the defect is a word a reader cannot read cleanly — the same rung as
``label_over_label`` at ≥50 % eclipse; not LETHAL because the netlist is what the
drawing says.

REPORTER-ONLY, the ``wire_detour`` / ``wire_across_label_flag`` shape:
``score_schematic(detect_label_struck_by_own_wire=True)`` runs it, which the eyeball
lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and ``corpus_render.diagnose``'s
default ink frame). It is OFF in ``score_schematic``'s own default and in every
``diagnose(..., ink_overlaps=False)`` call, so selection, the rescue, the SR-126 ship
guard and the floors are untouched. Measured with it ON in the selector's frame
(SR-2177): 40 of the 101 routine goldens carry it (223 labels, every one confirmed
against the kicad-cli SVG), 17 of 30 re-swept picks move, and one of those
(bus_with_third_consumer) moves to a combo whose SHIPPED sheet carries two LETHAL
``inter_net_wire_overlap`` the selector's legacy frame (SR-628) does not see — so the
selector adoption is its own lane.
"""
from __future__ import annotations

from .boundary_score import _LABEL_KINDS, _label_text_zone
from .boundary_score_model import Tier, Violation, ViolationKind, _wire_endpoints
from .connection_points import COINCIDENCE_TOL_MM
from .obstacle_pool import _PIN_STUB_HALF_MM, Kind, ObstaclePool

STRUCK_MIN_MM = 0.5
STRUCK_MIN_FRACTION = 0.25

# Plain-label ink band across the anchor line, as a fraction of the font
# (kicad-cli 10.0.0 SVG, 1.27 mm font: 1.04 mm toward the glyph tops, 0.23 mm
# past the anchor line on the baseline side). The pool's label zone is
# ``1.2·h`` tall for text height ``h`` (cap ``h`` + descender ``0.2·h``), so the
# band is expressed against that zone height to follow a non-default font.
_INK_UP_OF_ZONE = 1.04 / 1.82
_INK_DOWN_OF_ZONE = 0.23 / 1.82


def _horizontal(lab) -> bool:
    return lab.rotation_deg % 180 == 0


def _ink_band(lab, zone) -> tuple[float, float]:
    """``(lo, hi)`` of the perpendicular coordinate the label's glyphs ink."""
    if _horizontal(lab):
        p, z0, z1 = lab.anchor[1], zone[1], zone[3]
    else:
        p, z0, z1 = lab.anchor[0], zone[0], zone[2]
    if lab.kind is not Kind.LABEL:
        # A global / hierarchical label's hex frame is centred on the wire and
        # the pool box carries no pad: its whole perpendicular extent is ink.
        return (z0, z1)
    h = z1 - z0
    p -= getattr(lab, "lift_mm", 0.0)        # SR-3146: ``bottom`` text sits above its wire
    return (p - _INK_UP_OF_ZONE * h, p + _INK_DOWN_OF_ZONE * h)


def _stub_ends(stub) -> tuple[tuple[float, float], tuple[float, float]]:
    """``(tip, root)`` of a pin-stub obstacle — its box minus the perpendicular
    keepout half-width on every side; the tip is the obstacle's anchor."""
    x0, y0, x1, y1 = stub.bbox
    d = _PIN_STUB_HALF_MM
    x0, y0, x1, y1 = x0 + d, y0 + d, x1 - d, y1 - d
    tx, ty = stub.anchor
    if (x1 - x0) >= (y1 - y0):
        root = (x1 if abs(tx - x0) <= abs(tx - x1) else x0, ty)
    else:
        root = (tx, y1 if abs(ty - y0) <= abs(ty - y1) else y0)
    return stub.anchor, root


def _run_on_axis(a, b, horizontal: bool, band) -> tuple[float, float] | None:
    """The reading-axis interval of segment ``a``→``b`` when it runs parallel to
    the label and its centre line lies inside ``band``; else None."""
    if horizontal:
        if abs(a[1] - b[1]) > COINCIDENCE_TOL_MM:
            return None
        perp, lo, hi = (a[1] + b[1]) / 2.0, min(a[0], b[0]), max(a[0], b[0])
    else:
        if abs(a[0] - b[0]) > COINCIDENCE_TOL_MM:
            return None
        perp, lo, hi = (a[0] + b[0]) / 2.0, min(a[1], b[1]), max(a[1], b[1])
    if not (band[0] < perp < band[1]):
        return None
    return (lo, hi)


def _covered(span: tuple[float, float], runs: list[tuple[float, float]]) -> float:
    """Length of ``span`` covered by the union of ``runs``."""
    clipped = sorted((max(lo, span[0]), min(hi, span[1])) for lo, hi in runs)
    total, cur_lo, cur_hi = 0.0, None, None
    for lo, hi in clipped:
        if hi <= lo:
            continue
        if cur_hi is None or lo > cur_hi:
            if cur_hi is not None:
                total += cur_hi - cur_lo
            cur_lo, cur_hi = lo, hi
        else:
            cur_hi = max(cur_hi, hi)
    if cur_hi is not None:
        total += cur_hi - cur_lo
    return total


def text_run(lab, a, b) -> tuple[float, float] | None:
    """``(covered, text_len)`` when segment ``a``→``b`` runs along ``lab``'s text —
    parallel to the reading axis, centre line inside the ink band — over at least
    ``STRUCK_MIN_MM`` and ``STRUCK_MIN_FRACTION`` of the text span; else None.

    The single-segment form of the struck-through test, with no net filter: the
    caller decides whose wire it is. SR-2210 prices a FOREIGN wire with it
    (``pair_classify._wire_x_label``), this module an own one."""
    zone = _label_text_zone(lab)
    horiz = _horizontal(lab)
    span = (zone[0], zone[2]) if horiz else (zone[1], zone[3])
    length = span[1] - span[0]
    if length <= 0.0:
        return None
    r = _run_on_axis(a, b, horiz, _ink_band(lab, zone))
    if r is None:
        return None
    covered = _covered(span, [r])
    if covered < STRUCK_MIN_MM or covered < STRUCK_MIN_FRACTION * length:
        return None
    return covered, length


# A pin line longer than this is not inferred from a body edge (the longest pin
# in the corpus symbols is BQ25622's 7.62 mm).
_MAX_INFERRED_PIN_MM = 7.62


def _pin_lines(pool: ObstaclePool) -> list[tuple[tuple, tuple, str]]:
    """``(tip, root, uuid)`` of every part pin LINE the pool can recover.

    A ≥3-pin symbol's pins are ``PIN_STUB`` obstacles. A 2-pin passive's (and a
    mirrored single-unit part's) are not registered — the stub keepout is scoped
    to pin columns — so for a tip with no stub the line is inferred: from the tip
    straight to the nearest edge of the closest body (``_build_pin_owning_body``),
    along the one axis the tip lies outside that body's box. Power-glyph pins
    (``#PWR…``) are skipped; their glyph is not a body."""
    from .boundary_score import _build_pin_owning_body
    out = [(*_stub_ends(s), s.uuid) for s in pool.iter_kind(Kind.PIN_STUB)]
    have = {(round(s[0][0], 2), round(s[0][1], 2)) for s in out}
    owner = _build_pin_owning_body(pool)
    for tip in pool.iter_kind(Kind.PIN_TIP):
        tx, ty = tip.anchor
        if tip.name.startswith("#") or (round(tx, 2), round(ty, 2)) in have:
            continue
        body = pool.get(owner.get(tip.uuid, ""))
        if body is None:
            continue
        bx0, by0, bx1, by1 = body.bbox
        dx = max(0.0, bx0 - tx, tx - bx1)
        dy = max(0.0, by0 - ty, ty - by1)
        if (dx > 0.0) == (dy > 0.0):        # inside the box, or off a corner
            continue
        if dx > 0.0 and by0 <= ty <= by1 and dx <= _MAX_INFERRED_PIN_MM:
            out.append(((tx, ty), (bx0 if tx < bx0 else bx1, ty), tip.uuid))
        elif dy > 0.0 and bx0 <= tx <= bx1 and dy <= _MAX_INFERRED_PIN_MM:
            out.append(((tx, ty), (tx, by0 if ty < by0 else by1), tip.uuid))
    return out


def detect_label_struck_by_own_wire(
    pool: ObstaclePool,
    wire_nets_by_uuid: dict[str, frozenset[str]] | None,
) -> list[Violation]:
    """HARD ``label_struck_by_own_wire`` per label whose text an own-net wire or its
    own pin line runs through (see the module docstring). Pure function of its
    inputs; deterministic order (pool insertion order of the labels)."""
    nets = wire_nets_by_uuid or {}
    wires = [(w, ep) for w in pool.iter_kind(Kind.WIRE_SEGMENT)
             if (ep := _wire_endpoints(w)) is not None]
    labels = [o for o in pool.iter_obstacles() if o.kind in _LABEL_KINDS]
    pins = _pin_lines(pool) if labels else []
    out: list[Violation] = []
    for lab in labels:
        zone = _label_text_zone(lab)
        horiz = _horizontal(lab)
        span = (zone[0], zone[2]) if horiz else (zone[1], zone[3])
        length = span[1] - span[0]
        if length <= 0.0:
            continue
        band = _ink_band(lab, zone)
        ax, ay = lab.anchor
        cands = [(a, b, w.uuid, "wire") for w, (a, b) in wires
                 if lab.name in nets.get(w.uuid, ())]
        cands += [(tip, root, u, "pin line") for tip, root, u in pins
                  if abs(tip[0] - ax) <= COINCIDENCE_TOL_MM
                  and abs(tip[1] - ay) <= COINCIDENCE_TOL_MM]
        runs: list[tuple[float, float]] = []
        who: list[tuple[str, str]] = []
        for a, b, u, what in cands:
            r = _run_on_axis(a, b, horiz, band)
            if r is not None and _covered(span, [r]) > 0.0:
                runs.append(r)
                who.append((u, what))
        if not runs:
            continue
        struck = _covered(span, runs)
        if struck < STRUCK_MIN_MM or struck < STRUCK_MIN_FRACTION * length:
            continue
        what = " and ".join(sorted({w for _u, w in who}, reverse=True))
        out.append(Violation(
            tier=Tier.HARD,
            kind=ViolationKind.LABEL_STRUCK_BY_OWN_WIRE,
            items=(lab.uuid, *(u for u, _w in who)),
            overlap_area_mm2=0.0,
            location=(ax, ay),
            description=(
                f"{lab.kind.value} '{lab.name}' text drawn along its own {what}: "
                f"struck through over {struck:.2f} of {length:.2f} mm"),
        ))
    return out
