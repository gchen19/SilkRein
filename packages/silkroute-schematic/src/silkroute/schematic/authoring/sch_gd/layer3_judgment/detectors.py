"""Layer 3 — trigger detectors (motif recognition for the lever selector).

Cheap, side-effect-free topology probes the lever-selector cascade consults to
decide which placement lever a spec earns: a coupled IC bus pair, a status-
indicator motif, an FB/output divider, a dropped external-interface port, a
scattered signal bus, a comb-able decap bank. Each returns a structural
description or a metric — never mutates geometry.

Extracted VERBATIM from ``glue.py`` (Phase 2). Their only ex-glue dependencies
are the shared leaf utilities (``_lib_id`` / ``_catalog_for`` / ``_is_transistor_
ref``) now in ``sch_gd/_util.py`` and the production ``sch`` layer, so they
import from ``_util`` / layer0, never from glue (the one-directional rule).
"""

from __future__ import annotations

import re as _re
from typing import Optional

from silkroute.core.authoring.pcb.spec_model import layout_group_of
from silkroute.core.authoring.sch.net_roles import is_ground_net as _is_ground_net
from silkroute.core.authoring.sch.net_roles import is_power_net as _is_power_net
from silkroute.core.authoring.sch.net_roles import rail_role as _rail_role
from silkroute.parts.authoring.pcb.spec_parse import parse_spec

from ...sch.geometry import pin_outward_unit, pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _catalog_for, _is_transistor_ref, _lib_id


def _has_comb_bank(circuit) -> bool:
    """Cheap spec-level test: does some multi-pin IC have ≥2 bypass decaps (a comb
    bank)? Used by the lever selector to SKIP the comb override entirely on fixtures
    with no bank (crystal/signal-bus residual-overlay fixtures) — so the comb's extra
    builds are proportional to need (mirrors the orient override). Net-membership ≥3
    is the multi-pin proxy (no catalog needed here)."""
    from ...sch.placement.decoupler_snap import (
        _looks_like_decoupler,
        _pin_count_per_ref,
        _resolve_consumer,
    )
    pin_counts = _pin_count_per_ref(circuit.nets)
    pbr = {p.ref: p for p in circuit.parts}
    by_consumer: dict[str, int] = {}
    for p in circuit.parts:
        if not _looks_like_decoupler(p.ref, circuit.nets):
            continue
        try:
            c = _resolve_consumer(p.ref, layout_group_of(p),
                                  circuit.nets, pin_counts, pbr, stable_order=True)
        except KeyError:
            continue
        if c is not None and pin_counts.get(c, 0) >= 3:
            by_consumer[c] = by_consumer.get(c, 0) + 1
    return any(n >= 2 for n in by_consumer.values())


# "led" as a word-start token: matches ``Device:LED``, ``LED_Small``, a value of
# ``LED`` / ``Green LED`` / ``led_red``, but not ``coupled`` / ``controlled``.
_LED_TOKEN = _re.compile(r"(?<![a-z])led", _re.IGNORECASE)


def _is_led(ref, part) -> bool:
    """SR-2157: an INDICATOR is an LED — an ``LED*`` ref, or a part whose value or
    lib_id names an LED. A bare ``D*`` ref is NOT enough: that accepted every
    diode, so timer_555_pwm's 1N4148 steering diode (D1 on DISCH) matched the
    ``stat_fanout`` motif as an "indicator"."""
    if ref.startswith("LED"):
        return True
    if part is None:
        return False
    value = getattr(part, "value", "") or ""
    return bool(_LED_TOKEN.search(value) or _LED_TOKEN.search(_lib_id(part)))


def _detect_indicator_motif(parts, circuit, catalog):
    """Find a (resistor, indicator, ic, ic_pad, shared_net, rail_net) indicator
    motif, or None. The resistor is a 2-pin 'R*' whose IC-side net connects
    EXACTLY {R, one >=3-pin IC, one LED indicator part (``_is_led``)} and
    whose OTHER net is a 2+-member supply rail. Conservative: requires the LED
    chain so it fires only on a real status-indicator, never a plain pull-up."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)

    def _is_indicator(ref) -> bool:
        return _is_led(ref, parts.get(ref))

    for ref in sorted(parts):
        if not ref.startswith("R"):
            continue
        rnets = nets_of.get(ref, [])
        if len(rnets) != 2:
            continue
        ic = ic_pad = shared = indicator = None
        for net in rnets:
            others = {r for (r, _p) in net.nodes if r != ref}
            # IC-side status net: exactly one >=3-pin IC AND >=1 indicator part.
            ics = [o for o in others if pin_counts.get(o, 0) >= 3 and o in parts]
            inds = [o for o in others if _is_indicator(o) and o in parts]
            if len(ics) == 1 and inds:
                ic = ics[0]
                indicator = sorted(inds)[0]
                shared = net
                cpins = [p for (r, p) in net.nodes if r == ic]
                ic_pad = cpins[0] if cpins else None
                break
        if ic is None or ic_pad is None or indicator is None:
            continue
        # the OTHER R net is the supply rail (>=2 members → a real rail).
        rail = next((n for n in rnets if n is not shared), None)
        if rail is None or len({r for (r, _p) in rail.nodes}) < 2:
            continue
        # SR-2123: ... and it must BE a supply rail. Member count alone let any
        # 2+-member signal net pass for one, so the motif matched shapes that are
        # not indicators at all: transimpedance_amp's feedback resistor (Rf from
        # -IN to OUT, "rail" = OUT, "indicator" = the photodiode), whose fan-out
        # pulled Rf out of the drawn feedback loop and joined it to OUT by name;
        # regulator_with_fb_and_indicator's Rfb2 (shared GND, "rail" FB); and
        # led_bank4's R1 (U1 as both IC and indicator, "rail" A0). bq25622's STAT
        # chain — the motif this lever was built for — hangs off +3V3.
        if not _is_power_net(rail.name):
            continue
        return (ref, indicator, ic, str(ic_pad), shared.name, rail.name)
    return None


def _coupled_pair_for_mirror(circuit, parts):
    """STRICT E1 detector. Return ``(upstream, downstream, ordered_links)`` for a
    genuine coupled point-to-point-bus pair, else ``None``.

    ``ordered_links`` is ``[(up_pin:int, R_ref|None, dn_pin:int), ...]`` sorted by
    upstream pin. The trigger requires:
      * two distinct >=3-pin ICs (A, B);
      * >=2 inter-IC nets, each connecting exactly ONE pin of A to exactly ONE pin
        of B, either directly (a 2-node net) or through exactly ONE 2-pin series
        part R (net1={A,R}, net2={R,B}); NO third consumer on any of those nets;
      * the A pins are CONSECUTIVE and the B pins are CONSECUTIVE (a parallel bus,
        not two unrelated point links).
    Direction: the upstream IC is the one named as a net ``driver``; with no driver
    info the lexicographically smaller ref is upstream (deterministic). Mirroring
    the upstream IC points its bus pins at the downstream IC.

    Strictness keeps this a no-op on every other corpus fixture: only signal_bus
    has a >=2-wide parallel point-to-point bus between two ICs."""
    from collections import defaultdict
    pin_counts: dict = {}
    for net in circuit.nets:
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
    nets_of: dict = defaultdict(list)
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            if r in seen:
                continue
            seen.add(r)
            nets_of[r].append(net)

    # (icA, icB) -> [(icA, a_pin, R_ref|None, icB, b_pin, drives_a)]
    links: dict = defaultdict(list)
    # (a) direct 2-node IC<->IC nets
    for net in circuit.nets:
        nodes = list(net.nodes)
        if len(nodes) != 2:
            continue
        ic_nodes = [(r, p) for r, p in nodes if pin_counts.get(r, 0) >= 3 and r in parts]
        if len(ic_nodes) != 2 or ic_nodes[0][0] == ic_nodes[1][0]:
            continue
        (ra, pa), (rb, pb) = ic_nodes
        drv = getattr(net, "driver", None)
        key = tuple(sorted([ra, rb]))
        links[key].append((ra, pa, None, rb, pb, drv))
    # (b) IC <-> 2-pin series R <-> IC
    for ref in sorted(parts):
        if pin_counts.get(ref, 0) != 2:
            continue
        if ref.startswith("U"):        # a 2-pin "IC" is not a series passive
            continue
        rnets = nets_of.get(ref, [])
        if len(rnets) != 2:
            continue
        ic_side = []
        for net in rnets:
            others = [(rr, pp) for rr, pp in net.nodes if rr != ref]
            if len(others) != 1:       # net carries a 3rd part -> not point-to-point
                continue
            orf, opp = others[0]
            if pin_counts.get(orf, 0) >= 3 and orf in parts:
                ic_side.append((orf, opp, getattr(net, "driver", None)))
        if len(ic_side) != 2 or ic_side[0][0] == ic_side[1][0]:
            continue
        (ra, pa, da), (rb, pb, db) = ic_side
        key = tuple(sorted([ra, rb]))
        # the driver, if any, sits on the A-side net (the one feeding the R)
        drv = da or db
        links[key].append((ra, pa, ref, rb, pb, drv))

    best = None
    for (ra, rb), ls in sorted(links.items()):
        if len(ls) < 2:
            continue
        try:
            a_pins = sorted(int(l[1]) for l in ls)
            b_pins = sorted(int(l[4]) for l in ls)
        except (TypeError, ValueError):
            continue
        a_adj = a_pins[-1] - a_pins[0] == len(a_pins) - 1
        b_adj = b_pins[-1] - b_pins[0] == len(b_pins) - 1
        if not (a_adj and b_adj):
            continue
        # direction: prefer the IC named as a driver on any link
        upstream = None
        for l in ls:
            drv = l[5]
            if drv:
                cand = str(drv).split("/")[0]
                if cand in (ra, rb):
                    upstream = cand
                    break
        if upstream is None:
            upstream = min(ra, rb)
        downstream = rb if upstream == ra else ra
        ordered = []
        for (xa, pa, R, xb, pb, _drv) in ls:
            up_pin = pa if xa == upstream else pb
            dn_pin = pb if xb == downstream else pa
            ordered.append((int(up_pin), R, int(dn_pin)))
        ordered.sort()
        best = (upstream, downstream, ordered)
    return best


def _coupled_pair_internal_nets(circuit, parts) -> set:
    """Net names INTERNAL to a coupled IC pair (the ``_coupled_pair_for_mirror``
    topology): non-power nets all of whose nodes sit on the pair's two ICs or its
    bridging series-R column. These are driver -> R -> receiver point-to-point nets
    wired DIRECTLY when the pair is faced/merged — they read as 2-pin one-IC-pin
    "ports" but have no boundary, so Scope-D port labelling must skip them (kickoff
    #3). Returns ``set()`` when there is no coupled pair (every other fixture)."""
    pair = _coupled_pair_for_mirror(circuit, parts)
    if pair is None:
        return set()
    up, dn, links = pair
    pair_refs = {up, dn} | {R for (_up_pin, R, _dn_pin) in links if R is not None}
    internal: set = set()
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        nodes = list(net.nodes)
        if nodes and all(r in pair_refs for r, _p in nodes):
            internal.add(net.name)
    return internal


def _current_mirror_pair(circuit, parts):
    """STRICT current-mirror detector (research note motif #6). Return
    ``(qref, qout)`` for a matched transistor pair whose control pads (base/gate)
    are TIED (same net) AND ``qref`` is DIODE-CONNECTED (its output pad —
    collector/drain — net IS that same control net), else ``None``.

    The base-tie + diode-connect is a near-unique fingerprint (nothing else shorts
    a transistor's control pad to its output pad); it separates a mirror from
    push-pull (§8: complementary, opposite polarity, bases DRIVEN not tied) and
    from back-to-back FETs (§9: common source/drain, no control tie). Deterministic:
    transistors scanned in sorted-ref order, first (qref, qout) match wins. Pads
    resolve by letter — Device:Q_NPN/Q_PNP -> B/C/E, Q_NMOS/Q_PMOS -> G/D/S."""
    pin_net: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            pin_net[(r, str(p))] = net.name

    def _roles(ref):
        ctrl = next((pin_net[(ref, p)] for p in ("B", "G") if (ref, p) in pin_net), None)
        out = next((pin_net[(ref, p)] for p in ("C", "D") if (ref, p) in pin_net), None)
        return ctrl, out

    trans = []
    for ref in sorted(parts):
        if not _is_transistor_ref(ref, parts):
            continue
        ctrl, out = _roles(ref)
        if ctrl is not None and out is not None:
            trans.append((ref, _lib_id(parts[ref]), ctrl, out))

    for qref, lib_r, ctrl_r, out_r in trans:
        if ctrl_r != out_r:                     # qref must be diode-connected
            continue
        for qout, lib_o, ctrl_o, out_o in trans:
            if qout == qref or lib_o != lib_r:  # a distinct, same-polarity twin
                continue
            if ctrl_o != ctrl_r:                # control pads TIED (same net)
                continue
            if ctrl_o == out_o:                 # qout is the OUTPUT leg, not diode-connected
                continue
            return (qref, qout)
    return None


_OPEN_DRAIN_OUT_TYPES = frozenset({"open_collector", "open_emitter", "output", "tri_state"})


def _open_drain_pullup(circuit, parts, catalog):
    """Open-drain (open-collector) comparator output + mandatory pull-up (research
    note motif #3). Return a sorted list of ``(comparator_ref, out_net, rpu_ref)``,
    one per open-drain OUT: a net whose comparator pin is an OUTPUT-typed pin
    (``open_collector`` — an LM393/LM339/LM311 output sinks only, so a pull-up is
    mandatory) plus a 2-pin ``R`` whose OTHER net is a supply rail. ``[]`` otherwise.

    Gating on the pin TYPE (not just "a comparator pin on the net") is what
    distinguishes the real open-drain OUT from an INPUT divider — the threshold
    resistors also put a comparator input pin on a rail-fed net (research #3 risk 1).
    Keys off a comparator PART, so it never re-fires on a plain EN/signal pull-up.
    A recognizer: the emission is already handled by the comparator placement.

    RECOGNIZER-ONLY BY DECISION — do NOT delete as "uncalled" (SR-403). It has no
    production caller because ``comparator_open_drain_pullup`` shipped by extending
    the ``pullup_column`` lever instead, but it is covered by 8 passing tests
    (``tests/test_open_drain_pullup.py``) and it encodes a discriminator that lever
    does NOT have: ``pullup_column`` keys on the GEOMETRY of a same-rail companion
    fan, whereas this keys on the pin's electrical TYPE. Whether ``pullup_column``
    should consume it is a behaviour change with its own measurement — decide it in
    SR-391 (``i2c_pullup_pair``), which lands on the same lever."""
    comparators = {r for r, p in parts.items()
                   if "COMPARATOR" in _lib_id(p).upper()}
    if not comparators:
        return []

    def _ref_net_count(r):
        return sum(1 for n in circuit.nets for rr, _ in n.nodes if rr == r)

    def _is_out_pin(ref, pad):
        try:
            return (catalog.pin_type(_lib_id(parts[ref]), str(pad)) or "").lower() \
                in _OPEN_DRAIN_OUT_TYPES
        except Exception:
            return False

    out: list = []
    for net in circuit.nets:
        out_pins = [(r, p) for r, p in net.nodes
                    if r in comparators and _is_out_pin(r, p)]
        if len(out_pins) < 1:
            continue
        cref = out_pins[0][0]
        for r, _p in net.nodes:
            if r in comparators or not r.startswith("R"):
                continue
            if _ref_net_count(r) != 2:            # a 2-pin pull-up resistor
                continue
            others = [n for n in circuit.nets if n.name != net.name
                      and any(rr == r for rr, _ in n.nodes)]
            if len(others) == 1 and power_symbol_for(others[0].name):
                out.append((cref, net.name, r))
                break
    return sorted(out)


def _back_to_back_fet_pair(circuit, parts):
    """STRICT back-to-back FET load-switch detector (research note motif #9). Return
    ``(q1, q2)`` for two SAME-CHANNEL MOSFETs with their SOURCE nets the SAME net
    (common source) OR their drain nets the same (common drain), AND their GATES
    TIED (same control net), else ``None``.

    Same-channel + common source/drain + gates-tied is the reverse-block fingerprint;
    it separates from push-pull (§8: OPPOSITE channel, shared output to a load) and
    the current mirror (§6: diode-connected, SEPARATE current paths). Deterministic:
    FETs scanned in sorted-ref order, first pair wins. Pads G/S/D by letter.

    RECOGNIZER-ONLY BY DECISION — do NOT delete as "uncalled" (SR-403, restating
    SR-104). No lever consumes it because the ``back_to_back_fet`` fixture already
    emits with no lethal/HARD, so a lever would have nothing to buy. It is covered
    by 8 passing tests (``tests/test_back_to_back_fet.py``, both the positive pair
    and the no-false-positive cases) and its fixture carries committed emit goldens,
    so together they guard the clean emit against a future placement regression."""
    pin_net: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            pin_net[(r, str(p))] = net.name

    fets = []
    for ref in sorted(parts):
        if not _is_transistor_ref(ref, parts):
            continue
        lib = _lib_id(parts[ref])
        if "MOS" not in lib.upper():           # FETs only; the BJT mirror is §6
            continue
        g = pin_net.get((ref, "G"))
        s = pin_net.get((ref, "S"))
        d = pin_net.get((ref, "D"))
        if g and s and d:
            fets.append((ref, lib, g, s, d))

    for i, (q1, l1, g1, s1, d1) in enumerate(fets):
        for q2, l2, g2, s2, d2 in fets[i + 1:]:
            if l2 != l1 or g1 != g2:           # same channel, gates TIED
                continue
            common_src = s1 == s2 and d1 != d2  # common source, distinct outer drains
            common_drn = d1 == d2 and s1 != s2  # common drain, distinct outer sources
            if common_src or common_drn:
                return (q1, q2)
    return None


def _has_indicator_motif(spec) -> bool:
    """Scope B spec-level trigger: the design has a status-INDICATOR motif (series
    R + LED off a >=3-pin IC status pin). Cheap test the selector uses to add the
    ``stat_fanout`` override only where it can fire (so the other fixtures skip the
    extra build + stay byte-identical)."""
    try:
        circuit = parse_spec(spec, strict=False)
        parts = {p.ref: p for p in circuit.parts}
        catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
        return _detect_indicator_motif(parts, circuit, catalog) is not None
    except Exception:
        return False


def _dropped_port_nets(res, circuit) -> set:
    """External-interface (port) nets that ``res`` emitted NO label for — the
    Scope-D "dropped port" set. A port whose net is rendered as a plain wire (the
    opamp OUT) leaves the reviewer unable to tell it's a connection point to another
    system. Used by the port-label override to fire ONLY when there is a genuine
    dropped port to recover (so the lever is never selected as pure churn). Returns
    ``set()`` on any failure (no recovery attempted)."""
    try:
        from ..layer1_geometry.port_label import detect_port_nets
        parts = res.parts
        catalog = res.catalog

        def _pin_xy(ref, pad):
            p = parts.get(ref)
            if p is None:
                return None
            try:
                return pin_world_position(p, pad, catalog)
            except Exception:
                return None

        def _pin_outward(ref, pad):
            try:
                ox, oy = pin_outward_unit(parts.get(ref), pad, catalog)
            except Exception:
                return (0.0, 1.0)
            if abs(ox) >= abs(oy):
                return (1.0 if ox >= 0 else -1.0, 0.0)
            return (0.0, 1.0 if oy >= 0 else -1.0)

        def _pin_type(symbol, pad):
            try:
                return catalog.pin_type(symbol, pad)
            except Exception:
                return "passive"

        pin_count = {}
        for ref, part in parts.items():
            try:
                pin_count[ref] = len(catalog.pin_numbers(_lib_id(part)))
            except Exception:
                pin_count[ref] = 99
        ports = detect_port_nets(
            circuit, parts, catalog, pin_xy=_pin_xy, pin_outward=_pin_outward,
            pin_count=pin_count, power_symbol_for=power_symbol_for, pin_type=_pin_type,
            internal_nets=_coupled_pair_internal_nets(circuit, parts))
        labeled = {lab.net for lab in res.geometry.labels}
        # SR-1651: a PWR_FLAG-only net's REPAIR label (``pwr_flag_naming``) names the
        # net for ERC, but it is not a port label — it is anchored wherever it fits,
        # not slid to the cluster edge. Counting it here disarmed the port_labels
        # lever on every op-amp whose V+/V- it names.
        labeled -= set(getattr(res.geometry, "flag_named_nets", ()))
        return {p.name for p in ports if p.name not in labeled}
    except Exception:
        return set()


def _has_fb_divider(circuit, parts) -> bool:
    """A feedback / output divider tapping a >=3-pin NON-transistor IC pin: a net on
    exactly one such IC carrying >=2 two-pin series resistors, at least one of which
    bleeds to a power rail (GND/VCC) on its other net (kickoff #6 — the FB-divider
    motif nothing owns). Distinguishes the regulator's Rfb1/Rfb2 from an op-amp's
    feedback junction (no R-to-rail) and a transistor gate-drive (the central part is
    a transistor). Fires only on regulator_with_fb_and_indicator across the corpus."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        refs = {r for r, _p in net.nodes}
        ics = [r for r in refs if pin_counts.get(r, 0) >= 3 and r in parts
               and not _is_transistor_ref(r, parts)]
        rs = [r for r in refs if r.startswith("R") and pin_counts.get(r, 0) == 2]
        if len(ics) != 1 or len(rs) < 2:
            continue
        to_rail = any(
            any(power_symbol_for(n.name) for n in nets_of.get(r, []) if n.name != net.name)
            for r in rs)
        if to_rail:
            return True
    return False


# --- pin-anchor bus override thresholds (P1; see _signal_bus_scatter) -------------
# A multi-pin IC fed by >=2 series/pull-up resistors on ADJACENT signal pins reads as a
# parallel bus only when those resistors sit aligned in pin order (one column/row). The
# cluster placer scatters them; the pin_anchor lever snaps them flush + in pin order. The
# selector's area / visual-short objectives are BLIND to that alignment, so it never takes
# pin_anchor for a bus (it only RAISES honest area / wire length — EXPERIMENT E1). The
# override (the registry pin_anchor_bus lever) fires LAZILY when a real adjacent-pin bus is scattered
# and pin_anchor tidies it, accepting ONLY an electrically + faithfully clean result. The
# longer bus's cosmetic / wire-length rise is the accepted report-only Tier-2 trade
# (mirrors the comb's soft 7->12 on four_sided). See
# design/sch_gd_pin_anchor_bus_override_2026-06-08.md.
_BUS_SCATTER_TRIGGER_MM = 10.0   # a bus is "scattered" (override-worthy) above this spread
_BUS_ALIGNED_CEIL_MM = 5.0       # accept pin_anchor only if the bus lands ~column/row-aligned


def _signal_bus_scatter(res, circuit) -> float:
    """The worst min-axis-spread (mm) over the SIGNAL-RESISTOR BUS groups in ``res`` — a
    deterministic "is the bus scattered?" legibility proxy.

    A bus group = >=2 two-pin resistors whose ONE net is exactly {R, one >=3-pin IC} (the
    same target set the pin_anchor lever snaps) anchored to the SAME IC on ADJACENT
    (consecutive-numbered) pins. ``min(x_spread, y_spread)`` of the group's resistor centers
    is ~0 when the resistors are aligned in one column/row (the tidy, in-pin-order bus) and
    large when they are scattered (signal_bus's default 2x2 grid = 31.8 mm).

    Returns 0.0 when there is no qualifying bus, so the override can never fire on a fixture
    without a real scattered adjacent-pin bus: opamp / crystal / dual_ldo have NO such group;
    four_sided's [1,4] and mcu's [2,32] groups are NON-adjacent (not a parallel bus); bq's
    aligned [12,13] reads ~0. It measures REAL legibility (bus alignment), NOT "pin_anchor is
    on" — a hand layout that aligns the bus by other means reads 0 too."""
    from collections import defaultdict
    parts = res.parts
    pin_counts: dict = {}
    for net in circuit.nets:
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            if r in seen:
                continue
            seen.add(r)
            nets_of.setdefault(r, []).append(net)
    groups: dict = defaultdict(list)   # consumer IC -> [(cpin, (x, y))]
    for ref in sorted(parts):
        if not ref.startswith("R"):
            continue
        rnets = nets_of.get(ref, [])
        if len(rnets) != 2:
            continue
        for net in rnets:
            others = {r for (r, _p) in net.nodes if r != ref}
            if len(others) != 1:
                continue
            c = next(iter(others))
            if pin_counts.get(c, 0) >= 3 and c in parts:
                cpins = [p for (r, p) in net.nodes if r == c]
                if cpins:
                    p = parts[ref]
                    groups[c].append((cpins[0], (p.at_mm[0], p.at_mm[1])))
                    break
    worst = 0.0
    for _c, members in groups.items():
        if len(members) < 2:
            continue
        # Adjacency: a true parallel bus connects CONSECUTIVE IC pins. Two unrelated
        # pull-ups on far-apart pins (mcu [2,32], four_sided [1,4]) are NOT a bus, so they
        # are excluded even if scattered — the proxy must mean "bus", not "any 2 resistors".
        try:
            pins = sorted(int(m[0]) for m in members)
        except (TypeError, ValueError):
            continue
        if pins[-1] - pins[0] != len(pins) - 1:
            continue
        xs = [m[1][0] for m in members]
        ys = [m[1][1] for m in members]
        worst = max(worst, min(max(xs) - min(xs), max(ys) - min(ys)))
    return round(worst, 1)


def _has_compensation_network(circuit, parts) -> bool:
    """A type-II loop-compensation network on a regulator's COMP/ITH/VC pin (SR-405):
    a 2-pin ``R*`` from the COMP net into a DANGLING node (degree exactly 2) that
    terminates in a 2-pin ``C*`` to ground. Cheap probe mirroring
    ``layer2_templates/compensation_network.py``'s recognizer; used only as the
    LEVER TRIGGER, so it skips that module's type-I / HF-cap variant flags.

    The degree-2 mid node is the whole discriminator against ``rc_lowpass``, whose
    mid node has degree >= 3 because the filtered signal drives something. Roles
    come from the shared stem table (``sch.net_roles``), not a local regex.
    """
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net.name)
    by_name = {net.name: net for net in circuit.nets}
    for net in circuit.nets:
        if _rail_role(net.name)[0] != "comp":
            continue
        refs = {r for r, _p in net.nodes}
        ics = [r for r in refs if pin_counts.get(r, 0) >= 3 and r in parts]
        if len(ics) != 1:
            continue
        for rref in refs:
            if rref in ics or pin_counts.get(rref, 0) != 2:
                continue
            if not rref.upper().startswith("R"):
                continue
            mids = [n for n in nets_of.get(rref, []) if n != net.name]
            if len(mids) != 1:
                continue
            mid = by_name.get(mids[0])
            if mid is None or len(mid.nodes) != 2:
                continue          # THE test: the mid node must be dangling
            for cref, _p in mid.nodes:
                if cref == rref or pin_counts.get(cref, 0) != 2:
                    continue
                if not cref.upper().startswith("C"):
                    continue
                far = [n for n in nets_of.get(cref, []) if n != mid.name]
                if len(far) == 1 and _is_ground_net(far[0]):
                    return True
    return False


_FB_STEM_RE = _re.compile(r"^(?:FB|VFB|VSNS|FBVOUT)(\d*)$", _re.IGNORECASE)
_GND_STEM_NAMES = frozenset({"GND", "GND0", "VSS", "AGND", "DGND", "GNDA",
                             "GNDD", "PGND"})


def _has_fb_divider_column(circuit, parts) -> bool:
    """A regulator FEEDBACK DIVIDER column (SR-401): an ``FB``-stem net carrying
    exactly one >=3-pin IC plus a top leg to a NON-rail net and a bottom leg to
    GND. Cheap trigger probe mirroring ``layer2_templates/fb_divider.py``.

    Distinct from the older, looser ``_has_fb_divider`` above (which gates the
    rank-4 ``pin_anchor_fb`` lever and fires only on
    ``regulator_with_fb_and_indicator``): this one is net-name anchored and
    requires BOTH legs, so it rejects the set-resistor shapes (``lt3045`` SET,
    ``ltm4644`` FB1-4) and the fixed-output tie (``tps546c23``).

    Anchors on net names + ref prefixes because every regulator fixture has an
    empty ``_lib_symbols`` (see the Primitive's docstring)."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net.name)
    for r, p in parts.items():
        blob = f"{_lib_id(p)} {getattr(p, 'value', '') or ''}".upper()
        if "TL431" in blob or "TLV431" in blob:
            return False          # tl431_shunt_ref owns that setpoint divider
    for net in circuit.nets:
        if not _FB_STEM_RE.match(net.name.strip()):
            continue
        if power_symbol_for(net.name):
            continue
        refs = {r for r, _p in net.nodes}
        if len([r for r in refs if pin_counts.get(r, 0) >= 3 and r in parts]) != 1:
            continue
        top = bot = False
        for rref in refs:
            if pin_counts.get(rref, 0) != 2 or not rref.upper().startswith("R"):
                continue
            others = [n for n in nets_of.get(rref, []) if n != net.name]
            if len(others) != 1:
                continue
            far = others[0].strip()
            if far.upper() in _GND_STEM_NAMES or far.upper().startswith("PGND") \
                    or power_symbol_for(far) == "power:GND":
                bot = True
            elif not power_symbol_for(far):
                top = True
        if top and bot:
            return True
    return False
