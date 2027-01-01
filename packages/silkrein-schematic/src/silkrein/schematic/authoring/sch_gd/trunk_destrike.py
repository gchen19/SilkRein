"""SR-3292 — a wire net drawn THROUGH other nets' labels becomes per-pin labels,
LAST, on the build that ships.

On SR-3292's dense sheets most shipped wire-through-label strikes are one long
trunk drawn a grid step off an IC's pin tips, straight down the column of net
labels sitting on those tips: ksz8081's MDC wire runs through 9 labels,
rp2350b's SWCLK through 10. Three rounds of pricing the strike in the scorer
(SR-3292) moved labels instead of wires, and the blind judge preferred main each
time; the labels landed on connector strips, inside bodies and over pin text.

This pass removes the wire. For each wire net, most strikes first, it

1. drops every wire of the net and every label of the net that is not on one
   of its pin tips (a trunk label would dangle), then
2. puts a net label on each of the net's pin tips that does not already carry
   one, reading OUTWARD (SR-192's justify: a pin-tip label justified the default
   way draws back over its own pin).

The conversion is then SCORED on the sheet as it ships (the golden's ship
serialization), in the production and eyeball lenses, and kept only when the sheet's strike
count strictly drops, neither lens gains a LETHAL or a HARD, neither lex is
worse, and the emitted netlist partition is unchanged. Connect-by-name is the
convention the sheet already uses for every port and per-pin label.

Nets are read by the names the drawing uses (#1173): a part listed once per unit is
drawn as ``U2#u1``, ``U2#u2`` …, and a pin all units share is drawn on each of them, so
each place gets its label. A net with a pin that is not found keeps its wire, and when
the netlist comparison misses any pin of the spec the whole pass is refused.

Ship-only, like the flip, re-pose and uncross passes before it
(``struck_label_flip._ship_label_flip``): no selection frame sees it, so it
cannot steer which combo is picked. ``DESTRIKE_TRUNKS = False`` reproduces the
ship step without it. A sheet with no strike costs one pass over the IR and is
not serialized.
"""
from __future__ import annotations

import copy
import tempfile
from contextvars import ContextVar
from pathlib import Path

from . import work_bound
from .ir import LabelGlyph

#: The writer that ships this build, when one is running: ``sch.gd_bridge`` sets
#: ``(geometry, parts, catalog, path, net_intent, driven) -> None`` — its own
#: serialize call plus the one-global-label promotion it runs on the file. SR-3292
#: measured the golden ship frame miss what that promotion does to a converted net
#: (pcm2902: VCCX's new flag on VCCP1, a ``label_over_label`` HARD). Unset (the
#: goldens, a bare ``run_on_spec``): the golden's ship serialization.
SHIP_WRITER: ContextVar = ContextVar("trunk_destrike_ship_writer", default=None)

#: Master switch. False ⇒ the ship step as it was before this pass. On since the
#: SR-3292 round-3 blind judge (pre-registered, Opus both orders, clean controls):
#: the 10 goldens it moves 9-0-1, 7 fresh dense sheets 7-0-0.
DESTRIKE_TRUNKS = True
#: Nets converted per sheet at most (each one costs two serialize + score).
MAX_NETS = 8
#: A run shorter than this through a label box is a corner touch, not a strike
#: (``sch.wire_through_text.MIN_RUN_MM``).
_MIN_RUN_MM = 0.05
_EPS = 0.05


def _near(p, q, eps: float = _EPS) -> bool:
    return abs(p[0] - q[0]) < eps and abs(p[1] - q[1]) < eps


def strikes_by_net(geometry) -> dict[str, int]:
    """``{wire net: (segment, foreign label) strikes}`` on the IR."""
    from ..sch.wire_through_text import run_through_box
    from .layer1_geometry.wire_label import _glyph_justify, _label_bbox
    hex_nets = getattr(geometry, "hex_label_nets", frozenset())
    boxes = []
    for lab in geometry.labels:
        bb = _label_bbox(lab.net, lab.at, round(lab.rotation) % 360,
                         _glyph_justify(lab), hex_nets)
        boxes.append((lab, (min(bb[0], bb[2]), min(bb[1], bb[3]),
                            max(bb[0], bb[2]), max(bb[1], bb[3]))))
    out: dict[str, int] = {}
    for w in geometry.wires:
        x0, x1 = min(w.a[0], w.b[0]), max(w.a[0], w.b[0])
        y0, y1 = min(w.a[1], w.b[1]), max(w.a[1], w.b[1])
        for lab, box in boxes:
            if lab.net == w.net or x1 < box[0] or x0 > box[2] or y1 < box[1] or y0 > box[3]:
                continue
            if _near(w.a, lab.at) or _near(w.b, lab.at):
                continue
            if run_through_box(w.a, w.b, box) > _MIN_RUN_MM:
                out[w.net] = out.get(w.net, 0) + 1
    return out


def _pin_tips(net, parts, catalog) -> list[tuple] | None:
    """``[(tip, outward)]`` for every pin of ``net``; ``None`` when one is not found:
    a conversion would take its wire and give it no label (#1173)."""
    from ..sch.geometry import pin_outward_unit, pin_world_position
    out = []
    for ref, pad in sorted(net.nodes):
        try:
            tip = pin_world_position(parts[ref], pad, catalog)
            ox, oy = pin_outward_unit(parts[ref], pad, catalog)
        except Exception:
            return None
        ow = ((1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy)
              else (0.0, 1.0 if oy >= 0 else -1.0))
        out.append(((round(tip[0], 4), round(tip[1], 4)), ow))
    return out


def _convertible(geometry, circuit, driven_power_nets, catalog) -> dict:
    """``{net name: Net}`` a conversion may touch: a wire net of two or more pins
    that no power glyph names, each pin on the unit that draws it."""
    from ..sch.unit_pins import with_unit_nodes
    powered = {ps.net for ps in geometry.power_symbols} | set(driven_power_nets or ())
    wired = {w.net for w in geometry.wires}
    return {n.name: n for n in with_unit_nodes(circuit, catalog).nets
            if n.name in wired and n.name not in powered and len(n.nodes) >= 2}


def _convert(geometry, net, tips) -> None:
    from .occupancy import justify_for_label_outward, rotation_for_label_outward
    tip_xy = [t for t, _ in tips]
    geometry.wires[:] = [w for w in geometry.wires if w.net != net.name]
    geometry.labels[:] = [lab for lab in geometry.labels
                          if lab.net != net.name or any(_near(lab.at, t) for t in tip_xy)]
    have = [lab.at for lab in geometry.labels if lab.net == net.name]
    for tip, ow in tips:
        if any(_near(tip, h) for h in have):
            continue
        geometry.labels.append(LabelGlyph(
            at=tip, net=net.name, rotation=float(rotation_for_label_outward(ow)),
            justify=justify_for_label_outward(ow)))
        have.append(tip)               # #455: stacked pins share one label


class _Sheet:
    """Serialize-and-score in both lenses, plus the strike count and the emitted
    netlist partition."""

    def __init__(self, geometry, parts, catalog, circuit, spec, driven_power_nets,
                 net_intent=None):
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.circuit, self.spec, self.driven = circuit, spec, driven_power_nets
        self.net_intent = net_intent

    def partition(self):
        from .verification.netlist import guard_partition
        return guard_partition(self.geometry, self.parts, self.catalog, self.spec)

    def read(self) -> tuple:
        """``(production lex, eyeball lex, strikes)`` of the sheet AS IT SHIPS, from a
        private copy: :data:`SHIP_WRITER`'s file, else the golden's ship
        serialization. A plain-A4 frame (``label_uncross``'s) misses what the ship
        serializer and the writer's promotion do to a converted net (SR-3292)."""
        from ...schematic_inspect import EYEBALL_SCORE_KWARGS
        from ..sch.boundary_score import score_schematic
        from .serialize import serialize
        from .verification.golden import SERIALIZE_KW, SHIP_RUNGS
        writer = SHIP_WRITER.get()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "destrike.kicad_sch"
            if writer is not None:
                writer(copy.deepcopy(self.geometry), self.parts, self.catalog, p,
                       self.net_intent, self.driven)
            else:
                p.write_text(serialize(
                    copy.deepcopy(self.geometry), self.parts, self.catalog,
                    net_intent=self.net_intent, **SERIALIZE_KW, destack_escape_rings=True,
                    omit_invented_titles=True, driven_power_nets=self.driven, **SHIP_RUNGS))
            prod = score_schematic(p).lex_tuple()
            eye = score_schematic(p, **EYEBALL_SCORE_KWARGS).lex_tuple()
        return prod, eye, sum(strikes_by_net(self.geometry).values())


def _no_worse(new, old) -> bool:
    """``label_uncross._no_worse``: neither lens gains a LETHAL or a HARD, neither
    lex is worse, and the strike count strictly drops."""
    return (all(a <= b for a, b in zip(new[0][:2], old[0][:2], strict=True))
            and all(a <= b for a, b in zip(new[1][:2], old[1][:2], strict=True))
            and new[0] <= old[0] and new[1] <= old[1] and new[2] < old[2])


def _record_last_resort(geometry, net: str, *, before: int, left: int, pins: int) -> None:
    """SR-3245's record of a label standing in for a wire: this net's wire was drawn
    and struck text, so the wire was tried and failed (SR-3292, user's call 2026-12-09)."""
    from .layer1_geometry.crossing_wire_first import last_resort_entry
    geometry.label_last_resort[net] = last_resort_entry(
        (), (), getattr(geometry, "lanes_tried", False), stage="trunk_destrike",
        cause="wire_through_text", before=before, left=left, pins=pins)


@work_bound.stage("trunk_destrike")
def destrike_trunks(geometry, parts, catalog, circuit, spec,
                    driven_power_nets=frozenset(), net_intent=None, diag=None) -> list[str]:
    """Convert striking wire nets to per-pin labels under the module docstring's
    rules. Mutates ``geometry.wires`` / ``geometry.labels``; returns the nets kept."""
    if not DESTRIKE_TRUNKS or not geometry.labels or not geometry.wires:
        return []
    from .verification.netlist import UnplacedPinsError
    nets = _convertible(geometry, circuit, driven_power_nets, catalog)
    counts = {n: c for n, c in strikes_by_net(geometry).items() if n in nets}
    if not counts or work_bound.cut("trunk_destrike"):      # #768: no time to read it
        return []
    sheet = _Sheet(geometry, parts, catalog, circuit, spec, driven_power_nets, net_intent)
    try:
        base_part, best = sheet.partition(), sheet.read()
    except UnplacedPinsError as e:
        if diag is not None:
            diag.record(component="trunk_destrike", subject="(sheet)", decision="refused",
                        rule="netlist_unreadable",
                        rationale=f"not on the drawing: {e}; no wire is turned into labels")
        return []
    except Exception:
        return []
    kept: list[str] = []
    order = sorted(counts, key=lambda n: (-counts[n], n))[:MAX_NETS]
    for name in work_bound.each("trunk_destrike", order):
        struck = strikes_by_net(geometry).get(name, 0)
        if not struck:
            continue
        tips = _pin_tips(nets[name], parts, catalog)
        if tips is None or len(tips) < 2:
            continue
        snap_w, snap_l = list(geometry.wires), list(geometry.labels)
        _convert(geometry, nets[name], tips)
        try:
            new = sheet.read()
            # #768: a read the clock cut (its promotion took first choices) judges nothing
            ok = (_no_worse(new, best) and sheet.partition() == base_part
                  and not work_bound.cut("trunk_destrike"))
        except Exception:
            new, ok = None, False
        if diag is not None:
            diag.record(component="trunk_destrike", subject=name,
                        decision="converted" if ok else "reverted", rule="wire_through_label",
                        rationale=(f"{name} wire -> per-pin labels; strikes "
                                   f"{best[2]}->{new[2] if new else '?'}, production "
                                   f"{best[0]}->{new[0] if new else '?'}, eyeball "
                                   f"{best[1]}->{new[1] if new else '?'}"))
        if ok:
            _record_last_resort(geometry, name, before=struck,
                                left=strikes_by_net(geometry).get(name, 0), pins=len(tips))
            best = new
            kept.append(name)
        else:
            geometry.wires[:], geometry.labels[:] = snap_w, snap_l
    return kept
