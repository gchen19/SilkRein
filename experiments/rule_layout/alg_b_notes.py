"""Owner rules O4 and O8: short notes beside the parts and titled outlines round the functional groups, from the spec only.

    notes(d, spec, facts)      adds d.notes
    regions(d, spec)           adds d.regions, only when the spec names more than one subsystem (or isolation domain)

A note is written when, and only when, one of these holds:
  * a bypass capacitor's wire does not show which pin it serves: "C1: at U1 pin 4" when the spec says `decouples`, else
    "C1: bypass, U1 pin 4" from the netlist (the one supply pin on its net) or "C1: bypass, U1";
  * the part's `purpose` states a rule for the board or the part choice (a clause with "must be", "close to", "keep ...
    short", "required for ..."): that clause, with the part's name in front;
  * the part's `criticality` is "high".
The text is always the spec's own clause. Nothing is written that the spec or the netlist does not say.
"""
from __future__ import annotations

import re
import textwrap
from collections import defaultdict

from alg_b_pre import serves
from alg_b_rails import Scene, _owners, groups
from kit import CHAR_W, G, is_ground_net, snap

SHOWN, SHOWN_ALONE = 50.8, 101.6   # mm of wire along which a capacitor still visibly belongs to its pin; when one chip only is on it
REACH = 14.0                       # mm from the part to its note
_BOARD = re.compile(
    r"\bmust (?:be|sit|stay)\b|\bplaced? .{0,25}\b(?:close|near|next|within)\b|\bclose to\b|\bwithin \d+(?:\.\d+)? ?mm\b|\bstar (?:ground|point)\b"
    r"|\bisolat(?:ed|ion)\b|\bcreepage\b|\bclearance\b|\bkelvin\b|\bguard ring\b|\bkeep\b.{0,30}\b(?:short|away|apart|clear|close)\b"
    r"|\blength.match|\bsymmetric pair\b|\brequired for\b|\bmandatory for\b", re.IGNORECASE)
_SHEET = re.compile(r"\bdrawn\b|\blabel|\bmotif\b|\bfixture\b|\bhandled\b|\bdecoy\b|\bsheet\b|\bschematic\b|#\d|\bseed\b|\bnets?\b", re.IGNORECASE)


def clause(purpose):
    """The clause of a purpose text that states a board rule, in plain words; "" when there is none."""
    t = re.sub(r"\s+", " ", str(purpose or ""))
    t = re.sub(r" \([^()]*\)(?= [a-z])", "", t)                         # an aside in the middle: the clause goes on after it
    t = re.sub(r"(\b(?:required|mandatory) for\b[^,]*),\s+(?:which|that)\b[^.;]*", r"\1", t, flags=re.IGNORECASE)
    for c in re.split(r"[.;]\s|[.;]$|[()]|\s(?:--|\u2014|\u2013)\s", t):
        if not _BOARD.search(c) or _SHEET.search(c):
            continue
        c = re.sub(r"^[^:]{0,24}(?:critical|placement|note|layout|board)[^:]{0,24}:\s*", "", c.strip(), flags=re.IGNORECASE)
        c = re.sub(r"\s+=\s+", " ", c).strip(" ,:")
        c = re.sub(r"\bMUST\b", "must", c)
        if 6 <= len(c) <= 70:
            return c[0].lower() + c[1:] if c[0].isupper() and not c[1:2].isupper() else c
    return ""


def _span(refs):
    """C1 C2 C3 -> "C1-C3"; anything else is listed."""
    m = [re.fullmatch(r"([A-Za-z]+)(\d+)", r) for r in refs]
    if len(refs) > 2 and all(m) and len({q[1] for q in m}) == 1:
        v = sorted(int(q[2]) for q in m)
        if v == list(range(v[0], v[-1] + 1)):
            return f"{m[0][1]}{v[0]}-{m[0][1]}{v[-1]}"
    rest = [r for r in refs if not re.fullmatch(r"[A-Za-z]+\d+", r)]
    if len(refs) > 3 and rest and len(refs) - len(rest) > 2:          # C1-C4, Cbulk
        return ", ".join([_span([r for r in refs if r not in rest]), *rest])
    return ", ".join(refs)


def _run_mm(d, net, a, b):
    """Shortest way along the drawn wires of `net` from a to b, mm; None when they are not joined."""
    segs = [(p, q) for n, p, q in d.wires if n == net]
    pts = {p for s in segs for p in s} | {a, b}
    near = defaultdict(list)
    for p, q in segs:
        i = 0 if p[1] == q[1] else 1
        on = sorted(t for t in pts if abs(t[1 - i] - p[1 - i]) < 1e-3 and min(p[i], q[i]) - 1e-3 <= t[i] <= max(p[i], q[i]) + 1e-3)
        for t, u in zip(on, on[1:]):
            w = abs(t[0] - u[0]) + abs(t[1] - u[1])
            near[t].append((w, u))
            near[u].append((w, t))
    best, todo = {a: 0.0}, [a]
    while todo:
        p = min(todo, key=best.get)
        todo.remove(p)
        for w, q in near[p]:
            if best[p] + w < best.get(q, 1e9) - 1e-9:
                best[q] = best[p] + w
                todo.append(q)
    return best.get(b)


def _bypass(d, spec, facts):
    """{(text after the names): [caps]}: capacitors whose wire does not say which pin they serve."""
    raw = {str(p["ref"]): p for p in spec["parts"]}
    pins = {(q.ref, q.num): q for r in d.parts for q in d.pins(r)}
    chip = {r for r in d.parts if re.match(r"(U|IC)\d", r)}
    out, shown, rail = defaultdict(list), defaultdict(list), {}
    order = lambda r: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", r)]
    for c in sorted(d.parts, key=order):
        said = str(raw[c].get("decouples") or "")
        role = facts["parts"].get(c, {}).get("role")
        if not said and role not in ("bypass", "bulk", "pin_bypass"):
            continue
        ends = [q for q in d.pins(c) if q.net and not is_ground_net(q.net)]
        if not ends:
            continue
        me = ends[0]
        if (who := serves(d, spec, c, me.net)) and who not in chip:
            out[f"bypass, {who}"].append(c)
            continue
        on = [q for q in pins.values() if q.net == me.net and q.ref in chip]
        ref, _, pad = said.partition(".")
        mine = [q for q in on if q.ref == ref and (not pad or q.num == pad)] if said else on
        if not said and (sup := [q for q in mine if facts["pins"].get(f"{q.ref}.{q.num}", {}).get("role") == "supply_in"]):
            mine = sup
        if not mine:
            continue
        ways = {q: w for q in on if (w := _run_mm(d, me.net, me.at, q.at)) is not None}
        near = min(ways, key=ways.get) if ways else None
        limit = SHOWN if len({q.ref for q in ways}) > 1 else SHOWN_ALONE
        others = [q for q in ways if q.ref == mine[0].ref and q not in mine]
        if said:
            if near in mine and ways[near] <= limit and not others:
                continue
            out[f"at {ref} pin {pad}" if pad else f"at {ref}"].append(c)
            continue
        refs = sorted({q.ref for q in mine})
        if len(mine) > 1 and sum(1 for k in raw if facts["parts"].get(k, {}).get("role") in ("bypass", "bulk", "pin_bypass")
                                 and any(q.net == me.net for q in (d.pins(k) if k in d.parts else ()))) > 3:
            near = None                                               # a bank for several pins: the wire does not tell which
        if near is not None and ways[near] <= limit:
            shown[me.net, refs[0]].append(c)
            continue
        if role == "bulk" and len(refs) > 1 or len(refs) > 2:
            continue                                                  # a bulk capacitor on a shared rail serves the rail
        names = {q.name for q in mine} - {me.net, ""}                 # as the sheet prints them
        what = f"bypass, {refs[0]} pin {mine[0].num}" if len(mine) == 1 else f"bypass, {refs[0]} pins {', '.join(q.num for q in mine)}" \
            if len(refs) == 1 and len(mine) < 5 else f"bypass, {refs[0]} {names.pop()}" if len(refs) == 1 and len(names) == 1 else \
            f"bypass, {' and '.join(refs)}"
        out[what].append(c)
        rail[what] = (me.net, refs[0])
    for what, k in rail.items():                                      # the rest of the same row belongs to the same note
        out[what] = sorted(out[what] + shown.pop(k, []), key=order)
    return out


def _wrap(text, width):
    """Broken between words, never between "pin" and its number."""
    t = re.sub(r"\b(pins?) (?=\d)", "\\1\u00a0", text)
    return "\n".join(textwrap.wrap(t, width, break_long_words=False, break_on_hyphens=False)).replace("\u00a0", " ")


def _wraps(text):
    """The text on one line, and broken into two to four lines at narrower widths."""
    if "\n" in text:
        return [text]
    out = [text]
    for w in (34, 26, 20, 16):
        t = _wrap(text, w)
        if t not in out and t.count("\n") < 4:
            out.append(t)
    return out


def _gap(a, b):
    return max(a[0] - b[2], b[0] - a[2], 0.0) + max(a[1] - b[3], b[1] - a[3], 0.0)


def _put(d, sc, text, refs, tight=True, room=None, away=()):
    """Free place for a note near its parts: beside them, under them, over them; the nearest one that touches nothing, that is
    not closer to some other part, that no wire parts from its subject, and that does not make the sheet wider."""
    bs = [d.body(r) for r in refs]
    x0, y0, x1, y1 = own = _hull(bs)
    rest = [d.body(r) for r in d.parts if r not in refs]
    level = [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for _n, a, b in d.wires if a[1] == b[1]]
    upright = [(min(a[1], b[1]), max(a[1], b[1]), a[0]) for _n, a, b in d.wires if a[0] == b[0]]
    page = _hull([d.extent(), *sc.texts])
    best = None
    for t in _wraps(text):
        ls = t.split("\n")
        w, h = max(map(len, ls)) * CHAR_W, len(ls) * 2.1
        ni, nj = int((x1 - x0 + 2 * w) / G / 2) + 14, int((y1 - y0 + h) / G / 2) + 14
        for i in range(-ni, ni + 1):
            for j in range(-nj, nj + 1):
                x, y = snap((x0 + x1) / 2 - w / 2 + i * G), snap((y0 + y1) / 2 + j * G)
                bx = (x, y - h / 2, x + w, y + h / 2)
                gap = _gap(bx, own)
                if gap > (REACH if tight else 3 * REACH):
                    continue
                cost = gap + .12 * abs((bx[0] + bx[2]) / 2 - (x0 + x1) / 2) + (2 if bx[3] <= y0 else 0) + 2.5 * (len(ls) - 1)
                cost += .12 * sum(max(0, q) for q in (page[0] - bx[0], page[1] - bx[1], bx[2] - page[2], bx[3] - page[3]))
                if room:                                              # inside the outline its group will get
                    cost += max(room[0] - bx[0], bx[2] - room[2], 0) + max(room[1] - bx[1], bx[3] - room[3], 0)
                if best and cost >= best[0]:
                    continue
                if any(bx[0] < o[2] + 4 and o[0] < bx[2] + 4 and bx[1] < o[3] + 4 and o[1] < bx[3] + 4 for o in away):
                    continue
                if room and tight and w < room[2] - room[0] + 4 and (bx[0] < room[0] - 2 or bx[2] > room[2] + 2):
                    continue
                cost += 5 * any(_gap(bx, o) < 1.3 * gap + .5 for o in rest)
                cx, cy = min(max((x0 + x1) / 2, bx[0]), bx[2]), min(max((y0 + y1) / 2, bx[1]), bx[3])
                lo, hi = sorted((cy, (y0 + y1) / 2))
                cost += 4 * any(a < cx < b and lo < v < hi and not y0 < v < y1 for a, b, v in level)
                lo, hi = sorted((cx, (x0 + x1) / 2))
                cost += 4 * any(a < cy < b and lo < v < hi and not x0 < v < x1 for a, b, v in upright)
                if (best is None or cost < best[0] - 1e-6) and sc.clear(bx, .7):
                    best = (cost, t, (x, y))
    if best:
        d.note(*best[1:])
        return True
    return False if not tight else _put(d, sc, text, refs, False, room, away)


def _each(d, sc, lines):
    """One short note per capacitor, all at the same place relative to their capacitor; False when there is no such place."""
    items = [(t, d.body(c[0])) for t, c in lines]
    best = None
    for dy in range(-12, 13):
        for dx in range(-9, 6):
            at = [(t, (snap(b[0] + dx * G), snap((b[1] + b[3]) / 2 + dy * G))) for t, b in items]
            cost = abs(dy) + .3 * abs(dx) + (4 if dy < 0 else 0)
            if best and cost >= best[0]:
                continue
            bxs = [d.note_box(t, p) for t, p in at]
            if any(a[2] > b[0] - 1 for a, b in zip(bxs, bxs[1:])) or not all(sc.clear(b, .5) for b in bxs):
                continue
            best = (cost, at)
    for t, p in best[1] if best else ():
        d.note(t, p)
    return bool(best)


def _same_job(d, spec, ref):
    """Parts that do the job of `ref` on another line: same kind of name, value and purpose, the numbers and brackets apart."""
    raw = {str(p["ref"]): p for p in spec["parts"] if str(p["ref"]) in d.parts}
    norm = lambda p: re.sub(r"\W+", " ", re.sub(r"\d+", "#", re.sub(r"\([^)]*\)", "", str(p.get("purpose") or "")))).strip().lower()
    letters = lambda r: re.match(r"[A-Za-z]*", r)[0]
    me = raw[ref]
    return [r for r, p in raw.items() if r == ref or letters(r) == letters(ref) and p.get("value") == me.get("value") and
            p.get("symbol") == me.get("symbol") and norm(p) == norm(me) and norm(me)]


_RETURN = re.compile(r"\b(?:the\s+)?(\w+)\s*(?:\([^)]*\)\s*)?(?:bypass|decoupling|input|output)\s+cap(?:acitor)?s?\s+(returns? to [^.;]*?|must [^.;]*?|goes? to [^.;]*?)"
                     r"(?=,\s*not\b|[.;]|$)", re.IGNORECASE)


def _from_comment(d, spec):
    """[(clause, [capacitor])] from the spec's own `_comment`: "the VIN bypass cap returns to analog ground". Only when the net it
    names carries exactly one capacitor to ground."""
    out = []
    for m in _RETURN.finditer(re.sub(r"\s+", " ", str(spec.get("_comment") or ""))):
        net = next((n for n in spec["nets"] if n["name"].upper() == m[1].upper()), None)
        if net is None or len(m[2]) > 60:
            continue
        caps = [r for r, _p in net["nodes"] if re.match(r"C\w*$", r) and r in d.parts and any(is_ground_net(q.net or "") for q in d.pins(r))]
        if len(caps) == 1:
            t = re.sub(r"\b([A-Z]{4,})\b", lambda q: q[1].lower(), m[2]).strip()
            t = re.sub(r"^returns? to ", "route the return to ", t, flags=re.IGNORECASE)          # said as what to do: the sheet shows one ground
            out.append((re.sub(r",(?=\S)", ", ", t), caps))
    return out


def memos(d, spec):
    """{ref: wrapped rule} for the parts whose rule is about them alone: the layout keeps room for it under the part's value."""
    out = {}
    for p in spec["parts"]:
        r = str(p["ref"])
        if r in d.parts and (c := clause(p.get("purpose"))) and len(_same_job(d, spec, r)) == 1:
            out[r] = _wrap(f"{r}: {c}", 20)
    return out


def raw_purpose(spec, ref):
    return next((p.get("purpose") for p in spec["parts"] if str(p["ref"]) == ref), "")


def _num(r):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", r)]


def notes(d, spec, facts):
    todo = []                                                         # (text, refs it is about)
    by = defaultdict(list)
    for what, caps in _bypass(d, spec, facts).items():
        by[what.split(" pin ")[0]].append((what, caps))
    for grp in by.values():
        lines = [(f"{_span(caps)}: {what}", caps) for what, caps in grp]
        if len(lines) > 1 and all(len(c) == 1 for _t, c in lines) and _each(d, Scene(d), [
                (f"{c[0]}: bypass\n{what.removeprefix('at ').removeprefix('bypass, ')}", c) for what, c in grp]):
            continue
        todo.append(("\n".join(t for t, _c in lines), [c for _t, cs in lines for c in cs]))
    todo += [(f"{c[0]}: {t}", c) for t, c in _from_comment(d, spec)]
    told = set()
    for p in spec["parts"]:
        r = str(p["ref"])
        if r not in d.parts or r in told:
            continue
        if c := clause(p.get("purpose")):
            all_of = _same_job(d, spec, r)
            told |= {q for q in all_of if clause(raw_purpose(spec, q)) in ("", c)}
            all_of = sorted((q for q in all_of if q in told), key=_num)
            todo.append((f"{_span(all_of)}: {c}", all_of))
        elif p.get("criticality") == "high":
            todo.append((f"{r}: placement critical", [r]))
    done = {re.match(r"[^:]*", t)[0] for t, _at in d.notes}            # placed with its part already
    todo = [(t, rs) for t, rs in todo if re.match(r"[^:]*", t)[0] not in done or "bypass" in t]
    left = []
    group = groups(spec)
    hull = {}
    for g in {v for v in group.values() if v}:
        hull[g] = _hull([d.body(r) for r in d.parts if group.get(r) == g] +
                        [d.text_box(s, x, y, j) for r in d.parts if group.get(r) == g for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r))])
    for text, refs in todo:
        g = group.get(refs[0])
        if not _put(d, Scene(d), text, refs, True, hull.get(g), [h for k, h in sorted(hull.items()) if k != g]):
            left.append(text)
    return left


# ------------------------------------------------------------------------------------------------ outlines
def _sections(spec):
    """[{title: refs}] of what is to be outlined: isolation domains when declared, and subsystems when there are several."""
    sub = defaultdict(set)
    for r, g in groups(spec).items():
        if g:
            sub[g].add(r)
    out = [sub] if len(sub) > 1 else []
    iso = defaultdict(set)
    tag = {n["name"]: str(n["isolation_domain"]) for n in spec["nets"] if n.get("isolation_domain")}
    on = defaultdict(set)
    for n in spec["nets"]:
        for r, _p in n["nodes"]:
            if n["name"] in tag:
                on[str(r)].add(tag[n["name"]])
    for p in spec["parts"]:
        r = str(p["ref"])
        if p.get("isolation_domain"):
            iso[str(p["isolation_domain"])].add(r)
        elif len(on[r]) == 1 and not p.get("isolation_rating"):
            iso[next(iter(on[r]))].add(r)
    if len(iso) > 1 and sorted(map(sorted, iso.values())) != sorted(map(sorted, sub.values())):
        out.append(iso)
    return out


def _hull(bs):
    return [min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)]


def regions(d, spec):
    """One dashed, titled outline per group of two or more parts. An outline holds its own parts and texts, no other part,
    and its sides keep off every text, glyph and parallel wire. Groups that would overlap are reported, not outlined."""
    failed = []
    for secs in _sections(spec):
        own, _find = _owners(d, {r: g for g, rs in secs.items() for r in rs})
        cap = {r: [d.body(r)] + [d.text_box(s, x, y, j) for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r))] for r in d.parts}
        items = defaultdict(list)
        for g, rs in secs.items():
            for r in rs:
                items[g] += cap[r]
        for gl, g in own.items():
            if g in items:
                items[g] += d.glyph_boxes(*gl)
        for t, at in d.notes:
            g = next((g for g, rs in secs.items() if re.match(r"[A-Za-z]+\w*", t)[0].split("-")[0] in rs), None)
            if g:
                items[g].append(d.note_box(t, at))
        soft = [b for bs in items.values() for b in bs] + [d.label_box(*q) for q in d.labels]
        soft += [d.label_box(d.bus_name(ms), at, sd) for ms, _p, at, sd in d.buses]
        done = {}
        for g in sorted(items, key=lambda g: -len(items[g])):
            if len(secs[g]) < 2:
                continue
            for keep in (items[g], [b for r in secs[g] for b in cap[r]], [d.body(r) for r in secs[g]]):
                core = _hull(keep)
                others = [b for h, rs in secs.items() if h != g for r in rs for b in cap[r]] + [q for h, q in done.items()]
                box = _grow(d, core, others, soft, len(g) * CHAR_W * 1.45)
                if box:
                    break
            if box:
                done[g] = box
                d.region(re.sub(r"[_\s]+", " ", g).upper(), box)
            else:
                failed.append(g)
    _level(d)
    return failed


def _level(d):
    """Outlines that stand side by side get one top and one bottom line, where the added strip is empty."""
    for k in (1, 3):
        for i, (t, b) in enumerate(d.regions):
            mates = [o for j, (_t, o) in enumerate(d.regions) if j != i and (o[2] <= b[0] or b[2] <= o[0]) and abs(o[k] - b[k]) < 20 * G
                     and min(o[3], b[3]) - max(o[1], b[1]) > .5 * min(o[3] - o[1], b[3] - b[1])]
            if not mates:
                continue
            v = min([b[1], *[o[1] for o in mates]]) if k == 1 else max([b[3], *[o[3] for o in mates]])
            if v == b[k]:
                continue
            strip = (b[0] - 1, v - 1, b[2] + 1, b[1] - .1) if k == 1 else (b[0] - 1, b[3] + .1, b[2] + 1, v + 1)
            hit = lambda o, s=strip: s[0] < o[2] and o[0] < s[2] and s[1] < o[3] and o[1] < s[3]
            if Scene(d).clear(strip) and not any(hit(o) for j, (_t, o) in enumerate(d.regions) if j != i):
                d.regions[i] = (t, tuple(v if q == k else w for q, w in enumerate(b)))


def _grow(d, core, others, soft, wide=0.0):
    x0, y0, x1, y1 = core
    hit = lambda a, b: a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
    if any(hit(core, o) for o in others):
        return None
    lines = [(a, b) for _n, a, b in d.wires] + [s for _m, pts, *_ in d.buses for s in zip(pts, pts[1:])]

    def side(k, near, far):
        """First clean place for one side, outwards from the core. `near`, `far`: span of that side."""
        sg = -1 if k in (0, 1) else 1
        first = 2 if k != 1 else 4                                    # the title stands under the top side
        for step in range(first, first + 9):
            v = snap(core[k] + sg * step * G)
            if k == 1 and any(hit((out[0] or x0, v, (out[0] or x0) + 2.6 + wide, v + 3.6), b) for b in soft):
                continue
            strip = (v - .5, near, v + .5, far) if k in (0, 2) else (near, v - .5, far, v + .5)
            if any(hit(strip, b) for b in soft) or any(hit(strip, b) for b in others):
                continue
            i = 0 if k in (0, 2) else 1
            if any(abs(a[i] - v) < 1.0 and abs(b[i] - v) < 1.0 and max(min(a[1 - i], b[1 - i]), near) < min(max(a[1 - i], b[1 - i]), far) for a, b in lines):
                continue
            return v
        return None
    out = [side(0, y0, y1)]
    out += [side(1, x0, x1), side(2, y0, y1), side(3, x0, x1)]
    if None in out:
        # a neighbour is close: go as far as the middle of the gap
        for k in range(4):
            if out[k] is None:
                sg = -1 if k in (0, 1) else 1
                out[k] = snap(core[k] + sg * G * (1 if k != 1 else 3))
    out[2] = max(out[2], snap(out[0] + 2.6 + wide))                   # room for the title
    box = tuple(out)
    return None if any(hit(box, o) for o in others) else box
