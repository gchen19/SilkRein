"""SR-3245 — what the placement levers ``comb_planner`` and ``connector_ic_compact``
fire on, besides a dirty incumbent.

Both levers used to trigger only when the incumbent build scored a defect
(``comb_planner``: a visual short; ``connector_ic_compact``: a serialized
LETHAL / HARD). On lm2662 and tlv70033 that defect was the residue of the
uncross pass hiding a crossing on a vertex (SR-3165), so the pick depended on the
bug: count the crossing honestly, the incumbent reads clean, the lever never
fires, and the sheet ships a part flung across the page with its nets on labels.

Each lever now also fires on a fact of the drawing it exists to repair, and is
accepted on that fact — the wire-first order (SR-3165 decision, 2026-12-08): a
placement repair is tried before a label is left standing in for a wire.

``connector_ic_compact``
    a companion of the connector-as-IC sits BEHIND the body, on the side its
    pins do not face (:func:`flung_companions`). Its wire has to go round the
    body; the compact pose puts it on the pin side. Accepted when fewer
    companions are flung, lethal / HARD held by the guard, and the shipped
    sheet no worse.
``comb_planner``
    the incumbent ended a crossing by turning a wired net into labels
    (:func:`last_resort_labels` — ``Geometry.label_last_resort``, written by
    ``crossing_wire_first`` only after its wire repairs failed). Accepted when
    the comb leaves no more such labels and the sheet it SHIPS is strictly
    better (:func:`comb_beats_label`).

The legacy triggers and improvements are unchanged and still apply, so a build
that fired a lever before fires it now.

The selector's rescue gets the same order one level up (:func:`rescue`, its own
block after the family rescue in ``registry_select``). A pick that left a
last-resort label is not clean: the base candidates that left fewer are
re-folded, and the pick gives way to a closure — an end
closure or a candidate a lever declined — that takes nets OFF labels and puts none on
(:func:`label_joined_nets`) when the sheet that closure SHIPS is no worse
(:func:`shipped_not_worse`, :func:`closure_keeps_wires`).
tps56a37: ``{decap_anchor, port_labels}`` reads family-clean with BOOT, MODE and
PG on last-resort labels; the divider closure wires MODE, PG and FB and ships a
sheet better in the selector's and the ink lens.

Wires win over port names (SR-3378, user decision 2026-12-09): when a sheet
cannot have both, the drawn wire is kept and the port name is given up. That is
:func:`wires_win`, a second pass that runs after the lane and side-comb search
(``open_lanes.rescue``) — the repairs that cost no name go first (lt3045: the
comb wires PG and keeps its name, where ``{lane_arbiter}`` wires it unnamed and
leaves ILIM and SET on labels). On a pick that still has a last-resort label it
weighs the closures the rescue built again, with two rules (:func:`admitted`):

* a name the pick has only because a last-resort label replaced the wire, on a
  net the closure draws as a wire again, is not a name the closure owes
  (:func:`rewired_names` — MODE on tps56a37);
* any other port name the closure drops (PG and SS on tps56a37, which
  ``port_labels`` adds) is owed, unless the sheet with BOTH — the same closure
  with ``port_labels`` on, its named twin — was built and is not one the rescue
  may take, or keeps fewer wires. A twin that has both is taken instead of the
  closure; with no twin measured the name stays owed and the closure is
  refused. So a name is given up only where keeping it costs a wire.

The family rescue itself is held to the same order (SR-3493,
:func:`family_keeps_wires`): with the honest crossing count on it takes no closure that
connects more nets by name than the pick. Without that it trades wires for a cleaner family and the
passes above cannot trade them back (tps61088: COMP and ILIM against BOOT).

Either way the sheet the closure SHIPS must connect by name a proper subset of
the nets the pick's shipped sheet does (:func:`ships_fewer_labels`): the
candidate frame converts a different set of nets than the sheet that ships.
"""
from __future__ import annotations

from collections import Counter


def last_resort_labels(build) -> int:
    """How many wired nets ``build`` drew as labels because a crossing was left
    after every wire repair."""
    recs = getattr(build[1].geometry, "label_last_resort", None) or {}
    return sum(1 for r in recs.values() if r.get("stage", "L3") == "L3")


def flung_companions(build, circuit) -> int:
    """Companions of ``build``'s connector-as-IC placed behind its body: on the
    far side of the IC's centre from the edge its pins leave by. 0 when the
    motif is absent."""
    from .layer2_templates.connector_ic import detect_connector_ic
    res = build[1]
    try:
        det = detect_connector_ic(res.parts, circuit, res.catalog)
    except Exception:
        return 0
    if det is None:
        return 0
    ic, out, companions = det
    ix, iy = res.parts[ic].at_mm
    n = 0
    for ref in sorted(companions):
        cx, cy = res.parts[ref].at_mm
        if (cx - ix) * out[0] + (cy - iy) * out[1] < 0:
            n += 1
    return n


def connector_ic_flung(ctx, chosen) -> bool:
    return flung_companions(chosen, ctx.circuit) > 0


def connector_ic_unflings(ctx, cand, chosen) -> bool:
    """Fewer flung companions, serialized (lethal, HARD) not worse, and the
    sheet it SHIPS no worse (:func:`shipped_not_worse`). same_net_doubled_wire:
    the compact pose un-flings R1 and ships soft 1 -> 3 in the production lens
    (the decaps end up far from the pin they bypass); refused, the pick stays."""
    return (tuple(cand[3][:2]) <= tuple(chosen[3][:2])
            and flung_companions(cand, ctx.circuit) < flung_companions(chosen, ctx.circuit)
            and shipped_not_worse(ctx.spec, cand[0], chosen[0]))


def comb_after_label(ctx, chosen) -> bool:
    return last_resort_labels(chosen) > 0


def _tiers(lex) -> tuple:
    return tuple(lex[:3])


def shipped_not_worse(spec, alt_combo, chosen_combo, *, strictly: bool = False) -> bool:
    """The sheet ``alt_combo`` SHIPS against the one ``chosen_combo`` ships:
    (lethal, HARD, soft) no higher, lexicographically, in the selector's lens,
    the ink lens and the production scorer, and no short kind (net merge,
    overlay, crossing, wire over a pin stub) higher on the final emit — nor
    more spec nets split into pieces (SR-3446: SR-3391 shipped NE555 DIS open; an
    open is the half of the netlist the merge count does not see).
    ``strictly`` also asks for a strict gain in one lens, or on the selector's
    whole lex. Unmeasurable declines: every caller widens the pick set — except
    the split count, which a harness error must not turn into a pick change
    (:func:`registry_frames._splits_more`). Declined too when a deadline has no time left
    for it (#960)."""
    from . import ship_guard as sg
    from .registry_frames import _final_frame_shorts, _splits_more
    if sg.no_time_to_compare(spec, alt_combo, chosen_combo):
        return False
    better = False
    for lens in (sg.shipped_diag_lex, sg.shipped_ink_lex, sg.shipped_prod_lex):
        a, c = lens(spec, alt_combo), lens(spec, chosen_combo)
        if a is None or c is None or _tiers(a) > _tiers(c):
            return False
        better = (better or _tiers(a) < _tiers(c)
                  or (lens is sg.shipped_diag_lex and a < c))
    sa, sc = _final_frame_shorts(spec, alt_combo), _final_frame_shorts(spec, chosen_combo)
    if sa is None or sc is None or any(x > y for x, y in zip(sa, sc, strict=True)):
        return False
    if _splits_more(spec, alt_combo, chosen_combo):
        return False
    return better or not strictly


def comb_beats_label(ctx, cand, chosen) -> bool:
    """The comb candidate against an incumbent that fell back on labels: no more
    last-resort labels, and the sheet it SHIPS strictly better
    (:func:`shipped_not_worse`). The comb's guard declines the candidate-frame
    overlay count because its legacy improvement is that count falling; here the
    shipped sheet's shorts are held instead (max38641: ``{comb_planner}`` reads
    overlay 0 -> 3 and ships them, refused)."""
    if last_resort_labels(chosen) == 0 or last_resort_labels(cand) > last_resort_labels(chosen):
        return False
    return shipped_not_worse(ctx.spec, cand[0], chosen[0], strictly=True)


def label_joined_nets(build) -> frozenset:
    """The nets ``build`` connects by NAME: two or more labels of one net (a
    single label on a wired net is a port name, not a connection). Power nets,
    which are drawn with symbols, are not counted."""
    res = build[1]
    render = getattr(res, "net_render", None) or {}
    per_net = Counter(lb.net for lb in res.geometry.labels)
    return frozenset(net for net, n in per_net.items()
                     if n >= 2 and render.get(net) != "power")


def rescue_armed(chosen) -> bool:
    """The pick left a label standing in for a crossed wire: the rescue looks
    for a closure that keeps the wire."""
    return last_resort_labels(chosen) > 0


def seeds_fewer_labels(base, chosen) -> bool:
    """A base candidate worth re-folding from: fewer last-resort labels than the pick."""
    return last_resort_labels(base) < last_resort_labels(chosen)


def wire_on_family(build, circuit) -> int:
    """Wires over a foreign pin, a pin stub or through a body — the
    exemption-free quartet of ``_family``. The shipped lenses exempt a wire
    through its OWN part's body, so a closure that "keeps a wire" by drawing it
    through the IC reads clean there (lm2662 ``{connection_aware_orient}``:
    N_CAPP and N_CAPM straight through U1, shipped lex (0, 0, 0, 2))."""
    from .scoring import _orient_override_metrics
    return sum(_orient_override_metrics(build[1], circuit)[1:])


#: The switch for :func:`family_keeps_wires` (SR-3493). ``False``: the family
#: rescue takes a cleaner closure whatever it does to the pick's wires, as before.
#: The guard also needs the honest crossing count (:func:`family_guard_armed`),
#: so with ``same_ink.COUNT_ON_DRAWN_LINE`` off this switch changes nothing.
#: The count ships ON since SR-3535, so the guard is armed.
FAMILY_RESCUE_KEEPS_WIRES = True


def family_guard_armed() -> bool:
    """The family rescue's wire guard applies: its switch is on AND crossings
    are counted on the drawn line (``same_ink.COUNT_ON_DRAWN_LINE``, SR-3165).

    Tied to the count because that is where the guard is needed. With the count
    off the wire-first rescue takes back what the family rescue gave up
    (tps61088: from ``{decap_anchor, lane_arbiter, port_labels}`` it reaches
    ``{align_decaps, decap_anchor}``, COMP and ILIM wired), so the closure the
    guard would refuse is a step on the way to main's sheet. Measured with the
    guard on in that mode too (2026-12-10, routine fixtures), two sheets move
    and both get worse. tps61088 goes to ``{decap_anchor, port_labels}`` with
    R4 seated against U1 by the lane search — FSW wired, COMP / ILIM / SS
    named, no LETHAL or HARD gained, cosmetic 8 -> 14 in the ink lens — and
    the blind judge prefers main's sheet in both orders. timer_555_pwm loses
    the closure that puts CV on labels and clears the pick's overlay short,
    and ships HARD 0 -> 3 in the ink lens. With the count on timer_555_pwm
    keeps main's sheet, and tps61088 shipped that same judged sheet until
    ``slide_salvage`` (SR-3535), with which the count went on."""
    from .layer1_geometry import same_ink
    return FAMILY_RESCUE_KEEPS_WIRES and same_ink.COUNT_ON_DRAWN_LINE


def family_keeps_wires(alt, chosen) -> bool:
    """The family rescue's wire guard (SR-3493): ``alt`` connects no more nets by
    name than the pick does (:func:`label_joined_nets`, candidate frame). The
    rescue looks for a closure cleaner on (lethal, HARD, family); a label never
    crosses anything, so a closure that turns wires into labels reads cleaner
    for that alone. The wire-first order (SR-3165, SR-3378) applied one stage
    earlier: a cleaner family is not bought with a net loss of wires. Always
    true while the guard is not armed (:func:`family_guard_armed`).

    tps61088 with the crossing count on the drawn line: the fold's pick
    ``{decap_anchor, port_labels}`` has BOOT, FB, SW, VIN and VOUT by name;
    ``{decap_anchor, lane_arbiter, port_labels}`` reads a cleaner family with
    COMP, FSW and ILIM on labels and only BOOT taken off, and the wire-first
    rescue cannot take them back because every closure that wires them has
    BOOT by name.

    A count, not a subset. tps7h4012: the rescue's closure ``{connection_aware_
    orient, pin_anchor}`` puts VIN on labels and wires COMP and RT. Refused for
    VIN alone (measured), the sheet ships ``{decap_anchor}`` with COMP, RT and
    VSNS on labels and two more HARD in the ink lens; under the count it is
    taken and the sheet is main's in both modes."""
    return (not family_guard_armed()
            or len(label_joined_nets(alt)) <= len(label_joined_nets(chosen)))


def closure_keeps_wires(ctx, alt, chosen) -> bool:
    """``alt`` instead of a pick that fell back on a label: the nets it connects
    by name are a PROPER SUBSET of the pick's — some net goes back to wires and
    none goes the other way (tps56a37 ``{joint_power_annotation, pin_anchor}``
    wires MODE, PG and FB but puts SW, the switch node, on labels: fewer nets by
    count, refused) — with candidate-frame lethal / HARD and the wire-on family
    not worse, the netlist partition not measured as changed (SR-770), and the
    shipped sheet no worse."""
    from .registry_frames import _netlist_preserved_or_unknown
    if not rescue_armed(chosen) or alt[0] == chosen[0]:
        return False
    if not label_joined_nets(alt) < label_joined_nets(chosen):   # a proper subset
        return False
    if alt[3][0] > chosen[3][0] or alt[3][1] > chosen[3][1]:
        return False
    if wire_on_family(alt, ctx.circuit) > wire_on_family(chosen, ctx.circuit):
        return False
    return (_netlist_preserved_or_unknown(alt[1], ctx.spec) is not False
            and shipped_not_worse(ctx.spec, alt[0], chosen[0]))


def wired_fold_candidate(ctx, chosen, pool, take=None):
    """The fold candidate — accepted or declined — that keeps the most wires
    and passes :func:`closure_keeps_wires`, or ``None``. Ordered by nets on
    labels, serial lex, honest area, then the combo's flags, so the result is a
    pure function of the spec. Only already-built candidates are weighed.
    ``take(t)`` is what is returned for a candidate that keeps its wires —
    ``t``, a sheet taken in its place, or ``None``; by default ``t`` when it
    keeps every port name and the floor (:func:`keeps_names_and_floor`)."""
    if not rescue_armed(chosen):
        return None
    seen, ranked = set(), []
    for t in pool:
        k = tuple(sorted(t[0].items()))
        if k in seen or t[0] == chosen[0]:
            continue
        seen.add(k)
        if label_joined_nets(t) < label_joined_nets(chosen):
            ranked.append(((len(label_joined_nets(t)), tuple(t[3]), t[2], k), t))
    if take is None:
        def take(t):
            return t if keeps_names_and_floor(ctx, t, chosen) else None
    for _, t in sorted(ranked, key=lambda r: r[0]):
        took = take(t) if closure_keeps_wires(ctx, t, chosen) else None
        if took is not None:
            return took
    return None


def _strictly_cleaner(ctx, alt, chosen) -> bool:
    """The family rescue's own test: (lethal, HARD, family) strictly lower,
    lethal and HARD each not worse."""
    from .registry_frames import _family
    af, cf = _family(ctx, alt), _family(ctx, chosen)
    return af < cf and af[0] <= cf[0] and af[1] <= cf[1]


def keeps_names_and_floor(ctx, alt, chosen) -> bool:
    """A closure the rescue may take: it drops no port name the pick draws, and
    its shipped sheet holds the legibility floor's tier lex (the SR-2035 guard).
    tps546c25: the closure that wires BOOT is the pick without ``port_labels`` —
    GOSNS, PMB_ADDR and SMB_ALERT lose their names and the floor's lens reads
    HARD 0 -> 1. A wire is not bought with a name."""
    from .layer3_judgment.detectors import _dropped_port_nets
    from .registry_select import _legibility_not_worse
    if not (_dropped_port_nets(alt[1], ctx.circuit)
            <= _dropped_port_nets(chosen[1], ctx.circuit)):
        return False
    return _legibility_not_worse(ctx.spec, alt[0], chosen[0])


#: The switch for :func:`wires_win` (SR-3378). ``False``: a closure that drops a
#: port name the pick draws is refused whatever it wires, as before.
NAMES_YIELD_TO_WIRES = True


def rewired_names(alt, chosen) -> frozenset:
    """The nets ``chosen`` names only because a last-resort label replaced
    their wire, and ``alt`` draws as a wire again. The wired sheet does not owe
    these names (SR-3378): the pick never chose to name them."""
    recs = getattr(chosen[1].geometry, "label_last_resort", None) or {}
    return (frozenset(recs) & label_joined_nets(chosen)) - label_joined_nets(alt)


def names_owed(ctx, alt, chosen) -> frozenset:
    """The port names ``chosen`` draws and ``alt`` does not, less the ones
    ``alt`` took back to a wire (:func:`rewired_names`)."""
    from .layer3_judgment.detectors import _dropped_port_nets
    gone = (_dropped_port_nets(alt[1], ctx.circuit)
            - _dropped_port_nets(chosen[1], ctx.circuit))
    return frozenset(gone) - rewired_names(alt, chosen)


def _shipped(spec, combo):
    """The build ``combo`` ships, as a build tuple's first two slots, or ``None``."""
    from .open_lanes import shipped
    res = shipped(spec, combo)
    return None if res is None else (combo, res)


def ships_fewer_labels(ctx, alt, chosen) -> bool:
    """On the sheets that SHIP, ``alt`` connects by name a proper subset of the
    nets ``chosen`` does. The candidate frame runs with the late actors off and
    converts a different set of nets (lt3045 SET), so a wire that is the price
    of a name is counted where the user sees it. Unmeasurable declines."""
    a, c = _shipped(ctx.spec, alt[0]), _shipped(ctx.spec, chosen[0])
    return a is not None and c is not None and label_joined_nets(a) < label_joined_nets(c)


def twin_keeps_both(ctx, twin, alt, chosen) -> bool:
    """``twin`` — ``alt`` with ``port_labels`` on — is the sheet with the wires
    AND the names: it connects no net by name that ``alt`` wires, owes no name,
    and is itself a closure the rescue may take."""
    from .registry_select import _legibility_not_worse
    return (label_joined_nets(twin) <= label_joined_nets(alt)
            and not names_owed(ctx, twin, chosen)
            and closure_keeps_wires(ctx, twin, chosen)
            and ships_fewer_labels(ctx, twin, chosen)
            and _legibility_not_worse(ctx.spec, twin[0], chosen[0]))


def admitted(ctx, alt, chosen, named_twin=None):
    """What :func:`wires_win` takes for a closure ``alt`` that keeps wires:
    ``alt``, its named twin, or ``None``.

    ``alt`` must ship fewer nets on labels (:func:`ships_fewer_labels`), hold
    the legibility floor's tier lex (the SR-2035 guard) and owe no port name
    (:func:`names_owed`). When it owes one, ``named_twin(alt)`` builds the same
    closure with ``port_labels`` on. A twin that keeps both
    (:func:`twin_keeps_both`) is returned in ``alt``'s place; a twin that does
    not means keeping the name costs a wire, and the name is given up. No
    ``named_twin`` or no twin built: the name is owed and ``alt`` is refused.

    tps546c25: the closure that wires BOOT is the pick without ``port_labels``
    — GOSNS, PMB_ADDR and SMB_ALERT lose their names and the floor's lens reads
    HARD 0 -> 1. Its twin is the pick, so here the names do not refuse it; the
    floor does."""
    from .registry_select import _legibility_not_worse
    if not ships_fewer_labels(ctx, alt, chosen):
        return None
    if names_owed(ctx, alt, chosen):
        twin = named_twin(alt) if named_twin is not None else None
        if twin is None:
            return None
        if twin_keeps_both(ctx, twin, alt, chosen):
            return twin
    return alt if _legibility_not_worse(ctx.spec, alt[0], chosen[0]) else None


def wires_win(ctx, chosen, *, pool, built, build, stop):
    """The pick, or a closure that keeps a wire the pick gave up for a port
    name (SR-3378). Runs after the lane search, on a pick that still has a
    last-resort label: every candidate the rescues built (``pool``) is weighed
    again by :func:`wired_fold_candidate`, this time under :func:`admitted`.
    The named twin is ``build`` of the closure's combo with ``port_labels`` on,
    built once per closure and only when a name is at stake. ``built`` gains
    what is taken. Off, unarmed or out of budget: the pick, untouched."""
    if not NAMES_YIELD_TO_WIRES or not rescue_armed(chosen) or stop():
        return chosen
    twins: dict = {}

    def named_twin(alt):
        if alt[0].get("port_labels"):
            return None
        combo = {**alt[0], "port_labels": True}
        k = tuple(sorted(combo.items()))
        if k not in twins:
            try:
                twins[k] = None if stop() else build(combo)
            except Exception:
                twins[k] = None
        return twins[k]

    alt = wired_fold_candidate(ctx, chosen, pool,
                               take=lambda t: admitted(ctx, t, chosen, named_twin))
    if alt is None:
        return chosen
    built.append(alt)
    return alt


def rescue(ctx, chosen, *, runs, cheap_best, pool, built, build, fold, stop, weighed=None):
    """The wire-first rescue: from a pick that left a last-resort label, re-fold
    from the seeds that might keep the wire and take what does.

    Seeds: every base candidate with fewer last-resort labels than the pick; the
    orient seed; ``pin_anchor`` composed onto the pick and onto the base pick
    (tps56a37: the fold added ``port_labels`` on the way, and the closure that
    wires MODE, PG and FB is the base pick's, ``{decap_anchor, pin_anchor,
    fb_divider}``). A seed's end closure is taken when it is strictly cleaner by
    the family rescue's own test (timer_555_pwm: the ``decap_anchor`` seed leaves
    no last-resort label and its closure clears the pick's overlay short) or
    passes :func:`closure_keeps_wires`; then every candidate a fold built —
    here or in the family rescue (``pool``) — is weighed by
    :func:`wired_fold_candidate`. Whatever is taken also has to keep every port
    name and the legibility floor (:func:`keeps_names_and_floor`). ``built``
    gains only what is TAKEN: the ship-frame floors fall back over that list,
    and a seed this rescue built and refused must not become their fallback.
    ``weighed``, when given, gains every candidate this rescue built or weighed
    (:func:`wires_win` weighs them again). Unarmed, or out of budget: the pick,
    untouched."""
    if weighed is None:
        weighed = []
    weighed += pool
    if not rescue_armed(chosen) or stop():
        return chosen
    combos = [t[0] for t in runs if t[0] != cheap_best[0] and seeds_fewer_labels(t, chosen)]
    combos.append({"connection_aware_orient": True})
    combos += [{**c, "pin_anchor": True} for c in (chosen[0], cheap_best[0])
               if not c.get("pin_anchor")]
    seen_keys = {tuple(sorted(chosen[0].items()))}
    for combo in combos:
        k = tuple(sorted(combo.items()))
        if k in seen_keys or stop():
            continue
        seen_keys.add(k)
        try:
            seed = build(combo)
        except Exception:
            continue
        if seed is None:
            continue
        seen: list = []
        alt = fold(seed, seen)
        weighed += [seed, *seen, alt]
        if ((_strictly_cleaner(ctx, alt, chosen) or closure_keeps_wires(ctx, alt, chosen))
                and keeps_names_and_floor(ctx, alt, chosen)):
            chosen = alt
            built.append(alt)
    alt = wired_fold_candidate(ctx, chosen, weighed)
    if alt is not None:
        chosen = alt
        built.append(alt)
    return chosen
