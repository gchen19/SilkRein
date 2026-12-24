"""Checks for the faults the owner named in the blind ballot of #645, beside O1..O8 in owner_rules.py (issue #673).

    from owner_rules_support import check
    r = check("sheet.kicad_sch", spec)          # {"protection": {...}, "crystal": {...}, "symbols": {...}, "filter": {...}, "wires": {...}}
    python owner_rules_support.py OUT.json name=sheet.kicad_sch:spec.json ...

Results have the form of owner_rules.check. The first four read one thing: is a small part drawn on a wire with the part it
serves, or only joined by name? "wires" reads the shape of the wires at small parts. Limits marked OURS are not the owner's words.
"""
from __future__ import annotations

import itertools
import json
import re
import sys
from collections import Counter
from pathlib import Path

from enrich import is_ground_net, rail_sign
from owner_rules import CS, View, _bus_index, _find, on_one_bus, verdict
from silkrein.schematic.authoring.sch.power_symbols import STOCK_POWER_NAMES

RULES = ("protection", "crystal", "symbols", "filter", "wires")
KINK_MM = (0.3, 2.0)          # OURS: a sideways step of this size in a wire that goes on in the same direction is a kink; less is rounding
PART_PITCH_MM = 3.81          # OURS: a part with its caption needs this much; chip pins closer than this force a fan
_STOCK = {n.upper() for n in STOCK_POWER_NAMES}
SIDE_BY_SIDE_MM = 25.4        # OURS: parts further apart than this do not stand side by side
LEVEL_MM = 2.54               # OURS: the two capacitors of a crystal stand at the same height within this
FAN_MM = 0.7                  # OURS: parts of a fan stand in one column; their pins are this close to one line
# parts made to clamp a line, by value or symbol name
_CLAMP = re.compile(r"TVS|(?<![A-Z0-9])[PL]?ESD|USBLC|SRV05|SP05\d\d|SP30[0-5]\d|PRTR5|TPD\d+[EFS]|IP4\d{3}|RCLAMP|SMF\d|SM[A-D]J\d|SM712|SM24CAN|"
                    r"P6(?:SMB|KE)|1\.5(?:SMC|KE)|NUP\d{4}|CM12\d\d|CDSOT|Varistor|(?<![A-Z])MOV(?![A-Z])|GDT|Gas_?Discharge|Spark_?Gap", re.IGNORECASE)
_CLAMPS = re.compile(r"\b(?:ESD|TVS|surge|transient)", re.IGNORECASE)      # a diode's purpose text; other parts only mention it


def _wired(v: View, here, there):
    """Do these two sets of drawn pins share a wired piece?"""
    return bool({q.comp for q in here} & {q.comp for q in there})


def _pins_of(v: View, ref, net):
    return [q for (r, p), q in v.pin.items() if r == ref and v.n.net_of.get((r, p)) == net]


def _ground(net):
    return is_ground_net(net.removeprefix("/"))                          # KiCad writes "/GND" for a net named by a local label


def _rail(v: View, net):
    return v.is_rail(net) or (net.startswith("/") and rail_sign(net[1:]) is not None)


def _signals(v: View, ref):
    """The nets of a part that are neither ground nor a supply."""
    return sorted({n for n in v.n.pads[ref].values() if n and not _ground(n) and not _rail(v, n)})


def _is_clamp(v: View, ref):
    part, kind = v.n.parts[ref], v.n.kind(ref)
    if kind in ("R", "C", "L", "FB", "Y", "LED", "SW", "J", "TP", "Q") and not _CLAMP.search(v.n.lib[ref]):
        return False
    return bool(_CLAMP.search(f"{part.get('value')} {v.n.lib[ref]}") or (kind == "D" and _CLAMPS.search(part.get("purpose") or "")))


def protection(v: View):
    """A clamp array hangs on a wire with the connector whose lines it protects. A single clamp may instead sit at the pin it
    protects (OURS): the owner named the array only. A drawn bus joins like a wire (OURS). A clamp on a supply is told in
    `on_a_supply` and not judged, nor is a line that a supply symbol of its name marks at both ends."""
    findings, un, seen, supply = [], [], [], []
    buses = _bus_index(v, by_name=False)
    marked = {(c, g.name.lstrip("/")) for g, c in v.sh.glyphs}
    for ref in sorted(v.n.parts):
        if not _is_clamp(v, ref):
            continue
        if not _signals(v, ref):
            supply.append(ref)
        loose = []
        for net in _signals(v, ref):
            cons = sorted({r for r, _p in v.n.nets[net] if v.n.kind(r) == "J"})
            if not cons:
                continue
            mine = _pins_of(v, ref, net)
            goal = [q for r in cons for q in _pins_of(v, r, net)]
            if len(v.n.pads[ref]) == 2:
                goal += [q for r, _p in v.n.nets[net] if r != ref and v.active(r) for q in _pins_of(v, r, net)]
            if not mine or not goal:
                un.append(f"{ref} or its connector is not on this sheet")
                continue
            seen.append(ref)
            by_symbol = all(any((q.comp, net.lstrip("/")) in marked for q in qs) for qs in (mine, goal))
            if not (_wired(v, mine, goal) or by_symbol or on_one_bus(v, net, mine, goal, buses)):
                loose.append((net, cons, mine[0]))
        if loose:
            cons = "/".join(sorted({c for _n, cs, _q in loose for c in cs}))
            findings.append(_find(loose[0][2].xy, f"{ref} protects {cons} but no wire joins them on {', '.join(n for n, *_ in loose)}", ref=ref))
    return verdict(seen or un, findings, un, parts=sorted(set(seen)), on_a_supply=supply)


def _leaves(v: View, pin, cap, way_out):
    """(place, direction) where the wire to the chip leaves the piece between the crystal and its capacitor; None when it does not."""
    bar, way = v.path(pin, cap), v.path(pin, way_out)
    if not bar or not way:
        return None
    key = lambda seg: frozenset(map(CS._key, seg))
    on_bar = {CS._key(pin.xy)} | {k for seg in bar[1] for k in key(seg)}
    taken = {key(seg) for seg in bar[1]}
    for a, b in way[1]:
        if key((a, b)) not in taken and (CS._key(a) in on_bar or CS._key(b) in on_bar):
            a, b = (a, b) if CS._key(a) in on_bar else (b, a)
            return a, _unit(a, b)[:2]
    return None


def _figure(v: View, ref, sides):
    """What is unusual in the figure of a crystal: [(place, what)]. The usual form, agreed with the owner on 2026-12-23: a matching
    capacitor on each side of the crystal, and the wires of the chip arriving opposite the grounds. `sides` is [(net, pin of the
    crystal, pin the wire goes to or None)]. Without two load capacitors there is no figure to judge."""
    if len(sides) != 2:
        return []
    caps = []
    for net, pin, _out in sides:
        on = [(c, _pins_of(v, c, net), _pins_of(v, c, o)) for c, o in v.n.hang(net, ("C",)) if _ground(o)]
        on = [(c, a[0], b[0]) for c, a, b in on if a and b and a[0].comp == pin.comp]
        if len(on) != 1:
            return []
        caps.append(on[0])
    (_n1, p1, _o1), (_n2, p2, _o2) = sides
    ux, uy, span = _unit(p1.xy, p2.xy)
    down = [_unit(a.xy, b.xy)[:2] for _c, a, b in caps]
    names = f"{caps[0][0]} and {caps[1][0]}"
    along = [(a.xy[0] - p1.xy[0]) * ux + (a.xy[1] - p1.xy[1]) * uy for _c, a, _b in caps]
    level = [(a.xy[0] - p1.xy[0]) * -uy + (a.xy[1] - p1.xy[1]) * ux for _c, a, _b in caps]
    out = []
    if down[0][0] * down[1][0] + down[0][1] * down[1][1] < .99 or abs(down[0][0] * ux + down[0][1] * uy) > .01:
        out.append((caps[0][1].xy, f"{names} do not both stand across the line of {ref} and point the same way"))
    elif along[0] > span / 4 or along[1] < span * 3 / 4 or abs(level[0] - level[1]) > LEVEL_MM:
        out.append((caps[0][1].xy, f"{names} do not stand at the same height, one on each side of {ref}"))
    for (net, pin, way_out), (c, a, _b), d in zip(sides, caps, down, strict=True):
        got = way_out and _leaves(v, pin, a, way_out)
        if got and got[1][0] * d[0] + got[1][1] * d[1] > .99:
            out.append((got[0], f"the wire of {net} to the chip leaves between {ref} and {c} on the side of the grounds; bring it in from the opposite side"))
    return out


def crystal(v: View):
    """A crystal is wired to its chip, straight or through its series resistor, and drawn in the usual form. The length of the wire
    is information: the owner said it is a matter of the figure, not of a length."""
    findings, un, far = [], [], {}
    crystals = [r for r in sorted(v.n.parts) if v.n.kind(r) == "Y" or v.n.lib[r].split(":")[-1].startswith("Resonator")]
    for ref in crystals:
        loose, sides = [], []
        for net in _signals(v, ref):
            if len(v.n.nets[net]) < 2:
                continue
            mine = _pins_of(v, ref, net)
            chips = [r for r, _p in v.n.nets[net] if v.active(r) and r not in crystals]
            chips = [r for r in chips if v.n.kind(r) == "IC"] or chips   # a connector on the line is not what the crystal serves
            goal = [(r, q) for r in chips for q in _pins_of(v, r, net)]
            # a part in series; one from pin to pin of the crystal is its feedback resistor
            hop = [(r, o) for r, o in v.n.hang(net, ("R", "L", "FB")) if o not in _signals(v, ref) and not _rail(v, o) and not _ground(o)
                   and any(v.active(x) for x, _p in v.n.nets[o])]
            if mine:
                served = [q for _r, q in goal] or [q for r, _o in hop[:1] for q in _pins_of(v, r, net)]
                sides.append((net, mine[0], next((q for q in served if q.comp == mine[0].comp), None)))
            if not mine or (chips and not goal):
                un.append(f"{ref} or its chip is not on this sheet")
            elif goal:
                if not _wired(v, mine, [q for _r, q in goal]):
                    loose.append((net, goal[0][0], mine[0]))
                else:
                    ways = [w[0] for q in mine for _r, g in goal if (w := v.path(q, g))]
                    far[ref] = round(max(far.get(ref) or 0, min(ways)), 1) if ways else far.get(ref)
            elif len(hop) == 1:
                r, o = hop[0]
                chip = [q for x, _p in v.n.nets[o] if v.active(x) for q in _pins_of(v, x, o)]
                if not _pins_of(v, r, net) or not chip:
                    un.append(f"{r}, between {ref} and its chip, or the chip is not on this sheet")
                elif not _wired(v, mine, _pins_of(v, r, net)) or not _wired(v, _pins_of(v, r, o), chip):
                    loose.append((net, r, mine[0]))
                else:
                    legs = [min((w[0] for a in x for b in y if (w := v.path(a, b))), default=0)
                            for x, y in ((mine, _pins_of(v, r, net)), (_pins_of(v, r, o), chip))]
                    far[ref] = round(max(far.get(ref) or 0, sum(legs)), 1)
            else:
                un.append(f"{ref} on {net}: the way to its chip is not understood")
        if loose:
            findings.append(_find(loose[0][2].xy, f"{ref} is joined to {'/'.join(sorted({o for _n, o, _q in loose}))} by name only, on "
                                                  f"{', '.join(n for n, *_ in loose)}", ref=ref))
        findings += [_find(at, what, ref=ref) for at, what in _figure(v, ref, sides)]
    return verdict(crystals, findings, un, wire_to_chip_mm=far)


def _made_by_an_output(v: View, net):
    """A supply or ground made by a chip's plain output (rail splitter, reference): a symbol with a flag there is a KiCad error.
    An output strapped to a net that also feeds its own chip did not make that net."""
    nodes = [(r, v.n.sym[r][p][1]) for r, p in v.n.nets.get(net) or v.n.nets.get("/" + net) or () if v.n.kind(r) == "IC" and p in v.n.sym[r]]
    fed = {r for r, t in nodes if t == "power_in"}
    return any(t == "output" and r not in fed for r, t in nodes) and all(t != "power_out" for _r, t in nodes)


def symbols(v: View):
    """Ground is a symbol, and so is a supply that KiCad has a symbol for. `made_by_an_output` lists the nets left out on purpose."""
    glyph = {(c, g.name) for g, c in v.sh.glyphs}
    texts, where, on, spared = Counter(), {}, {}, set()
    for o, c in v.sh.labels:
        name = (o.name or "").removeprefix("/")
        if (c, name) in glyph or not (_ground(name) or (rail_sign(name) is not None and name.upper() in _STOCK)):
            continue
        if _made_by_an_output(v, name):
            spared.add(name)
            continue
        texts[name] += 1
        where.setdefault(name, o.anchor)
        on.setdefault(name, set()).update(r for (r, _p), q in v.pin.items() if q.comp == c)
    findings = [_find(where[n], f"{n} is written as text {texts[n]} time(s) instead of a {'ground' if _ground(n) else 'supply'} symbol, "
                                f"at {', '.join(sorted(on[n])) or 'no part'}", net=n) for n in sorted(texts)]
    return verdict(findings or any(_ground(n) or _rail(v, n) for n in v.n.nets), findings, made_by_an_output=sorted(spared))


def input_filter(v: View):
    """The resistor of an RC filter at a connector is wired to that connector, and to its capacitor (the second half is OURS)."""
    findings, un, seen = [], [], []
    for r, ends in sorted(v.n.two.items()):
        if v.n.kind(r) != "R" or not all(ends) or any(_rail(v, n) for n in ends):
            continue
        for near, far in (ends, ends[::-1]):
            cons = sorted({x for x, _p in v.n.nets[near] if v.n.kind(x) == "J"})
            held = any(_ground(o) for _c, o in v.n.hang(far, ("C",)))
            read = any(v.n.kind(x) == "IC" and v.n.sym[x].get(p, ("", ""))[1] not in ("output", "power_out") for x, p in v.n.nets[far])
            if not cons or not held or not read or any(v.n.kind(x) in ("IC", "Q") and not _is_clamp(v, x) for x, _p in v.n.nets[near]):
                continue
            mine, goal = _pins_of(v, r, near), [q for c in cons for q in _pins_of(v, c, near)]
            out = _pins_of(v, r, far)
            caps = [c for c, o in v.n.hang(far, ("C",)) if _ground(o)]
            held = [q for c in caps for q in _pins_of(v, c, far)]
            if not mine or not goal or not out or not held:
                un.append(f"{r}, its connector or its capacitor is not on this sheet")
                continue
            seen.append(r)
            if not _wired(v, mine, goal):
                findings.append(_find(mine[0].xy, f"{r} filters {near} from {'/'.join(cons)} but no wire joins them", ref=r, net=near))
            if not _wired(v, out, held):
                findings.append(_find(out[0].xy, f"{r} and {'/'.join(caps)} filter {far} but no wire joins them", ref=r, net=far))
    return verdict(seen or un, findings, un, filters=seen)


# --- shape of the wires at small parts --------------------------------------------------------------------------------------
def _runs(segs, start):
    """The path as [(point, point)] from `start`, straight pieces merged."""
    pts, here, left = [start], CS._key(start), list(segs)
    while left:
        i = next((i for i, (a, b) in enumerate(left) if here in (CS._key(a), CS._key(b))), None)
        if i is None:
            return []
        a, b = left.pop(i)
        nxt = b if CS._key(a) == here else a
        pts.append(nxt)
        here = CS._key(nxt)
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        a, p, b = out[-1], pts[i], pts[i + 1]
        if abs((p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0])) > 1e-6:
            out.append(p)
    return list(itertools.pairwise([*out, pts[-1]]))


def _unit(a, b):
    d = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** .5
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d, d) if d else (0.0, 0.0, 0.0)


def _level(me, other, q, q_other):
    """Two two-pin parts side by side, joined from the lower end of one to the upper end of the other: the wire has to run back
    along a part. Turning one of them, or moving it to the free end, makes the wire straight."""
    ux, uy, span = _unit(other.xy, me.xy)
    wx, wy, span2 = _unit(q_other.xy, q.xy)
    if ux * wx + uy * wy > -.99:                                         # their free ends do not point opposite ways
        return False
    along = [(p.xy[0] - other.xy[0]) * ux + (p.xy[1] - other.xy[1]) * uy for p in (q, q_other)]
    aside = abs((q.xy[0] - me.xy[0]) * uy - (q.xy[1] - me.xy[1]) * ux)
    return .1 < aside <= SIDE_BY_SIDE_MM and min(span, max(along)) - max(0, min(along)) > min(span, span2) / 2


def _staggered(v: View, comp, jog):
    """Is this step a piece of a longer straight wire with a branch at each end? That is how a four-way junction is avoided."""
    (ax, ay), (bx, by) = jog
    ux, uy, d = _unit(*jog)
    before = after = False
    for a, b in v.segs.get(comp, []):
        if any(abs((x - ax) * uy - (y - ay) * ux) > .05 for x, y in (a, b)):
            continue
        at = sorted((x - ax) * ux + (y - ay) * uy for x, y in (a, b))
        before |= at[0] < -.1 and at[1] >= -.05
        after |= at[1] > d + .1 and at[0] <= d + .05
    return before and after


def _fan(steps, me, q, net, step):
    """Does the next part of the same column run on another net to a pin of the same chip, with the pins closer than parts can stand
    and the parts further apart than the pins? Then no move makes both wires straight."""
    side = [s for s in steps if s[0] != me.ref and s[1].ref == q.ref and s[4] != net
            and min(abs(s[2][0] - me.xy[0]), abs(s[2][1] - me.xy[1])) <= FAN_MM]
    if step is None or not side:
        return False
    near = min(side, key=lambda s: _unit(s[2], me.xy)[2])
    parts, pins = _unit(near[2], me.xy)[2], _unit(near[1].xy, q.xy)[2]
    return pins < PART_PITCH_MM - .1 and pins + .1 < parts <= SIDE_BY_SIDE_MM


def _step(runs):
    """How far a wire that ends in the direction it began moved sideways; None for a wire that turned."""
    (a, b), (c, d) = runs[0], runs[-1]
    u, w = _unit(a, b), _unit(c, d)
    return None if u[0] * w[0] + u[1] * w[1] < .99 else round((d[0] - a[0]) * -u[1] + (d[1] - a[1]) * u[0], 2)


def _steps(v: View, ends):
    """[(part, chip pin, pin place, sideways step, net)] of the straight-on wires from small parts to chips."""
    out = []
    for ref, two in ends.items():
        for me in two:
            for q in v.pin.values():
                if q.comp == me.comp and q.ref in v.n.parts and v.n.kind(q.ref) in ("IC", "J") and (way := v.path(me, q)) and way[1]:
                    runs = _runs(way[1], me.xy) or _runs(way[1][::-1], me.xy)
                    if runs and (s := _step(runs)) is not None:
                        out.append((ref, q, me.xy, s, v.net_name(me.comp)))
    return out


def _fan_jogs(v: View, ends, steps):
    """The sideways pieces that a fan needs, whichever part on that wire they are looked at from."""
    out = set()
    for ref, q, xy, step, net in steps:
        me = next(p for p in ends[ref] if p.xy == xy)
        if _fan(steps, me, q, net, step):
            way = v.path(me, q)[1]
            out |= {frozenset(map(CS._key, r)) for r in _runs(way, me.xy) or _runs(way[::-1], me.xy)}
    return out


def wires(v: View):
    """No wire joins the opposite ends of two parts that stand side by side, and none has a tiny sideways step. Judged from pin to
    pin at resistors, capacitors, inductors and ferrites; what they stand beside may also be a diode, an LED or a switch."""
    findings, seen, told, jogs = [], set(), set(), []
    small = ("R", "C", "L", "FB")
    ends = {}
    for ref in v.n.two:
        pads = v.n._two_pads(ref)
        if v.n.kind(ref) in (*small, "D", "LED", "SW") and all((ref, p) in v.pin for p in pads):
            ends[ref] = [v.pin[(ref, p)] for p in pads]
    whose = {id(q): (ref, two[1 - i]) for ref, two in ends.items() for i, q in enumerate(two)}
    steps = _steps(v, {r: two for r, two in ends.items() if v.n.kind(r) in small})
    fans = _fan_jogs(v, ends, steps)
    for ref, (a, b) in sorted((r, two) for r, two in ends.items() if v.n.kind(r) in small):
        for me, other in ((a, b), (b, a)):
            net = v.net_name(me.comp)
            for q in [q for q in v.pin.values() if q.comp == me.comp and q is not me and q is not other]:
                way = v.path(me, q)
                if not way:
                    continue
                seen.add(ref)
                runs = _runs(way[1], me.xy) or _runs(way[1][::-1], me.xy)
                mate, far = whose.get(id(q), (None, None))
                if mate and mate != ref and (key := frozenset((ref, mate))) not in told and _level(me, other, q, far):
                    told.add(key)
                    findings.append(_find(me.xy, f"{ref} and {mate} stand side by side, but {net} joins opposite ends of them, so its wire "
                                                 f"doubles back; shift or turn one of them", ref=ref, net=net))
                for r0, r1, r2 in zip(runs, runs[1:], runs[2:], strict=False):
                    u, w = _unit(*r0), _unit(*r2)
                    if KINK_MM[0] <= _unit(*r1)[2] <= KINK_MM[1] and u[0] * w[0] + u[1] * w[1] > .99 and \
                            not any(net == n and abs(r1[0][0] - x) + abs(r1[0][1] - y) < 5 for n, x, y in jogs) and \
                            not _staggered(v, me.comp, r1) and frozenset(map(CS._key, r1)) not in fans:
                        jogs.append((net, *r1[0]))
                        findings.append(_find(r1[0], f"the wire of {net} at {ref} has a kink of {_unit(*r1)[2]:.2f} mm; line the parts up", ref=ref, net=net))
    return verdict(seen, findings)


def check(sch_path, spec) -> dict:
    """Every rule of this file on one sheet. A rule that cannot be judged says so; it is never a pass."""
    try:
        v = View(sch_path, spec)
    except Exception as e:                                               # noqa: BLE001 - any unreadable file
        return {k: {"checked": False, "why": f"cannot read the sheet: {type(e).__name__}: {e}"[:200]} for k in RULES}
    undrawn = [f"{r}.{p}" for (r, p), n in sorted(v.n.net_of.items()) if r not in v.missing and (r, p) not in v.pin and len(v.n.nets[n]) > 1]
    gone = ([f"{', '.join(v.missing[:6])} {'and more ' if len(v.missing) > 6 else ''}not on this sheet"] if v.missing else []) + \
        ([f"pins {', '.join(undrawn[:6])} not on this sheet"] if undrawn else []) + \
        ([f"{v.child_sheets} child sheet(s) not read"] if v.child_sheets else [])
    out = {}
    for k, fn in zip(RULES, (protection, crystal, symbols, input_filter, wires), strict=True):
        try:
            out[k] = fn(v)
        except Exception as e:                                           # noqa: BLE001 - one rule must not hide the rest
            out[k] = {"checked": False, "why": f"checker error: {type(e).__name__}: {e}"[:200]}
        if gone and not out[k].get("findings"):                          # what is not here may be what breaks the rule
            out[k] = {"checked": False, "why": out[k].get("why") or "; ".join(gone)}
    return out


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    rows = {}
    for a in argv[1:]:
        name, _, pair = a.partition("=")
        sch, _, spec = pair.rpartition(":")
        rows[name] = check(sch, json.loads(Path(spec).read_text()))
    Path(argv[0]).write_text(json.dumps(rows, indent=1) + "\n")
    print(f"{'rule':12}{'applies':>8}{'fail':>6}{'unchecked':>11}{'findings':>10}   of {len(rows)} sheets")
    for k in RULES:
        rs = [r[k] for r in rows.values()]
        ap = [r for r in rs if r["checked"] and r["applicable"]]
        print(f"{k:12}{len(ap):8}{sum(not r['ok'] for r in ap):6}{sum(not r['checked'] for r in rs):11}{sum(len(r['findings']) for r in ap):10}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
