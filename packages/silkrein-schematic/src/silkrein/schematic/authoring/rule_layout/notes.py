"""Notes (O4, O8): what each capacitor serves, and the board rules the spec states."""

from __future__ import annotations

import itertools
import re
import textwrap
from collections import defaultdict

from ..sch.text_layout import wrapped
from .grid import G, drawn_width, snap
from .known_caps import known_part, makers, users
from .legend import WIDTH
from .rails import groups
from .regions import _hull
from .scene import Scene
from .values import CHIPS, letter

SHOWN = 50.8
SHOWN_ALONE = 101.6
REACH = 14.0


# words of a rule about the board
_BOARD = re.compile(
    r"\bmust (?:be|sit|stay)\b|\bplaced? .{0,25}\b(?:close|near|next|within)\b|\bclose to\b"
    r"|\bwithin \d+(?:\.\d+)? ?mm\b|\bstar (?:ground|point)\b|\bisolat(?:ed|ion)\b|\bcreepage\b"
    r"|\bclearance\b|\bkelvin\b|\bguard ring\b|\blength.match|\bsymmetric pair\b"
    r"|\bkeep\b.{0,30}\b(?:short|away|apart|clear|close)\b|\b(?:required|mandatory) for\b",
    re.IGNORECASE,
)
# words of a remark about the drawing or the test it comes from
_SHEET = re.compile(
    r"\bdrawn\b|\blabel|\bmotif\b|\bfixture\b|\bhandled\b|\bdecoy\b|\bsheet\b|\bschematic\b"
    r"|#\d|\bseed\b|\bnets?\b",
    re.IGNORECASE,
)
_HEAD = re.compile(
    r"^[^:]{0,24}(?:critical|placement|note|layout|board)[^:]{0,24}:\s*", re.IGNORECASE
)
_ASIDE = re.compile(
    r"(\b(?:required|mandatory) for\b[^,]*),\s+(?:which|that)\b[^.;]*", re.IGNORECASE
)


def clause(purpose):
    """The clause of a purpose text that states a board rule, in plain words; empty when there
    is none."""
    t = re.sub(r"\s+", " ", str(purpose or ""))
    t = re.sub(r" \([^()]*\)(?= [a-z])", "", t)  # an aside in the middle: the clause goes on
    t = _ASIDE.sub(r"\1", t)
    for part in re.split(r"[.;]\s|[.;]$|[()]|\s(?:--|\u2014|\u2013)\s", t):
        if not _BOARD.search(part) or _SHEET.search(part):
            continue
        c = re.sub(r"\s+=\s+", " ", _HEAD.sub("", part.strip())).strip(" ,:")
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
    if len(refs) > 3 and rest and len(refs) - len(rest) > 2:  # C1-C4, Cbulk
        return ", ".join([_span([r for r in refs if r not in rest]), *rest])
    return ", ".join(refs)


_SERVES = re.compile(r"(\S+(?:, \S+)*): (?:at|bypass) ")


def served_in(texts):
    """The capacitors that the notes of :func:`_bypass` among these texts put at a pin or a part:
    ``C4, C5: at U2 pin 6``."""
    out = set()
    for text in texts:
        for names in _SERVES.findall(" ".join(text.split())):  # it may be broken anywhere
            for name in names.split(", "):
                m = re.fullmatch(r"([A-Za-z]+)(\d+)-\1(\d+)", name)
                out |= {f"{m[1]}{k}" for k in range(int(m[2]), int(m[3]) + 1)} if m else {name}
    return out


def _run_mm(d, net, a, b):
    """Shortest way along the drawn wires of `net` from a to b, mm; None when they are not
    joined."""
    segs = [(p, q) for n, p, q in d.wires if n == net]
    pts = {p for s in segs for p in s} | {a, b}
    near = defaultdict(list)
    for p, q in segs:
        i = 0 if p[1] == q[1] else 1
        on = sorted(
            t
            for t in pts
            if abs(t[1 - i] - p[1 - i]) < 1e-3
            and min(p[i], q[i]) - 1e-3 <= t[i] <= max(p[i], q[i]) + 1e-3
        )
        for t, u in itertools.pairwise(on):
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


def _bank(d, raw, reading, net):
    """How many capacitors of the spec with a role stand on the net."""
    on = {q.ref for r in d.parts for q in d.pins(r) if q.net == net}
    return sum(1 for k in raw if k in on and reading.capacitor_role(k))


def _served(ref, mine, net):
    """The pins of a note, by number, or by the name the sheet prints at them."""
    names = {q.name for q in mine} - {net, ""}
    if len(mine) == 1:
        return f"{ref} pin {mine[0].num}"
    if len(mine) < 5:
        return f"{ref} pins {', '.join(q.num for q in mine)}"
    return f"{ref} {names.pop()}" if len(names) == 1 else ref


def _near_chips(d, pin):
    """``(way in mm, chip)`` of the chips that a wire from the pin reaches, and so near that a
    reader sees it, the nearest first."""
    on = [q for r in d.parts if d.kinds.get(r) in CHIPS for q in d.pins(r) if q.net == pin.net]
    ways = {q: w for q in on if (w := _run_mm(d, pin.net, pin.at, q.at)) is not None}
    limit = SHOWN if len({q.ref for q in ways}) > 1 else SHOWN_ALONE
    return sorted((w, q.ref) for q, w in ways.items() if w <= limit)


def wire_shows(d, pin, refs):
    """Is the pin of a capacitor wired to a chip of ``refs``, and so near that a reader sees it?"""
    return any(r in refs for _w, r in _near_chips(d, pin))


def wire_leads_to(d, pin, ref):
    """Is ``ref`` the first chip that a reader finds on the wire of a capacitor?"""
    return [r for _w, r in _near_chips(d, pin)][:1] == [ref]


def _bypass(d, spec, reading):
    """{(text after the names): [caps]}: capacitors whose wire does not say which pin they serve.
    The text names a chip only where that is known (:mod:`.known_caps`), else the rail."""
    raw = {str(p["ref"]): p for p in spec["parts"]}
    pins = {(q.ref, q.num): q for r in d.parts for q in d.pins(r)}
    chip = {r for r in d.parts if d.kinds.get(r) in CHIPS}
    out, shown, rail = defaultdict(list), defaultdict(list), {}
    for c in sorted(d.parts, key=_num):
        said = str(raw[c].get("decouples") or "")
        role = reading.capacitor_role(c)
        ends = [q for q in d.pins(c) if q.net and not d.is_ground(q.net)]
        if not ends or not (said or role):
            continue
        me = ends[0]
        on = [q for q in pins.values() if q.net == me.net and q.ref in chip]
        ways = {q: w for q in on if (w := _run_mm(d, me.net, me.at, q.at)) is not None}
        near = min(ways, key=ways.get) if ways else None
        limit = SHOWN if len({q.ref for q in ways}) > 1 else SHOWN_ALONE
        if said:
            ref, _, pad = said.partition(".")
            mine = [q for q in on if q.ref == ref and (not pad or q.num == pad)]
            others = [q for q in ways if mine and q.ref == ref and q not in mine]
            if mine and not (near in mine and ways[near] <= limit and not others):
                out[f"at {ref} pin {pad}" if pad else f"at {ref}"].append(c)
            continue
        who = known_part(d, spec, reading, c, me.net)
        if who and who not in chip:
            out[f"bypass, {who}"].append(c)
            continue
        made = makers(d, reading, me.net)
        if who in made:  # the output capacitor of a regulator
            if not any(q.ref == who for q in ways):
                out[f"{me.net}, output of {who}"].append(c)
            continue
        fed = {who} if who else users(d, reading, c, me.net)
        mine = [q for q in on if q.ref in fed]
        mine = [q for q in mine if reading.role(q.ref, q.num) == "supply"] or mine
        if not mine or (role == "bulk" and not who):
            continue  # a bulk capacitor on a shared rail serves the rail
        if who and len(mine) > 1 and _bank(d, raw, reading, me.net) > 3:
            near = None  # a bank for several pins: the wire does not tell which
        if near in mine and ways[near] <= limit:
            shown[me.net, who].append(c)
            continue
        if not who and near and near.ref in made and ways[near] <= limit:
            continue  # it stands at the output of the chip that makes the rail
        what = f"bypass, {_served(who, mine, me.net) if who else me.net}"
        out[what].append(c)
        rail[what] = (me.net, who)
    for what, k in rail.items():  # the rest of the same row belongs to the same note
        out[what] = sorted(out[what] + shown.pop(k, []), key=_num)
    return out


def _wrap(text, width):
    """Broken between words, never between "pin" and its number."""
    t = re.sub(r"\b(pins?) (?=\d)", "\\1\u00a0", text)
    return "\n".join(
        textwrap.wrap(t, width, break_long_words=False, break_on_hyphens=False)
    ).replace("\u00a0", " ")


def _wraps(text):
    """The text on one line, and broken into two to four lines at narrower widths."""
    wide = max(map(len, text.split("\n"))) > WIDTH  # what an author wrote may be of any length
    out = ["\n".join(wrapped(text, WIDTH)) if wide else text]
    if "\n" in text:
        return out
    for w in (34, 26, 20, 16):
        t = _wrap(text, w)
        if t not in out and t.count("\n") < 4:
            out.append(t)
    return out


def _gap(a, b):
    return max(a[0] - b[2], b[0] - a[2], 0.0) + max(a[1] - b[3], b[1] - a[3], 0.0)


def _put(d, sc, text, refs, tight=True, room=None, away=()):
    """Free place for a note near its parts: beside them, under them, over them; the nearest one
    that touches nothing, that is not closer to some other part, that no wire parts from its
    subject, and that does not make the sheet wider."""
    bs = [d.body(r) for r in refs]
    x0, y0, x1, y1 = own = _hull(bs)
    rest = [d.body(r) for r in d.parts if r not in refs]
    level = [(min(a[0], b[0]), max(a[0], b[0]), a[1]) for _n, a, b in d.wires if a[1] == b[1]]
    upright = [(min(a[1], b[1]), max(a[1], b[1]), a[0]) for _n, a, b in d.wires if a[0] == b[0]]
    page = _hull([d.extent(), *sc.texts])
    best = None
    for t in _wraps(text):
        ls = t.split("\n")
        w, h = max(map(drawn_width, ls)), len(ls) * 2.1
        ni, nj = int((x1 - x0 + 2 * w) / G / 2) + 14, int((y1 - y0 + h) / G / 2) + 14
        for i in range(-ni, ni + 1):
            for j in range(-nj, nj + 1):
                x, y = snap((x0 + x1) / 2 - w / 2 + i * G), snap((y0 + y1) / 2 + j * G)
                bx = (x, y - h / 2, x + w, y + h / 2)
                gap = _gap(bx, own)
                if gap > (REACH if tight else 3 * REACH):
                    continue
                cost = (
                    gap
                    + 0.12 * abs((bx[0] + bx[2]) / 2 - (x0 + x1) / 2)
                    + (2 if bx[3] <= y0 else 0)
                    + 2.5 * (len(ls) - 1)
                )
                cost += 0.12 * sum(
                    max(0, q)
                    for q in (page[0] - bx[0], page[1] - bx[1], bx[2] - page[2], bx[3] - page[3])
                )
                if room:  # inside the outline its group will get
                    cost += max(room[0] - bx[0], bx[2] - room[2], 0) + max(
                        room[1] - bx[1], bx[3] - room[3], 0
                    )
                if best and cost >= best[0]:
                    continue
                if any(
                    bx[0] < o[2] + 4 and o[0] < bx[2] + 4 and bx[1] < o[3] + 4 and o[1] < bx[3] + 4
                    for o in away
                ):
                    continue
                if (
                    room
                    and tight
                    and w < room[2] - room[0] + 4
                    and (bx[0] < room[0] - 2 or bx[2] > room[2] + 2)
                ):
                    continue
                cost += 5 * any(_gap(bx, o) < 1.3 * gap + 0.5 for o in rest)
                cx, cy = (
                    min(max((x0 + x1) / 2, bx[0]), bx[2]),
                    min(max((y0 + y1) / 2, bx[1]), bx[3]),
                )
                lo, hi = sorted((cy, (y0 + y1) / 2))
                cost += 4 * any(a < cx < b and lo < v < hi and not y0 < v < y1 for a, b, v in level)
                lo, hi = sorted((cx, (x0 + x1) / 2))
                cost += 4 * any(
                    a < cy < b and lo < v < hi and not x0 < v < x1 for a, b, v in upright
                )
                if (best is None or cost < best[0] - 1e-6) and sc.clear(bx, 0.7):
                    best = (cost, t, (x, y))
    if best:
        d.note(*best[1:])
        return True
    return False if not tight else _put(d, sc, text, refs, False, room, away)


def _each(d, sc, lines):
    """One short note per capacitor, all at the same place relative to their capacitor; False
    when there is no such place."""
    items = [(t, d.body(c[0])) for t, c in lines]
    best = None
    for dy in range(-12, 13):
        for dx in range(-9, 6):
            at = [(t, (snap(b[0] + dx * G), snap((b[1] + b[3]) / 2 + dy * G))) for t, b in items]
            cost = abs(dy) + 0.3 * abs(dx) + (4 if dy < 0 else 0)
            if best and cost >= best[0]:
                continue
            bxs = [d.note_box(t, p) for t, p in at]
            if any(a[2] > b[0] - 1 for a, b in itertools.pairwise(bxs)) or not all(
                sc.clear(b, 0.5) for b in bxs
            ):
                continue
            best = (cost, at)
    for t, p in best[1] if best else ():
        d.note(t, p)
    return bool(best)


def _same_job(d, spec, ref):
    """Parts that do the job of `ref` on another line: same kind of name, value and purpose, the
    numbers and brackets apart. The gates of a package are always among them."""
    raw = {str(p["ref"]): p for p in spec["parts"] if str(p["ref"]) in d.parts}

    def norm(p):
        return (
            re.sub(
                r"\W+",
                " ",
                re.sub(r"\d+", "#", re.sub(r"\([^)]*\)", "", str(p.get("purpose") or ""))),
            )
            .strip()
            .lower()
        )

    def letters(r):
        return re.match(r"[A-Za-z]*", r)[0]

    me = raw[ref]
    return [
        r
        for r, p in raw.items()
        if r == ref
        or (
            letters(r) == letters(ref)
            and p.get("value") == me.get("value")
            and p.get("symbol") == me.get("symbol")
            and norm(p) == norm(me)
            and norm(me)
        )
    ]


_RETURN = re.compile(
    r"\b(?:the\s+)?(\w+)\s*(?:\([^)]*\)\s*)?(?:bypass|decoupling|input|output)\s+cap(?:acitor)?s?"
    r"\s+(returns? to [^.;]*?|must [^.;]*?|goes? to [^.;]*?)(?=,\s*not\b|[.;]|$)",
    re.IGNORECASE,
)


def _from_comment(d, spec):
    """[(clause, [capacitor])] from the spec's own `_comment`: "the VIN bypass cap returns to
    analog ground". Only when the net it names carries exactly one capacitor to ground."""
    out = []
    for m in _RETURN.finditer(re.sub(r"\s+", " ", str(spec.get("_comment") or ""))):
        net = next((n for n in spec["nets"] if n["name"].upper() == m[1].upper()), None)
        if net is None or len(m[2]) > 60:
            continue
        caps = [
            r
            for r, _p in net["nodes"]
            if letter(d.kinds.get(r)) == "C"
            and r in d.parts
            and any(d.is_ground(q.net or "") for q in d.pins(r))
        ]
        if len(caps) == 1:
            t = re.sub(r"\b([A-Z]{4,})\b", lambda q: q[1].lower(), m[2]).strip()
            t = re.sub(
                r"^returns? to ", "route the return to ", t, flags=re.IGNORECASE
            )  # said as what to do: the sheet shows one ground
            out.append((re.sub(r",(?=\S)", ", ", t), caps))
    return out


def memos(d, spec):
    """{ref: wrapped rule} for the parts whose rule is about them alone: the layout keeps room
    for it under the part's value."""
    out = {}
    for p in spec["parts"]:
        r = str(p["ref"])
        if r in d.parts and (c := clause(p.get("purpose"))) and len(_same_job(d, spec, r)) == 1:
            out[r] = _wrap(f"{r}: {c}", 20)
    return out


def raw_purpose(spec, ref):
    """The purpose text of a part as the spec has it."""
    return next((p.get("purpose") for p in spec["parts"] if str(p["ref"]) == ref), "")


def _num(r):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", r)]


def notes(d, spec, reading, said=()):
    """Write the notes, and what the author ``said`` of some parts, ``[(text, parts)]``. Returns
    the texts that found no room."""
    todo = []  # (text, refs it is about)
    by = defaultdict(list)
    for what, caps in _bypass(d, spec, reading).items():
        by[what.split(" pin ")[0]].append((what, caps))
    for grp in by.values():
        lines = [(f"{_span(caps)}: {what}", caps) for what, caps in grp]
        if (
            len(lines) > 1
            and all(len(c) == 1 for _t, c in lines)
            and _each(
                d,
                Scene(d),
                [
                    (f"{c[0]}: bypass\n{what.removeprefix('at ').removeprefix('bypass, ')}", c)
                    for what, c in grp
                ],
            )
        ):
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
            refs = list(dict.fromkeys(d.parts[q].ref for q in all_of))
            todo.append((f"{_span(refs)}: {c}", all_of))
        elif p.get("criticality") == "high":
            whole = [q for q in d.parts if d.parts[q].ref == d.parts[r].ref]
            told |= set(whole)
            todo.append((f"{d.parts[r].ref}: placement critical", whole))
    done = {re.match(r"[^:]*", t)[0] for t, _at in d.notes}  # placed with its part already
    todo = [(t, rs) for t, rs in todo if re.match(r"[^:]*", t)[0] not in done or "bypass" in t]
    return _placed(d, spec, [*said, *todo])


def _placed(d, spec, todo):
    """Put each text by its part or its block. Returns those that found no room."""
    left = []
    group = groups(spec)
    hull = {}
    for g in {v for v in group.values() if v}:
        hull[g] = _hull(
            [d.body(r) for r in d.parts if group.get(r) == g]
            + [
                d.text_box(s, x, y, j)
                for r in d.parts
                if group.get(r) == g
                for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)
            ]
        )
    for text, refs in todo:
        g = group.get(refs[0])
        if not _put(
            d,
            Scene(d),
            text,
            refs,
            True,
            hull.get(g),
            [h for k, h in sorted(hull.items()) if k != g],
        ):
            left.append(text)
    return left
