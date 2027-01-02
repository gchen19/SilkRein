"""SR-3166 — open a lane before a label: shift or seat a two-pin part, then draw the wire.

The L3 crossing actor and the derake rungs turn a wired net into per-pin labels
when its wire crosses another net or rides a body. Nothing in the lex prices a
label standing in for a wire, a crossing is LETHAL, and no step makes room, so
the conversion always wins and the wire is what gives. Measured on the 101
routine fixtures (issue SR-3166): 35 nets on 15 sheets are converted; the in-stage
reroute and lane shift of ``crossing_wire_first`` keep none of them, because
the wires are not what is in the way. The two-pin parts are: 21 of the 35 nets
have their companion on the body side of the pin it serves.

This module is the room-making step, at the selection level.

* A **seed** is a set of small parts (three pins at most) each moved after
  placement and before routing: shifted by whole lanes (:data:`LANE_MM`, at
  most :data:`MAX_LANES`), or seated at the IC pin it serves when the placer
  left it away from or behind that pin (:func:`seat_candidates`). It is
  recorded in the lever combo as the string value of ``open_lanes``
  (``"C3:0,2.54;R5:2.54,0"``; ``"0"`` = searched, nothing kept), so the sheet a
  user receives is one build of the recorded combo, with no search at ship time.
* ``_run_once(open_lanes=...)`` applies it where the declash seed is applied
  (:func:`apply`). The router then draws the net in the room that is now there
  and L3 has no crossing to convert.
* :func:`search` finds the seed. For the nets the combo SHIPS on labels by a
  conversion it tries one move per build, cheapest first: one lane, a seat at
  the pin, two lanes, three; each net's own companions before the parts of the
  nets it crossed. A move is kept when the shipped sheet then connects strictly
  fewer nets by name and no new one, and :func:`step_refusal` finds nothing
  against it. Kept moves accumulate and the search starts again from the
  opened sheet.
* It runs twice: on the selector's pick (:func:`rescue`, before the ship-frame
  floors) and on the combo the SR-102 legibility ladder leaves
  (:func:`after_rescue`), because that ladder can add a converting lever or
  replace the pick.

Bounds: :data:`MAX_LANES` lanes per shift; a seat no further than the last of
:data:`SEAT_OUT_MM` from its pin; :data:`MAX_TRIALS_PER_NET` and
:data:`MAX_TRIALS` builds per search; the sheet's ink bounding box may grow by
:data:`MAX_AREA_GROWTH` at most.

A build made with ``open_lanes`` set says so: a net it still converts carries
``lane_open`` in ``label_last_resort[net]["wire_repairs_tried"]``. That means
the search ran on this sheet's combo. Since SR-3383 it is also true of each net:
when the ladder's rung, composed after the selector's search, converts a net that
search never targeted (:func:`untargeted`), :func:`after_rescue` searches again
from that combo, so the nets that combo's sheet converts are targets of the
search the record names (:data:`TARGET_LADDER_NETS`). A replayed combo (no search
in the process) is not re-searched: the record then still only says the search
ran.
"""
from __future__ import annotations

import functools
import os
from dataclasses import replace

from silkrein.core import build_status

from . import build_deadline, search_stops

#: A/B switch. ``False``: the selector never searches (a recorded seed still applies).
ENABLED = True
LANE_MM = 2.54
#: The furthest one part may be shifted, in lanes.
MAX_LANES = 3
#: Builds the search may spend on one converted net / on one sheet.
MAX_TRIALS_PER_NET = 16
MAX_TRIALS = 32
#: The ink bounding box of the sheet may grow by this fraction at most.
MAX_AREA_GROWTH = 0.25
#: A seat: how far out from the IC pin tip the companion's pad may stand, and
#: how far across the pin's row. The bound on a seat is "at its pin".
SEAT_OUT_MM = (5.08, 10.16, 15.24, 20.32)
SEAT_ACROSS_MM = (0.0, 2.54, -2.54)
#: A part with more pins than this is not a companion and is never shifted.
_MAX_PINS = 3
#: How near a crossed POWER net's part must stand to the converted net's pins
#: to be a candidate (a rail has parts all over the sheet).
_NEAR_MM = 12.7
_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))
#: The value recorded when the search ran and kept nothing.
NONE_KEPT = "0"
#: #93: ON by default. A search whose first round starts from the same seed
#: and the same targeted nets as an earlier search of the same spec in this
#: process takes that search's first-round "no net comes off labels" verdicts
#: instead of building those seeds again (each still counts against the trial
#: budget). In practice that is ``after_rescue``'s second search, run after the
#: legibility ladder added levers. The trial builds differ in those levers, so
#: this can change what is kept; the corpus A/B on #93 changed no sheet and saved
#: 281 passes (connector_constrained #1: 693 -> 439). A selection change under
#: SR-1817. ``SILKREIN_93_SKIP_PRIOR=0`` restores the old search.
SKIP_PRIOR_REFUSED = os.environ.get("SILKREIN_93_SKIP_PRIOR", "1") != "0"
#: ``(spec key, start seed, targeted nets)`` -> seeds a first round refused
#: with "no net comes off labels" (filled only while the skip is on).
_FIRST_ROUND_REFUSED: dict = {}
#: SR-3496 A/B switch. ``True``: a step may not give up the rail wire of a part
#: it does not move for a glyph (:func:`splits_a_bystander_rail`). ``False``:
#: the behaviour before.
HOLD_RAIL_WIRES = True
#: SR-3383 A/B switch. ``True``: :func:`after_rescue` searches again a combo that
#: carries a seed when the ladder's rung converts a net its search never
#: targeted (:func:`untargeted`). ``False``: the behaviour before.
TARGET_LADDER_NETS = True
#: Set to a list to collect what the search tried: one dict per trial build
#: (``net``, ``seed``, ``outcome``). ``None`` (the default) collects nothing.
TRACE: list | None = None


def _note(net: str, seed: dict, outcome: str) -> None:
    if TRACE is not None:
        TRACE.append({"net": net, "seed": encode(seed), "outcome": outcome})


# --- the seed --------------------------------------------------------------

def encode(seed: dict) -> str:
    """``{ref: (dx, dy)}`` as the combo value: refs sorted, millimetres to 2 dp."""
    items = [(r, round(float(dx), 2), round(float(dy), 2)) for r, (dx, dy) in seed.items()]
    items = [(r, dx, dy) for r, dx, dy in items if dx or dy]
    if not items:
        return NONE_KEPT
    return ";".join(f"{r}:{dx:g},{dy:g}" for r, dx, dy in sorted(items))


def decode(value) -> dict:
    """The seed a combo value stands for; ``{}`` for ``None`` / ``"0"`` / junk."""
    if not value or not isinstance(value, str) or value == NONE_KEPT:
        return {}
    out: dict = {}
    for item in value.split(";"):
        ref, _, xy = item.partition(":")
        try:
            dx, dy = (float(v) for v in xy.split(","))
        except ValueError:
            continue
        if ref and (dx or dy):
            out[ref] = (dx, dy)
    return out


def apply(value, parts: dict, diag=None, snap=lambda v: v) -> None:
    """Shift the seeded parts in ``parts`` (in place). No seed: untouched."""
    for ref, (dx, dy) in sorted(decode(value).items()):
        part = parts.get(ref)
        if part is None:
            continue
        x, y = part.at_mm
        parts[ref] = replace(part, at_mm=(snap(x + dx), snap(y + dy)))
        if diag is not None:
            diag.record(component="placement", subject=ref, decision="lane_opened",
                        rule="open_lanes",
                        rationale=f"shifted ({dx:+.2f},{dy:+.2f}) to open a lane "
                                  f"for a wire -> {parts[ref].at_mm}")


# --- what a build left on labels ---------------------------------------------

def converted_nets(build) -> dict:
    """``{net: record}`` — the nets ``build`` drew as labels because a wire
    crossed or rode something (L3 and the derake rungs), easiest first."""
    recs = getattr(getattr(build[1], "geometry", None), "label_last_resort", None) or {}
    # SR-3292: the ship pass's records are provenance, written after the solve; the
    # search targets what the build itself converted, so selection is unchanged.
    recs = {n: r for n, r in recs.items() if r.get("stage") != "trunk_destrike"}
    order = sorted(recs, key=lambda n: (recs[n].get("crossings_before") or 0, n))
    return {n: recs[n] for n in order}


def _joined(build) -> frozenset:
    from .lever_wire_first import label_joined_nets
    return label_joined_nets(build)


def ink_area(res) -> float:
    """Area of the box round every body, wire end, label and power glyph."""
    xs: list = []
    ys: list = []
    for bb in res.ref_bboxes.values():
        if bb:
            xs += [bb[0], bb[2]]
            ys += [bb[1], bb[3]]
    geo = res.geometry
    for w in geo.wires:
        xs += [w.a[0], w.b[0]]
        ys += [w.a[1], w.b[1]]
    for g in (*geo.labels, *geo.power_symbols):
        xs.append(g.at[0])
        ys.append(g.at[1])
    return (max(xs) - min(xs)) * (max(ys) - min(ys)) if xs else 0.0


# --- candidates ------------------------------------------------------------

def _frozen(res) -> set:
    """Parts a shift would tear from wires a motif drew to their pads, or that
    the user placed: every template's parts but the decoupler's (which the
    declash seed may move too), the lane-owned and coupled caps, pinned poses."""
    out = set(getattr(res, "lane_owned", ()) or ()) | set(getattr(res, "coupled_decaps", ()) or ())
    for e in (getattr(res, "layer2", None) or {}).get("engaged", ()) or ():
        if e.get("template") != "decoupler":
            out |= set(e.get("owns_refs", ()) or ())
    out |= set((getattr(res, "pinned_report", None) or {}).get("pinned", ()) or ())
    return out


def _overlaps(a, b, pad: float = 0.0) -> bool:
    return a[0] < b[2] + pad and a[2] > b[0] - pad and a[1] < b[3] + pad and a[3] > b[1] - pad


def _census(res, circuit):
    """``(pins per ref, refs per net, movable(ref))`` for ``res``."""
    pins: dict = {}
    on: dict = {}
    for n in circuit.nets:
        for ref, _pad in n.nodes:
            pins[ref] = pins.get(ref, 0) + 1
            on.setdefault(n.name, []).append(ref)
    frozen = _frozen(res)

    def movable(ref) -> bool:
        return (ref in res.parts and ref not in frozen and pins.get(ref, 0) <= _MAX_PINS
                and res.ref_bboxes.get(ref) is not None)

    return pins, on, movable


def _clear(res, ref: str, dx: float, dy: float) -> bool:
    """``ref`` shifted by ``(dx, dy)`` stands on no other part's body."""
    bb = res.ref_bboxes[ref]
    moved = (bb[0] + dx, bb[1] + dy, bb[2] + dx, bb[3] + dy)
    return not any(r2 != ref and b2 is not None and _overlaps(moved, b2)
                   for r2, b2 in res.ref_bboxes.items())


def seat_candidates(res, circuit, net: str, seed: dict) -> list:
    """Seats worth a build for ``net``: each of its companions translated so
    the pad it has on the net stands on the row of an IC pin of the net,
    :data:`SEAT_OUT_MM` out from the pin tip (nearest first) and at most one
    lane across. ``[{ref: (dx, dy)}]`` as whole seeds. This is the fan-out for
    a companion the placer flung away from, or behind, the pin it serves: 20 of
    the 35 converted nets measured on SR-3166 have theirs behind the pin."""
    from ..sch.geometry import pin_outward_unit, pin_world_position
    pins, _on, movable = _census(res, circuit)
    nodes = next((list(n.nodes) for n in circuit.nets if n.name == net), [])
    out: list = []
    for hub, hub_pad in nodes:
        if pins.get(hub, 0) <= _MAX_PINS or hub not in res.parts:
            continue
        try:
            tip = pin_world_position(res.parts[hub], hub_pad, res.catalog)
            ox, oy = pin_outward_unit(res.parts[hub], hub_pad, res.catalog)
        except Exception:
            continue
        for ref, pad in nodes:
            if not movable(ref):
                continue
            try:
                at = pin_world_position(res.parts[ref], pad, res.catalog)
            except Exception:
                continue
            for d in SEAT_OUT_MM:
                for e in SEAT_ACROSS_MM:
                    dx = round(tip[0] + ox * d - oy * e - at[0], 2)
                    dy = round(tip[1] + oy * d + ox * e - at[1], 2)
                    if (abs(dx) < 1e-6 and abs(dy) < 1e-6) or not _clear(res, ref, dx, dy):
                        continue
                    px, py = seed.get(ref, (0.0, 0.0))
                    out.append({**seed, ref: (round(px + dx, 2), round(py + dy, 2))})
    return out


def candidates(res, circuit, net: str, record: dict, seed: dict, lanes: int) -> list:
    """Shifts of ``lanes`` lanes worth a build for ``net``: ``[{ref: (dx, dy)}]``
    as whole seeds (``seed`` plus one more shift). The net's own companions
    before the parts of the nets it crossed; a shift that would stand the body
    on another part, or take a part past :data:`MAX_LANES`, is not offered."""
    from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net
    _pins, on, movable = _census(res, circuit)
    own = [r for r in dict.fromkeys(on.get(net, ())) if movable(r)]
    anchor = [res.parts[r].at_mm for r in dict.fromkeys(on.get(net, ())) if r in res.parts]
    others: list = []
    for other in sorted(record.get("crossed") or ()):
        rail = is_power_net(other) or is_ground_net(other)
        for r in dict.fromkeys(on.get(other, ())):
            if not movable(r) or r in own or r in others:
                continue
            x, y = res.parts[r].at_mm
            if rail and not any(abs(x - ax) <= _NEAR_MM and abs(y - ay) <= _NEAR_MM
                                for ax, ay in anchor):
                continue
            others.append(r)
    out: list = []
    for ref in (*own, *others):
        px, py = seed.get(ref, (0.0, 0.0))
        for ux, uy in _DIRS:
            dx, dy = ux * lanes * LANE_MM, uy * lanes * LANE_MM
            if not _clear(res, ref, dx, dy):
                continue
            out.append({**seed, ref: (round(px + dx, 2), round(py + dy, 2))})
    return out


# --- acceptance --------------------------------------------------------------

def shipped_tiers_held(spec, alt_combo, cur_combo) -> bool:
    """The sheet ``alt_combo`` SHIPS gains no LETHAL and no HARD over the one
    ``cur_combo`` ships — each tier on its own, in the selector's lens, the ink
    lens and the production scorer — and no short kind (net merge, overlay,
    crossing, wire over a pin stub) on the final emit. SOFT and cosmetic may
    move: a wire is ink where two labels were not, and that is the trade this
    step exists to make (``lever_wire_first.shipped_not_worse`` holds the soft
    tier too, and refuses every seat on i2c_bidir_ports for one SOFT).
    Unmeasurable declines."""
    from . import ship_guard as sg
    from .registry_frames import _final_frame_shorts
    for lens in (sg.shipped_diag_lex, sg.shipped_ink_lex, sg.shipped_prod_lex):
        a, c = lens(spec, alt_combo), lens(spec, cur_combo)
        if a is None or c is None or a[0] > c[0] or a[1] > c[1]:
            return False
    sa, sc = _final_frame_shorts(spec, alt_combo), _final_frame_shorts(spec, cur_combo)
    return not (sa is None or sc is None or any(x > y for x, y in zip(sa, sc, strict=True)))


def drawn_crossings(res) -> int:
    """Crossings between different nets' wires, counted on the drawn line
    (``same_ink.ink_key``): a corner or a split put on the crossing point does
    not hide it. The shipped lenses count on the stored polyline (SR-3165, switch
    OFF until SR-3365), so a seat whose wire is crossed at a vertex reads clean
    there — i2c_bidir_ports: R3 seated at INT, SCL drawn across the INT wire."""
    from .layer1_geometry import crossing_wire_first as wf
    from .layer1_geometry.wire_cleanup import _crossings_of_segs
    runs = [(n, wf._segs(wf.ink_key(r))) for n, r in wf._all_runs(res.geometry.wires)]
    return sum(_crossings_of_segs(b, a) for i, (n, a) in enumerate(runs)
               for n2, b in runs[i + 1:] if n2 != n)


def glyphs_on_parts(res) -> tuple:
    """``(pairs, area)`` of power glyphs drawn over part bodies. No lens prices
    a graze under 3 mm2 (SR-1552), and a shifted cap can carry its ground glyph
    onto its neighbour — opamp_difference: Cvn one lane left, GND on Rf's end."""
    from .occupancy import power_symbol_bbox
    pairs, area = 0, 0.0
    for ps in res.geometry.power_symbols:
        bb = power_symbol_bbox(ps.net, ps.sym_at if ps.sym_at is not None else ps.at,
                               rotation=int(ps.rotation))
        for b in res.ref_bboxes.values():
            if b is None or not _overlaps(bb, b):
                continue
            pairs += 1
            area += (min(bb[2], b[2]) - max(bb[0], b[0])) * (min(bb[3], b[3]) - max(bb[1], b[1]))
    return pairs, area


def rail_glyphs(res) -> dict:
    """``{rail: glyphs}`` — how many power glyphs each supply rail is drawn
    with (grounds and PWR_FLAGs left out). Pins of a rail that share a wire
    share a glyph, so one more glyph is a wire given up for a name."""
    from ._util import _is_ground
    out: dict = {}
    for ps in res.geometry.power_symbols:
        if not (ps.lib or "").endswith("PWR_FLAG") and not _is_ground(ps.net):
            out[ps.net] = out.get(ps.net, 0) + 1
    return out


def step_parts(trial_combo: dict, current_combo: dict) -> frozenset:
    """The parts a step names: those whose ``open_lanes`` seed it changes, and
    every part of a ``pin_pose`` value it changes."""
    from . import pin_pose, seat_text
    refs = set(seat_text.moved_refs(trial_combo, current_combo))
    a, b = trial_combo.get("pin_pose"), current_combo.get("pin_pose")
    if a != b:
        for value in (a, b):
            refs |= set(pin_pose.decode(value)) | set(pin_pose.decode_hidden(value))
            refs |= {ref for steps in pin_pose.decode_chains(value).values()
                     for verb, ref, _gap in steps if verb != "end"}
    return frozenset(refs)


def splits_a_bystander_rail(circuit, trial, current) -> bool:
    """The step draws a supply rail with more glyphs than before, and none of
    the parts it names is on that rail. The step counts the nets joined by
    label and never looked at the rails — tps546c25, C11 one lane left for
    VDRV: C10 is pushed off U1's VCC pin and VCC goes from one wire to two
    glyphs, a net put on names that reads as "no new one" (SR-3496). A part the
    step itself moves may take its rail glyph with it (i2c_bidir_ports: R1
    seated at SDA carries its own +3V3) — that is the step's own trade."""
    t, c = rail_glyphs(trial[1]), rail_glyphs(current[1])
    more = {net for net, n in t.items() if n > c.get(net, 0)}
    if not more:
        return False
    named = step_parts(trial[0], current[0])
    own = {n.name for n in circuit.nets if any(ref in named for ref, _pad in n.nodes)}
    return bool(more - own)


def wires_through_leads(res, circuit) -> int:
    """Wires of another net drawn across a small part's lead: the line from one
    of its pin tips to its centre. No lens prices it for a two-pin part, and a
    seat can stand a cap astride a neighbour's wire — opamp_difference: Cvn
    seated at pin 4 with the OUT wire through its lower lead, which reads as a
    short. The test is ``sch.wire_through_lead.lead_hits``, the one the
    ``wire_through_lead`` reporter (SR-3383) prices the shipped sheet with."""
    from ..sch.geometry import pin_world_position
    from ..sch.wire_through_lead import lead_hits
    pads: dict = {}
    for n in circuit.nets:
        for ref, pad in n.nodes:
            pads.setdefault(ref, []).append((str(pad), n.name))
    leads: list = []
    for ref, mine in sorted(pads.items()):
        part = res.parts.get(ref)
        if part is None or len(mine) > _MAX_PINS:
            continue
        for pad, net in mine:
            try:
                tip = pin_world_position(part, pad, res.catalog)
            except Exception:
                continue
            leads.append((tip, part.at_mm, net))
    wires = [(w.a, w.b, (w.net,)) for w in res.geometry.wires]
    return len(lead_hits(leads, wires))


def labels_crossed(spec, circuit, combo) -> int | None:
    """Plain labels a foreign wire crosses on the sheet ``combo`` ships (the
    SR-2461 kind, SOFT, ink lens only), or ``None`` when unmeasurable. The corpus
    ledger of that kind only shrinks; a seat that wires a net must not strike
    another net's label doing it — tps546c23: C5 seated at BOOT, and the wire
    drawn across ``SMB_ALERT``."""
    import tempfile
    from pathlib import Path

    from . import ship_guard as sg
    from .verification.corpus_render import diagnose
    if sg.shipped_diag_lex(spec, combo) is None:
        return None
    text = sg.SHIPPED_TEXT_CACHE.get(sg._key(spec, combo))
    if not text:
        return None
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "shipped.kicad_sch"
            out.write_text(text)
            found = diagnose(out, circuit, ink_overlaps=True)["violations"]
    except Exception:
        return None
    return sum(1 for v in found if v.get("kind") == "label_crossed_by_foreign_wire")


def step_refusal(ctx, trial, current, base_area: float, *,
                 rewired_owe: bool = True) -> str | None:
    """Why one more shift is NOT kept, or ``None`` when it is. ``trial`` and
    ``current`` are ``(combo, shipped build)``: everything is judged on the
    sheet that ships. The caller has already seen the trial connect strictly
    fewer nets by name and none the current one wires; here the sheet must stay
    inside the area bound, the wire-on family (a wire over a pin, a pin stub or
    through a body, its own IC's included) must not rise, no wire crossing may
    be drawn (:func:`drawn_crossings`), no wire run through a small part's lead
    (:func:`wires_through_leads`) and no power glyph put on a part
    (:func:`glyphs_on_parts`), the netlist partition
    must not be measured as changed, no LETHAL, HARD or short may be gained in
    any lens (:func:`shipped_tiers_held`), no port name or legibility-floor
    tier may be lost, no more labels may be crossed by a foreign wire
    (:func:`labels_crossed`), and the moved part's own text may not land on an
    IC's pin names (``seat_text.refuses``, SR-3516), and no supply rail of a
    part the step does not move may be drawn with more glyphs
    (:func:`splits_a_bystander_rail`, SR-3496). ``rewired_owe=False`` (#78): a
    port name the current sheet drew only for a converted wire is not lost when
    the trial draws that wire (``lever_wire_first.names_owed``)."""
    from . import lever_wire_first as lw
    from . import seat_text
    from .registry_frames import _netlist_preserved_or_unknown
    from .registry_select import _legibility_not_worse

    def glyph_lands() -> bool:
        (tp, ta), (cp, ca) = glyphs_on_parts(trial[1]), glyphs_on_parts(current[1])
        return tp > cp or ta > ca + 0.05

    def strikes_a_label() -> bool:
        t = labels_crossed(ctx.spec, ctx.circuit, trial[0])
        c = labels_crossed(ctx.spec, ctx.circuit, current[0])
        return t is None or c is None or t > c

    checks = (
        ("past the area bound",
         lambda: ink_area(trial[1]) > base_area * (1.0 + MAX_AREA_GROWTH) + 1e-6),
        ("wire-on family rises",
         lambda: lw.wire_on_family(trial, ctx.circuit) > lw.wire_on_family(current, ctx.circuit)),
        ("draws a wire crossing",
         lambda: drawn_crossings(trial[1]) > drawn_crossings(current[1])),
        ("draws a wire through a part's lead",
         lambda: wires_through_leads(trial[1], ctx.circuit)
         > wires_through_leads(current[1], ctx.circuit)),
        ("puts a power glyph on a part", glyph_lands),
        ("netlist partition changed",
         lambda: _netlist_preserved_or_unknown(trial[1], ctx.spec) is False),
        ("shipped sheet gains a LETHAL, a HARD or a short",
         lambda: not shipped_tiers_held(ctx.spec, trial[0], current[0])),
        ("drops a port name or the legibility floor",
         lambda: (not lw.keeps_names_and_floor(ctx, trial, current) if rewired_owe
                  else bool(lw.names_owed(ctx, trial, current))
                  or not _legibility_not_worse(ctx.spec, trial[0], current[0]))),
        ("draws a wire across another net's label", strikes_a_label),
        ("puts the moved part's text on an IC's pin names",
         lambda: seat_text.refuses(ctx.spec, ctx.circuit, trial[0], current[0])),
        ("gives up another part's rail wire for a glyph",
         lambda: HOLD_RAIL_WIRES and splits_a_bystander_rail(ctx.circuit, trial, current)),
    )
    return next((why for why, fails in checks if fails()), None)


# --- the search --------------------------------------------------------------

def shipped(spec, combo):
    """The build ``combo`` SHIPS (the full-default build through the ship step),
    or ``None``. What stays on labels is read off this, never off a selection
    candidate: the candidate frame runs with the late actors off and converts
    a different set of nets (lt3045 SET)."""
    from .glyph_clear_for_flip import candidate_frame  # #438: never re-ranks
    from .verification.emit_cache import cached_run_once
    from .verification.golden import shipped_build
    try:
        with candidate_frame():
            return shipped_build(spec, cached_run_once(spec, combo), combo)
    except Exception:
        return None


def _labels(res) -> frozenset:
    return _joined((None, res))


def _next_shift(ctx, plain, cur_combo, cur_res, seed, base_area, seen, stop, spent,
                prior=frozenset(), refused=None):
    """The first candidate shift that passes, as ``(combo, shipped res, seed)``,
    or ``None``. The cheapest move first, and within a kind of move each
    converted net in turn, so no net's candidates starve another's. A seed in
    ``prior`` is refused unbuilt; ``refused`` collects the seeds no net comes
    off labels for (#93, :data:`SKIP_PRIOR_REFUSED`)."""
    targets = converted_nets((None, cur_res))
    per_net: dict = {}
    # One lane, then a seat at the pin, then two lanes, then three.
    for phase in (1, "seat", *range(2, MAX_LANES + 1)):
        for net, record in targets.items():
            if net not in _labels(cur_res):
                continue
            offered = (seat_candidates(cur_res, ctx.circuit, net, seed) if phase == "seat"
                       else candidates(cur_res, ctx.circuit, net, record, seed, phase))
            for cand in offered:
                key = encode(cand)
                if key in seen:
                    continue
                if search_stops.at_limit("open_lanes", spent[0], MAX_TRIALS, "lane shifts tried"):
                    break
                if per_net.get(net, 0) >= MAX_TRIALS_PER_NET:
                    search_stops.note("open_lanes", "trial_limit_per_net",
                                      limit=MAX_TRIALS_PER_NET,
                                      unit="lane shifts tried", detail=f"net {net}")
                    break
                if stop():
                    break
                seen.add(key)
                spent[0] += 1
                build_status.doing(f"opening a lane for net {net}: shift {spent[0]} "
                                   f"of at most {MAX_TRIALS}")
                per_net[net] = per_net.get(net, 0) + 1
                combo = {**plain, "open_lanes": key}
                if key in prior:
                    _note(net, cand, "no net comes off labels (earlier search)")
                    refused.add(key)
                    continue
                res = shipped(ctx.spec, combo)
                if res is None:
                    _note(net, cand, "no build")
                    continue
                if refused is not None and _labels(res) >= _labels(cur_res):
                    refused.add(key)
                if not _labels(res) < _labels(cur_res):
                    _note(net, cand, "no net comes off labels" if _labels(res) >= _labels(cur_res)
                          else "puts another net on labels")
                    continue
                why = step_refusal(ctx, (combo, res), (cur_combo, cur_res), base_area)
                _note(net, cand, why or "kept")
                if why is None:
                    return combo, res, cand
    return None


#: ``_memo_key`` -> the ``search_stops`` rows of the search that answered it (#498)
_SEARCH_STOPS: dict = {}


def _keeping_stops(run):
    """:func:`search`, with what it left untried kept beside its memoised answer and
    marked with the combo it searched."""
    @functools.wraps(run)
    def kept(spec, circuit, combo, stop=lambda: False):
        with search_stops.collecting() as got, search_stops.about(combo):
            out = run(spec, circuit, combo, stop)
        memo = _memo_key(spec, combo)
        if got and memo is not None and not build_deadline.cut_short():     # nor kept
            _SEARCH_STOPS[memo] = list(got.values())
        return out
    return kept


@_keeping_stops
def search(spec, circuit, combo: dict, stop=lambda: False) -> dict:
    """``combo`` with lanes opened for the nets the sheet it ships left on
    labels. Returns ``combo`` itself when that sheet converted nothing or the
    search is off or out of budget before its first build; otherwise a combo
    whose ``open_lanes`` is the seed kept (starting from the seed ``combo``
    already carries), or ``"0"`` when no shift passed — the record that lanes
    were tried."""
    from types import SimpleNamespace
    if not ENABLED or stop():
        return combo
    cur_res = shipped(spec, combo)
    if cur_res is None or not converted_nets((None, cur_res)):
        return combo
    ctx = SimpleNamespace(spec=spec, circuit=circuit)
    plain = {k: v for k, v in combo.items() if k != "open_lanes"}
    base_area = ink_area(cur_res)
    cur_combo, seed, seen, spent = combo, decode(combo.get("open_lanes")), set(), [0]
    targets = set(converted_nets((None, cur_res)))
    prior_key = _prior_key(spec, seed, cur_res) if SKIP_PRIOR_REFUSED else None
    refused: set | None = set() if prior_key is not None else None
    prior = frozenset(_FIRST_ROUND_REFUSED.get(prior_key, ()))
    while True:
        got = _next_shift(ctx, plain, cur_combo, cur_res, seed, base_area, seen, stop, spent,
                          prior, refused)
        if refused is not None:                 # #93: the first round only
            _FIRST_ROUND_REFUSED.setdefault(prior_key, set()).update(refused)
            prior, refused = frozenset(), None
        if got is None:
            break
        cur_combo, cur_res, seed = got
        targets |= set(converted_nets((None, cur_res)))
    # SR-3437: the sides that still carry a net on labels are combed whole;
    # SR-3382: a net still on labels gets its companion hung on its pin;
    # #78: a capacitor bridging two pins of one side is seated on them.
    from . import cap_bridge, pin_pose, side_comb
    out = side_comb.search(ctx, {**plain, "open_lanes": encode(seed)}, base_area, stop)
    out = pin_pose.search(ctx, out, base_area, stop)
    out = cap_bridge.search(ctx, out, base_area, stop)
    _remember_targets(spec, out, targets)
    return out


def _prior_key(spec, seed: dict, cur_res):
    """The key of :data:`_FIRST_ROUND_REFUSED` for a search starting at
    ``seed`` on ``cur_res``, or ``None`` when the spec has no key."""
    from .selection import _spec_key
    key = _spec_key(spec)
    nets = frozenset(n for n in converted_nets((None, cur_res)) if n in _labels(cur_res))
    return None if key is None else (key, encode(seed), nets)


def rescue(ctx, chosen, *, build, stop, built=None):
    """The selector's pick, with lanes opened (:func:`search`). ``chosen`` comes
    back untouched when nothing was searched, the pick already carries a seed,
    or no move was kept. A search that kept nothing does NOT mark the pick
    here: the ship-frame floors, the SR-126 guard and the SR-102 ladder that follow
    key their answers on the pick's combo, and must see the combo main sees
    (tps546c25 with the mark shipped without ``port_labels``). The answer is
    remembered instead, and :func:`after_rescue` writes the mark at the end.
    ``built`` (the list the ship-frame floors fall back over) gains only a pick
    this search took a shift for."""
    if chosen[0].get("open_lanes") is not None:
        return chosen
    combo = search(ctx.spec, ctx.circuit, chosen[0], stop)
    if combo is chosen[0]:
        return chosen
    if not decode(combo.get("open_lanes")) and not combo.get("pin_pose"):
        if not build_deadline.cut_short():       # #619: a search the caller ended early
            _remember(ctx.spec, chosen[0], combo)
        return chosen
    try:
        pick = build(combo)
    except Exception:
        pick = None
    if pick is None:
        return chosen
    if built is not None:
        built.append(pick)
    return pick


#: ``(spec key, combo items)`` -> combo: what a search answered for a combo, so
#: :func:`after_rescue` does not search a combo the selector already searched,
#: nor a second bare build of one spec in a process.
_AFTER_RESCUE: dict = {}


def _memo_key(spec, combo: dict):
    from .selection import _spec_key
    key = _spec_key(spec)
    return None if key is None else (key, tuple(sorted(combo.items())))


def _remember(spec, combo: dict, answer: dict) -> None:
    memo = _memo_key(spec, combo)
    if memo is not None:
        build_deadline.keep(_AFTER_RESCUE, memo, dict(answer))


#: ``spec key`` -> ``[(combo items, nets)]``: the nets each search targeted (every
#: net a sheet it searched carried on labels by a conversion) and the combo it
#: returned, so :func:`after_rescue` can tell a conversion the ladder added after
#: the search from one the search tried to open (SR-3383 item 4).
_TARGETS: dict = {}


def _remember_targets(spec, combo: dict, nets) -> None:
    from .selection import _spec_key
    key = _spec_key(spec)
    if key is not None:
        _TARGETS.setdefault(key, []).append((frozenset(combo.items()), frozenset(nets)))


def untargeted(spec, combo: dict) -> frozenset | None:
    """The nets the sheet ``combo`` ships converts that no search of this
    process targeted for it — the search whose returned combo ``combo`` extends
    (a ladder rung added on top). ``None`` when no such search ran here (a
    replayed combo): unknown, not empty."""
    from .selection import _spec_key
    key = _spec_key(spec)
    items = frozenset((combo or {}).items())
    runs = [nets for done, nets in _TARGETS.get(key, ()) if done <= items]
    if key is None or not runs:
        return None
    res = shipped(spec, combo)
    if res is None:
        return None
    return frozenset(converted_nets((None, res))) - frozenset().union(*runs)


def _found(spec, combo: dict) -> dict | None:
    """What a finished search of ``combo`` added to it, as the combo that carries it. ``None``
    when no search of it is remembered or it kept nothing."""
    memo = _memo_key(spec, combo)
    out = build_deadline.recall(_AFTER_RESCUE, memo) if memo is not None else None
    return None if out in (None, combo, {"open_lanes": NONE_KEPT, **combo}) else out


def _found_in_time(spec, combo: dict, diag):
    """#1326: ``(combo, build)`` with the lanes a search cut short had already found for
    ``combo`` (``ship_finish`` opens them to compare a refused pick), when that sheet is
    built: no time is left to build it. ``None`` otherwise."""
    memo = _memo_key(spec, combo)
    if not build_deadline.cut_short() or memo is None \
            or build_deadline.recall(_AFTER_RESCUE, memo) is None:
        return None
    search_stops.replay(_SEARCH_STOPS.get(memo, ()))     # ``only_compared`` dropped them
    out = _found(spec, combo)
    if out is None:
        return None
    from .verification.emit_cache import held
    res = held(spec, out, diag)
    return None if res is None else (dict(out), res)


def _note_not_run(spec, combo: dict, res, reason: str) -> None:
    """#498: say so when nets stay on labels and no lane search was asked about this
    combo. The selector's own search may have been: then nothing is missing, unless it
    found lanes this sheet goes without (#1326)."""
    found = _found(spec, combo) if reason == "search_ended_early" else None
    if found is not None:
        search_stops.note("open_lanes", reason, detail="found for the shipped combo and left out: "
                          + ", ".join(f"{k}={v}" for k, v in sorted(found.items())
                                      if combo.get(k) != v))
        return
    memo = _memo_key(spec, combo)
    if combo.get("open_lanes") is not None or memo is None \
            or build_deadline.recall(_AFTER_RESCUE, memo) is not None:
        return
    nets = sorted(converted_nets((None, res)))
    if nets:
        search_stops.note("open_lanes", reason, count=0, unit="lane shifts tried",
                          detail="not run for the shipped combo; nets left on labels: "
                                 + ", ".join(nets))


def after_rescue(spec, combo: dict, res, *, diag=None, context: dict | None = None,
                 metered: bool = False):
    """``(combo, build)`` after the SR-102 legibility ladder has had its say.

    The ladder runs after the selector and can compose a lever that converts a
    wire to labels (``derake_body_ride``) or replace the pick outright (SR-599), so
    the sheet that ships may carry conversions the selector's own search never
    saw (lmr33630, max38641). Lanes are opened on THAT combo when it carries no
    ``open_lanes`` yet. Then ``slide_salvage.last_word`` (SR-3535) is asked about
    the combo that leaves. Not run under a build context (pinned poses, hex label
    nets, wire net names: the search builds context-free) or a metered budget;
    the combo and build come back untouched then. Once the search was cut short,
    only what it had already found and built is taken (#1326)."""
    from .glue import _run_once
    combo = dict(combo or {})

    def stop():                                  # #498: between builds, never inside one
        return build_deadline.stop("open_lanes")
    if context or metered or stop():
        ready = None if context else _found_in_time(spec, combo, diag)
        if ready is not None:
            return ready
        _note_not_run(spec, combo, res, "build_context" if context else "search_ended_early")
        return combo, res
    out = finished_combo(spec, combo, stop)
    if out == combo:
        return combo, res
    return dict(out), _run_once(spec, diag=diag, **out)


def finished_combo(spec, combo: dict, stop=None) -> dict:
    """The combo that ships for ``combo``, the ladder's answer: its lanes opened
    (:func:`search`, asked once per combo) and ``slide_salvage.last_word`` given.
    :func:`after_rescue` ships it; ``ship_finish`` compares on it."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    from . import slide_salvage
    stop = stop or (lambda: build_deadline.stop("open_lanes"))
    out = combo
    if combo.get("open_lanes") is None:
        memo = _memo_key(spec, combo)
        out = build_deadline.recall(_AFTER_RESCUE, memo) if memo is not None else None  # #941
        if out is None:
            out = search(spec, parse_spec(spec, strict=False), combo, stop=stop)
            if not build_deadline.cut_short():   # #498: a cut-short search is not kept
                _remember(spec, combo, out)
        else:
            search_stops.replay(_SEARCH_STOPS.get(memo, ()))
    elif TARGET_LADDER_NETS and untargeted(spec, combo):
        # SR-3383 item 4: a rung the ladder added after the selector's search
        # converts a net that search never targeted; search again from here so
        # its ``lane_open`` record is true of every net it carries.
        out = search(spec, parse_spec(spec, strict=False), combo, stop=stop)
    # SR-3535: the last word — a slide pass that reverted whole over the salvage cap.
    done = slide_salvage.last_word(spec, dict(out))
    if not build_deadline.cut_short():           # #1326: a stop from here on ships this
        _remember(spec, combo, done)
    return done
