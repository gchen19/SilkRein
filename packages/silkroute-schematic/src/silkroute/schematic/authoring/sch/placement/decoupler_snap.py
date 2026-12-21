"""K11 — snap each decoupling cap to its consumer IC.

For every part with ``role="decoupling"``, find the IC it shares a
non-GND power net with and snap the cap to within
:data:`DECOUPLER_PROXIMITY_MM` of that IC. Decouplers without a
detectable consumer keep whatever coordinates the FR loop converged
on.

A cap whose ``decouples`` names its consumer (``"U1"`` / ``"U1.D2"``) gets
that consumer, and that pin, when both are on its rail (SR-2705,
:func:`declared_consumer`). Otherwise consumer resolution is a two-tier search:

1. **Subsystem-mate sharing a power net** — wins regardless of pin
   count. Author intent: same subsystem means "this cap goes here". One
   exception in sch_gd (SR-2797, :func:`_past_a_series_mate`): a two-terminal
   mate in SERIES with the rail (a bead, a sense resistor) yields to a chip
   that has a ``power_in`` pin on that rail.
2. **Highest pin-count IC sharing a power net** (≥3 net memberships,
   so we don't accidentally snap to another passive) — fallback when
   no subsystem-mate exists.

Multiple caps on the same consumer fan out vertically: pad 0 sits
``DECOUPLER_PROXIMITY_MM`` to the right of the IC; each sibling
stacks 5 mm below the previous one. Mutates ``positions`` in place.

Tightens subsystem bboxes (closes K12) and matches the standard PCB
convention that decouplers sit physically adjacent to the power pin
they decouple.
"""
from __future__ import annotations

import itertools
import math
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec, layout_group_of

from ..power_symbols import power_symbol_for

DECOUPLER_PROXIMITY_MM = 6.0
DECOUPLER_SIBLING_GAP_MM = 5.0
CONSUMER_MIN_PIN_COUNT = 3  # Tier-2 candidate must look like an IC, not a passive.


def _consumer_half_width(consumer_ref: str, half_extents: dict) -> float:
    """Half-width of the consumer's bbox. Lets the snap land the
    decoupler OUTSIDE the chip body. Without this the snap places
    caps at consumer.x + 6 mm — which is INSIDE a big chip like
    BQ25622 (~30 mm wide, 15 mm half-width). The downstream
    intra-subsystem and global separators then push the cap far
    away to escape the body overlap, undoing the snap entirely.
    """
    he = half_extents.get(consumer_ref)
    if he is None:
        return 0.0
    return he[0]


def _pin_count_per_ref(nets: list) -> dict[str, int]:
    """Count net memberships per ref (proxy for pin count)."""
    out: dict[str, int] = {}
    for net in nets:
        for ref, _pad in net.nodes:
            out[ref] = out.get(ref, 0) + 1
    return out


def declared_consumer(
    decoupler_ref: str, nets: list, parts_by_ref: dict,
) -> tuple[str, str | None] | None:
    """SR-2705: ``(consumer, pin)`` a cap's own ``decouples`` field names, or None.

    ``decouples: "U1.D2"`` is the author saying which chip, and which supply
    pin, this cap bypasses. The orientation and alignment passes below already
    read it; the SNAP and the de-collision's outward axis did not, so on
    bga100_stm32f103 six caps that each name a VDD ball of U1 resolved to the
    ferrite bead L1 that happened to share their layout group.

    Honoured only when it can be drawn: the consumer is on the sheet and shares
    exactly one non-GND net with the cap. ``pin`` is None when the field names
    no pin (``"U1"``) or names one that is not on that shared net; the caller
    then picks a pin the way it does for an undeclared cap."""
    part = parts_by_ref.get(decoupler_ref)
    dec = getattr(part, "decouples", None)
    if not dec:
        return None
    consumer, _, pin = str(dec).partition(".")
    if consumer == decoupler_ref or consumer not in parts_by_ref:
        return None
    net = _shared_power_net(decoupler_ref, consumer, nets)
    if net is None:
        return None
    if not pin or not any(r == consumer and str(p) == pin for (r, p) in net.nodes):
        return consumer, None
    return consumer, pin


def _resolve_consumer(
    decoupler_ref: str,
    decoupler_subsystem: str | None,
    nets: list,
    pin_counts: dict[str, int],
    parts_by_ref: dict[str, PartSpec],
    *,
    prefer_ic: bool = False,
    stable_order: bool = False,
    positions: dict | None = None,
    catalog=None,
) -> str | None:
    """The consumer a decoupler is drawn at: the one its ``decouples`` field
    names when that can be drawn (SR-2705, :func:`declared_consumer`), else the
    two-tier search of :func:`_tiered_consumer` (same arguments)."""
    declared = declared_consumer(decoupler_ref, nets, parts_by_ref)
    if declared is not None:
        return declared[0]
    return _tiered_consumer(
        decoupler_ref, decoupler_subsystem, nets, pin_counts, parts_by_ref,
        prefer_ic=prefer_ic, stable_order=stable_order, positions=positions,
        catalog=catalog)


def _tiered_consumer(
    decoupler_ref: str,
    decoupler_subsystem: str | None,
    nets: list,
    pin_counts: dict[str, int],
    parts_by_ref: dict[str, PartSpec],
    *,
    prefer_ic: bool = False,
    stable_order: bool = False,
    positions: dict | None = None,
    catalog=None,
) -> str | None:
    """Return the consumer IC ref. Looks at EVERY non-GND net the
    decoupler is on (not just named power rails) — many real
    decouplers connect GND + an auto-named local net like
    ``Net-(C5-Pad1)`` whose other endpoint is a chip's power pin.

    Among same-subsystem mates: with placement known (``positions`` + ``catalog``
    and ``stable_order=False`` — build_sch's snap), snap to the mate whose shared
    power pin is PHYSICALLY NEAREST the cap (deterministic + shortest stub, issue
    SR-41); with ``positions`` but no ``catalog`` (plain legacy, pin-aware snap
    off), nearest consumer BODY CENTRE — same total order without pin resolution
    (SR-994); ``stable_order=True`` (sch_gd) keeps the net-node-first order it is
    baselined against. With no subsystem-mate, the highest-pin-count peer
    (≥CONSUMER_MIN_PIN_COUNT, so we don't snap to another passive) is the fallback.
    Every branch is PYTHONHASHSEED-independent (SR-41/SR-994): iteration is net-node
    first-appearance order, never bare-set order.

    ``prefer_ic=True`` (used by the orientation pass, NOT the snap): among
    subsystem-mates prefer a real IC (≥CONSUMER_MIN_PIN_COUNT) over a
    passive mate like a series pull-up — a decoupler bypasses the chip,
    not the resistor that happens to share its subsystem and rail. Kept
    opt-in because flipping the snap's choice shifts dense layouts
    (solar charger_and_usb_pd 0→2 LETHAL).

    SR-2102: the pin-count fallback never picks a CONNECTOR
    (``bypass_bank._is_connector``, SR-2075: a ``J`` ref or ``role ==
    "connector"``, NOT the symbol library). A header is where a rail ENTERS the
    sheet, not a chip whose supply pin a cap bypasses, and its pin column is
    where its port labels sit: the fallback named the ISP header J2 for C3/C4/C7
    on the SR-2075 repro and the snap seated C7 on J2's MOSI label. With no other
    candidate the cap gets no consumer (None) and keeps its solved position.
    The subsystem tier never DECLINES a connector (SR-2326 below only ranks it
    last): there the author grouped the cap with the connector, and declining
    it moved usb_front_end_c's selection to a combo a blind judge rejected and
    dropped usb_front_end_micro's VBUS cap between J1's port labels (measured
    in SR-2102).

    SR-2326: in the subsystem tier a CONNECTOR mate (``bypass_bank._is_connector``:
    a ``J`` ref or ``role == "connector"``) is a LAST resort. Every branch below
    ranks the non-connector mates and falls back to the connector only when the
    rail has no other subsystem-mate. usb_front_end_c is the case: VBUS runs
    J1 → U2 (USBLC6) → C2, all in ``usb``; net-node order named the jack J1, and
    the snap seated C2 on J1's VBUS pin column, stacking six VBUS labels (HARD
    label_over_label). A jack is where a rail enters the sheet, not the chip a
    bulk cap bypasses. With the jack as the only mate (usb_front_end_micro's
    VBUS) the pick is unchanged. The jack yields only to an IC-like mate
    (≥``CONSUMER_MIN_PIN_COUNT`` pins): beside a sibling cap and no chip
    (decap_posed_held_1853: C1, C2, J1 in one block, U1 outside it) "any
    non-connector" made C1 and C2 each other's consumer, and the decoupler
    template laid them out round each other instead of round the rail.

    SR-2705: a cap whose ``decouples`` names a consumer on the sheet that shares
    its rail never gets here: :func:`_resolve_consumer` answers first.

    SR-2797: with a ``catalog``, the two picks that read no placement (sch_gd's
    ``stable_order`` and ``prefer_ic``) go through :func:`_past_a_series_mate`:
    a two-terminal mate in series with the rail yields to a chip with a
    ``power_in`` pin on it. The placement-ranked picks (build_sch's snap) are
    unchanged.
    """
    from ...sch_gd.bypass_bank import _is_connector
    subsys_mate: Optional[str] = None
    subsys_ic_mate: str | None = None   # SR-2326: first non-connector IC-like mate
    subsys_mates: dict[str, int] = {}   # ref -> pin-membership count
    fallback_scores: dict[str, int] = {}

    for net in nets:
        if net.name.upper() == "GND":
            continue
        # Iterate net-node first-appearance order (deterministic) so "the FIRST
        # subsystem-mate wins" doesn't depend on PYTHONHASHSEED. This used to be
        # a bare hash-ordered set on the ``stable_order=False`` path, which made
        # the legacy snap's pick — and ~6% of the legacy corpus's emitted bytes —
        # vary run to run (SR-994). The order only decides ``subsys_mate`` (the
        # first-mate fallback below); the ranked picks are order-independent.
        seen_refs: set = set()
        iter_refs: list = []
        for (ref, _) in net.nodes:
            if ref not in seen_refs:
                seen_refs.add(ref)
                iter_refs.append(ref)
        member = decoupler_ref in seen_refs
        if not member:
            continue
        for other in iter_refs:
            if other == decoupler_ref:
                continue
            other_part = parts_by_ref[other]
            pc = pin_counts.get(other, 0)
            if (
                decoupler_subsystem is not None
                and layout_group_of(other_part) == decoupler_subsystem
            ):
                if subsys_mate is None:
                    subsys_mate = other
                if (subsys_ic_mate is None and pc >= CONSUMER_MIN_PIN_COUNT
                        and not _is_connector(other_part)):
                    subsys_ic_mate = other
                subsys_mates[other] = pc
            if pc >= CONSUMER_MIN_PIN_COUNT and not _is_connector(other_part):
                fallback_scores[other] = max(fallback_scores.get(other, 0), pc)

    if subsys_mates:
        # SR-2326: a connector mate yields to a non-connector IC-like mate.
        if subsys_ic_mate is not None:
            subsys_mates = {r: c for r, c in subsys_mates.items()
                            if not _is_connector(parts_by_ref[r])}
            if _is_connector(parts_by_ref[subsys_mate]):
                subsys_mate = subsys_ic_mate
        if prefer_ic:
            ic_mates = {r: c for r, c in subsys_mates.items()
                        if c >= CONSUMER_MIN_PIN_COUNT}
            pool = ic_mates or subsys_mates
            return _past_a_series_mate(
                max(pool, key=lambda r: (pool[r], r)), decoupler_ref,
                decoupler_subsystem, nets, pin_counts, parts_by_ref,
                fallback_scores, catalog)
        # issue SR-41: build_sch's snap (``stable_order=False``) used to return the
        # FIRST subsystem-mate in *set* iteration order — PYTHONHASHSEED-dependent.
        # When placement is known (positions + catalog), make the choice both
        # DETERMINISTIC and quality-driven: snap to the mate whose shared power pin
        # is PHYSICALLY NEAREST the cap's current position — the shortest stub,
        # least likely to rake a neighbour's pin column. (A pin-count tie-break
        # alone snaps to the big IC across the sheet → solar 0→2 LETHAL; nearest
        # keeps solar at 0.) Ties: higher pin-count (more IC-like), then ref.
        # ``stable_order=True`` (sch_gd) already has a deterministic net-node-first
        # order it is baselined against — left untouched here.
        if positions is not None and catalog is not None and not stable_order:
            return min(
                subsys_mates,
                key=lambda r: (round(_nearest_shared_pin_dist(
                    decoupler_ref, r, nets, positions, parts_by_ref, catalog), 4),
                    -subsys_mates[r], r))
        if positions is not None and not stable_order:
            # SR-994: the catalog-less legacy snap (pin_aware_decouplers off) used
            # to return the FIRST mate out of a hash-ordered set — the one branch
            # SR-41 didn't reach, and the source of the 30/525 seed-dependent
            # corpus rows. Same idea as above without pin resolution: nearest
            # consumer BODY CENTRE (shortest snap travel). Ties: higher
            # pin-count (more IC-like), then ref.
            return min(
                subsys_mates,
                key=lambda r: (round(_centre_dist(decoupler_ref, r, positions), 4),
                               -subsys_mates[r], r))
        return _past_a_series_mate(
            subsys_mate, decoupler_ref, decoupler_subsystem, nets, pin_counts,
            parts_by_ref, fallback_scores, catalog)
    if fallback_scores:
        return max(fallback_scores, key=lambda r: (fallback_scores[r], r))
    return None


def _past_a_series_mate(
    mate: str, decoupler_ref: str, group: str | None, nets: list,
    pin_counts: dict[str, int], parts_by_ref: dict, ic_scores: dict[str, int],
    catalog,
) -> str:
    """SR-2797: ``mate`` unless it only passes the cap's rail THROUGH and a chip
    on that rail draws from it; then that chip.

    A two-terminal subsystem mate whose other terminal is on another non-ground
    net (a ferrite bead, a sense resistor, an inductor) is in series with the
    rail: the rail goes through it to somewhere else. The part a decoupling cap
    bypasses is one that takes its supply FROM the rail, which the symbol
    library states as a ``power_in`` pin. bga100_stm32f103: +3V3 feeds U1's six
    VDD balls and, through the bead L1, VDDA; the bulk caps C7 and C11 shared
    L1's layout group, resolved to L1, and were drawn beside a header 100 mm
    from U1.

    Narrow on purpose (census in SR-2797, 101 goldens at their recorded combos):
    "any 2-pin mate yields to the best IC on the rail" moves 15 sheets and adds
    a LETHAL to 5; restricted to a series mate it still moves 9 and adds a
    LETHAL to 3, because a regulator's FB / sense input sits on its own output
    rail and takes the output caps away from the inductor. Requiring a
    ``power_in`` pin leaves those where they are (0 sheets move). A sibling cap
    (other terminal on ground) is not in series and never yields here (SR-2326).

    Needs the ``catalog`` for pin types; without one the mate stands. A chip in
    the cap's own layout group is preferred, then pin count, then ref."""
    if catalog is None or pin_counts.get(mate, 0) != 2:
        return mate
    rails = [n for n in nets if n.name.upper() != "GND"
             and any(r == decoupler_ref for (r, _p) in n.nodes)]
    rail_names = {n.name for n in rails}
    beyond = [n.name for n in nets if n.name not in rail_names
              and any(r == mate for (r, _p) in n.nodes)]
    if len(beyond) != 1 or beyond[0].upper() in _GND_NAMES:
        return mate
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
    supplied: dict[str, tuple] = {}
    for net in rails:
        for (r, pad) in net.nodes:
            if r not in ic_scores or r in supplied:
                continue
            part = parts_by_ref[r]
            lib = part.symbol or default_symbol_for(part.ref, part.footprint)
            try:
                kind = catalog.pin_type(lib, str(pad))
            except Exception:
                continue
            if kind == "power_in":
                supplied[r] = (layout_group_of(part) == group and group is not None,
                               ic_scores[r], r)
    if not supplied:
        return mate
    return max(supplied, key=supplied.get)


def _centre_dist(dref: str, consumer: str, positions: dict) -> float:
    """Distance between the decoupler's and the consumer's current centres.
    ``inf`` when either is unplaced (so it never wins the ``min``)."""
    d = positions.get(dref)
    c = positions.get(consumer)
    if d is None or c is None:
        return math.inf
    return math.hypot(c[0] - d[0], c[1] - d[1])


def _nearest_shared_pin_dist(
    dref: str, consumer: str, nets: list, positions: dict,
    parts_by_ref: dict, catalog,
) -> float:
    """Distance from the decoupler's current position to the consumer's NEAREST
    pin on the non-GND net they share — the stub length the snap would create.
    ``inf`` if the shared net or the pins can't be resolved (so it never wins the
    ``min``). Deterministic (reads placed positions + the catalog)."""
    net = _shared_power_net(dref, consumer, nets)
    if net is None:
        return math.inf
    dpos = positions.get(dref)
    if dpos is None:
        return math.inf
    cx, cy = dpos[0], dpos[1]
    best = math.inf
    for (r, pin) in net.nodes:
        if r != consumer:
            continue
        pw = _consumer_pin_world(consumer, pin, positions, parts_by_ref, catalog)
        if pw is None:
            continue
        (px, py), _ = pw
        best = min(best, math.hypot(px - cx, py - cy))
    return best


def _looks_like_decoupler(
    ref: str, nets: list,
) -> bool:
    """Heuristic decoupler detection — broader than role_inference's
    strict GND+power rule. A 2-pin cap with one pin on GND is treated
    as a decoupler regardless of whether the OTHER pin is on a named
    power rail or an auto-named local net.

    Rationale: most schematic decouplers connect GND + a chip's power
    pin. The connecting net is often auto-named like
    ``Net-(C5-Pad1)`` rather than a named rail (``+VSYS``, ``+5V``).
    The strict rule misses these. Snapping any GND-side cap to its
    other-net consumer covers both cases without false positives —
    a non-decoupler 2-pin cap won't have a GND connection.
    """
    if not ref or not ref.startswith("C"):
        return False
    on_nets: list[str] = []
    for net in nets:
        if any(r == ref for r, _ in net.nodes):
            on_nets.append(net.name)
            if len(on_nets) > 2:
                return False
    if len(on_nets) != 2:
        return False
    return any(n.upper() == "GND" for n in on_nets)


def _shared_power_net(dref: str, consumer: str, nets: list):
    """The single non-GND net carrying both the decoupler and its
    consumer (the rail being bypassed). None if ambiguous."""
    found = None
    for net in nets:
        if net.name.upper() == "GND":
            continue
        refs = {r for (r, _p) in net.nodes}
        if dref in refs and consumer in refs:
            if found is not None:
                return None  # >1 shared non-GND net — ambiguous
            found = net
    return found


def _consumer_pin_world(
    consumer: str, pin: str, positions: dict, parts_by_ref: dict, catalog,
) -> Optional[tuple[tuple[float, float], tuple[float, float]]]:
    """(pin_world, outward_unit) for a consumer pin at the consumer's
    CURRENT placement. The lib offset is rotation-only (position-
    independent), so we add it to ``positions[consumer]`` rather than the
    stale ``part.at_mm``. None if the catalog can't resolve the pin."""
    from ..geometry import pin_outward_unit, pin_world_position
    part = parts_by_ref[consumer]
    try:
        px, py = pin_world_position(part, pin, catalog)
        ox, oy = pin_outward_unit(part, pin, catalog)
    except Exception:
        return None
    off_x = px - part.at_mm[0]
    off_y = py - part.at_mm[1]
    cx, cy = positions[consumer]
    return ((cx + off_x, cy + off_y), (ox, oy))


def _snap_pin_aware(
    decoupler_refs: list[str], positions: dict, parts_by_ref: dict,
    nets: list, pin_counts: dict, he: dict, catalog,
    *, stable_order: bool = False, fan_out: bool = False,
) -> set[str]:
    """Pin-aware K11: place each decoupler at the world position of the
    SPECIFIC power pin it bypasses, just outside the body in that pin's
    outward direction. Siblings on a multi-Vcc-pin consumer fan out across
    the pins (one cap per Vcc pin, at ITS own Y/side) instead of stacking
    at the body centre. Returns the set of refs it placed; the caller
    handles the rest via the legacy path.

    This closes the Y-blindness (mcu_quad_decoupling) AND the pin-side
    problem (four_sided_chip) in one pass: outward is per-pin, so a
    bottom-side pin's cap lands below it, a left-side pin's cap to its
    left, etc.

    ``fan_out`` (#427, default OFF): after the seats are taken, :func:`_fan_out_edges`
    lays the caps of each consumer edge out as one row.
    """
    # Group decouplers by (consumer, shared power net), resolving the
    # consumer's Vcc pins on that net to world coords + outward.
    groups: dict[tuple[str, str], dict] = {}
    placed: set[str] = set()
    seated: dict[str, tuple] = {}
    for dref in decoupler_refs:
        dpart = parts_by_ref[dref]
        consumer = _resolve_consumer(
            dref, layout_group_of(dpart), nets, pin_counts, parts_by_ref,
            stable_order=stable_order, positions=positions, catalog=catalog,
        )
        if consumer is None:
            continue
        net = _shared_power_net(dref, consumer, nets)
        if net is None:
            continue
        key = (consumer, net.name)
        if key not in groups:
            pins = []
            names = []
            for (r, pin) in net.nodes:
                if r != consumer:
                    continue
                pw = _consumer_pin_world(consumer, pin, positions, parts_by_ref, catalog)
                if pw is not None:
                    pins.append(pw)  # (pin_world, outward)
                    names.append(str(pin))
            if not pins:
                continue  # catalog couldn't resolve — leave for legacy
            groups[key] = {"pins": pins, "names": names,
                           "count": [0] * len(pins), "decs": []}
        if key in groups:
            groups[key]["decs"].append(dref)

    for (consumer, net_name), g in groups.items():
        pins = g["pins"]
        counts = g["count"]
        # SR-2705: a cap that NAMES its pin (``decouples: "U1.D2"``) takes that pin,
        # and takes it first, so the caps that name none balance over what is left.
        want = {}
        seat = {}
        for dref in g["decs"]:
            dec = declared_consumer(dref, nets, parts_by_ref)
            if dec is not None and dec[1] in g["names"]:
                want[dref] = g["names"].index(dec[1])
        for dref in sorted(g["decs"], key=lambda r: (r not in want, r)):
            dpos = positions[dref]
            # Pick the pin minimizing (assigned-count, distance) — balances
            # caps across Vcc pins, then prefers the nearest.
            best_i = want[dref] if dref in want else min(
                range(len(pins)),
                key=lambda i: (counts[i], math.hypot(
                    pins[i][0][0] - dpos[0], pins[i][0][1] - dpos[1])),
            )
            (pwx, pwy), (ox, oy) = pins[best_i]
            sib = counts[best_i]
            counts[best_i] += 1
            seat[dref] = best_i
            dec_hw, dec_hh = he.get(dref, (0.0, 0.0))
            reach = DECOUPLER_PROXIMITY_MM + abs(ox) * dec_hw + abs(oy) * dec_hh
            # Perpendicular stagger for caps wrapped onto the same pin.
            perp_x, perp_y = -oy, ox
            stag = sib * DECOUPLER_SIBLING_GAP_MM
            positions[dref][0] = pwx + ox * reach + perp_x * stag
            positions[dref][1] = pwy + oy * reach + perp_y * stag
            placed.add(dref)
            seated[dref] = (consumer, pins[best_i], net_name)
        _row_out_declared_bank(want, pins, positions, he, seat)
    if fan_out:
        _fan_out_edges(seated, positions, he, parts_by_ref)
    return placed


#: #427: how far apart the caps of a fanned-out row stand, centre to centre. A cap
#: standing across the row has its Reference on one side and its Value on the other
#: ("100nF" alone is 5.6 mm); at 10.16 mm one cap's Value ran into the next one's
#: Reference on regulator_with_fb_and_indicator, at 12.7 mm (five grid steps) they clear.
FAN_OUT_PITCH_MM = 12.7
#: #427: how much farther out than a lone seat a fanned-out row starts: past the chip's
#: pin-name column (a 4-letter net label is 6.9 mm, a GND glyph on a 7.62 mm stub ends
#: 10.2 mm out) with the first cap's caption clear of it. Measured on
#: regulator_with_fb_and_indicator: at 7.62 mm the sheet is clear of U1's names and its
#: first bypass cap within the scorer's 20 mm decoupler reach; at 8.89 and 10.16 mm it
#: is just as clear but that cap lands past 20 mm (``critical_attach_far``, SOFT).
FAN_OUT_LANE_MM = 7.62
#: #427: the least distance between two fanned-out rows on one edge: a cap standing
#: across its row is 7.6 mm of pins plus a net name above and a glyph below.
FAN_OUT_ROW_GAP_MM = 15.24


def _fan_out_edges(seated: dict, positions: dict, he: dict, parts_by_ref: dict) -> None:
    """#427: the caps seated on one edge of one consumer, laid out in rows running
    straight out from that edge — one row per supply net, at :data:`FAN_OUT_PITCH_MM`,
    the bypass caps nearest the chip and the bulk ones (1 µF and up, which may stand
    twice as far) beyond them.

    The pin-aware seat puts each cap :data:`DECOUPLER_PROXIMITY_MM` off its own pin. On a
    chip whose supply pins sit a grid step or two apart (a regulator's VIN, VIN, VOUT on
    one side) the caps then stand in one column right where the chip's other pins write
    their net names, and their captions and glyphs land among those names. A row starts
    :data:`FAN_OUT_LANE_MM` farther out than a lone seat — past the name column — on the
    line through the middle of its net's pins; rows closer than
    :data:`FAN_OUT_ROW_GAP_MM` are moved apart, about the middle of the edge's pins."""
    from ..boundary_score_attach import _looks_bulk  # the scorer's own bulk/bypass split

    edges: dict[tuple, dict] = {}
    for dref, (consumer, (_pw, (ox, oy)), net) in seated.items():
        edges.setdefault((consumer, round(ox), round(oy)), {}).setdefault(net, []).append(dref)
    for (_c, ox, oy), rows in sorted(edges.items()):
        if (ox, oy) == (0, 0) or (ox != 0 and oy != 0):
            continue
        axis = 1 if ox else 0               # the coordinate that runs along the edge
        sign = ox or oy
        caps = [r for refs in rows.values() for r in refs]
        edge = (max if sign > 0 else min)(seated[r][1][0][1 - axis] for r in caps)
        lines = sorted(
            (sum(seated[r][1][0][axis] for r in refs) / len(refs), net)
            for net, refs in rows.items())
        at = [lines[0][0]]
        for line, _net in lines[1:]:
            at.append(max(line, at[-1] + FAN_OUT_ROW_GAP_MM))
        shift = sum(ln for ln, _ in lines) / len(lines) - sum(at) / len(at)
        def order(r, axis=axis):
            return (_looks_bulk(getattr(parts_by_ref.get(r), "value", None)),
                    seated[r][1][0][axis], r)
        for (_line, net), row_at in zip(lines, at, strict=True):
            for k, dref in enumerate(sorted(rows[net], key=order)):
                dec_hw, dec_hh = he.get(dref, (0.0, 0.0))
                reach = (DECOUPLER_PROXIMITY_MM + FAN_OUT_LANE_MM
                         + abs(ox) * dec_hw + abs(oy) * dec_hh + k * FAN_OUT_PITCH_MM)
                positions[dref][1 - axis] = edge + sign * reach
                positions[dref][axis] = row_at + shift


#: SR-2705: pitch of a row of caps that each name one of a run of adjacent supply
#: pins. A horizontal ``Device:C`` with its reference, value and two power
#: glyphs is about 9 mm wide; four 2.54 mm grid steps is the next pitch up.
DECLARED_BANK_PITCH_MM = 10.16
#: SR-2705: how much farther out than a lone cap such a row sits, so the chip's
#: other pins on that edge keep a lane to leave through.
DECLARED_BANK_LANE_MM = 12.7


def _row_out_declared_bank(want: dict, pins: list, positions: dict, he: dict,
                           seat: dict | None = None) -> None:
    """SR-2705: caps that each NAME one of several adjacent pins on one chip edge
    become a row in pin order, instead of a pile.

    bga100_stm32f103's six VDD balls are 2.54 mm apart along U1's top edge, so
    six caps seated one per ball overlapped five deep; the de-collision then
    pushed them apart pairwise in ref order, which scattered them (C6, on the
    leftmost ball, ended up fifth from the left) and left the chip's VDDA pin
    no way out except through the VDD pin stubs: six LETHAL rakes, build
    refused. Here the caps of one edge whose named pins are closer than
    :data:`DECLARED_BANK_PITCH_MM` are laid out at that pitch, in pin order,
    centred on their pins, :data:`DECLARED_BANK_LANE_MM` farther out.

    Only caps that name their pin make a row (``want``: ``{cap: pin index}``),
    and only when two of them are closer than the pitch, so a cap per chip side
    (four_sided_chip) keeps the seat the snap gave it.

    SR-2797: once an edge has such a row, the caps that name no pin but were
    seated on a pin of that edge (``seat``: ``{cap: pin index}`` for every cap of
    the group) join it, next to the cap whose pin they share. Left at the lone
    seat they sit inside the row's lane: bga100's bulk caps C7 and C11, resolved
    to U1, landed among C1..C6 and the de-collision scattered all eight."""
    edges: dict[tuple, list[str]] = {}
    for dref, i in want.items():
        (_pw, (ox, oy)) = pins[i]
        edges.setdefault((round(ox), round(oy)), []).append(dref)
    for (ox, oy), caps in edges.items():
        if len(caps) < 2 or (ox, oy) == (0, 0) or (ox != 0 and oy != 0):
            continue
        t = (lambda r: pins[want[r]][0][1]) if ox else (lambda r: pins[want[r]][0][0])
        caps.sort(key=lambda r: (t(r), r))
        if min(t(b) - t(a) for a, b in itertools.pairwise(caps)) >= DECLARED_BANK_PITCH_MM:
            continue
        row = dict(want)
        for r, i in (seat or {}).items():
            (_p, (sx, sy)) = pins[i]
            if r not in row and (round(sx), round(sy)) == (ox, oy):
                row[r] = i
                caps.append(r)
        axis = 1 if ox else 0
        along_of = {r: pins[row[r]][0][axis] for r in caps}
        caps.sort(key=lambda r, a=along_of: (a[r], r not in want, r))
        mid = (along_of[caps[0]] + along_of[caps[-1]]) / 2.0
        for k, dref in enumerate(caps):
            along = mid + (k - (len(caps) - 1) / 2.0) * DECLARED_BANK_PITCH_MM
            (pwx, pwy), _o = pins[row[dref]]
            dec_hw, dec_hh = he.get(dref, (0.0, 0.0))
            reach = (DECOUPLER_PROXIMITY_MM + DECLARED_BANK_LANE_MM
                     + abs(ox) * dec_hw + abs(oy) * dec_hh)
            if ox:
                positions[dref][0], positions[dref][1] = pwx + ox * reach, along
            else:
                positions[dref][0], positions[dref][1] = along, pwy + oy * reach


_GND_NAMES = frozenset({"GND", "GNDA", "AGND", "DGND", "VSS", "GROUND"})


def _pad_net_map(nets: list) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for net in nets:
        for (r, p) in net.nodes:
            out[(r, str(p))] = net.name
    return out


def _perpendicular_cap_rotation(
    sym: str, gnd_pad: str, sig_pad: str,
    ox: float, oy: float, catalog,
) -> Optional[float]:
    """Rotation (0/90/180/270) that orients a 2-pin cap PERPENDICULAR to
    a connection wire running along the outward axis ``(ox, oy)``: the
    cap's pin axis ends up ⊥ to the wire (horizontal outward → vertical
    cap; vertical outward → horizontal cap). Of the two perpendicular
    rotations, pick the one that puts the GND pin lowest on the page
    (then leftmost) so the GND power symbol reads down-conventional.

    ``None`` if the symbol pins can't be resolved. Pin world =
    origin + ``rotate_2d(lx, -ly, rot)`` (matching _pin_world_position),
    so the offsets alone fix both the perpendicularity test and the
    GND-low tie-break (the shared origin cancels)."""
    from ..geometry import rotate_2d
    try:
        lg = catalog.pin_local(sym, gnd_pad)
        ls = catalog.pin_local(sym, sig_pad)
    except Exception:
        return None
    best: Optional[tuple] = None
    for rot in (0.0, 90.0, 180.0, 270.0):
        gx, gy = rotate_2d(lg[0], -lg[1], rot)
        sx, sy = rotate_2d(ls[0], -ls[1], rot)
        ax, ay = (gx - sx, gy - sy)
        norm = math.hypot(ax, ay) or 1.0
        if abs(ax * ox + ay * oy) / norm > 0.2:
            continue  # pin axis not perpendicular to the wire
        key = (-gy, gx, rot)  # GND pin lowest (max y), then leftmost
        if best is None or key < best[0]:
            best = (key, rot)
    return best[1] if best else None


#: How far along the outward axis the parallel (straight-out-to-GND) shape needs:
#: the cap's own span plus its GND stub and glyph. Measured from the cap centre.
OUTWARD_CORRIDOR_MM = 12.0
#: Half-width of that corridor — a cap body is ~2 mm wide; 3.5 mm keeps a
#: neighbour that merely sits beside the stub from vetoing the shape.
OUTWARD_CORRIDOR_HALF_W_MM = 3.5


def _outward_corridor_is_clear(
    dref: str, cap_xy: tuple[float, float], ox: float, oy: float,
    placed: dict, catalog,
) -> bool:
    """SR-128 — is there ROOM to run this cap straight out to GND?

    The parallel/GND-outward shape only reads better than the perpendicular one
    when the outward direction is OPEN. Where it is not, forcing the cap along
    the stub pushes the cap (and its GND glyph) into the lane a neighbouring
    part's wiring needs, and the router answers with an inter-net crossing —
    measured as a LETHAL on ``instrumentation_amp``, whose stacked gates leave no
    open lane above the bypassed supply pins.

    So gate the override on a purely geometric occupancy test: the rectangle from
    the cap centre out to :data:`OUTWARD_CORRIDOR_MM` along ``(ox, oy)``, half
    :data:`OUTWARD_CORRIDOR_HALF_W_MM` wide, must contain no OTHER part's body.
    Deterministic, catalog-only, no re-score. Returns True when the corridor is
    clear (take the override) and — conservatively — False whenever a body bbox
    can't be resolved.
    """
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..geometry import body_world_bbox
    cx, cy = cap_xy
    nx = ox / (math.hypot(ox, oy) or 1.0)
    ny = oy / (math.hypot(ox, oy) or 1.0)
    fx, fy = cx + nx * OUTWARD_CORRIDOR_MM, cy + ny * OUTWARD_CORRIDOR_MM
    hw = OUTWARD_CORRIDOR_HALF_W_MM
    # Axis-aligned corridor (ox/oy is a cardinal outward axis here).
    corridor = (min(cx, fx) - (hw if abs(nx) < 0.5 else 0.0),
                min(cy, fy) - (hw if abs(ny) < 0.5 else 0.0),
                max(cx, fx) + (hw if abs(nx) < 0.5 else 0.0),
                max(cy, fy) + (hw if abs(ny) < 0.5 else 0.0))
    for ref, part in placed.items():
        if ref == dref:
            continue
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            bb = body_world_bbox(part, lib, catalog)
        except Exception:
            return False  # can't prove the lane is open → keep the shipped rule
        if _bbox_overlap(corridor, bb):
            return False
    return True


def _parallel_gnd_outward_rotation(
    sym: str, gnd_pad: str, sig_pad: str,
    ox: float, oy: float, catalog,
) -> float | None:
    """SR-128 — rotation putting the cap's pin axis PARALLEL to the connection
    wire, GND pin pointing OUTWARD (away from the consumer). This is the hand
    reference's "straight up/down to GND" shape for a V± bypass cap on an
    x-mirrored gate, where the perpendicular rule instead lays the cap across
    the stub and crowds its caption against the over-top feedback resistor.

    ``None`` if the symbol pins can't be resolved or no rotation qualifies."""
    from ..geometry import rotate_2d
    try:
        lg = catalog.pin_local(sym, gnd_pad)
        ls = catalog.pin_local(sym, sig_pad)
    except Exception:
        return None
    best: tuple | None = None
    for rot in (0.0, 90.0, 180.0, 270.0):
        gx, gy = rotate_2d(lg[0], -lg[1], rot)
        sx, sy = rotate_2d(ls[0], -ls[1], rot)
        ax, ay = (gx - sx, gy - sy)
        norm = math.hypot(ax, ay) or 1.0
        # PARALLEL to the wire: |cos| ~ 1 (perpendicular rule uses |cos| < 0.2).
        if abs(ax * ox + ay * oy) / norm < 0.8:
            continue
        # GND pin points OUTWARD (same sense as the pin's outward axis).
        if (ax * ox + ay * oy) <= 0:
            continue
        key = (-gy, gx, rot)
        if best is None or key < best[0]:
            best = (key, rot)
    return best[1] if best else None


def decoupler_orientations(
    placed: dict[str, PartSpec],
    nets: list,
    catalog,
    *,
    skip_refs: frozenset = frozenset(),
) -> dict[str, float]:
    """Structure-driven perpendicular-orientation rule (post-placement).

    A decoupler should be PERPENDICULAR to its connection wire — the
    bypassed pin's outward axis IS that wire's direction, so a pin on a
    left/right chip edge wants a VERTICAL cap and a pin on a top/bottom
    edge wants a HORIZONTAL cap, GND pin down.

    Runs on the FINAL ``{ref: PartSpec}`` (positions already chosen, by
    the snap or the optimizer's honor-positions emit) so it survives both
    paths. Re-resolves each cap's consumer the same way the snap does
    (IC-preferred subsystem-mate / highest-pin-count peer on a shared
    non-GND net) and binds to the consumer pin NEAREST the cap — which,
    after placement, is the pin the cap sits next to. Returns
    ``{ref: rotation_deg}`` only for caps it can resolve.

    ``skip_refs`` excludes parts a more specific template already placed
    (the crystal oscillator owns its load caps' geometry).
    """
    positions = {r: [ps.at_mm[0], ps.at_mm[1]] for r, ps in placed.items()}
    pin_counts = _pin_count_per_ref(nets)
    pad_net = _pad_net_map(nets)
    out: dict[str, float] = {}
    for dref in sorted(placed):
        if dref in skip_refs:
            continue
        dpart = placed[dref]
        if not (dpart.role == "decoupling"
                or (dpart.role is None and _looks_like_decoupler(dref, nets))):
            continue
        # Explicit target wins: `decouples="U1"` / `"U1.1"` names the
        # consumer (and optionally the exact bypassed pin) directly —
        # the structural signal can't (VCC is global). Else infer it,
        # IC-preferred.
        want_pin: Optional[str] = None
        if dpart.decouples:
            consumer, _, want_pin = dpart.decouples.partition(".")
            want_pin = want_pin or None
            if consumer not in placed:
                continue
            net = _shared_power_net(dref, consumer, nets)
        else:
            try:
                consumer = _resolve_consumer(
                    dref, layout_group_of(dpart), nets, pin_counts, placed,
                    prefer_ic=True, catalog=catalog)
            except KeyError:
                continue  # net references an off-sheet ref — skip
            if consumer is None:
                continue
            net = _shared_power_net(dref, consumer, nets)
        if net is None:
            continue
        cx, cy = positions[dref]
        cands = []
        for (r, pin) in net.nodes:
            if r != consumer:
                continue
            if want_pin is not None and str(pin) != want_pin:
                continue
            pw = _consumer_pin_world(consumer, pin, positions, placed, catalog)
            if pw is not None:
                cands.append(pw)
        if not cands:
            continue
        _pinw, (ox, oy) = min(
            cands, key=lambda pw: math.hypot(pw[0][0] - cx, pw[0][1] - cy))

        sym = dpart.symbol
        if not sym:
            continue
        try:
            cap_pads = [str(p) for p in catalog.pin_numbers(sym)]
        except Exception:
            continue
        if len(cap_pads) != 2:
            continue
        gnd_pad = next(
            (p for p in cap_pads
             if pad_net.get((dref, p), "").upper() in _GND_NAMES), None)
        sig_pad = next((p for p in cap_pads if p != gnd_pad), None)
        if gnd_pad is None or sig_pad is None:
            continue
        # SR-128 — NARROW override: on an x-MIRRORED consumer gate whose bypassed
        # pin exits TOP/BOTTOM (vertical outward axis), route the cap PARALLEL to
        # the stub with GND outward ("straight up/down to GND", the hand ref).
        # Everything else keeps the perpendicular rule untouched.
        rot = None
        cpart = placed.get(consumer)
        if (getattr(cpart, "mirror", None) == "x"
                and abs(oy) > abs(ox)
                and _outward_corridor_is_clear(
                    dref, (cx, cy), ox, oy, placed, catalog)):
            rot = _parallel_gnd_outward_rotation(
                sym, gnd_pad, sig_pad, ox, oy, catalog)
        if rot is None:
            rot = _perpendicular_cap_rotation(sym, gnd_pad, sig_pad, ox, oy, catalog)
        if rot is not None:
            out[dref] = rot
    return out


def _bbox_overlap(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def align_decoupler_signal_pins(
    placed: dict[str, PartSpec],
    nets: list,
    catalog,
    rots: dict[str, float],
    *,
    skip_refs: frozenset = frozenset(),
    title_boxes: tuple = (),
    glyph_margin_mm: float = 6.0,
) -> dict[str, tuple[float, float]]:
    """Slide each decoupler ALONG its connection wire so its SIGNAL pin is
    collinear with the bypassed consumer pin — a straight stub instead of an
    up-and-over rake. Returns ``{ref: (x, y)}`` for the caps it shifts.

    A 2-pin cap's connecting pin sits half its body-span OFF its center
    (Device:C: ±3.81 mm), so a GND-down vertical cap centered on a left/right
    chip pin strands its signal pin ~3.81 mm off the pin row and the wire jogs
    up-and-over, raking the neighboring pin stubs (bq25622 C4/C5 left column).
    The hand reference aligns the signal pin EXACTLY (C5.1 dy≈0). Runs
    post-orientation (needs ``rots``).

    LEFT/RIGHT-edge pins ONLY (horizontal wire → align Y): the raking case.
    Top/bottom-edge pins (vertical wire) are left alone — an X-shift there buys
    no de-rake and risks sliding the cap under the chip annotation.

    DETERMINISTIC LOCAL GUARD: a shift is kept only if the cap's shifted body
    bbox + ``glyph_margin_mm`` stays CLEAR of every ``title_box``. Decap moves
    cascade — a cap shifted toward a subsystem title puts its GND/VCC power glyph
    on that title (mcu/four_sided ``label_over_annotation`` HARD). The guard is
    pure geometry — no re-score, no PYTHONHASHSEED dependence — so the alignment
    is cascade-free by construction (no global gate needed). ``skip_refs``
    excludes caps a more specific template owns (oscillator load caps).
    """
    from dataclasses import replace

    from ..geometry import body_world_bbox, pin_world_position
    positions = {r: (ps.at_mm[0], ps.at_mm[1]) for r, ps in placed.items()}
    pin_counts = _pin_count_per_ref(nets)
    pad_net = _pad_net_map(nets)
    out: dict[str, tuple[float, float]] = {}
    for dref in sorted(placed):
        if dref in skip_refs:
            continue
        dpart = placed[dref]
        if not (dpart.role == "decoupling"
                or (dpart.role is None and _looks_like_decoupler(dref, nets))):
            continue
        want_pin: Optional[str] = None
        if dpart.decouples:
            consumer, _, want_pin = dpart.decouples.partition(".")
            want_pin = want_pin or None
            if consumer not in placed:
                continue
            net = _shared_power_net(dref, consumer, nets)
        else:
            try:
                consumer = _resolve_consumer(
                    dref, layout_group_of(dpart), nets, pin_counts, placed,
                    prefer_ic=True, catalog=catalog)
            except KeyError:
                continue
            if consumer is None:
                continue
            net = _shared_power_net(dref, consumer, nets)
        if net is None:
            continue
        cx, cy = positions[dref]
        cands = []
        for (r, pin) in net.nodes:
            if r != consumer:
                continue
            if want_pin is not None and str(pin) != want_pin:
                continue
            pw = _consumer_pin_world(consumer, pin, positions, placed, catalog)
            if pw is not None:
                cands.append(pw)
        if not cands:
            continue
        (tx, ty), (ox, oy) = min(
            cands, key=lambda pw: math.hypot(pw[0][0] - cx, pw[0][1] - cy))
        if abs(ox) < abs(oy):
            continue  # top/bottom-edge pin (vertical wire) — not the rake case

        sym = dpart.symbol
        if not sym:
            continue
        try:
            cap_pads = [str(p) for p in catalog.pin_numbers(sym)]
        except Exception:
            continue
        if len(cap_pads) != 2:
            continue
        sig_pad = next(
            (p for p in cap_pads
             if pad_net.get((dref, p), "").upper() not in _GND_NAMES), None)
        gnd_pad = next((p for p in cap_pads if p != sig_pad), None)
        if sig_pad is None:
            continue
        rot = float(rots.get(dref, dpart.rotation_deg))
        moved = replace(dpart, at_mm=(cx, cy), rotation_deg=rot)
        try:
            sx, sy = pin_world_position(moved, sig_pad, catalog)
        except Exception:
            continue
        new_pos = (cx, cy + (ty - sy))   # align Y (horizontal wire)

        # --- deterministic local guard: don't shift onto a subsystem title ---
        # The cascade is the GND power GLYPH (placed downstream at the cap's GND
        # pin) landing on a subsystem title (mcu/four_sided label_over_annotation
        # HARD). The cap BODY can clear the title while the GND pin + its glyph do
        # not, so guard the GND-pin region (a generous power-glyph footprint),
        # not just the body. Pure geometry → deterministic.
        if title_boxes:
            shifted = replace(dpart, at_mm=new_pos, rotation_deg=rot)
            boxes: list[tuple] = []
            try:
                boxes.append(body_world_bbox(shifted, sym, catalog))
            except Exception:
                boxes.append((new_pos[0] - 1.0, new_pos[1] - 1.0,
                              new_pos[0] + 1.0, new_pos[1] + 1.0))
            if gnd_pad is not None:
                try:
                    gx, gy = pin_world_position(shifted, gnd_pad, catalog)
                    boxes.append((gx, gy, gx, gy))  # GND-pin point → glyph anchor
                except Exception:
                    pass
            m = glyph_margin_mm
            guarded = [(b[0] - m, b[1] - m, b[2] + m, b[3] + m) for b in boxes]
            if any(_bbox_overlap(g, tb) for g in guarded for tb in title_boxes):
                continue  # keep this cap centered — the rake is the lesser evil
        out[dref] = new_pos
    return out


def snap_decouplers_to_consumers(
    positions: dict[str, list[float]],
    refs: list[str],
    parts_by_ref: dict[str, PartSpec],
    nets: list,
    pinned_positions: dict,
    half_extents: Optional[dict[str, tuple[float, float]]] = None,
    catalog=None,
    *,
    stable_order: bool = False,
    fan_out: bool = False,
) -> None:
    """K11 in-place snap. Pinned decouplers stay put.

    ``stable_order`` keeps sch_gd's baselined first-mate-in-net-node-order
    consumer pick; the default (build_sch) picks the NEAREST mate instead
    (SR-41 pin-nearest with a catalog, SR-994 centre-nearest without). Every
    branch is PYTHONHASHSEED-independent either way.

    Snaps parts that have either ``role="decoupling"`` set explicitly
    OR match the inline decoupler heuristic. The heuristic catches
    extracted schematics where the role field is uniformly ``None``.

    ``half_extents`` (optional): per-ref ``(half_w, half_h)`` so the
    snap places the cap OUTSIDE the consumer's body. Without it the
    snap places the cap at ``consumer.x + 6 mm``, which is INSIDE
    big chips (BQ25622 is ~30 mm wide → 15 mm half-width). The
    downstream intra-subsystem / global separators then push the
    cap far away to escape the body overlap.

    ``catalog`` (optional :class:`SymbolCatalog`): when supplied, each
    cap is placed at the world position of the SPECIFIC Vcc pin it
    bypasses, in that pin's outward direction — Y-aware AND side-aware
    (one cap per Vcc pin at its own Y, on its own side). When ``None``
    the legacy body-centre + stack-east behaviour is preserved
    byte-for-byte, so callers that don't pass a catalog are unaffected.

    ``fan_out`` (#427, default OFF; only the declared-motif re-lay sets it) lays the
    pin-aware seats of each consumer edge out in rows past the chip's pin-name column
    (:func:`_fan_out_edges`). Off, the snap is byte-identical.

    Orientation (rotating each cap perpendicular to its connection wire)
    is a SEPARATE post-placement step, :func:`decoupler_orientations` —
    it runs on the final positions so it survives the optimizer's
    honor-positions emit, where this snap is skipped.
    """
    pin_counts = _pin_count_per_ref(nets)
    decoupler_refs = [
        r for r in refs
        if r not in pinned_positions
        and (parts_by_ref[r].role == "decoupling"
             or (parts_by_ref[r].role is None
                 and _looks_like_decoupler(r, nets)))
    ]
    he = half_extents or {}

    placed: set[str] = set()
    if catalog is not None:
        placed = _snap_pin_aware(
            decoupler_refs, positions, parts_by_ref, nets, pin_counts, he,
            catalog, stable_order=stable_order, fan_out=fan_out,
        )

    # Legacy path: any decoupler the pin-aware pass didn't place (no
    # catalog, unresolved consumer, or catalog miss) falls back here.
    consumer_load: dict[str, int] = {}
    for dref in decoupler_refs:
        if dref in placed:
            continue
        dpart = parts_by_ref[dref]
        consumer = _resolve_consumer(
            dref, layout_group_of(dpart), nets, pin_counts, parts_by_ref,
            stable_order=stable_order, positions=positions, catalog=catalog,
        )
        if consumer is None:
            continue
        cx, cy = positions[consumer]
        # Land OUTSIDE the consumer's body: half_width + proximity.
        # Falls back to bare proximity when extents aren't known
        # (legacy two-phase callers).
        consumer_half_w = he.get(consumer, (0.0, 0.0))[0]
        dec_half_w = he.get(dref, (0.0, 0.0))[0]
        offset_x = consumer_half_w + dec_half_w + DECOUPLER_PROXIMITY_MM
        sib_idx = consumer_load.get(consumer, 0)
        consumer_load[consumer] = sib_idx + 1
        positions[dref][0] = cx + offset_x
        positions[dref][1] = cy + sib_idx * DECOUPLER_SIBLING_GAP_MM

