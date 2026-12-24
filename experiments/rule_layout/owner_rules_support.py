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
from owner_rules import CS, View, _find, verdict
from silkrein.schematic.authoring.sch.power_symbols import STOCK_POWER_NAMES

RULES = ("protection", "crystal", "symbols", "filter", "wires")
KINK_MM = (0.3, 2.0)          # OURS: a sideways step of this size in a wire that goes on in the same direction is a kink; less is rounding
_STOCK = {n.upper() for n in STOCK_POWER_NAMES}
# parts whose whole purpose is to clamp a line; matched on value, symbol and purpose
_CLAMP = re.compile(r"\bESD|USBLC|\bTVS|SRV05|SP05\d\d|PRTR5|TPD\dE|TPD\dS|IP4\d{3}|RCLAMP|PESD|SMF\d|SM[ABC]J\d|\bsurge", re.IGNORECASE)


def _wired(v: View, here, there):
    """Do these two sets of drawn pins share a wired piece?"""
    return bool({q.comp for q in here} & {q.comp for q in there})


def _pins_of(v: View, ref, net):
    return [q for (r, p), q in v.pin.items() if r == ref and v.n.net_of.get((r, p)) == net]


def _signals(v: View, ref):
    """The nets of a part that are neither ground nor a supply."""
    return sorted({n for n in v.n.pads[ref].values() if n and not is_ground_net(n) and not v.is_rail(n)})


def protection(v: View):
    """A clamp array hangs on a wire with the connector whose lines it protects. A single clamp may instead sit at the pin it
    protects (OURS): the owner named the array only."""
    findings, un, seen = [], [], []
    for ref in sorted(v.n.parts):
        part = v.n.parts[ref]
        if v.n.kind(ref) == "J" or not _CLAMP.search(f"{part.get('value')} {v.n.lib[ref]} {part.get('purpose') or ''}"):
            continue
        loose = []
        for net in _signals(v, ref):
            cons = sorted({r for r, _p in v.n.nets[net] if v.n.kind(r) == "J"})
            if not cons:
                continue
            mine = _pins_of(v, ref, net)
            goal = [q for r in cons for q in _pins_of(v, r, net)]
            if ref in v.n.two:
                goal += [q for r, _p in v.n.nets[net] if r != ref and v.active(r) for q in _pins_of(v, r, net)]
            if not mine or not goal:
                un.append(f"{ref} or its connector is not on this sheet")
                continue
            seen.append(ref)
            if not _wired(v, mine, goal):
                loose.append((net, cons, mine[0]))
        if loose:
            cons = "/".join(sorted({c for _n, cs, _q in loose for c in cs}))
            findings.append(_find(loose[0][2].xy, f"{ref} protects {cons} but no wire joins them on {', '.join(n for n, *_ in loose)}", ref=ref))
    return verdict(seen or un, findings, un, parts=sorted(set(seen)))


def crystal(v: View):
    """A crystal is wired to its chip, straight or through its series resistor. The distance is reported, not judged: the
    owner asked for nearness without a number."""
    findings, un, far = [], [], {}
    crystals = [r for r in sorted(v.n.parts) if v.n.kind(r) == "Y"]
    for ref in crystals:
        loose = []
        for net in _signals(v, ref):
            mine = _pins_of(v, ref, net)
            goal = [(r, q) for r, _p in v.n.nets[net] if v.active(r) and v.n.kind(r) != "Y" for q in _pins_of(v, r, net)]
            hop = [(r, o) for r, o in v.n.hang(net, ("R",)) if any(v.active(x) for x, _p in v.n.nets[o]) and not v.is_rail(o)]
            if not mine:
                un.append(f"{ref} is not on this sheet")
            elif goal:
                if not _wired(v, mine, [q for _r, q in goal]):
                    loose.append((net, goal[0][0], mine[0]))
                else:
                    ways = [w[0] for q in mine for _r, g in goal if (w := v.path(q, g))]
                    far[ref] = round(max(far.get(ref, 0), min(ways)), 1) if ways else far.get(ref)
            elif len(hop) == 1:                                          # the resistor in series; one across the crystal reaches no chip
                r, o = hop[0]
                chip = [q for x, _p in v.n.nets[o] if v.active(x) for q in _pins_of(v, x, o)]
                if not _wired(v, mine, _pins_of(v, r, net)) or not _wired(v, _pins_of(v, r, o), chip):
                    loose.append((net, r, mine[0]))
        if loose:
            findings.append(_find(loose[0][2].xy, f"{ref} is joined to {'/'.join(sorted({o for _n, o, _q in loose}))} by name only, on "
                                                  f"{', '.join(n for n, *_ in loose)}", ref=ref))
    return verdict(crystals, findings, un, wire_to_chip_mm=far)


def _made_by_an_output(v: View, net):
    """A supply or ground made by a chip's plain output (rail splitter, reference): a symbol with a flag there is a KiCad error."""
    types = {v.n.sym[r][p][1] for r, p in v.n.nets.get(net, ()) if v.n.kind(r) == "IC" and p in v.n.sym[r]}
    return "output" in types and "power_out" not in types


def symbols(v: View):
    """Ground is a symbol, and so is a supply that KiCad has a symbol for. `made_by_an_output` lists the nets left out on purpose."""
    glyph = {(c, g.name) for g, c in v.sh.glyphs}
    texts, where, on, spared = Counter(), {}, {}, set()
    for o, c in v.sh.labels:
        name = (o.name or "").rsplit("/", 1)[-1]
        if (c, name) in glyph or not (is_ground_net(name) or (rail_sign(name) is not None and name.upper() in _STOCK)):
            continue
        if _made_by_an_output(v, name):
            spared.add(name)
            continue
        texts[name] += 1
        where.setdefault(name, o.anchor)
        on.setdefault(name, set()).update(r for (r, _p), q in v.pin.items() if q.comp == c)
    findings = [_find(where[n], f"{n} is written as text {texts[n]} time(s) instead of a {'ground' if is_ground_net(n) else 'supply'} symbol, "
                                f"at {', '.join(sorted(on[n])) or 'no part'}", net=n) for n in sorted(texts)]
    return verdict(any(is_ground_net(n) or v.is_rail(n) for n in v.n.nets), findings, made_by_an_output=sorted(spared))


def input_filter(v: View):
    """The resistor of an RC filter at a connector is wired to that connector."""
    findings, un, seen = [], [], []
    for r, ends in sorted(v.n.two.items()):
        if v.n.kind(r) != "R" or not all(ends) or any(v.is_rail(n) for n in ends):
            continue
        for near, far in (ends, ends[::-1]):
            cons = sorted({x for x, _p in v.n.nets[near] if v.n.kind(x) == "J"})
            held = any(is_ground_net(o) for _c, o in v.n.hang(far, ("C",)))
            read = any(v.n.kind(x) == "IC" for x, _p in v.n.nets[far])
            if not cons or not held or not read or any(v.n.kind(x) in ("IC", "Q") for x, _p in v.n.nets[near]):
                continue
            mine, goal = _pins_of(v, r, near), [q for c in cons for q in _pins_of(v, c, near)]
            if not mine or not goal:
                un.append(f"{r} or its connector is not on this sheet")
                continue
            seen.append(r)
            if not _wired(v, mine, goal):
                findings.append(_find(mine[0].xy, f"{r} filters {near} from {'/'.join(cons)} but no wire joins them", ref=r, net=near))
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
    return aside > .1 and min(span, max(along)) - max(0, min(along)) > min(span, span2) / 2


def wires(v: View):
    """No wire joins the opposite ends of two parts that stand side by side, and none has a tiny sideways step."""
    findings, seen, told = [], set(), set()
    ends = {}
    for ref in v.n.two:
        pads = v.n._two_pads(ref)
        if v.n.kind(ref) in ("R", "C", "L", "FB") and all((ref, p) in v.pin for p in pads):
            ends[ref] = [v.pin[(ref, p)] for p in pads]
    whose = {id(q): (ref, two[1 - i]) for ref, two in ends.items() for i, q in enumerate(two)}
    for ref, (a, b) in sorted(ends.items()):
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
                    if KINK_MM[0] <= _unit(*r1)[2] <= KINK_MM[1] and u[0] * w[0] + u[1] * w[1] > .99 and (key := frozenset(map(CS._key, r1))) not in told:
                        told.add(key)
                        findings.append(_find(r1[0], f"the wire of {net} at {ref} has a kink of {_unit(*r1)[2]:.2f} mm; line the parts up", ref=ref, net=net))
    return verdict(seen, findings)


def check(sch_path, spec) -> dict:
    """Every rule of this file on one sheet. A rule that cannot be judged says so; it is never a pass."""
    try:
        v = View(sch_path, spec)
    except Exception as e:                                               # noqa: BLE001 - any unreadable file
        return {k: {"checked": False, "why": f"cannot read the sheet: {type(e).__name__}: {e}"[:200]} for k in RULES}
    out = {}
    for k, fn in zip(RULES, (protection, crystal, symbols, input_filter, wires), strict=True):
        try:
            out[k] = fn(v)
        except Exception as e:                                           # noqa: BLE001 - one rule must not hide the rest
            out[k] = {"checked": False, "why": f"checker error: {type(e).__name__}: {e}"[:200]}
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
