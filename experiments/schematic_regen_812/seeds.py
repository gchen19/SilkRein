"""The seeded errors of PROTOCOL.md section 4: one change to a host sheet, and what must follow.

    python seeds.py fetch DIR        # the host sheets that come from the open-schematics dataset

What must happen is written down here from the protocol's two tables alone. Each maker below walks
the sites of its class on one host in random order and yields either a ``Seed`` or a string, the
reason why a site was passed over. A seed counts only after ``confirm`` has found the claim true
with KiCad's netlist, ERC and plot of the edited files (``kicad_facts.py``).

``fetch`` needs ``pyarrow``, ``fsspec`` and ``aiohttp``. No circuit is committed.
"""
from __future__ import annotations

import collections
import copy
import dataclasses
import hashlib
import itertools
import json
import math
import random
import re
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))                # Python's -I leaves the script's own folder out

import kicad_facts as kf
from kicad_facts import kid, kids, num, quote, unquote

REPO = HERE.parents[1]
_HAND = "kicad_mcp/tests/datasets/hand_authored_references"
#: Hosts of this repository, by path, and of the DEV half of ../open_schematics_366, by id.
REPO_HOSTS = {
    "solar_charger": "solar_charger/solar_charger.kicad_sch",              # root and two sheets
    "bq25622_charger": f"{_HAND}/bq25622_charger/hand_wired.kicad_sch",
    "mcu_quad_decoupling": f"{_HAND}/mcu_quad_decoupling/hand_wired.kicad_sch",
    "tps61088": f"{_HAND}/tps61088/good_placement.kicad_sch",
}
#: Root sheets only: a sub-sheet on its own has nets that KiCad leaves out of its netlist.
DEV_HOSTS = ("dev079", "dev080", "dev102", "dev104", "dev124", "dev128", "dev140", "dev142")


def dev_rows() -> list[dict]:
    """The dataset rows of ``DEV_HOSTS``; an owner of the test half stops everything."""
    known = json.loads((HERE.parent / "open_schematics_366/manifest.json").read_text())
    owner = {c["id"]: c["project"].split("/")[0].lower() for c in known["circuits"]}
    locked = {owner[c["id"]] for c in known["circuits"] if c["split"] == "test"}
    rows = [c for c in known["circuits"] if c["id"] in DEV_HOSTS]
    if any(c["split"] != "dev" or owner[c["id"]] in locked for c in rows):
        msg = "a host is not from the dev half"
        raise ValueError(msg)
    return [{**c, "dataset": known["dataset"], "revision": known["revision"]} for c in rows]


def fetch(folder: Path) -> None:
    import fsspec
    import pyarrow.parquet as pq
    fs = fsspec.filesystem("https", client_kwargs={"trust_env": True})
    for c in dev_rows():
        url = f"https://huggingface.co/datasets/{c['dataset']}/resolve/{c['revision']}/{c['shard']}"
        with fs.open(url, block_size=2**20) as f:
            text = pq.ParquetFile(f).read(columns=["schematic"]).column(0)[c["row"]].as_py()
        if hashlib.sha256(text.encode()).hexdigest() != c["sha256"]:
            msg = f"{c['id']}: not the file that was selected"
            raise ValueError(msg)
        (folder / c["id"]).mkdir(parents=True, exist_ok=True)
        (folder / c["id"] / f"{c['id']}.kicad_sch").write_text(text, encoding="utf-8")
        print(c["id"], c["licence"])


# --- what a seed is ---------------------------------------------------------------------------

@dataclasses.dataclass
class Seed:
    what: str
    project: kf.Project
    #: ``{path in the scorer's answer: (operator, value)}``, from the protocol's table. Paths
    #: joined by ``+`` are added up.
    must: dict[str, tuple[str, object]]
    #: For a drawing seed, by how much each kind changes; a kind not named must not change.
    only: dict[str, int] | None = None
    netlist_same: bool = False


LISTS = ("parts_missing", "parts_extra", "pins_missing", "pins_extra", "values_changed")
SAME_CIRCUIT = {"netlist.equivalent": ("==", True),
                **{f"netlist.{k}": ("==", []) for k in LISTS},
                **{f"netlist.{k}": ("==", 0) for k in ("shorts", "opens", "net_names_changed")}}
NO_NEW_ERC = {"erc.new_errors": ("==", 0), "erc.new_warnings": ("==", 0)}
ALL_ZERO = {**SAME_CIRCUIT, **NO_NEW_ERC,
            "erc.fixed_errors": ("==", 0), "erc.fixed_warnings": ("==", 0),
            **{f"drawing.delta.{k}": ("==", 0) for k in ("sheets", "symbols", *kf.KINDS)}}


def answer(base: kf.Facts, new: kf.Facts) -> dict:
    """The facts in the form of the scorer's own answer."""
    def drawing(f):
        some = f.project.files.values()
        return {"sheets": len(some), "symbols": sum(len(kids(t, "symbol")) for t in some),
                **f.counts(loose=False), "detail": []}
    a, b = drawing(base), drawing(new)
    return {"netlist": {"checked": True, **kf.netlist_diff(base.netlist, new.netlist)},
            "erc": {"checked": True, **kf.erc_diff(base.erc, new.erc)},
            "drawing": {"original": a, "candidate": b,
                        "delta": {k: b[k] - a[k] for k in a if k != "detail"}}}


def names(value: object) -> object:
    """A list of parts whether they are written ``"R1"``, ``["R1", …]`` or ``{"ref": "R1"}``."""
    if not isinstance(value, list):
        return value
    first = [v.get("ref", v) if isinstance(v, dict) else v[0] if isinstance(v, list) and v else v
             for v in value]
    return [re.split(r"[\s:]", v)[0] if isinstance(v, str) else v for v in first]


def look_up(got: dict, path: str) -> object:
    values = []
    for one in path.split("+"):
        value: object = got
        for key in one.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        values.append(names(value))
    if len(values) == 1:
        return values[0]
    return None if None in values else sum(values)


_OPS: dict[str, Callable[[object, object], bool]] = {
    "==": lambda a, b: a == b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}


def broken(must: dict, got: dict) -> list[str]:
    """Which of the demands an answer does not meet. A check that was not made meets none."""
    parts = {one.split(".")[0] for path in must for one in path.split("+")} & {"netlist", "erc"}
    out = [f"{p} was not checked" for p in sorted(parts)
           if (got.get(p) or {}).get("checked") is not True]
    for path, (op, want) in must.items():
        value = look_up(got, path)
        if value is None or not _OPS[op](value, want):
            out.append(f"{path} is {value!r}, not {op} {want!r}")
    return out


def confirm(seed: Seed, base: kf.Facts, new: kf.Facts) -> str | None:
    """Why the claim does not hold in KiCad's eyes, or ``None`` when it does."""
    if any("erc." in path for path in seed.must) and not (base.erc_steady and new.erc_steady):
        return "KiCad: its ERC differs from run to run"
    ours = answer(base, new)
    if wrong := broken(seed.must, ours):
        return "KiCad: " + re.sub(r" is .*?, not", " not", wrong[0])
    if seed.netlist_same and broken(SAME_CIRCUIT, ours):
        return "KiCad: the netlist changed"
    if seed.only is not None:
        for loose in (False, True):
            change = {k: n - base.counts(loose=loose)[k]
                      for k, n in new.counts(loose=loose).items()}
            if any(n != seed.only.get(k, 0) for k, n in change.items()):
                return "plot: not isolated"
    return None


# --- small edits ------------------------------------------------------------------------------

def _uuid(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _wire(rng: random.Random, a, b) -> list:
    return ["wire", ["pts", ["xy", *map(num, a)], ["xy", *map(num, b)]],
            ["stroke", ["width", "0"], ["type", "default"]], ["uuid", quote(_uuid(rng))]]


def _dot(rng: random.Random, p) -> list:
    return ["junction", ["at", *map(num, p)], ["diameter", "0"], ["color", "0", "0", "0", "0"],
            ["uuid", quote(_uuid(rng))]]


def _nodes(project: kf.Project, *tags: str) -> list[tuple[str, int]]:
    return [(name, i) for name, tree in project.files.items()
            for i, n in enumerate(tree) if isinstance(n, list) and n[0] in tags]


def _shuffled(rng: random.Random, some) -> list:
    some = list(some)
    rng.shuffle(some)
    return some


def _some(rng: random.Random, sites: list, n: int) -> list:
    return rng.sample(sites, min(n, len(sites)))


def _without(project: kf.Project, gone: list[tuple[str, int]]) -> kf.Project:
    new = project.copy()
    for name, i in sorted(gone, reverse=True):
        del new.files[name][i]
    return new


def _plus(project: kf.Project, name: str, *nodes: list) -> kf.Project:
    new = project.copy()
    new.files[name].extend(nodes)
    return new


def _rows(project: kf.Project, symbol: list) -> list[list]:
    """Where reference and value of a placed symbol are written besides its properties: in the
    symbol since KiCad 7, in one table of the root file before."""
    mine = unquote(kid(symbol, "uuid")[1])
    rows = [p for block in kids(symbol, "instances") for q in kids(block, "project")
            for p in kids(q, "path")]
    for table in kids(project.files[project.root], "symbol_instances"):
        rows += [p for p in kids(table, "path") if unquote(p[1]).split("/")[-1] == mine]
    return rows


def _set(project: kf.Project, name: str, i: int, field: str, text: str) -> None:
    """Reference or value of a placed symbol, everywhere the file states it."""
    symbol = project.files[name][i]
    kf.prop(symbol, field)[2] = quote(text)
    for row in _rows(project, symbol):
        if entry := kid(row, field.lower()):
            entry[1] = quote(text)


def _own_drawing(project: kf.Project, name: str, i: int) -> list:
    """Give one placed symbol a library drawing of its own, so that a change stays with it."""
    tree = project.files[name]
    symbol, alias = tree[i], f"SEED_{i}"
    lib = kf.clone(kf.lib_symbol(tree, symbol))
    lib[1] = quote(alias)
    for sub in kids(lib, "symbol"):
        sub[1] = quote(alias + "_" + "_".join(unquote(sub[1]).rsplit("_", 2)[1:]))
    kid(tree, "lib_symbols").append(lib)
    symbol[:] = [k for k in symbol if not (isinstance(k, list) and k[0] == "lib_name")]
    symbol.insert(1, ["lib_name", quote(alias)])
    return lib


def _shift_at(node: list, dx: float, dy: float) -> None:
    where = kid(node, "at")
    where[1], where[2] = num(float(where[1]) + dx), num(float(where[2]) + dy)


def _shifted(box: kf.Box, dx: float, dy: float) -> kf.Box:
    return dataclasses.replace(box, **{k: kf.shift(getattr(box, k), dx, dy)
                                       for k in ("ink", "line", "outer")})


def _parts(base: kf.Facts) -> dict[str, list[tuple[str, int]]]:
    """Reference -> the places of its symbols, for what KiCad lists as parts."""
    out = collections.defaultdict(list)
    for name, i in _nodes(base.project, "symbol"):
        ref = kf.reference(base.project.files[name][i])
        if ref in base.netlist.values:
            out[ref].append((name, i))
    return out


# --- netlist ----------------------------------------------------------------------------------

Maker = Callable[[kf.Facts, random.Random], Iterator["Seed | str"]]


def n1(base, rng):
    for site in _shuffled(rng, _nodes(base.project, "wire")):
        yield Seed(f"wire {site[1]} of {site[0]} deleted", _without(base.project, [site]),
                   {"netlist.opens": (">=", 1)})


def _pin_pairs(base, rng, pins):
    """Pairs of pins of one sheet that are on two nets, in random order."""
    net = base.netlist.net_of
    pins = [p for p in pins if (p.ref, p.number) in net]
    pairs = [(a, b) for a, b in itertools.combinations(pins, 2)
             if a.file == b.file and net[a.ref, a.number] != net[b.ref, b.number]]
    return _shuffled(rng, pairs)


def _join(base, rng, a, b) -> kf.Project:
    """A wire from pin to pin, with one corner where they are not in line."""
    corner = rng.choice([(a.xy[0], b.xy[1]), (b.xy[0], a.xy[1])])
    legs = [(p, q) for p, q in ((a.xy, corner), (corner, b.xy)) if p != q]
    return _plus(base.project, a.file, *(_wire(rng, *leg) for leg in legs))


def n2(base, rng):
    for a, b in _pin_pairs(base, rng, base.pins):
        yield Seed(f"{a.ref}.{a.number} wired to {b.ref}.{b.number}", _join(base, rng, a, b),
                   {"netlist.shorts": ("==", 1), "netlist.opens": ("==", 0)})


def _labels(base) -> dict[tuple, list[tuple[str, int]]]:
    """Labels that name one net together: a local one only within its sheet."""
    out = collections.defaultdict(list)
    for name, i in _nodes(base.project, *kf.LABELS):
        node = base.project.files[name][i]
        scope = "" if node[0] == "global_label" else name
        out[node[0], unquote(node[1]), scope].append((name, i))
    return out


def _relabel(project, sites, text) -> kf.Project:
    new = project.copy()
    for name, i in sites:
        new.files[name][i][1] = quote(text)
    return new


def n3(base, rng):
    sites = [(key, s) for key, some in _labels(base).items() if len(some) > 1 for s in some]
    for (_tag, text, _scope), site in _shuffled(rng, sites):
        yield Seed(f"one label {text!r} renamed", _relabel(base.project, [site], "SEED_NET"),
                   {"netlist.opens": (">=", 1)})


def n4(base, rng):
    groups = _labels(base)
    pairs = [(a, b, s) for a, b in itertools.permutations(groups, 2)
             if (a[0], a[2]) == (b[0], b[2]) for s in groups[a]]
    for a, b, site in _shuffled(rng, pairs):
        yield Seed(f"label {a[1]!r} now says {b[1]!r}", _relabel(base.project, [site], b[1]),
                   {"netlist.shorts": (">=", 1)})


def n5(base, rng):
    for ref, places in _shuffled(rng, _parts(base).items()):
        yield Seed(f"{ref} deleted", _without(base.project, places),
                   {"netlist.parts_missing": ("==", [ref]), "netlist.parts_extra": ("==", [])})


def n6(base, rng):
    for ref, places in _shuffled(rng, _parts(base).items()):
        other = re.sub(r"\d*$", "", ref) + "9" + (re.findall(r"\d+$", ref) or ["1"])[0]
        new = base.project.copy()
        for name, i in places:
            _set(new, name, i, "Reference", other)
        yield Seed(f"{ref} is now {other}", new, {"netlist.parts_missing": ("==", [ref]),
                                                  "netlist.parts_extra": ("==", [other])})


def n7(base, rng):
    """Two ways: two pin numbers of one part exchanged, or the texts of two labels."""
    net = base.netlist.net_of
    must = {"netlist.equivalent": ("==", False)}
    numbers = {places[0]: sorted({p.number for p in base.pins if p.ref == ref})
               for ref, places in _parts(base).items() if len(places) == 1}
    swaps = [("pins", place, pair) for place, some in numbers.items()
             for pair in itertools.combinations(some, 2)]
    groups = _labels(base)
    pairs = [("labels", a, b) for a, b in itertools.combinations(groups, 2)
             if (a[0], a[2]) == (b[0], b[2]) and len(groups[a]) + len(groups[b]) > 2]
    # As many of one way as of the other: a part with many pins must not crowd out the labels.
    for how, a, b in _shuffled(rng, _some(rng, swaps, 60) + _some(rng, pairs, 60)):
        if how == "labels":
            one, two = rng.choice(groups[a]), rng.choice(groups[b])
            new = _relabel(_relabel(base.project, [one], b[1]), [two], a[1])
            yield Seed(f"labels {a[1]!r} and {b[1]!r} exchanged", new, must)
            continue
        new, (name, i) = base.project.copy(), a
        ref = kf.reference(new.files[name][i])
        if net.get((ref, b[0])) == net.get((ref, b[1])):
            yield "both pins are on one net"
            continue
        other = {b[0]: b[1], b[1]: b[0]}
        for sub in kids(_own_drawing(new, name, i), "symbol"):
            for pin in kids(sub, "pin"):
                number = kid(pin, "number")
                number[1] = quote(other.get(unquote(number[1]), unquote(number[1])))
        yield Seed(f"pins {b[0]} and {b[1]} of {ref} exchanged", new, must)


def n8(base, rng):
    for ref, places in _shuffled(rng, _parts(base).items()):
        new = base.project.copy()
        for name, i in places:
            _set(new, name, i, "Value", "SEED 47k")
        yield Seed(f"value of {ref} changed", new, {"netlist.values_changed": ("==", [ref]),
                                                    "netlist.equivalent": ("==", True)})


# --- electrical rules -------------------------------------------------------------------------

NEW_ERROR = {"erc.new_errors": (">=", 1)}


def e1(base, rng):
    for site in _shuffled(rng, _nodes(base.project, "no_connect")):
        yield Seed(f"no-connect marker {site[1]} deleted", _without(base.project, [site]),
                   NEW_ERROR, netlist_same=True)


def e2(base, rng):
    for name, i in _shuffled(rng, _nodes(base.project, "symbol")):
        if unquote(kid(base.project.files[name][i], "lib_id")[1]).endswith("PWR_FLAG"):
            yield Seed(f"flag {i} deleted", _without(base.project, [(name, i)]), NEW_ERROR,
                       netlist_same=True)


def e3(base, rng):
    outs = [p for p in base.pins if p.type in ("output", "power_out")]
    for a, b in _pin_pairs(base, rng, outs):
        yield Seed(f"outputs {a.ref}.{a.number} and {b.ref}.{b.number} joined",
                   _join(base, rng, a, b), NEW_ERROR)


def _hangs(base, rng) -> Iterator[tuple[str, tuple, tuple, kf.Sheet]]:
    """A wire end, and a point 2.54 mm away from it with nothing near."""
    ends = {(name, p) for name, sheet in base.sheets.items() for w in sheet.wires for p in w}
    for name, p in _shuffled(rng, sorted(ends)):
        sheet = base.sheets[name]
        dx, dy = rng.choice([(2.54, 0), (-2.54, 0), (0, 2.54), (0, -2.54)])
        q = round(p[0] + dx, 4), round(p[1] + dy, 4)
        if (all(kf.gap(q, w) > 0.6 for w in sheet.wires)
                and all(math.dist(q, e) > 0.6 for e in sheet.ends)):
            yield name, p, q, sheet


def e4(base, rng):
    for name, p, q, _sheet in _hangs(base, rng):
        yield Seed(f"wire from {p} ends in the open at {q}",
                   _plus(base.project, name, _wire(rng, p, q)),
                   {"erc.new_errors+erc.new_warnings": (">=", 1)}, netlist_same=True)


# --- the drawing ------------------------------------------------------------------------------

def _isolated(base: kf.Facts, name: str, after: kf.Sheet, only: dict[str, int]) -> bool:
    """A cheap look at one sheet before KiCad is asked; ``confirm`` decides."""
    for loose in (False, True):
        was, now = base.sheet_counts(name, loose=loose), kf.faults(after, loose=loose)
        if any(now[k] - was[k] != only.get(k, 0) for k in kf.KINDS):
            return False
    return True


def _drawn(base, rng, what, name, wires, only, must, dots=()) -> Seed | str:
    """A seed that only adds wires (and dots)."""
    if not _isolated(base, name, kf.with_wires(base.sheets[name], wires, dots), only):
        return "not isolated"
    new = _plus(base.project, name, *(_wire(rng, *w) for w in wires), *(_dot(rng, d) for d in dots))
    return Seed(what, new, must, only, netlist_same=True)


def _moved_text(base, box: kf.Box, dx: float, dy: float, what, only, must) -> Seed | str:
    after = copy.copy(base.sheets[box.file])
    after.texts = [_shifted(t, dx, dy) if t is box else t for t in after.texts]
    if not _isolated(base, box.file, after, only):
        return "not isolated"
    new = base.project.copy()
    node = new.files[box.file][box.node]
    _shift_at(kf.prop(node, box.part) if box.part else node, dx, dy)
    return Seed(what, new, must, only, netlist_same=True)


def _movable(base) -> list[kf.Box]:
    """Texts that may go anywhere: fields and free text. A label is held by its anchor."""
    return [t for s in base.sheets.values() for t in s.texts if t.tag in ("symbol field", "text")]


def _rise(kind: str) -> tuple[dict[str, int], dict]:
    return {kind: 1}, {f"drawing.delta.{kind}": (">=", 1)}


def _put(rng, box: kf.Rect, on: kf.Rect) -> tuple[float, float]:
    """A random shift that lays ``box`` over ``on`` by at least 0.7 mm both ways, if it can."""
    out = []
    for lo in (0, 1):
        size, room = box[lo + 2] - box[lo], on[lo + 2] - on[lo]
        deep = min(0.7, size * 0.6, room * 0.6)
        out.append(round(rng.uniform(on[lo] - size + deep, on[lo + 2] - deep) - box[lo], 3))
    return out[0], out[1]


def _middle(b: kf.Rect) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _glyph(base, rng, a: kf.Box, b: kf.Box) -> tuple[kf.Project, kf.Sheet]:
    """A copy of power symbol ``a``, its texts hidden, dropped on body ``b``."""
    new, after = base.project.copy(), copy.copy(base.sheets[a.file])
    tree = new.files[a.file]
    dx, dy = _put(rng, a.line, b.line)
    after.bodies = [*after.bodies, dataclasses.replace(_shifted(a, dx, dy), node=len(tree))]
    symbol = kf.clone(tree[a.node])
    _shift_at(symbol, dx, dy)
    kid(symbol, "uuid")[1] = quote(_uuid(rng))
    for p in kids(symbol, "property"):
        if kid(p, "effects") is None:
            p.append(["effects"])
        p[:] = [k for k in p if not (isinstance(k, list) and k[0] == "hide")]
        kid(p, "effects").append(["hide", "yes"])
    tree.append(symbol)
    _set(new, a.file, len(tree) - 1, "Reference", "#PWR0999")
    return new, after


def _reach(base, a: kf.Box, b: kf.Box) -> tuple[kf.Project, kf.Sheet]:
    """The body of ``a`` drawn on, by a rectangle from its middle to just past that of ``b``."""
    new, after = base.project.copy(), copy.copy(base.sheets[a.file])
    p, q = _middle(a.line), _middle(b.line)
    arm = kf.grow(kf.union([(*p, *p), (*q, *q)]), 0.3)       # KiCad plots no rectangle of width 0
    wide = kf.union([a.line, arm])
    after.bodies = [dataclasses.replace(t, ink=wide, line=wide, outer=wide) if t is a else t
                    for t in after.bodies]
    symbol = new.files[a.file][a.node]
    o, *axes = (kf.to_sheet(symbol, *u) for u in ((0, 0), (1, 0), (0, 1)))

    def in_library(s):
        return [num(sum((s[k] - o[k]) * (e[k] - o[k]) for k in (0, 1))) for e in axes]
    lib = _own_drawing(new, a.file, a.node)
    kf.shown_parts(lib, symbol)[0].append(
        ["rectangle", ["start", *in_library(arm[:2])], ["end", *in_library(arm[2:])],
         ["stroke", ["width", "0"], ["type", "default"]], ["fill", ["type", "none"]]])
    return new, after


def o1(base, rng):
    """Two ways: a power symbol dropped on a part, or a part whose body reaches into the next."""
    only, must = _rise("body_body")
    drop, near = [], []
    for s in base.sheets.values():
        power = [b for b in s.bodies if b.owner.startswith("#")]
        drop += [("glyph", g, b) for g in power for b in s.bodies]
        near += [("reach", a, b) for a, b in itertools.permutations(s.bodies, 2)
                 if a not in power and math.dist(_middle(a.line), _middle(b.line)) < 25]
    for how, a, b in _shuffled(rng, _some(rng, drop, 200) + _some(rng, near, 200)):
        new, after = _glyph(base, rng, a, b) if how == "glyph" else _reach(base, a, b)
        if _isolated(base, a.file, after, only):
            yield Seed(f"{how}: body of {a.owner} on {b.owner}", new, must, only,
                       netlist_same=True)
        else:
            yield "not isolated"


def _text_on(base, rng, kind, targets):
    only, must = _rise(kind)
    sites = [(t, b) for t in _movable(base) for b in targets(base.sheets[t.file])
             if b.node != t.node]
    for t, b in _shuffled(rng, sites):
        what = f"text {t.text!r} of {t.owner} on {b.text or b.owner!r}"
        yield _moved_text(base, t, *_put(rng, t.line, b.line), what, only, must)


def o2(base, rng):
    yield from _text_on(base, rng, "text_body", lambda s: s.bodies)


def o3(base, rng):
    yield from _text_on(base, rng, "text_text", lambda s: s.texts)


def _through(rng, box: kf.Rect, *, may_end_inside: bool) -> kf.Wire:
    """A level or upright wire through a box, away from its edges, on no grid."""
    k, out = rng.randrange(2), rng.uniform(0.7, 1.5)             # k = 1: level
    side = _middle(box)[k] + rng.uniform(-0.3, 0.3) * (box[k + 2] - box[k])
    lo, hi = box[1 - k] - out, box[3 - k] + out
    if may_end_inside and hi - lo > 6 and rng.random() < 0.5:
        hi = rng.uniform(lo + out + 1, hi - out - 1)
    ends = [(lo, side), (hi, side)] if k else [(side, lo), (side, hi)]
    return tuple((round(x, 3), round(y, 3)) for x, y in ends)


def o4(base, rng):
    """Two ways: a wire drawn through a text, or a text moved onto a wire."""
    only, must = _rise("wire_text")
    draw = [("wire", t, None) for s in base.sheets.values() for t in s.texts]
    move = [("text", t, w) for t in _movable(base) for w in base.sheets[t.file].wires]
    for how, t, w in _shuffled(rng, draw + _some(rng, move, len(draw))):
        if how == "wire":
            yield _drawn(base, rng, f"wire drawn through text {t.text!r}", t.file,
                         [_through(rng, t.line, may_end_inside=False)], only, must)
            continue
        f, middle = rng.uniform(0.2, 0.8), _middle(t.line)
        dx, dy = (round(w[0][k] + f * (w[1][k] - w[0][k]) - middle[k], 3) for k in (0, 1))
        yield _moved_text(base, t, dx, dy, f"text {t.text!r} moved onto a wire", only, must)


def o5(base, rng):
    only, must = _rise("wire_body")
    for name, b in _shuffled(rng, [(n, b) for n, s in base.sheets.items() for b in s.bodies]):
        yield _drawn(base, rng, f"wire through the body of {b.owner}", name,
                     [_through(rng, b.line, may_end_inside=True)], only, must)


def _unit(wire: kf.Wire) -> tuple[float, float]:
    n = math.dist(*wire)
    return (wire[1][0] - wire[0][0]) / n, (wire[1][1] - wire[0][1]) / n


def x1(base, rng, k):
    only, must = {"crossings": k}, {"drawing.delta.crossings": ("==", k)}
    sites = [(name, run, step) for name, s in base.sheets.items() for run in kf.runs(s.wires)
             for step in (0.635, 1.27, 2.54) if math.dist(*run) >= step * (k - 1) + 1.2]
    for name, run, step in _shuffled(rng, sites):
        (ux, uy), half = _unit(run), rng.choice([0.635, 1.27, 1.905])
        first = rng.uniform(0.6, math.dist(*run) - step * (k - 1) - 0.6)
        feet = [[run[0][j] + (ux, uy)[j] * (first + i * step) for j in (0, 1)] for i in range(k)]
        wires = [tuple((round(x - uy * h, 4), round(y + ux * h, 4)) for h in (-half, half))
                 for x, y in feet]
        yield _drawn(base, rng, f"{k} wires across one, {step} mm apart", name, wires, only, must)


def _crossing_sites(base, rng) -> list[tuple[str, tuple[float, float]]]:
    """Crossings, at the file's own resolution where the wires are level or upright."""
    out = []
    for name, sheet in base.sheets.items():
        for p in sorted(kf.crossings(sheet)):
            for a, b in sheet.wires:
                if kf.on_wire(p, (a, b), 0.02):
                    p = a[0] if a[0] == b[0] else p[0], a[1] if a[1] == b[1] else p[1]
            out.append((name, p))
    return _shuffled(rng, out)


def x2(base, rng):
    for name, p in _crossing_sites(base, rng):
        yield Seed(f"dot on the crossing at {p}", _plus(base.project, name, _dot(rng, p)),
                   {"drawing.delta.crossings": ("==", -1), "netlist.shorts": ("==", 1)},
                   {"crossings": -1})


def x3(base, rng):
    """From a wire end of another net straight to a wire, then along it. The netlist stays as it
    was, which is KiCad saying that the two are not joined."""
    only, must = _rise("wire_overlap")
    sites = []
    for name, s in base.sheets.items():
        net = kf.groups(s)
        for i, w in enumerate(s.wires):
            k = 0 if w[0][1] == w[1][1] else 1              # the axis the wire runs along
            if w[0][1 - k] != w[1][1 - k]:
                continue
            lo, hi = sorted((w[0][k], w[1][k]))
            sites += [(name, i, k, lo, hi, p) for j, v in enumerate(s.wires) if net[i] != net[j]
                      for p in v if lo + 0.4 < p[k] < hi - 0.4 and 1 < kf.gap(p, w) < 20]
    for name, i, k, lo, hi, p in _shuffled(rng, sites):
        reach = [r for r in (lo + 0.3 - p[k], hi - 0.3 - p[k]) if abs(r) > 1]
        if not reach:
            yield "too little of the wire to run along"
            continue
        r = rng.choice(reach)
        far = round(p[k] + math.copysign(rng.uniform(1, min(abs(r), 8)), r), 3)
        level = base.sheets[name].wires[i][0][1 - k]
        foot, end = ((p[0], level), (far, level)) if k == 0 else ((level, p[1]), (level, far))
        yield _drawn(base, rng, f"wire from {p} along wire {i}", name, [(p, foot), (foot, end)],
                     only, must)


# --- controls ---------------------------------------------------------------------------------

def c1(base, rng):
    yield Seed("the sheet itself", base.project.copy(), ALL_ZERO, {})


def _shift_all(node: list, dx: float, dy: float) -> None:
    if node[0] in ("at", "xy", "start", "mid", "end", "center") and len(node) > 2:
        node[1], node[2] = num(float(node[1]) + dx), num(float(node[2]) + dy)
        return
    for k in node:
        if isinstance(k, list) and k:
            _shift_all(k, dx, dy)


def c2(base, rng):
    dx, dy = (rng.choice([-1, 1]) * 1.27 * rng.randint(1, 30) for _ in "xy")
    new = base.project.copy()
    for tree in new.files.values():
        for node in tree:
            if isinstance(node, list) and node[0] not in ("lib_symbols", "sheet_instances",
                                                          "symbol_instances", "title_block"):
                _shift_all(node, dx, dy)
    yield Seed(f"moved by {dx:.2f}, {dy:.2f} mm", new, ALL_ZERO, {})


def c3(base, rng):
    fresh: dict[str, str] = {}
    pattern = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
    new = base.project.copy()
    for name, old in base.project.files.items():
        tree = kf.parse(pattern.sub(lambda m: fresh.setdefault(m[0], _uuid(rng)), kf.dump(old)))
        free = [i for i, n in enumerate(tree) if isinstance(n, list) and n[0] in (
            "symbol", "wire", "junction", "no_connect", "bus", "bus_entry", "text", "sheet",
            *kf.LABELS)]
        for i, node in zip(free, _shuffled(rng, [tree[i] for i in free]), strict=True):
            tree[i] = node
        new.files[name] = tree
    yield Seed(f"{len(fresh)} new uuids, other order", new, ALL_ZERO, {})


def c4(base, rng):
    groups = _labels(base)
    power = {unquote(kf.prop(base.project.files[n][i], "Value")[2])
             for n, i in _nodes(base.project, "symbol")}
    taken = collections.Counter(text for _tag, text, _scope in groups)
    for (_tag, text, _scope), sites in _shuffled(rng, groups.items()):
        if text in power or taken[text] > 1:
            yield "the name is also that of a power symbol or of another kind of label"
            continue
        yield Seed(f"net {text!r} renamed everywhere", _relabel(base.project, sites, "SEED_NAME"),
                   {"netlist.equivalent": ("==", True), **NO_NEW_ERC,
                    "netlist.net_names_changed": (">=", 1)})


def c5(base, rng):
    must = {f"drawing.delta.{k}": ("<=", 0) for k in kf.OVERLAPS}
    sites = [(t, b) for t in _movable(base) for b in base.sheets[t.file].texts if b is not t]
    for t, b in _shuffled(rng, sites):
        by = [m - n for m, n in zip(_middle(b.ink), _middle(t.ink), strict=True)]
        side = rng.randrange(4)
        k = side % 2
        by[k] = b.ink[k] - 0.5 - t.ink[k + 2] if side < 2 else b.ink[k + 2] + 0.5 - t.ink[k]
        yield _moved_text(base, t, round(by[0], 4), round(by[1], 4),
                          f"text {t.text!r} 0.5 mm from {b.text!r}", {}, must)


UNCROSSED = {"drawing.delta.crossings": ("==", 0)}


def _cut(rng, project: kf.Project, name: str, i: int, p) -> None:
    """Wire ``i`` (its place in the file) as two pieces that meet at ``p``."""
    wire = project.files[name][i]
    a, b = kf.wire_ends(wire)
    kid(wire, "pts")[1:] = [["xy", *map(num, a)], ["xy", *map(num, p)]]
    project.files[name].append(_wire(rng, p, b))


def _split(base, rng, name, i, p, what) -> Seed | str:
    a, b = kf.wire_ends(base.project.files[name][i])
    after = copy.copy(base.sheets[name])
    after.wires = [w for w in after.wires if w != (a, b)] + [(a, p), (p, b)]
    if not _isolated(base, name, after, {}):
        return "not isolated"
    new = base.project.copy()
    _cut(rng, new, name, i, p)
    return Seed(what, new, UNCROSSED, {}, netlist_same=True)


def _on_grid(wire: kf.Wire, rng) -> tuple[float, float] | None:
    """A random grid step along a level or upright wire, strictly inside it."""
    n = math.dist(*wire)
    if n < 2.5 or (wire[0][0] != wire[1][0] and wire[0][1] != wire[1][1]):
        return None
    step, (ux, uy) = 1.27 * rng.randint(1, max(1, int(n / 1.27 - 0.5))), _unit(wire)
    return round(wire[0][0] + ux * step, 4), round(wire[0][1] + uy * step, 4)


def c6(base, rng):
    for name, i in _shuffled(rng, _nodes(base.project, "wire")):
        p = _on_grid(kf.wire_ends(base.project.files[name][i]), rng)
        yield _split(base, rng, name, i, p, f"wire {i} split at {p}") if p else "wire too short"


def c6x(base, rng):
    for name, p in _crossing_sites(base, rng):
        here = [i for n, i in _nodes(base.project, "wire") if n == name
                and kf.on_wire(p, w := kf.wire_ends(base.project.files[name][i]))
                and min(math.dist(p, e) for e in w) > 0.1]
        if here:
            i = rng.choice(here)
            yield _split(base, rng, name, i, p, f"wire {i} split at its crossing at {p}")


def c7(base, rng):
    """A corner: on from a wire's end, square to it, and round a second corner."""
    for name, p, q, sheet in _hangs(base, rng):
        mine = [w for w in sheet.wires if p in w]
        dx, dy = q[0] - p[0], q[1] - p[1]
        ux, uy = _unit(mine[0]) if math.dist(*mine[0]) else (1, 1)
        if len(mine) != 1 or abs(ux * dx + uy * dy) > 0.1:
            yield "no single wire square to the new one ends here"
            continue
        turn = round(q[0] + dy, 4), round(q[1] + dx, 4)
        yield _drawn(base, rng, f"corner at {p}", name, [(p, q), (q, turn)], {}, UNCROSSED)


def c7t(base, rng):
    """A T with its dot, half of them with the straight wire cut there as KiCad does it."""
    for name, i in _shuffled(rng, _nodes(base.project, "wire")):
        wire = kf.wire_ends(base.project.files[name][i])
        if (p := _on_grid(wire, rng)) is None:
            yield "wire too short"
            continue
        (ux, uy), side = _unit(wire), rng.choice([-2.54, 2.54])
        stub = p, (round(p[0] - uy * side, 4), round(p[1] + ux * side, 4))
        seed = _drawn(base, rng, f"T on wire {i} at {p}", name, [stub], {}, UNCROSSED, (p,))
        if isinstance(seed, Seed) and rng.random() < 0.5:
            _cut(rng, seed.project, name, i, p)
            seed.what += ", cut"
        yield seed


def p1(base, rng):
    """Not in the protocol's table, but in its section 3: a project file that silences a rule
    must not make the sheet clean. E1 again, with the candidate's project ignoring the rule."""
    pro = json.dumps({"erc": {"rule_severities": {"pin_not_connected": "ignore"}},
                      "meta": {"filename": base.project.root, "version": 3}})
    for seed in e1(base, rng):
        seed.project.pro = pro
        silenced = kf.erc(seed.project, with_pro=True)
        if any(kind == "pin_not_connected" for kind, _severity, _named in silenced):
            yield "KiCad: the project file does not silence it"
            continue
        seed.what += ", rule silenced"
        yield seed


MAKERS: dict[str, Maker] = {
    "N1": n1, "N2": n2, "N3": n3, "N4": n4, "N5": n5, "N6": n6, "N7": n7, "N8": n8,
    "E1": e1, "E2": e2, "E3": e3, "E4": e4,
    "O1": o1, "O2": o2, "O3": o3, "O4": o4, "O5": o5,
    **{f"X1 k={k}": lambda base, rng, k=k: x1(base, rng, k) for k in (1, 3, 8)},
    "X2": x2, "X3": x3,
    "C1": c1, "C2": c2, "C3": c3, "C4": c4, "C5": c5, "C6": c6, "C6 at a crossing": c6x,
    "C7 corner": c7, "C7 T": c7t, "P1": p1,
}
#: One change that covers the whole host: every host is a site.
WHOLE = ("C1", "C2", "C3")
#: Beyond the protocol's table; reported, not part of the pass mark.
EXTRA = ("P1",)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "fetch":
        sys.exit(__doc__)
    fetch(Path(sys.argv[2]))
