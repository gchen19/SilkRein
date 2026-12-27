"""Comb planner — single-column decap-bank IC lane placement (Layer 2).

The ``comb_planner`` lever re-places a decap-bank IC\'s caps into pin-adjacent
per-side lanes (the gold comb), with bespoke co-planned 2-rail teeth + outboard
glyphs. Extracted VERBATIM from ``glue.py`` (Phase 2): the lane-pairing primitive
``_decap_anchored_groups`` (tested directly by test_comb), the planner
``_comb_replace_decaps``, and the tooth emitter ``_emit_comb_teeth`` + helpers.

Import direction (one-directional, no cycle): comb imports the rail-grouping
primitives ``_cluster_local`` / ``_RAIL_MERGE_MM`` from layer1_geometry.routing
(routing does NOT top-import comb — it pulls ``_decap_anchored_groups`` lazily
inside ``_rail_power_net``). Everything else resolves to ``_util`` / ``ir`` /
the production ``sch`` layer.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Optional

from silkrein.core.authoring.pcb.spec_model import layout_group_of

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _GRID_MM, _XY, _bbox_interior_hit, _lib_id, _snap_grid
from ..ir import PowerSym, WireSeg
from ..layer1_geometry.routing import _RAIL_MERGE_MM, _cluster_local
from ..occupancy import power_symbol_bbox as _power_symbol_bbox
from ..occupancy import rotation_for_outward as _rotation_for_outward
from ..pinned_sheet import held


def _decap_anchored_groups(power_pins: list, pin_count: dict,
                           decap_refs, exclude=frozenset()) -> list[list]:
    """Comb S1 — pair each multi-pin IC power pin with a bank decap into a 2-pin rail
    group, using LANE-ORDERED (planar) pairing: sort the IC power pins AND the bank
    decaps along the pin column's principal axis and pair in RANK order, so adjacent
    rails never cross. (Session-3 paired by greedy NEAREST distance, which crosses —
    nearest != planar order — and the faithful gate rejected it.) Unpaired pins fall
    back to distance clustering. ``exclude``: decaps owned by a template (oscillator
    load-caps) — not eligible.

    Single pin column (e.g. mcu): planar. Radial / 4-side (four_sided) needs PER-SIDE
    lanes — deferred to S3; here the dominant-axis sort is an approximation that may
    still cross across sides."""
    ic_pins = [p for p in power_pins if pin_count.get(p[0], 0) >= 3]
    decaps = [p for p in power_pins if p[0] in decap_refs and p[0] not in exclude]
    if not ic_pins or not decaps:
        return _cluster_local(power_pins, _RAIL_MERGE_MM)
    # Principal axis = the dimension the IC's power pins spread along (the pin column).
    xs = [p[2][0] for p in ic_pins]
    ys = [p[2][1] for p in ic_pins]
    axis = 1 if (max(ys) - min(ys)) >= (max(xs) - min(xs)) else 0
    key = lambda p: (p[2][axis], p[2][1 - axis])
    ic_sorted = sorted(ic_pins, key=key)
    dec_sorted = sorted(decaps, key=key)
    n = min(len(ic_sorted), len(dec_sorted))
    groups: list[list] = [[ic_sorted[i], dec_sorted[i]] for i in range(n)]
    paired = {(g[0], g[1]) for grp in groups for g in grp}
    rest = [p for p in power_pins if (p[0], p[1]) not in paired]
    groups.extend(_cluster_local(rest, _RAIL_MERGE_MM))
    return groups


# --- Comb planner (single-column decap-bank IC) ----------------------------
_COMB_REACH_MM = 17.78     # cap-center offset OUTBOARD of the IC pin column (gold
#                            spreads its caps ~17-23 mm out, clearing the pin-anchored
#                            pull-up resistors and leaving a wide glyph corridor)
_COMB_CAP_X_PITCH_MM = 10.16  # X stagger for extra caps sharing one tooth's rails
#                               (further outboard, same y — gold's Cbulk beside C1)
_COMB_GLYPH_STUB_MM = 10.16   # outboard stub for a comb glyph: clears the cap body
#                               (cap half ≈ 1 + glyph half ≈ 1.7 + margin)
_COMB_ORPHAN_STUB_MM = 5.08   # short outboard stub for a conflict tooth's stranded
#                               gnd pin glyph (lands clear of the lifted pull-up + rails)
_COMB_GLYPH_CLEAR_STEP_MM = 2.54  # extra outboard stub added per iter to de-collide a
#                                   tooth's two co-planned VDD/GND glyphs (see below)
# Stagger a tooth's second glyph until its overlap with the first is under this — well
# below the scorer's 0.5 mm² cosmetic-graze floor (DEFAULT_COSMETIC_AREA_THRESHOLD_MM2),
# so a de-collided pair can never read as the inter_net_power_symbol_overlap LETHAL.
_COMB_GLYPH_MAX_GRAZE_MM2 = 0.25


def _boxes_overlap(a: tuple, b: tuple) -> bool:
    """True if AABBs ``a`` / ``b`` (x0,y0,x1,y1) overlap by ≥ the graze floor."""
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox > 0.0 and oy > 0.0 and (ox * oy) >= _COMB_GLYPH_MAX_GRAZE_MM2
_COMB_GND_NAMES = frozenset({"GND", "GNDA", "AGND", "DGND", "VSS", "GROUND"})


def _cap_is_bulk(part) -> bool:
    """A bulk reservoir cap (>=1 µF) — tolerates a longer pin gap than an HF bypass
    cap (boundary_score.derive_critical_attachments: 40 mm bulk vs 20 mm bypass
    threshold). In a SHARED comb tooth the bulk cap takes the OUTERMOST slot so the
    HF bypass stays nearest the IC (the short HF return; gold's layout). Slice B."""
    v = (getattr(part, "value", "") or "").lower().replace("µ", "u")
    return "uf" in v or "mf" in v


def _comb_lift_pullup(parts, catalog, pad_net, rref, consumer, ic_pad, sig_w,
                      gnd_ca: float, ca: int, oa: int, rotset, *, diag=None) -> None:
    """Lift a straddled 2-pin pull-up out of a conflict tooth's rail channel: place
    its CONNECTING pad on the IC signal-pin row (a straight stub to the pin) with its
    body on the FAR side of that row from the new gnd rail at ``gnd_ca`` — so the body
    no longer rides a comb rail (gold's mcu R1: above the nRESET row, clear of the
    pin3 GND rail below). Keeps the resistor's outward (``oa``) position; only its
    column coord + rotation change. A pull-up the author pinned stays (#965)."""
    if rref in held(parts):
        return
    sig_net = pad_net.get((consumer, str(ic_pad)))
    conn_pad = next((p for p in ("1", "2")
                     if pad_net.get((rref, p)) == sig_net), None)
    if conn_pad is None:
        return
    other_pad = "2" if conn_pad == "1" else "1"
    d = 1.0 if sig_w[ca] >= gnd_ca else -1.0   # body extends AWAY from the gnd rail
    pick = None
    for rot in rotset:
        cand = replace(parts[rref], at_mm=(0.0, 0.0), rotation_deg=rot)
        try:
            cw = pin_world_position(cand, conn_pad, catalog)
            ow = pin_world_position(cand, other_pad, catalog)
        except Exception:
            continue
        # span from the connecting pad to the other pad along ``ca``: want the body
        # (hence the other pad) on the AWAY side from the gnd rail, i.e. its sign
        # matches ``d`` (away direction). Maximise (ow-cw)*d.
        sc = (ow[ca] - cw[ca]) * d
        if pick is None or sc > pick[2]:
            pick = (rot, cw[ca], sc)
    if pick is None:
        return
    rot, conn_local_ca, _sc = pick
    center = list(parts[rref].at_mm)
    center[ca] = _snap_grid(sig_w[ca] - conn_local_ca)
    parts[rref] = replace(parts[rref], at_mm=(center[0], center[1]),
                          rotation_deg=rot)
    if diag is not None:
        diag.record(component="comb", subject=rref, decision="lifted",
                    rule="comb_planner",
                    rationale=f"pull-up off {consumer}.{ic_pad} rail channel "
                              f"(body away from gnd rail @{gnd_ca:.1f})")


def _supply_decaps(decap_refs, circuit, parts, catalog) -> list:
    """SR-2573: the bank candidates, sorted — ``decap_refs`` minus the caps whose
    non-ground net is not a supply. ``_looks_like_decoupler`` takes ANY cap with
    one pad on GND, so a crystal's load caps and a reset cap reached the comb,
    which infers its supply nets FROM the bank: OSC_IN / OSC_OUT / NRST became
    rails, and each tooth drew a power glyph on them (a PWR_FLAG, as no rail
    glyph exists). Excluded here by the placer's rule (``decap_infer``): a net
    with a crystal on it, a reset / enable net by name, or one whose every IC
    pin carries a control name (``NRST`` on a net called ``RST_LINE``)."""
    from silkrein.core.control_nets import is_control_name, is_crystal_or_control_net

    def _control_pins_only(net) -> bool:
        names = []
        for r, pad in net.nodes:
            if str(r).startswith("U") and r in parts:
                try:
                    names.append(catalog.pin_name(_lib_id(parts[r]), str(pad)))
                except Exception:
                    return False
        return bool(names) and all(is_control_name(nm) for nm in names)

    keep = []
    for r in sorted(decap_refs):
        nets = [n for n in circuit.nets
                if any(x == r for x, _ in n.nodes)
                and n.name.upper() not in _COMB_GND_NAMES]
        if not any(is_crystal_or_control_net(n) or _control_pins_only(n)
                   for n in nets):
            keep.append(r)
    return keep


def _comb_replace_decaps(parts, circuit, catalog, decap_refs, *,
                         diag=None) -> set:
    """Comb planner step 1 (opt-in ``comb_planner``): re-place a single-column
    decap-bank IC's bank decaps into pin-adjacent vertical lanes so they nest like
    a comb (the gold mcu layout), instead of the crowded cluster the generic
    placer leaves (the resolved "decap re-spacing" open question — gold reaches
    (0,0) partly because it *places* the decaps in lanes; the rails/glyphs alone
    can't).

    For the dominant decap-bank IC whose power pins form ONE vertical column (all
    share a ±X outward axis — mcu's left-facing connector), pair each IC supply
    pin with one bank decap in column-rank (planar) order, then place that decap
    flush OUTBOARD of the pin column with its SUPPLY pad level with the supply pin
    (a straight horizontal rail) and its GROUND pad toward the column. Extra decaps
    sharing a supply pin stack along the column at ``_COMB_LANE_PITCH_MM``. The
    result: each cap sits in its own whitespace corridor ⇒ room for clean 2-rail
    teeth + outboard glyphs (emitted explicitly by :func:`_emit_comb_teeth`).

    Returns ``(moved_refs, comb_plan)`` — the set of re-placed caps and a list of
    per-tooth dicts (cap, IC, vdd/gnd pad+pin world coords, outboard axis) that
    :func:`_emit_comb_teeth` turns into rails + outboard glyphs. ``(set(), [])`` ⇒
    no recognized single-column bank (so the caller is byte-identical): a radial/
    multi-side IC (four_sided's QFN) or a top/bottom-facing column is SKIPPED —
    those need the per-side generalization (deferred). Default OFF everywhere."""
    from ...sch.placement.decoupler_snap import _pin_count_per_ref, _resolve_consumer
    pin_counts = _pin_count_per_ref(circuit.nets)
    pbr = {p.ref: p for p in circuit.parts}
    pin_count: dict[str, int] = {}
    for ref, part in parts.items():
        try:
            pin_count[ref] = len(catalog.pin_numbers(_lib_id(part)))
        except Exception:
            pin_count[ref] = 99

    def _is_gnd(net_name: str) -> bool:
        return net_name.upper() in _COMB_GND_NAMES

    pad_net: dict[tuple[str, str], str] = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            pad_net[(r, str(pad))] = net.name

    # Group bank decaps by the IC they bypass; pick the dominant bank.
    by_consumer: dict[str, list[str]] = {}
    for r in _supply_decaps(decap_refs, circuit, parts, catalog):
        if r not in parts:
            continue
        try:
            consumer = _resolve_consumer(
                r, layout_group_of(parts[r]), circuit.nets,
                pin_counts, pbr, stable_order=True, catalog=catalog)
        except KeyError:
            continue
        if (consumer is None or consumer not in parts
                or pin_count.get(consumer, 0) < 3):
            continue
        by_consumer.setdefault(consumer, []).append(r)
    if not by_consumer:
        return set(), []
    consumer = max(by_consumer,
                   key=lambda c: (len(by_consumer[c]), -pin_count.get(c, 0), c))
    bank = by_consumer[consumer]
    if len(bank) < 2:
        return set(), []
    cpart = parts[consumer]

    # The bank's SUPPLY nets = the non-GND net each bank decap sits on (the rail it
    # bypasses), inferred from the DECOUPLING TOPOLOGY, not the net NAME — so the comb
    # generalizes to real ICs whose rails are domain-specific labels (bq25622's VBUS/
    # SYS/PMID/REGN), not only generic power-glyph nets (mcu VDD / four_sided VCC).
    # On the glyph-net fixtures these ARE the VDD/VCC nets, and every glyph supply pin
    # carries a bank cap, so the detected supply-pin set is unchanged (byte-identical).
    supply_nets: set = set()
    for r in bank:
        for pad in ("1", "2"):
            nm = pad_net.get((r, pad))
            if nm and not _is_gnd(nm):
                supply_nets.add(nm)

    # IC supply (non-GND power) + ground pins, world + outward CARDINAL (side).
    def _cardinal(ox: float, oy: float) -> _XY:
        if abs(ox) >= abs(oy):
            return (1.0 if ox >= 0 else -1.0, 0.0)
        return (0.0, 1.0 if oy >= 0 else -1.0)

    supply_pins: list[tuple[str, _XY, str, _XY]] = []   # (pad, world, net, side)
    gnd_pins: list[tuple[str, _XY, str, _XY]] = []
    try:
        cpads = catalog.pin_numbers(_lib_id(cpart))
    except Exception:
        return set(), []
    for pad in cpads:
        nm = pad_net.get((consumer, str(pad)))
        if nm is None:
            continue
        try:
            w = pin_world_position(cpart, str(pad), catalog)
            ox, oy = pin_outward_unit(cpart, str(pad), catalog)
        except Exception:
            continue
        side = _cardinal(ox, oy)
        if _is_gnd(nm):
            gnd_pins.append((str(pad), w, nm, side))
        elif nm in supply_nets:
            supply_pins.append((str(pad), w, nm, side))
    if len(supply_pins) < 2 or not gnd_pins:
        return set(), []

    # Which pad of a decap is on a bank supply net (the other is ground).
    def _supply_pad(r: str) -> Optional[str]:
        for pad in ("1", "2"):
            nm = pad_net.get((r, pad))
            if nm and nm in supply_nets:
                return pad
        return None

    # IC SIGNAL pins that carry a 2-pin pull-up / series resistor (the same parts
    # ``pin_anchor`` snaps flush against the pin). A comb tooth whose straight,
    # supply-anchored bracket [supply pad .. gnd pad] would STRADDLE such a pin
    # can't host the resistor cleanly: its 7.62 mm body fills the rail gap and rides
    # a rail (the over-constrained mcu top band — R1 on the nRESET row between the
    # GND@pin1 and VDD@pin4 rails). For THAT tooth only, claim the gnd pin ADJACENT
    # to the supply pin and anchor the cap on its GROUND pad (the supply rail jogs,
    # auto-handled by :func:`_emit_comb_rail`), so the cap clears the signal-pin row;
    # the resistor then lifts to the far side of the row (:func:`_comb_lift_pullup`).
    # Gold's mcu top band. Guarded: where no straddle exists (four_sided's radial
    # teeth, mcu's lower teeth) ``pullup_pins`` is empty and the planner is
    # byte-identical.
    nets_of_ref: dict[str, list] = {}
    for net in circuit.nets:
        _seen: set = set()
        for r, _p in net.nodes:
            if r not in _seen:
                _seen.add(r)
                nets_of_ref.setdefault(r, []).append(net)
    pullup_pins: list[tuple[str, str, _XY, _XY]] = []  # (R ref, ic pad, world, side)
    for r in sorted(parts):
        if not r.startswith("R") or len(nets_of_ref.get(r, [])) != 2:
            continue
        for net in nets_of_ref[r]:
            others = {x for (x, _p) in net.nodes if x != r}
            if len(others) == 1 and consumer in others:
                cp = next(p for (x, p) in net.nodes if x == consumer)
                try:
                    w = pin_world_position(cpart, str(cp), catalog)
                    ox, oy = pin_outward_unit(cpart, str(cp), catalog)
                except Exception:
                    break
                pullup_pins.append((r, str(cp), w, _cardinal(ox, oy)))
                break

    # Assign each bank decap to its NEAREST IC supply pin ON THE CAP'S OWN SUPPLY NET
    # (by current cap pos). Restricting candidates to the cap's net is the multi-rail
    # correctness guard: a real IC's bank spans several rails (bq25622 VBUS/PMID/SYS),
    # so a net-blind nearest-pin pick could route a cap's supply pad to a foreign-net
    # pin — a cross-net short. On a single-rail bank (mcu VDD / four_sided VCC) every
    # supply pin is on the one net, so the candidate set is all supply pins → the pick
    # is unchanged (byte-identical). The chosen pin's SIDE routes the decap to that
    # side's comb (gold places one decap per QFN side; mcu has a single left side).
    assign: dict[str, list[str]] = {p[0]: [] for p in supply_pins}
    for r in bank:
        sp = _supply_pad(r)
        if sp is None:
            continue
        cap_net = pad_net.get((r, sp))
        cands = [p for p in supply_pins if p[2] == cap_net] or supply_pins
        cx, cy = parts[r].at_mm
        best = min(cands, key=lambda p: math.hypot(
            p[1][0] - cx, p[1][1] - cy))
        assign[best[0]].append(r)

    moved: set = set()
    plan: list[dict] = []
    claimed_gnd: set = set()       # IC gnd pins already claimed by a tooth
    # PER SIDE: one tooth per IC supply pin on that side (gold's structure — radial
    # for a QFN, a single column for mcu). Pins on a side share an outward axis ``oa``
    # (0 = ±X / side L,R → cap is vertical, pads stack in Y; 1 = ±Y / side U,D → cap
    # is horizontal, pads stack in X = the column axis ``ca``). The tooth's gnd pin is
    # picked + the cap flipped to ALIGN the gnd pad to its gnd pin (straight gnd rail,
    # clear of any foreign signal pin between two gnd pins). Caps sharing a supply pin
    # stack OUTBOARD along ``oa`` (gold's Cbulk-beside-C1); one VDD+GND glyph per tooth.
    sides = sorted({p[3] for p in supply_pins})
    for side in sides:
        oa = 0 if side[0] != 0.0 else 1       # outward axis
        ca = 1 - oa                            # column axis (along the IC edge)
        osign = side[oa]                       # +1 / -1 along the outward axis
        rotset = (0.0, 180.0) if ca == 1 else (90.0, 270.0)  # pads stack along ca
        side_sup = sorted((p for p in supply_pins if p[3] == side),
                          key=lambda p: p[1][ca])
        side_gnd = [g for g in gnd_pins if g[3] == side]
        side_signal = [(rr, cp, w) for (rr, cp, w, sd) in pullup_pins if sd == side]
        for spad, sworld, snet, _sd in side_sup:
            # HF bypass caps innermost, BULK reservoir caps outermost (Slice B): a
            # shared tooth stacks caps along the outward axis at j*pitch, and the bulk
            # cap's relaxed 40 mm threshold lets it take the far slot while the HF
            # bypass (strict 20 mm) stays nearest the IC pin. Same-class order is
            # unchanged (initial distance), so single-cap / all-HF teeth are
            # byte-identical; only a mixed bulk+HF tooth (mcu's C3+Cbulk) reorders.
            caps = sorted(assign[spad],
                          key=lambda r: (_cap_is_bulk(parts[r]),
                                         math.hypot(parts[r].at_mm[0] - sworld[0],
                                                    parts[r].at_mm[1] - sworld[1])))
            if not caps:
                continue
            # CENTRALIZED-GND (P3): this supply side has NO same-side IC GND pin (a real
            # single-GND QFN's far-side rails — bq25622 SYS/REGN on the left, the lone GND
            # pin on the right). A gnd rail to that far pin would cross the IC body, so form
            # a GND-via-GLYPH tooth: the supply rail still reaches the IC supply pin, but the
            # cap's GROUND pad gets a standalone GND power symbol (the global GND net) —
            # electrically identical + gold-faithful (a far cap carries a GND symbol, not a
            # cross-body rail). The same-side-GND teeth below are untouched, so mcu /
            # four_sided / bq-right stay byte-identical. See
            # design/sch_gd_comb_centralized_gnd_findings_2026-06-08.md.
            if not side_gnd:
                gnd_pad0 = "2" if _supply_pad(caps[0]) == "1" else "1"
                gnet = pad_net.get((caps[0], gnd_pad0))
                if gnet is None or not _is_gnd(gnet):
                    continue
                tooth_caps = []
                for j, r in enumerate(caps):
                    sup_pad = _supply_pad(r)
                    if sup_pad is None:
                        continue
                    gnd_pad = "2" if sup_pad == "1" else "1"
                    cand = replace(parts[r], at_mm=(0.0, 0.0), rotation_deg=rotset[0])
                    try:
                        sp = pin_world_position(cand, sup_pad, catalog)
                    except Exception:
                        continue
                    center = [0.0, 0.0]
                    center[ca] = sworld[ca] - sp[ca]      # supply pad aligns to supply pin
                    center[oa] = (sworld[oa]              # cap outboard along the side axis
                                  + osign * (_COMB_REACH_MM + j * _COMB_CAP_X_PITCH_MM)
                                  - sp[oa])
                    center = (_snap_grid(center[0]), _snap_grid(center[1]))
                    parts[r] = replace(parts[r], at_mm=center, rotation_deg=rotset[0])
                    moved.add(r)
                    vw = pin_world_position(parts[r], sup_pad, catalog)
                    gw = pin_world_position(parts[r], gnd_pad, catalog)
                    tooth_caps.append({
                        "cap": r, "vdd_pad": sup_pad, "gnd_pad": gnd_pad,
                        "vdd_pad_xy": (_snap_grid(vw[0]), _snap_grid(vw[1])),
                        "gnd_pad_xy": (_snap_grid(gw[0]), _snap_grid(gw[1])),
                    })
                if not tooth_caps:
                    continue
                plan.append({
                    "ic": consumer, "outboard": side, "oa": oa,
                    "vdd_net": snet, "gnd_net": gnet,
                    "vdd_pin": spad,
                    "vdd_pin_xy": (_snap_grid(sworld[0]), _snap_grid(sworld[1])),
                    "gnd_pin": None, "gnd_pin_xy": None,
                    "caps": tooth_caps, "conflict": False, "orphan_gnd": None,
                    "gnd_via_glyph": True,
                })
                if diag is not None:
                    diag.record(component="comb", subject=spad, decision="laned",
                                rule="comb_planner_glyph_gnd",
                                rationale=f"glyph-gnd tooth {consumer}.{spad}/{snet} "
                                          f"side={side} caps={[c['cap'] for c in tooth_caps]}")
                continue
            avail = [g for g in side_gnd if g[0] not in claimed_gnd] or side_gnd
            ref0 = caps[0]
            sup_pad0 = _supply_pad(ref0)
            gnd_pad0 = "2" if sup_pad0 == "1" else "1"
            best = None    # ((col_run, dist_to_sup), rot, gnd_pin)
            for rot in rotset:
                cand = replace(parts[ref0], at_mm=(0.0, 0.0), rotation_deg=rot)
                try:
                    sp = pin_world_position(cand, sup_pad0, catalog)
                    gp = pin_world_position(cand, gnd_pad0, catalog)
                except Exception:
                    continue
                # gnd-pad column coord once the supply pad aligns to the supply pin.
                gnd_pad_ca = (sworld[ca] - sp[ca]) + gp[ca]
                for g in avail:
                    key = (abs(g[1][ca] - gnd_pad_ca), abs(g[1][ca] - sworld[ca]))
                    if best is None or key < best[0]:
                        best = (key, rot, g)
            if best is None:
                continue
            _bk, best_rot, gnd_pin = best
            # CONFLICT GUARD (gold's mcu top band): if the default straight bracket
            # [supply pin .. claimed gnd pin] STRADDLES a pull-up signal pin, re-claim
            # the gnd pin ADJACENT to the supply pin and anchor the cap on its GROUND
            # pad (the supply rail then jogs, auto-handled by _emit_comb_rail), so the
            # cap+rails clear the signal row; the straddled pull-up is lifted to the
            # far side of the row below. Default-OFF where no straddle exists (this
            # whole block no-ops → byte-identical four_sided + lower mcu teeth).
            gnd_anchor = False
            lift: list = []
            orphan_gnd = None
            if side_signal:
                blo, bhi = (min(sworld[ca], gnd_pin[1][ca]),
                            max(sworld[ca], gnd_pin[1][ca]))
                straddled = [s for s in side_signal if blo < s[2][ca] < bhi]
                if straddled:
                    gnd_anchor = True
                    lift = straddled
                    default_gnd = gnd_pin   # the straight claim we're displacing

                    def _bracket_sig(g):
                        glo, ghi = (min(sworld[ca], g[1][ca]),
                                    max(sworld[ca], g[1][ca]))
                        return sum(1 for s in side_signal if glo < s[2][ca] < ghi)
                    gnd_pin = min(avail, key=lambda g: (_bracket_sig(g),
                                                        abs(g[1][ca] - sworld[ca])))
                    # The straight-claim gnd pin we displaced is now stranded in the
                    # congested band (the mcu top GND pin1): the comb emits its own
                    # standalone glyph below, stubbed clear of the rails, so it does
                    # not fall to the generic placer (which strands it on a rail).
                    if default_gnd[0] != gnd_pin[0]:
                        orphan_gnd = default_gnd
                    # 'away' from the STRADDLED signals (this tooth's, not the whole
                    # side — a far pull-up on the same side must not flip the sign).
                    sig_mean = sum(s[2][ca] for s in straddled) / len(straddled)
                    away = 1.0 if gnd_pin[1][ca] >= sig_mean else -1.0
                    best_rot, best_sc = rotset[0], None
                    for rot in rotset:
                        cand = replace(parts[ref0], at_mm=(0.0, 0.0),
                                       rotation_deg=rot)
                        try:
                            sp = pin_world_position(cand, sup_pad0, catalog)
                            gp = pin_world_position(cand, gnd_pad0, catalog)
                        except Exception:
                            continue
                        # supply-pad ca once the gnd pad aligns to the gnd pin —
                        # want it on the 'away' side (cap clear of the signal rows).
                        sc = away * ((gnd_pin[1][ca] - gp[ca] + sp[ca])
                                     - gnd_pin[1][ca])
                        if best_sc is None or sc > best_sc:
                            best_sc, best_rot = sc, rot
            claimed_gnd.add(gnd_pin[0])
            tooth_caps: list[dict] = []
            for j, r in enumerate(caps):
                sup_pad = _supply_pad(r)
                gnd_pad = "2" if sup_pad == "1" else "1"
                cand = replace(parts[r], at_mm=(0.0, 0.0), rotation_deg=best_rot)
                try:
                    sp = pin_world_position(cand, sup_pad, catalog)
                    gp = pin_world_position(cand, gnd_pad, catalog)
                except Exception:
                    continue
                # center: the ANCHOR pad aligned to its pin in the column axis (supply
                # pad → supply pin by default; gnd pad → gnd pin for a conflict tooth,
                # so the cap clears the straddled signal row). Placed outboard along
                # the outward axis by reach (+ pitch for stacked caps).
                center = [0.0, 0.0]
                if gnd_anchor:
                    center[ca] = gnd_pin[1][ca] - gp[ca]
                else:
                    center[ca] = sworld[ca] - sp[ca]
                center[oa] = (sworld[oa]
                              + osign * (_COMB_REACH_MM + j * _COMB_CAP_X_PITCH_MM)
                              - sp[oa])
                center = (_snap_grid(center[0]), _snap_grid(center[1]))
                parts[r] = replace(parts[r], at_mm=center, rotation_deg=best_rot)
                moved.add(r)
                vw = pin_world_position(parts[r], sup_pad, catalog)
                gw = pin_world_position(parts[r], gnd_pad, catalog)
                tooth_caps.append({
                    "cap": r, "vdd_pad": sup_pad, "gnd_pad": gnd_pad,
                    "vdd_pad_xy": (_snap_grid(vw[0]), _snap_grid(vw[1])),
                    "gnd_pad_xy": (_snap_grid(gw[0]), _snap_grid(gw[1])),
                })
            if not tooth_caps:
                continue
            # Lift each straddled pull-up to the FAR side of its signal row from the
            # new gnd rail (connecting pad on the pin row, body away from the rail) so
            # its body no longer rides a comb rail (the mcu wob).
            for (rref, ic_pad, sig_w) in lift:
                _comb_lift_pullup(parts, catalog, pad_net, rref, consumer, ic_pad,
                                  sig_w, gnd_pin[1][ca], ca, oa, rotset, diag=diag)
                moved.add(rref)
            plan.append({
                "ic": consumer, "outboard": side, "oa": oa,
                "vdd_net": snet, "gnd_net": gnd_pin[2],
                "vdd_pin": spad,
                "vdd_pin_xy": (_snap_grid(sworld[0]), _snap_grid(sworld[1])),
                "gnd_pin": gnd_pin[0],
                "gnd_pin_xy": (_snap_grid(gnd_pin[1][0]), _snap_grid(gnd_pin[1][1])),
                "caps": tooth_caps,
                "conflict": gnd_anchor,
                "orphan_gnd": (None if orphan_gnd is None else
                               (orphan_gnd[0],
                                (_snap_grid(orphan_gnd[1][0]),
                                 _snap_grid(orphan_gnd[1][1])),
                                orphan_gnd[2])),
            })
            if diag is not None:
                diag.record(component="comb", subject=spad, decision="laned",
                            rule="comb_planner",
                            rationale=f"tooth {consumer}.{spad}/{gnd_pin[0]} side"
                                      f"={side} caps={[c['cap'] for c in tooth_caps]} "
                                      f"rot {best_rot}")
    return moved, plan


def _emit_comb_rail(geometry, a: _XY, b: _XY, net: str, oa: int, jog: float,
                    router=None, obstacles=None, obstacles_thru=None,
                    foreign_pin_bbs=(), diag=None) -> None:
    """Emit a rail from cap pad ``a`` (outboard) to IC pin ``b``. ``oa`` is the
    OUTWARD axis (0 = rail runs mainly in x, side L/R; 1 = in y, side U/D); column
    axis ``ca = 1 - oa``. With a ``router``, route OBSTACLE-AWARE (``obstacles`` =
    route-AROUND set, the tooth's caps INCLUDED so the rail bends around the cap
    body). If that route would SHORT a foreign pin (``foreign_pin_bbs`` — a dense
    column like mcu can't route around the cap without clipping a neighbour pin),
    retry with ``obstacles_thru`` (caps excluded ⇒ the through-cap jog: same-net,
    scorer-EXEMPT, the lesser evil). Falls back to a naive orthogonal L via ``jog``."""
    def _emit_path(rt):
        for i in range(len(rt.points) - 1):
            p = (_snap_grid(rt.points[i][0]), _snap_grid(rt.points[i][1]))
            q = (_snap_grid(rt.points[i + 1][0]), _snap_grid(rt.points[i + 1][1]))
            if p != q:
                geometry.wires.append(WireSeg(a=p, b=q, net=net))

    if router is not None:
        try:
            rt = router.route(a, b, obstacles or [], diag=diag, subject=net)
        except Exception:
            rt = None
        if rt is not None and rt.clear:
            segs = list(zip(rt.points, rt.points[1:]))
            # Foreign-pin keepouts are already the small ±1 mm short-hazard box, so
            # test the FULL box (inset 0): a rail passing through it shorts that pin.
            shorts = any(_bbox_interior_hit(s, fb, inset=0.0)
                         for s in segs for fb in foreign_pin_bbs)
            if not shorts:
                _emit_path(rt); return
            # route-around shorts a foreign pin → retry through-cap (exempt)
            if obstacles_thru is not None:
                try:
                    rt2 = router.route(a, b, obstacles_thru, diag=diag, subject=net)
                except Exception:
                    rt2 = None
                if rt2 is not None and rt2.clear:
                    _emit_path(rt2); return
    ca = 1 - oa
    if abs(a[ca] - b[ca]) < 1e-6:           # aligned in the column axis → straight
        geometry.wires.append(WireSeg(a=a, b=b, net=net))
        return
    # L: a → (jog on out-axis, a's col) → (jog, b's col) → b
    p1 = [a[0], a[1]]; p1[oa] = jog
    p2 = [p1[0], p1[1]]; p2[ca] = b[ca]
    pts = [a, (p1[0], p1[1]), (p2[0], p2[1]), b]
    for i in range(len(pts) - 1):
        if pts[i] != pts[i + 1]:
            geometry.wires.append(WireSeg(a=pts[i], b=pts[i + 1], net=net))


def _comb_shared_tooth_hints(tooth: dict, ref_bboxes: dict, parts: dict) -> dict:
    """Reference/Value anchor OFFSETS (from each cap's ``at_mm``) that tuck a SHARED
    comb tooth's cap captions into the rail-clear body gaps — gold's shared-tooth
    layout. Returns ``{}`` unless the tooth has >1 cap AND horizontal rails (oa==0,
    a left/right column where the two rails run in x and bracket the body in y); a
    solo tooth (four_sided: 1 cap/side) or a top/bottom side is left to the generic
    placer (byte-identical). Reference → the gap between the upper rail and body top;
    Value → the gap between body bottom and lower rail (justify ``left`` = the
    captions grow inboard along the cap row, clear of the outboard glyph stub).

    A CONFLICT tooth (mcu's gnd-anchored top tooth) gets the same tuck even when
    SOLO: its jogged supply rail runs at the cap's outer pad row, so the default
    Value caption lands ON that rail (a label_over_annotation HARD) — the gap tuck
    lifts it clear. Non-conflict solo teeth keep the generic placer (byte-identical)."""
    caps = tooth.get("caps", [])
    if (len(caps) < 2 and not tooth.get("conflict")) or tooth.get("oa") != 0:
        return {}
    hints: dict = {}
    for c in caps:
        ref = c["cap"]
        bb = ref_bboxes.get(ref)
        p = parts.get(ref) if parts else None
        if bb is None or p is None:
            continue
        _bx0, by0, _bx1, by1 = bb
        cx, cy = p.at_mm
        upper = min(c["vdd_pad_xy"][1], c["gnd_pad_xy"][1])
        lower = max(c["vdd_pad_xy"][1], c["gnd_pad_xy"][1])
        # gaps exist only if the body sits strictly between the two rails; if a rail
        # coincides with the body edge there's no gap → skip (keep the generic placer).
        if not (upper < by0 and by1 < lower):
            continue
        ref_dy = (upper + by0) / 2.0 - cy
        val_dy = (by1 + lower) / 2.0 - cy
        hints[ref] = ((0.0, ref_dy, "left"), (0.0, val_dy, "left"))
    return hints


def _emit_comb_teeth(geometry, plan: list, pwr_pin_owner: dict, *,
                     router=None, ref_bboxes=None, pin_keepout=None,
                     net_pins=None, parts=None, diag=None) -> set:
    """Emit the comb teeth co-planned by :func:`_comb_replace_decaps`. Per tooth
    (one IC supply pin + its adjacent IC gnd pin + ≥1 shared cap):
      * a straight supply rail along the supply-pad y, from the OUTERMOST cap to
        the IC supply pin (every cap's supply pad lies on it — they share it);
      * an L-shaped ground rail along the gnd-pad y to a jog, then to the IC gnd
        pin (every cap's gnd pad lies on it);
      * exactly ONE VDD + ONE GND glyph, on the OUTERMOST cap, stubbed OUTBOARD
        (away from the IC) so each drops into the tooth's own whitespace corridor,
        never across a rail (gold's side-glyph). _place_power_keepout finalizes
        the stub along ``ps.outward``.

    Because every cap in a tooth shares one supply-pad y and one gnd-pad y, the two
    rails are single horizontals and the two glyph verticals never appear — the 5
    mcu rail/stub crossings are gone by construction. Returns the set of
    ``(ref, pad)`` the comb owns; the per-net power loop skips them. Leftover power
    pins (an unclaimed IC gnd pin, the pull-up resistors) fall through normally."""
    ref_bboxes = ref_bboxes or {}
    pin_keepout = pin_keepout or {}
    net_pins = net_pins or {}

    def _rail_obstacles(tooth, net, *, route_around_caps):
        """Bodies + foreign pin keepouts (pins NOT on this rail's net). ``route_around_
        caps``: when True the tooth's own caps STAY obstacles, so the router routes
        AROUND the cap body instead of jogging THROUGH it (a Device:C pad sits outside
        its ~1 mm body, so the rail still reaches the pad). On a roomy IC (four_sided's
        QFN) that yields a fully clean tooth; on a DENSE single column (mcu) routing
        around the cap pushes the rail into a foreign pin (a REAL short) — there the
        through-cap jog is the lesser evil (same-net, scorer-EXEMPT). So this is tried
        True-first then False (caller re-emits when the around route shorts a foreign
        pin). The IC is always excluded (its pin is the rail endpoint, on the body edge)."""
        skip = {tooth["ic"]}
        if not route_around_caps:
            skip |= {c["cap"] for c in tooth["caps"]}
        obs = [bb for r, bb in ref_bboxes.items() if r not in skip]
        own = net_pins.get(net, set())
        obs += [kb for key, kb in pin_keepout.items() if key not in own]
        return obs

    def _foreign_pins(net):
        own = net_pins.get(net, set())
        return [kb for key, kb in pin_keepout.items() if key not in own]

    handled: set = set()
    for t in plan:
        outb = t["outboard"]
        oa = t["oa"]                          # outward axis (0 = x-rail, 1 = y-rail)
        caps = t["caps"]
        # Caps ordered OUTERMOST → innermost along the outward axis. Each shared rail
        # (supply, ground) is a CHAIN that terminates at EVERY cap pad, so every cap
        # pad is a wire ENDPOINT — never a mid-span clip. (A single outer→IC span that
        # ran straight THROUGH an intermediate cap's own pad was a net-blind
        # wire_over_foreign_pin, and the redundant per-cap connector that paralleled it
        # was a collinear_wire_overlap; the chain dissolves BOTH.) Only the last hop —
        # innermost cap pad → IC pin — needs obstacle-aware routing; the cap→cap hops
        # are straight collinear segments along the shared rail line (caps in a tooth
        # share the rail's column-axis coord by construction).
        ordered = sorted(caps, key=lambda c: outb[0] * c["vdd_pad_xy"][0]
                                            + outb[1] * c["vdd_pad_xy"][1],
                         reverse=True)
        outer = ordered[0]                    # furthest outboard — carries the glyph
        inner = ordered[-1]                   # closest to the IC — routes to the pin
        # route AROUND the cap on a ROOMY IC (a clean tooth) but, when that around-
        # route would short a foreign pin (a DENSE single column like mcu can't avoid
        # the cap without clipping a neighbour pin), fall back to the through-cap jog
        # (same-net, scorer-EXEMPT — the lesser evil vs a real short). The jog is one
        # grid INBOARD (toward the IC) along the outward axis.
        # GND-via-GLYPH tooth (P3 centralized-GND): the cap GND pads have NO same-side IC
        # gnd pin to rail to (a rail to the far lone GND pin would cross the body), so emit
        # the SUPPLY rail only and chain the cap gnd pads — the outboard GND glyph (emitted
        # below) connects that chain to the global GND net. Same-side-GND teeth emit both
        # rails (byte-identical to before).
        rail_specs = [("vdd_pad_xy", t["vdd_pin_xy"], t["vdd_net"])]
        if not t.get("gnd_via_glyph"):
            rail_specs.append(("gnd_pad_xy", t["gnd_pin_xy"], t["gnd_net"]))
        else:
            for a_c, b_c in zip(ordered, ordered[1:]):   # chain gnd pads, no IC-pin rail
                if a_c["gnd_pad_xy"] != b_c["gnd_pad_xy"]:
                    geometry.wires.append(
                        WireSeg(a=a_c["gnd_pad_xy"], b=b_c["gnd_pad_xy"], net=t["gnd_net"]))
        for padk, pin_xy, net in rail_specs:
            for a_c, b_c in zip(ordered, ordered[1:]):   # cap→cap straight hops
                if a_c[padk] != b_c[padk]:
                    geometry.wires.append(WireSeg(a=a_c[padk], b=b_c[padk], net=net))
            jog = _snap_grid(inner[padk][oa] - outb[oa] * _GRID_MM)
            _emit_comb_rail(
                geometry, inner[padk], pin_xy, net, oa, jog,
                router=router, obstacles=_rail_obstacles(t, net, route_around_caps=True),
                obstacles_thru=_rail_obstacles(t, net, route_around_caps=False),
                foreign_pin_bbs=_foreign_pins(net), diag=diag)
        # One glyph per rail, on the outermost cap, with an EXPLICIT outboard stub
        # long enough to clear the cap body (the narrow corridor defeats the generic
        # placer's shortest-tier pick — it grazes the cap). _place_power_keepout
        # respects a pre-set sym_at.
        #
        # A tooth's two co-planned glyphs (VDD + GND) are each stubbed the SAME
        # distance outboard of their OWN cap pad. On a HORIZONTAL tooth (outward ±x)
        # the two pads are only a cap-pad-pitch apart along the stub-normal (y), while
        # the rail-arrow + GND-triangle bodies are ~4-5.5 mm tall and grow TOWARD each
        # other — so at equal stub length the two different-net glyphs overlap (the
        # inter_net_power_symbol_overlap LETHAL: a rail-to-rail short KiCad never makes;
        # four_sided's ±x teeth, worsened by the QFN16 resize). Since _place_power_keepout
        # respects a pre-set sym_at (won't de-collide these), stagger the SECOND glyph
        # further outboard until its faithful (scorer-matching) bbox clears the first's.
        # Vertical teeth spread the pads 7.62 mm along the stub-normal — wider than the
        # ~3.2 mm glyph width — so the first candidate already clears → byte-identical.
        placed_boxes: list = []
        for pad_xy, net, key in (
                (outer["vdd_pad_xy"], t["vdd_net"], (outer["cap"], outer["vdd_pad"])),
                (outer["gnd_pad_xy"], t["gnd_net"], (outer["cap"], outer["gnd_pad"]))):
            stub = _COMB_GLYPH_STUB_MM
            sym = box = None
            for _ in range(5):
                sym = (_snap_grid(pad_xy[0] + outb[0] * stub),
                       _snap_grid(pad_xy[1] + outb[1] * stub))
                box = _power_symbol_bbox(net, sym,
                                         rotation=_rotation_for_outward(net, outb))
                if not any(_boxes_overlap(box, b) for b in placed_boxes):
                    break
                stub += _COMB_GLYPH_CLEAR_STEP_MM
            placed_boxes.append(box)
            ps = PowerSym(at=pad_xy, net=net, outward=outb,
                          sym_at=sym, stub=[pad_xy, sym])
            pwr_pin_owner[id(ps)] = key
            geometry.power_symbols.append(ps)
        handled.add((t["ic"], t["vdd_pin"]))
        if t.get("gnd_pin") is not None:    # glyph-gnd teeth have no IC gnd pin
            handled.add((t["ic"], t["gnd_pin"]))
        for c in caps:
            handled |= {(c["cap"], c["vdd_pad"]), (c["cap"], c["gnd_pad"])}
        # Conflict tooth: emit the stranded (displaced) gnd pin's own glyph with a
        # SHORT outboard stub so it lands clear of the lifted pull-up + the rail band
        # (gold's standalone top-GND glyph), instead of falling to the generic placer
        # — which strands it on a rail (the mcu overlay short + a same-net wofp).
        og = t.get("orphan_gnd")
        if og is not None:
            opad, opin_xy, onet = og
            # L-stub: outward to clear the pin column, then AWAY (off the tooth, the
            # side the cap is NOT on) to lift the glyph clear of the adjacent signal
            # wire below the orphan pin (gold's up-and-out top-GND glyph). A straight
            # outward stub would sit one row above that wire — its symbol body grazes
            # it (overlay short).
            ca = 1 - oa
            away = -1.0 if opin_xy[ca] < t["gnd_pin_xy"][ca] else 1.0
            corner = [opin_xy[0] + outb[0] * _COMB_ORPHAN_STUB_MM,
                      opin_xy[1] + outb[1] * _COMB_ORPHAN_STUB_MM]
            osym = list(corner)
            osym[ca] = corner[ca] + away * _COMB_ORPHAN_STUB_MM
            corner = (_snap_grid(corner[0]), _snap_grid(corner[1]))
            osym = (_snap_grid(osym[0]), _snap_grid(osym[1]))
            ops = PowerSym(at=opin_xy, net=onet, outward=outb,
                           sym_at=osym, stub=[opin_xy, corner, osym])
            pwr_pin_owner[id(ops)] = (t["ic"], opad)
            geometry.power_symbols.append(ops)
            handled |= {(t["ic"], opad)}
        # Co-plan the shared tooth's caption placement (gold's body-gap tuck) so the
        # serializer doesn't strand a caption on a rail (label_over_annotation HARD).
        if parts is not None:
            geometry.annotation_hints.update(
                _comb_shared_tooth_hints(t, ref_bboxes, parts))
    return handled
