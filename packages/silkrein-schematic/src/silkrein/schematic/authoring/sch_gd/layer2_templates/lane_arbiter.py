"""Multi-group lane arbiter (Phase 3 slice 5) — Layer 2.

A small IC with ALL its connected pins on ONE edge (a ``Conn_01x0N`` /
fine-pitch package) accrues multiple part *groups* — cap banks, an FB/output
divider, a status/gate-drive branch — that all attach to the same pin column.
The cluster placer only separates whole subsystem boxes, so the groups crowd
the shared edge: net labels over pin text, and nets that must reach two groups
on opposite sides of the IC routing THROUGH its body (``wtb``/``wob`` the
router can't fix). Four in-loop attempts proved no lever composition or
last-actor nudge solves this (see design/sch_gd_lane_arbiter_handoff_2026-06-09.md);
the fix is a GLOBAL lane assignment computed up front and placed as one
coherent unit that downstream passes respect.

The arbiter:

1. detects THE multi-group IC (strict — see ``detect_multi_group_ic``);
2. partitions the pin column into contiguous *bands* in pin order, one per
   group, each band nearest its group's anchor pin (since "distinct sides" is
   impossible on a single-edge package, every group claims a lane ALONG the
   column on the pin side — which is exactly what keeps every net's span on
   one side of the body, retiring the through-body cut);
3. places each group as a coherent chain within its lane — co-relocating a
   shared downstream chain (a gate-drive transistor's load) so nothing is
   stranded;
4. runs as a single late actor at the ``lane_owned`` seam in ``_run_once``
   (AFTER stat_fanout, BEFORE the decap de-collision + routing), and every
   part it placed joins ``lane_owned`` so de-collision / block re-placement /
   legibility refine leave the arrangement intact (the ``coupled_decaps`` /
   ``bypass_owned`` exclusion pattern).

Placement-ONLY: the arbiter draws no wires — the router wires the bands, and
because each group's net now stays on the pin side there is no body to cross.

STRICT trigger discipline (every shipped lever's contract): the arbiter fires
only when the IC carries at least one UNOWNED functional chain (a divider or a
gate-drive — the motifs no existing lever places) alongside >=2 total groups.
On the corpus that is exactly ``regulator_with_fb_and_indicator`` and
``mosfet_gate_drive``; bq25622's indicator + cap banks stay with
stat_fanout/bypass_rail (its groups carry no unowned chain), so every other
fixture is byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id, _pad_on_net, _snap_grid
from ..layer1_geometry.orient import _orient_two_pin
from ..layer3_judgment.detectors import _is_led

# Lane geometry. REACH: chain centerline outboard of the pin tips — far enough
# that part bodies + their GND glyphs clear the pin text, near enough that the
# attach wires stay short (between stat_fanout's R proximity 10.16 and the
# comb's cap reach 17.78).
_LANE_REACH_MM = 12.7
_LANE_STEP_GAP_MM = 5.08      # extent-edge-to-extent-edge gap between chain parts
_LANE_GROUP_GAP_MM = 10.16    # gap between adjacent groups' bands
_LANE_PIN_CLEAR_MM = 5.08     # band may not start before the first pin's row
_LANE_GLYPH_ALLOWANCE_MM = 7.62  # room past a chain's last part for its rail
                                 # glyph stack (GND under the indicator/divider)
_LANE_CAP_PITCH_MM = 10.16    # outboard stagger between bank caps (the comb's
                              # cap X-pitch — leaves room for each rail glyph)


@dataclass(frozen=True)
class LaneGroup:
    """One pin-anchored part group competing for the IC's single pin edge.

    ``refs`` is the chain in placement order (inboard → outboard along the
    band). ``anchor_pad`` is the IC pad the group attaches at — its column
    coordinate orders the bands."""
    kind: str                 # "cap_bank" | "divider" | "indicator" | "gate_drive"
    anchor_pad: str
    net: str
    refs: tuple


def _net_index(circuit):
    """(pin_counts, nets_of) maps shared by every detector below."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)
    return pin_counts, nets_of


def _detect_gate_drive_motif(parts, circuit):
    """The kickoff-#7 detector (prototyped 2026-06-09, over-firing retired):
    a 2-pin ``R*`` whose one net connects EXACTLY {R, one >=3-pin non-transistor
    IC} and whose other net carries exactly one 3-pin transistor. Returns
    ``(rref, ic, ic_pad, qref, chain)`` or None. ``chain`` is the transistor's
    full downstream net — every 2-pin part reachable from the gate/drain side
    without passing through another >=3-pin IC or a power rail (the load chain
    that must co-relocate with Q, the failed-attempt-2 lesson) — in
    deterministic BFS order."""
    pin_counts, nets_of = _net_index(circuit)
    for rref in sorted(parts):
        if not rref.startswith("R") or pin_counts.get(rref, 0) != 2:
            continue
        rnets = nets_of.get(rref, [])
        if len(rnets) != 2:
            continue
        ic = ic_pad = qref = gate_net = None
        for net in rnets:
            others = {r for (r, _p) in net.nodes if r != rref}
            ics = [o for o in others if pin_counts.get(o, 0) >= 3 and o in parts
                   and not _is_transistor_ref(o, parts)]
            if len(others) == 1 and len(ics) == 1:
                ic = ics[0]
                cpins = [p for (r, p) in net.nodes if r == ic]
                ic_pad = str(cpins[0]) if cpins else None
            else:
                qs = [o for o in others
                      if _is_transistor_ref(o, parts) and pin_counts.get(o, 0) == 3]
                if len(qs) == 1:
                    qref, gate_net = qs[0], net
        if ic is None or ic_pad is None or qref is None:
            continue
        # BFS the transistor's downstream chain (2-pin parts only; stop at
        # rails and at any >=3-pin IC). Sorted frontier → deterministic.
        chain: list = []
        seen = {rref, qref, ic}
        frontier = [qref]
        while frontier:
            cur = frontier.pop(0)
            for net in nets_of.get(cur, []):
                # the gate net is walked too: its other members (a pull-down
                # like Rpd) belong to the chain.
                if power_symbol_for(net.name):
                    continue
                hangers = sorted(
                    r for (r, _p) in net.nodes
                    if r not in seen and r in parts and pin_counts.get(r, 0) <= 2)
                for h in hangers:
                    seen.add(h)
                    chain.append(h)
                    frontier.append(h)
        return (rref, ic, ic_pad, qref, tuple(chain))
    return None


def _series_indicator_groups(parts, circuit, ic):
    """SERIES indicator chains on ``ic`` (the regulator's PG topology:
    pin → R → shared node → LED → rail): a 2-pin ``R*`` whose one net is
    exactly {R, ic} and whose other net carries exactly one 2-pin
    LED. "LED" is ``detectors._is_led`` — the ONE definition the
    ``_detect_indicator_motif`` twin also uses (SR-2175): an ``LED*`` ref or an
    ``led`` token in value/lib_id. A bare ``D*`` ref or a value saying "diode"
    is NOT enough — pin → R → 1N4148/TVS → rail is a series clamp/steering
    chain, not a PG indicator, and must not take the indicator lane pose.
    The bq-style ``_detect_indicator_motif`` can't see this shape
    (its LED sits on the IC-side net) — and conversely its match through a
    GND rail net (Rfb2+D1 share GND with U1) is a false group, so the
    arbiter uses only this strict series detector."""
    pin_counts, nets_of = _net_index(circuit)

    out = []
    for rref in sorted(parts):
        if not rref.startswith("R") or pin_counts.get(rref, 0) != 2:
            continue
        rnets = nets_of.get(rref, [])
        if len(rnets) != 2:
            continue
        ic_pad = dref = attach = None
        for net in rnets:
            others = {r for (r, _p) in net.nodes if r != rref}
            if others == {ic}:
                cpins = [p for (r, p) in net.nodes if r == ic]
                ic_pad, attach = str(cpins[0]), net.name
            else:
                ds = [o for o in sorted(others)
                      if _is_led(o, parts.get(o)) and pin_counts.get(o, 0) == 2
                      and o in parts]
                if len(others) == 1 and len(ds) == 1:
                    dref = ds[0]
        if ic_pad is not None and dref is not None:
            out.append(LaneGroup("indicator", ic_pad, attach, (rref, dref)))
    return out


def _divider_groups(parts, circuit, ic):
    """FB/output divider groups on ``ic`` (the ``_has_fb_divider`` motif, with
    refs): a non-rail net carrying exactly one >=3-pin non-transistor IC (this
    one) and >=2 two-pin series resistors, >=1 of which bleeds to a power rail.
    Chain order: source-side R(s) first (other net non-rail), rail R(s) last —
    so the band reads source → tap → rail down the column."""
    pin_counts, nets_of = _net_index(circuit)
    out = []
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        refs = {r for r, _p in net.nodes}
        ics = [r for r in refs if pin_counts.get(r, 0) >= 3 and r in parts
               and not _is_transistor_ref(r, parts)]
        rs = sorted(r for r in refs if r.startswith("R") and pin_counts.get(r, 0) == 2)
        if ics != [ic] or len(rs) < 2:
            continue

        def _to_rail(r):
            return any(power_symbol_for(n.name)
                       for n in nets_of.get(r, []) if n.name != net.name)
        if not any(_to_rail(r) for r in rs):
            continue
        pads = [p for (r, p) in net.nodes if r == ic]
        ordered = tuple(sorted(rs, key=lambda r: (_to_rail(r), r)))
        out.append(LaneGroup("divider", str(pads[0]), net.name, ordered))
    return out


def _dedup_ladder_dividers(dividers):
    """Collapse divider groups that SHARE a resistor into one.

    Two divider taps that share a resistor are not independent lanes — they are
    a single series bias/reference ladder (VCC→R→R→R→GND) tapped at multiple
    points into the same IC. ``bias_string`` is the corpus case: its THR_HI
    ``(R1,R2)`` and THR_LO ``(R2,R3)`` groups share ``R2``, so the arbiter used
    to read a plain threshold string as a 2-lane IC and over-fire. Genuinely
    independent dividers (a regulator's FB divider vs its indicator) are
    resistor-DISJOINT and pass through untouched, so the two sanctioned lane
    fixtures — and every other corpus emit — stay byte-identical. Order-stable:
    the first tap of a ladder wins, later shared-resistor taps drop out."""
    kept, used = [], set()
    for g in dividers:
        refs = set(g.refs)
        if refs & used:
            continue
        kept.append(g)
        used |= refs
    return kept


def _cap_bank_groups(parts, circuit, ic, exclude=frozenset()):
    """One group per non-rail-glyph IC net carrying >=1 two-pin cap — the
    VIN/VOUT/VCC banks. GND is skipped (every cap also touches GND; a cap's
    bank is its supply net). Bulk-first chain order (larger body nearest the
    pin reads as gold's bulk-then-bypass fan)."""
    pin_counts, nets_of = _net_index(circuit)
    out = []
    for net in circuit.nets:
        name = net.name.upper()
        if power_symbol_for(net.name) and ("GND" in name or "VSS" in name):
            continue
        refs = {r for r, _p in net.nodes}
        if ic not in refs:
            continue
        caps = sorted(r for r in refs
                      if r.startswith("C") and pin_counts.get(r, 0) == 2
                      and r in parts and r not in exclude)
        if not caps:
            continue
        pads = sorted(p for (r, p) in net.nodes if r == ic)
        out.append(LaneGroup("cap_bank", str(pads[0]), net.name, tuple(caps)))
    return out


def detect_multi_group_ic(parts, circuit, catalog, exclude=frozenset()):
    """THE multi-group single-edge IC, or None: a >=3-pin non-transistor IC
    whose connected pins all sit on ONE edge (axis-quantized outward identical),
    hosting >=2 groups of which >=1 is an UNOWNED functional chain (divider or
    gate-drive). Returns ``(ic_ref, [LaneGroup, ...])`` with the groups in
    column order resolved later by the arbiter."""
    pin_counts, nets_of = _net_index(circuit)
    gd = _detect_gate_drive_motif(parts, circuit)
    for ic in sorted(parts):
        if pin_counts.get(ic, 0) < 3 or _is_transistor_ref(ic, parts):
            continue
        icpart = parts[ic]
        # single-edge check: every connected pin's outward unit quantizes the same.
        pads = sorted({str(p) for net in nets_of.get(ic, []) for (r, p) in net.nodes
                       if r == ic})
        outs = set()
        for pad in pads:
            try:
                ox, oy = pin_outward_unit(icpart, pad, catalog)
            except Exception:
                outs.add(None)
                continue
            if abs(ox) >= abs(oy):
                outs.add((1 if ox >= 0 else -1, 0))
            else:
                outs.add((0, 1 if oy >= 0 else -1))
        if len(outs) != 1 or None in outs:
            continue

        groups = _dedup_ladder_dividers(_divider_groups(parts, circuit, ic))
        if gd is not None and gd[1] == ic:
            rref, _ic, ic_pad, qref, chain = gd
            groups.append(LaneGroup("gate_drive", ic_pad, "", (rref, qref) + chain))
        groups.extend(_series_indicator_groups(parts, circuit, ic))
        if not any(g.kind in ("divider", "gate_drive") for g in groups):
            continue
        owned = {r for g in groups for r in g.refs}
        groups.extend(_cap_bank_groups(parts, circuit, ic,
                                       exclude=frozenset(exclude) | owned))
        if len(groups) < 2:
            continue
        return ic, groups
    return None


def detect_pullup_fan(parts, circuit, catalog):
    """The pull-up FAN cluster, or ``None``: a >=3-pin non-transistor IC with
    >=2 SIGNAL pins, each on a net that is exactly ``{IC, one 2-pin R}`` whose
    R's OTHER net is a COMMON power rail. Returns ``(ic, frozenset(cluster))``
    where ``cluster`` = the IC + every pull-up + the IC's non-GND decoupling
    cap(s) — the coherent unit to PIN so the force-directed solver can't scatter
    the clean seed.

    This is the I2C ``SDA-climbs-past-the-rail`` crossing (the corpus floor's
    one carrier): the solver moves the pull-ups off their clean seed, so a signal
    pin below the +3V3/GND escapes must route up past them to its pull-up. The
    proven fix is to keep the WHOLE cluster's seed arrangement — pinning only the
    pull-ups regresses (the IC drifts), pinning IC+pull-ups leaves 2 HARD, pinning
    IC+pull-ups+decap reaches (0,0). See
    design/sch_gd_item7_i2c_crossing_findings_2026-06-13.md.

    STRICT: the common-rail + exactly-``{IC, R}`` structure is the pull-up
    signature; an FB divider (``{IC, R, R}``) or an indicator (R→LED, R's other
    net is not a rail) fails it, so on the corpus this fires only on
    ``i2c_bidir_ports``. ``catalog`` is unused (kept for a uniform detector
    signature with ``detect_multi_group_ic``)."""
    pin_counts, nets_of = _net_index(circuit)
    for ic in sorted(parts):
        if pin_counts.get(ic, 0) < 3 or _is_transistor_ref(ic, parts):
            continue
        pullups, rails = [], set()
        for net in circuit.nets:
            if power_symbol_for(net.name):
                continue
            refs = {r for r, _p in net.nodes}
            if ic not in refs or len(refs) != 2:
                continue
            rs = [r for r in refs if r != ic and r.startswith("R")
                  and pin_counts.get(r, 0) == 2]
            if len(rs) != 1:
                continue
            other = [n for n in nets_of.get(rs[0], []) if n.name != net.name]
            if len(other) == 1 and power_symbol_for(other[0].name):
                pullups.append(rs[0])
                rails.add(other[0].name)
        if len(pullups) < 2 or len(rails) != 1:
            continue
        # the IC's non-GND decoupling cap(s) join the coherent unit: pinning
        # IC+pull-ups alone leaves 2 HARD (the decap drifts onto the rail); the
        # decap pinned with them is what reaches (0, 0).
        caps = set()
        for r in parts:
            if not r.startswith("C") or pin_counts.get(r, 0) != 2:
                continue
            for n in nets_of.get(r, []):
                nm = n.name.upper()
                if (power_symbol_for(n.name) and "GND" not in nm and "VSS" not in nm
                        and ic in {rr for rr, _ in n.nodes}):
                    caps.add(r)
                    break
        return ic, frozenset({ic, *pullups, *caps})
    return None


def arbitrate_lanes(parts, circuit, catalog, halves=None, *,
                    exclude=frozenset(), held=frozenset(), hints_out=None,
                    diag=None) -> set:
    """The ``lane_arbiter`` lever: detect the multi-group IC and re-place every
    group into a contiguous band along the pin column on the PIN side. Mutates
    ``parts``; returns the owned ref set (empty when the trigger doesn't fire —
    byte-identical no-op). Deterministic: sorted detection, rank-ordered walk.

    Band packing: groups sort by their anchor pin's column coordinate; a
    cursor walks the column placing each group's chain at
    ``max(anchor, cursor)`` — pin order is preserved, chains never overlap, and
    a chain too long for its slice spills toward the column end (gold's
    indicator-below-the-last-pin shape) instead of fighting its neighbour (the
    composition failure of the four reverted attempts)."""
    found = detect_multi_group_ic(parts, circuit, catalog, exclude=exclude | held)
    if found is None:
        return set()
    ic, groups = found
    if held:                        # #965: a chain with a pinned member is not laned
        groups = [g for g in groups if held.isdisjoint(g.refs)]
        if len(groups) < 2:
            return set()
    icpart = parts[ic]

    def pin_xy(pad):
        try:
            return pin_world_position(icpart, pad, catalog)
        except Exception:
            return None

    a0 = pin_xy(groups[0].anchor_pad)
    if a0 is None:
        return set()
    try:
        ox, oy = pin_outward_unit(icpart, groups[0].anchor_pad, catalog)
    except Exception:
        return set()
    if abs(ox) >= abs(oy):
        out = (1.0 if ox >= 0 else -1.0, 0.0)
    else:
        out = (0.0, 1.0 if oy >= 0 else -1.0)
    # column axis ⊥ outward; "down the column" = away from the FIRST connected
    # pin (pin 1 at the column head), so bands grow in pin-number direction.
    axis = 1 if out[1] == 0 else 0          # 0=x, 1=y component index varies
    tips = [pin_xy(g.anchor_pad) for g in groups]
    tips = [t for t in tips if t is not None]
    if len(tips) < 2:
        # single usable anchor — still lane the groups in declared order.
        tips = tips * 2
    coldir = [0.0, 0.0]
    coldir[axis] = 1.0   # +axis; groups sort by their coordinate, so the walk
    col = (coldir[0], coldir[1])  # direction is uniform regardless of pin order

    # reach: outboard of the FARTHEST pin tip among the anchors.
    pin_out = max(t[0] * out[0] + t[1] * out[1] for t in tips)

    def colv(p):
        return p[0] * col[0] + p[1] * col[1]

    ordered = sorted(
        (g for g in groups if pin_xy(g.anchor_pad) is not None),
        key=lambda g: (colv(pin_xy(g.anchor_pad)), g.anchor_pad, g.kind))

    def _body_halves(part):
        """Body-only half extents at the part's CURRENT rotation (position-
        independent)."""
        try:
            x0, y0, x1, y1 = body_world_bbox(part, _lib_id(part), catalog)
            return ((x1 - x0) / 2.0, (y1 - y0) / 2.0)
        except Exception:
            return (2.5, 3.81)

    def _step_halves(ref, part):
        """Half extents that set the COLUMN pitch: the larger of the body and
        the caller's annotation-aware extents. Body-only pitch packed bands so
        tight that Reference/Value text + chain-end GND glyphs spilled into
        the NEXT band (v1 measured: regulator HARD 0→5, all five at band
        boundaries — labels on cap references, PGOOD value under a glyph)."""
        bw, bh = _body_halves(part)
        if halves and ref in halves:
            aw, ah = halves[ref]
            return (max(bw, aw), max(bh, ah))
        return (bw, bh)

    owned: set = set()
    cursor = min(colv(t) for t in tips) - _LANE_PIN_CLEAR_MM
    for g in ordered:
        apin = pin_xy(g.anchor_pad)
        anchor = colv(apin)
        cur = max(anchor, cursor)
        prev_half = 0.0
        reach = _LANE_REACH_MM           # cap banks advance this per cap
        band_half = 0.0                  # cap banks: band height = tallest cap
        for i, ref in enumerate(g.refs):
            if ref not in parts:
                continue
            # orient FIRST (the extents depend on the rotation): 2-pin chain
            # parts point their inboard pad back toward the chain start (the
            # stat-fanout rail-up rule); caps face their supply pad at the IC
            # pin (the comb rule). 3-pin transistors KEEP their rotation —
            # _orient_two_pin's pad-1 heuristic turned the mosfet's Q1 pin
            # column perpendicular to the chain, so the chain wires raked all
            # three pin stubs (v1 measured: 3 LETHAL wire_over_pin_stub).
            rot = parts[ref].rotation_deg
            two_pin = len(
                {p for net in circuit.nets for (r, p) in net.nodes if r == ref}) <= 2
            inb = _inboard_pad(circuit, g, i, ref) if two_pin else None
            if inb is not None:
                want = (-out[0], -out[1]) if g.kind == "cap_bank" else \
                       (-col[0], -col[1])
                rot = _orient_two_pin(parts[ref], catalog, inb, want)
            cand = replace(parts[ref], rotation_deg=rot)
            shw, shh = _step_halves(ref, cand)   # column pitch: annotation-aware
            bhw, bhh = _body_halves(cand)        # outboard depth: body only
            half_col = shh if axis == 1 else shw
            half_out = bhw if axis == 1 else bhh
            if g.kind == "cap_bank":
                # one ROW per bank: caps stagger OUTBOARD (bulk nearest the
                # pin), not down the column — the band stays one part tall.
                # Pitch = the comb's cap X-pitch: each cap's rail glyph stubs
                # outboard of its far pad, so a body-gap pitch lands the inner
                # cap's glyph ON the next cap (v3 measured: GND×[Reference]C2).
                reach += half_out if i == 0 else 0.0
                cx = apin[0] + out[0] * reach if axis == 1 else cur
                cy = cur if axis == 1 else apin[1] + out[1] * reach
                if axis == 1:
                    cy = cur if cur > anchor else anchor
                else:
                    cx = cur if cur > anchor else anchor
                reach += half_out + _LANE_CAP_PITCH_MM
                band_half = max(band_half, half_col)
                prev_half = band_half
            else:
                if i > 0 or cur > anchor:
                    cur += prev_half + _LANE_STEP_GAP_MM + half_col
                if axis == 1:     # vertical column, horizontal outward
                    cx = apin[0] + out[0] * (_LANE_REACH_MM + half_out)
                    cy = cur
                else:             # horizontal column, vertical outward
                    cx = cur
                    cy = apin[1] + out[1] * (_LANE_REACH_MM + half_out)
                prev_half = half_col
            parts[ref] = replace(parts[ref],
                                 at_mm=(_snap_grid(cx), _snap_grid(cy)),
                                 rotation_deg=rot)
            owned.add(ref)
            if hints_out is not None:
                lat = (1.0, 0.0) if axis == 1 else (0.0, 1.0)
                if g.kind == "cap_bank":
                    # captions BELOW the bank row (further down the column):
                    # the row's wire + its net label ride at pad height, and
                    # the default above-body captions collide with the label
                    # (v2 measured: VIN×[Reference]C1, VOUT×[Reference]C3).
                    off = (bhh if axis == 1 else bhw) + 2.54
                    cdx, cdy = col[0] * off, col[1] * off
                    hints_out[ref] = ((cdx, cdy - 1.27, "left"),
                                      (cdx, cdy + 1.27, "left"))
                else:
                    # EVERY chain part's captions go to the OUTBOARD lateral
                    # side (the page-margin side): the chain wire + its net
                    # labels run along the lane centerline, and the rail glyph
                    # stubs at the chain end share it — both lateral-inboard
                    # and default-beside captions collide there (v3 measured:
                    # PGIND×[Value]PGOOD, VOUT×[Value]100k).
                    side = 1.0 if (lat[0] * out[0] + lat[1] * out[1]) > 0 else -1.0
                    off = 5.08
                    rdx, rdy = lat[0] * side * off, lat[1] * side * off
                    just = "left" if side > 0 else "right"
                    if rot % 180 == 90:
                        # annotations render ROTATED with the part: two
                        # vertical strings split by ±dy collapse onto each
                        # other (the garbled 'PGOOD'×'D1' eyeball defect) —
                        # split them laterally instead.
                        hints_out[ref] = ((rdx - 1.27, rdy, just),
                                          (rdx + 1.27, rdy, just))
                    else:
                        hints_out[ref] = ((rdx, rdy - 1.27, just),
                                          (rdx, rdy + 1.27, just))
        cursor = cur + prev_half + _LANE_GROUP_GAP_MM
        if g.kind in ("divider", "indicator", "gate_drive"):
            # a chain's last part drops a rail glyph further down the column
            # (the divider's GND, the indicator's cathode GND) — reserve the
            # stack room so the next band can't land under it.
            cursor += _LANE_GLYPH_ALLOWANCE_MM
        if diag is not None:
            diag.record(component="grouping", subject=ic, decision="laned",
                        rule="lane_arbiter",
                        rationale=f"{g.kind} {'+'.join(g.refs)} → band at "
                                  f"{ic}.{g.anchor_pad} (net {g.net or '-'})")
    return owned


def _inboard_pad(circuit, group, i, ref) -> Optional[str]:
    """The pad of ``ref`` that should face BACK toward the chain start: for the
    first chain part, its pad on the group's attach net; for later parts, the
    pad shared with the previous part's net. Caps face their supply pad inboard
    (toward the IC pin). None when not a resolvable 2-pin case."""
    if group.kind == "cap_bank" or i == 0:
        net = group.net
        if not net:
            return None
        return next((p for p in ("1", "2")
                     if _pad_on_net(circuit, ref, p) == net), None)
    prev = group.refs[i - 1]
    for net in circuit.nets:
        refs = {r for r, _p in net.nodes}
        if ref in refs and prev in refs:
            return next((p for p in ("1", "2")
                         if _pad_on_net(circuit, ref, p) == net.name), None)
    return None
