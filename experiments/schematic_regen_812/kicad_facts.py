"""What KiCad itself says about a sheet: the second opinion the seeded errors are checked against.

``seeds.py`` and ``validate.py`` use this file to confirm a claim ("these two nets are now one",
"this text now lies on that body") *before* the scorer is asked. Nothing here is taken from
``scorer.py``, whose text the author of this file has not read, nor from ``silkrein``.

Box sizes are not computed: each text and each symbol body gets a colour of its own in a scratch
copy, KiCad plots that copy to SVG, and the ink of one colour is one object's box.
"""
from __future__ import annotations

import collections
import copy
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

MAC_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
# As scorer.py finds it: the variable, then PATH, then the macOS bundle.
KICAD_CLI = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or MAC_CLI
LABELS = ("label", "global_label", "hierarchical_label")
OVERLAPS = ("body_body", "text_body", "text_text", "wire_text", "wire_body")
KINDS = (*OVERLAPS, "crossings", "wire_overlap")
#: PROTOCOL.md section 3: these describe the machine's libraries, not the circuit.
LIBRARY_RULES = {"lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues"}

#: The protocol does not say whether these are "text": the text of a box, and the two names on a
#: sub-sheet. They are measured, no seed relies on them, and a seed that comes near one is dropped.
UNSETTLED = {"text_box", "sheet field"}


class KicadError(RuntimeError):
    """kicad-cli did not do what it was asked."""


# --- S-expressions ----------------------------------------------------------------------------

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+', re.DOTALL)


def parse(text: str) -> list:
    """Nested lists; an atom keeps its quotes, so that writing it back changes nothing."""
    stack: list[list] = [[]]
    for token in _TOKEN.findall(text):
        if token == "(":
            stack.append([])
        elif token == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(token)
    return stack[0][0]


def dump(node: list | str) -> str:
    return node if isinstance(node, str) else "(" + " ".join(map(dump, node)) + ")"


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def unquote(atom: str) -> str:
    if not atom.startswith('"'):
        return atom
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m[1], m[1]), atom[1:-1],
                  flags=re.DOTALL)


def kids(node: list, *tags: str) -> list[list]:
    return [k for k in node if isinstance(k, list) and k and k[0] in tags]


def kid(node: list, tag: str) -> list | None:
    return next(iter(kids(node, tag)), None)


def clone(node: list) -> list:
    return [clone(k) if isinstance(k, list) else k for k in node]


def at(node: list) -> tuple[float, float]:
    a = kid(node, "at")
    return float(a[1]), float(a[2])


def num(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") if abs(x) > 5e-5 else "0"


def prop(node: list, name: str) -> list | None:
    return next((p for p in kids(node, "property") if unquote(p[1]) == name), None)


def reference(symbol: list) -> str:
    return unquote(prop(symbol, "Reference")[2])


# --- a project --------------------------------------------------------------------------------

@dataclass
class Project:
    """The sheet files of one design as trees, and its project file as text."""

    root: str
    files: dict[str, list]
    pro: str | None = None

    @classmethod
    def load(cls, root: Path) -> Project:
        files, todo = {}, [root.name]
        while todo:
            name = todo.pop()
            if name in files:
                continue
            files[name] = parse((root.parent / name).read_text(encoding="utf-8"))
            for sheet in kids(files[name], "sheet"):
                p = prop(sheet, "Sheetfile") or prop(sheet, "Sheet file")
                todo.append(unquote(p[2]))
        pro = root.with_suffix(".kicad_pro")
        return cls(root.name, files, pro.read_text(encoding="utf-8") if pro.is_file() else None)

    def copy(self) -> Project:
        return Project(self.root, {n: clone(t) for n, t in self.files.items()}, self.pro)

    def save(self, folder: Path, *, with_pro: bool = True) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        for name, tree in self.files.items():
            body = "\n".join(map(dump, tree[1:]))
            (folder / name).write_text(f"(kicad_sch\n{body}\n)\n", encoding="utf-8")
        if with_pro and self.pro is not None:
            (folder / self.root).with_suffix(".kicad_pro").write_text(self.pro, encoding="utf-8")
        return folder / self.root


def lib_symbol(tree: list, symbol: list) -> list | None:
    """The drawing of a placed symbol, from the sheet's own library."""
    name = kid(symbol, "lib_name") or kid(symbol, "lib_id")
    return next((s for s in kids(kid(tree, "lib_symbols"), "symbol") if s[1] == name[1]), None)


def shown_parts(lib: list, symbol: list) -> list[list]:
    """The sub-symbols a placed symbol shows: its unit and body style, and what all share."""
    unit = (kid(symbol, "unit") or ["", "1"])[1]
    style = (kid(symbol, "body_style") or kid(symbol, "convert") or ["", "1"])[1]
    out = []
    for sub in kids(lib, "symbol"):
        u, s = unquote(sub[1]).rsplit("_", 2)[1:]
        if u in ("0", unit) and s in ("0", style):
            out.append(sub)
    return out


def to_sheet(symbol: list, x: float, y: float) -> tuple[float, float]:
    """A library point (y up) on the sheet (y down): turned first, mirrored after."""
    a = kid(symbol, "at")
    turn = math.radians(float(a[3]) if len(a) > 3 else 0)
    c, s = round(math.cos(turn)), round(math.sin(turn))
    x, y = x * c - y * s, -(x * s + y * c)
    mirror = kid(symbol, "mirror")
    if mirror and "x" in mirror[1:]:
        y = -y
    if mirror and "y" in mirror[1:]:
        x = -x
    return round(float(a[1]) + x, 4), round(float(a[2]) + y, 4)


@dataclass(frozen=True)
class Pin:
    file: str
    ref: str
    number: str
    type: str
    xy: tuple[float, float]


def pins(project: Project) -> list[Pin]:
    out = []
    for name, tree in project.files.items():
        for symbol in kids(tree, "symbol"):
            lib = lib_symbol(tree, symbol)
            for sub in shown_parts(lib, symbol) if lib else []:
                out += [Pin(name, reference(symbol), unquote(kid(p, "number")[1]), p[1],
                            to_sheet(symbol, *at(p))) for p in kids(sub, "pin")]
    return out


# --- kicad-cli --------------------------------------------------------------------------------

_CONFIG = tempfile.TemporaryDirectory(prefix="kicad_facts_")


def _kicad(*args: str | Path) -> None:
    """Run it with an empty configuration, so that no user's colours or settings matter."""
    env = {**os.environ, "KICAD_CONFIG_HOME": _CONFIG.name}
    done = subprocess.run([KICAD_CLI, *map(str, args)], capture_output=True, text=True,
                          env=env, timeout=120, check=False)
    if done.returncode:
        msg = f"kicad-cli {args[1:3]}: {(done.stderr or done.stdout).strip()[-300:]}"
        raise KicadError(msg)


@dataclass
class Netlist:
    nets: dict[str, frozenset] = field(default_factory=dict)
    values: dict[str, str] = field(default_factory=dict)

    @property
    def net_of(self) -> dict[tuple[str, str], str]:
        return {pin: name for name, members in self.nets.items() for pin in members}


def netlist(project: Project) -> Netlist:
    with tempfile.TemporaryDirectory() as tmp:
        root, out = project.save(Path(tmp) / "p"), Path(tmp) / "net.xml"
        _kicad("sch", "export", "netlist", "--format", "kicadxml", "-o", out, root)
        tree = ET.parse(out).getroot()
    got = Netlist()
    got.values = {c.get("ref"): c.findtext("value") or "" for c in tree.iter("comp")
                  if not c.get("ref").startswith("#")}
    for net in tree.iter("net"):
        members = frozenset((n.get("ref"), n.get("pin")) for n in net.iter("node")
                            if not n.get("ref").startswith("#"))
        if members:
            got.nets[net.get("name")] = members
    return got


def netlist_diff(old: Netlist, new: Netlist) -> dict:
    """PROTOCOL.md section 3, "Netlist equivalence", written out a second time."""
    was, now = old.net_of, new.net_of
    shorts = sum(len({was[p] for p in m if p in was}) - 1 for m in new.nets.values()
                 if any(p in was for p in m))
    opens = sum(len({now[p] for p in m if p in now}) - 1 for m in old.nets.values()
                if len(m) > 1 and any(p in now for p in m))
    d = {"parts_missing": sorted(old.values.keys() - new.values.keys()),
         "parts_extra": sorted(new.values.keys() - old.values.keys()),
         "pins_missing": sorted(was.keys() - now.keys()),
         "pins_extra": sorted(now.keys() - was.keys()), "shorts": shorts, "opens": opens}
    d["equivalent"] = not any(d.values())
    d["values_changed"] = sorted(r for r in old.values.keys() & new.values.keys()
                                 if old.values[r] != new.values[r])
    d["net_names_changed"] = sum(m in set(old.nets.values()) and old.nets.get(n) != m
                                 for n, m in new.nets.items())
    return d


def erc(project: Project, *, with_pro: bool = False) -> collections.Counter:
    """Violations as (type, severity, things named). Without the project file unless asked:
    that is KiCad under its default rules."""
    with tempfile.TemporaryDirectory() as tmp:
        root, out = project.save(Path(tmp) / "p", with_pro=with_pro), Path(tmp) / "erc.json"
        _kicad("sch", "erc", "--format", "json", "--severity-all", "-o", out, root)
        report = json.loads(out.read_text())

    def named(text: str) -> str:
        return re.sub(r"#\w+", "#", re.sub(r"(,? length|,? at) .*$", "", text))
    return collections.Counter(
        (v["type"], v["severity"], tuple(sorted(named(i["description"]) for i in v["items"])))
        for sheet in report["sheets"] for v in sheet["violations"]
        if v["type"] not in LIBRARY_RULES)


def erc_diff(old: collections.Counter, new: collections.Counter) -> dict:
    count = {}
    for word, left in (("new", new - old), ("fixed", old - new)):
        for severity in ("error", "warning"):
            count[f"{word}_{severity}s"] = sum(n for k, n in left.items() if k[1] == severity)
    return count


# --- boxes, from KiCad's plot -----------------------------------------------------------------

Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class Box:
    """One text or one body as plotted. ``ink`` includes the width of the pen, ``line`` is the
    middle of the pen; ``outer`` adds the flag KiCad draws round a global label."""

    kind: str                       # text | body
    file: str
    node: int                       # place in the sheet file's list
    part: str | None                # the property's name, for a field
    tag: str
    owner: str | None
    text: str | None
    shown: str | None
    ink: Rect
    line: Rect
    outer: Rect


def union(boxes: list[Rect]) -> Rect:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def grow(b: Rect, by: float) -> Rect:
    return b[0] - by, b[1] - by, b[2] + by, b[3] + by


def shift(b: Rect, dx: float, dy: float) -> Rect:
    return b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy


def _tint(node: list, colour: list[str]) -> None:
    """Give a text's font or a shape's outline a colour of its own."""
    where = "font" if node[0] in ("property", "text", "text_box", *LABELS) else "stroke"
    parent = (kid(node, "effects") or node) if where == "font" else node
    if parent is node and where == "font":
        node.append(parent := ["effects"])
    if (target := kid(parent, where)) is None:
        parent.append(target := [where])
    target[:] = [k for k in target if not (isinstance(k, list) and k[0] == "color")]
    target.append(["color", *colour, "1"])


def _coloured(project: Project) -> tuple[Project, dict[str, tuple]]:
    """A copy with only symbols and texts, and which object each colour stands for."""
    out, owners = project.copy(), {}

    def colour(*what) -> list[str]:
        n = len(owners)                 # the blue channel is one no KiCad default colour has
        owners[f"#{n >> 8:02X}{n & 255:02X}5B"] = what
        return [str(n >> 8), str(n & 255), "91"]
    for name, tree in out.files.items():
        library = kid(tree, "lib_symbols")
        for i, node in enumerate(tree):
            if not isinstance(node, list):
                continue
            if node[0] in ("text", "text_box", *LABELS):
                _tint(node, colour("text", name, i, None, node[0], None, unquote(node[1])))
            elif node[0] in ("symbol", "sheet"):
                ref = reference(node) if node[0] == "symbol" else None
                for p in kids(node, "property"):
                    _tint(p, colour("text", name, i, unquote(p[1]), f"{node[0]} field", ref,
                                    unquote(p[2])))
                lib = lib_symbol(tree, node) if ref is not None else None
                if lib is None:
                    continue
                mine, alias, ink = clone(lib), f"M{i}", colour("body", name, i, None, "symbol",
                                                                ref, None)
                for sub in kids(mine, "symbol"):
                    sub[1] = quote(alias + "_" + "_".join(unquote(sub[1]).rsplit("_", 2)[1:]))
                    for shape in sub[2:]:
                        if isinstance(shape, list) and shape[0] not in ("pin", "unit_name"):
                            _tint(shape, ink)
                mine[1] = quote(alias)
                library.append(mine)
                node[:] = [k for k in node if not (isinstance(k, list) and k[0] in (
                    "lib_name", "dnp", "exclude_from_sim"))]
                node.insert(1, ["lib_name", quote(alias)])
        tree[:] = [k for k in tree if not isinstance(k, list) or k[0] not in (
            "wire", "bus", "junction", "no_connect", "bus_entry", "image", "rule_area",
            "polyline", "rectangle", "circle", "arc", "bezier")]
    return out, owners


_PATH = re.compile(r"[A-Za-z]|-?\d*\.?\d+(?:[eE][-+]?\d+)?")


def _arc_points(x0, y0, r, large, sweep, x1, y1) -> list[tuple[float, float]]:
    """Points along a circular SVG arc (KiCad writes no others)."""
    d = math.dist((x0, y0), (x1, y1))
    if d < 1e-9 or r <= 0:
        return [(x1, y1)]
    h = math.sqrt(max(r * r - d * d / 4, 0)) * (1 if large == sweep else -1)
    cx = (x0 + x1) / 2 + h * (y1 - y0) / d
    cy = (y0 + y1) / 2 - h * (x1 - x0) / d
    a0, a1 = math.atan2(y0 - cy, x0 - cx), math.atan2(y1 - cy, x1 - cx)
    span = (a1 - a0) % math.tau if sweep else -((a0 - a1) % math.tau)
    return [(cx + r * math.cos(a0 + span * i / 90), cy + r * math.sin(a0 + span * i / 90))
            for i in range(91)]


def _points(element: ET.Element) -> list[tuple[float, float]]:
    get, tag = (lambda k: float(element.get(k, 0))), element.tag.split("}")[-1]
    if tag == "circle":
        x, y, r = get("cx"), get("cy"), get("r")
        return [(x - r, y - r), (x + r, y + r)]
    if tag == "rect":
        x, y = get("x"), get("y")
        return [(x, y), (x + get("width"), y + get("height"))]
    if tag != "path":
        return []
    out, tokens, command = [], _PATH.findall(element.get("d", "")), "M"
    while tokens:
        if tokens[0].isalpha():
            command = tokens.pop(0).upper()
            continue
        size = {"A": 7, "C": 6}.get(command, 2)
        v = [float(t) for t in tokens[:size]]
        del tokens[:size]
        if command == "A":
            out += _arc_points(*out[-1], v[0], v[3] != 0, v[4] != 0, v[5], v[6])
        elif command == "C":
            p = [out[-1], *zip(v[::2], v[1::2], strict=True)]
            out += [tuple(sum(math.comb(3, k) * (1 - t) ** (3 - k) * t ** k * p[k][axis]
                              for k in range(4)) for axis in (0, 1))
                    for t in (i / 30 for i in range(1, 31))]
        else:
            out.append((v[0], v[1]))
    return out


def _svg_ink(path: Path, colours: dict[str, tuple]) -> dict[str, list]:
    """``{colour: [(in a text?, middle of the pen, half the pen, text)]}``."""
    found = collections.defaultdict(list)

    def walk(element, style, text):
        style = dict(style)
        for item in (element.get("style") or "").split(";"):
            key, _, value = item.partition(":")
            if value:
                style[key.strip()] = value.strip()
        if element.get("class") == "stroked-text":
            text = next((e.text or "" for e in element if e.tag.endswith("desc")), "")
        points = _points(element)
        hidden = element.get("opacity") == "0"
        pen = style.get("stroke", "none").upper()
        fill = style.get("fill", "none").upper()
        if points and not hidden and (pen in colours or fill in colours):
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            half = float(style.get("stroke-width", 0)) / 2 if pen != "NONE" else 0
            found[pen if pen in colours else fill].append(
                (text, (min(xs), min(ys), max(xs), max(ys)), half))
        for child in element:
            walk(child, style, text)
    walk(ET.parse(path).getroot(), {}, None)
    return found


def measure(project: Project) -> list[Box]:
    """Every visible text and every body, at the size KiCad plots it."""
    painted, owners = _coloured(project)
    with tempfile.TemporaryDirectory() as tmp:
        root, out = painted.save(Path(tmp) / "p", with_pro=False), Path(tmp) / "svg"
        _kicad("sch", "export", "svg", "--exclude-drawing-sheet", "-o", out, root)
        ink = {}
        for svg in sorted(out.glob("*.svg")):
            for colour, marks in _svg_ink(svg, owners).items():
                ink.setdefault(colour, marks)        # a sheet used twice is measured once
    boxes = []
    for colour, (kind, file, node, part, tag, owner, text) in owners.items():
        marks = ink.get(colour, [])
        mine = [m for m in marks if m[0] is not None or kind == "body"]
        if not mine:
            continue                                 # hidden, or nothing to see
        shown = "\n".join(dict.fromkeys(m[0] for m in mine)) if kind == "text" else None
        boxes.append(Box(kind, file, node, part, tag, owner, text, shown,
                         union([grow(b, h) for _t, b, h in mine]), union([m[1] for m in mine]),
                         union([grow(b, h) for _t, b, h in marks])))
    return boxes


# --- the drawing's faults, counted a second time ----------------------------------------------

Wire = tuple[tuple[float, float], tuple[float, float]]


@dataclass
class Sheet:
    """What the counts need of one sheet file."""

    wires: list[Wire]
    dots: list[tuple[float, float]]
    bodies: list[Box]
    texts: list[Box]
    unsettled: list[Box]
    anchors: dict[int, tuple[float, float]]          # label's place in the file -> anchor
    ends: list[tuple[float, float]]                  # pins, where wires may join


def wire_ends(node: list) -> Wire:
    a, b = kids(kid(node, "pts"), "xy")
    return (float(a[1]), float(a[2])), (float(b[1]), float(b[2]))


def sheets(project: Project, boxes: list[Box]) -> dict[str, Sheet]:
    out, every = {}, pins(project)
    for name, tree in project.files.items():
        here = [b for b in boxes if b.file == name]
        out[name] = Sheet(
            [wire_ends(w) for w in kids(tree, "wire")], [at(j) for j in kids(tree, "junction")],
            [b for b in here if b.kind == "body"],
            [b for b in here if b.kind == "text" and b.tag not in UNSETTLED],
            [b for b in here if b.tag in UNSETTLED],
            {i: at(n) for i, n in enumerate(tree) if isinstance(n, list) and n[0] in LABELS},
            [p.xy for p in every if p.file == name])
    return out


def on_wire(p: tuple[float, float], wire: Wire, slack: float = 0.01) -> bool:
    return gap(p, wire) <= slack


def gap(p: tuple[float, float], wire: Wire) -> float:
    """Distance from a point to a wire."""
    (x0, y0), (x1, y1) = wire
    dx, dy = x1 - x0, y1 - y0
    n = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - x0) * dx + (p[1] - y0) * dy) / n)) if n else 0.0
    return math.dist(p, (x0 + t * dx, y0 + t * dy))


def _inside(wire: Wire, box: Rect) -> bool:
    """Does some of the wire lie in the box? (Clipping, Liang and Barsky.)"""
    (x0, y0), (x1, y1) = wire
    lo, hi = 0.0, 1.0
    if box[0] >= box[2] or box[1] >= box[3]:
        return False
    for d, near, far in ((x1 - x0, box[0] - x0, box[2] - x0), (y1 - y0, box[1] - y0, box[3] - y0)):
        if abs(d) < 1e-9:
            if near > 0 or far < 0:
                return False
            continue
        a, b = sorted((near / d, far / d))
        lo, hi = max(lo, a), min(hi, b)
    return hi - lo > 1e-9


def _same_line(a: Wire, b: Wire) -> bool:
    (x0, y0), (x1, y1) = a
    n = math.dist(*a)
    return n > 0 and all(abs((x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)) / n < 0.005
                         for p in b)


def _shared(a: Wire, b: Wire) -> float:
    """Length two wires on one line have in common (negative: the space between them)."""
    (x0, y0), (x1, y1) = a
    n = math.dist(*a)
    s = sorted(((p[0] - x0) * (x1 - x0) + (p[1] - y0) * (y1 - y0)) / n for p in b)
    return min(n, s[1]) - max(0.0, s[0])


def runs(wires: list[Wire]) -> list[Wire]:
    """Collinear wires that touch, joined to one."""
    left, out = [w for w in wires if math.dist(*w) > 0], []
    while left:
        run = left.pop()
        while mate := next((w for w in left if _same_line(run, w) and _shared(run, w) > -0.005),
                           None):
            left.remove(mate)
            points = [*run, *mate]
            run = max(itertools.combinations(points, 2), key=lambda pair: math.dist(*pair))
        out.append(run)
    return out


def crossings(sheet: Sheet) -> set[tuple[float, float]]:
    """Points where two runs pass through each other and there is no dot."""
    found = set()
    for a, b in itertools.combinations(runs(sheet.wires), 2):
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = *a, *b
        d = (x1 - x0) * (y3 - y2) - (y1 - y0) * (x3 - x2)
        if abs(d) < 1e-9:
            continue
        t = ((x2 - x0) * (y3 - y2) - (y2 - y0) * (x3 - x2)) / d
        p = x0 + t * (x1 - x0), y0 + t * (y1 - y0)
        if (on_wire(p, a) and on_wire(p, b) and min(math.dist(p, e) for e in (*a, *b)) > 0.01
                and not any(math.dist(p, j) < 0.01 for j in sheet.dots)):
            found.add((round(p[0], 2), round(p[1], 2)))
    return found


def groups(sheet: Sheet) -> list[int]:
    """For each wire the number of the drawn net it belongs to: wires meet at their ends, at a
    dot, and at a label or pin that lies on both."""
    group = list(range(len(sheet.wires)))

    def find(i):
        while group[i] != i:
            i = group[i]
        return i
    meet = collections.defaultdict(list)
    for i, wire in enumerate(sheet.wires):
        for p in wire:
            meet[round(p[0], 2), round(p[1], 2)].append(i)
    for p in [*sheet.dots, *sheet.anchors.values()]:
        meet[round(p[0], 2), round(p[1], 2)] += [
            i for i, w in enumerate(sheet.wires) if on_wire(p, w)]
    for members in meet.values():
        for other in members[1:]:
            group[find(other)] = find(members[0])
    return [find(i) for i in range(len(group))]


def faults(sheet: Sheet, *, loose: bool) -> collections.Counter:
    """How often each kind occurs. ``loose`` counts what comes within 0.3 mm of being one, not
    loose only what is one by at least 0.5 mm. Where both change by the same number, the change
    does not hang on where exactly a box ends."""
    need = -0.3 if loose else 0.5
    n = collections.Counter(dict.fromkeys(KINDS, 0))
    rect = (lambda b: b.outer) if loose else (lambda b: b.line)
    texts = [*sheet.texts, *(sheet.unsettled if loose else [])]

    def meet(a, b):
        a, b = rect(a), rect(b)
        return (min(a[2], b[2]) - max(a[0], b[0]) > need
                and min(a[3], b[3]) - max(a[1], b[1]) > need)
    n["body_body"] = sum(meet(a, b) for a, b in itertools.combinations(sheet.bodies, 2))
    n["text_text"] = sum(meet(a, b) for a, b in itertools.combinations(texts, 2))
    n["text_body"] = sum(meet(t, b) for t in texts for b in sheet.bodies
                         if t.node != b.node)
    for wire in sheet.wires:
        n["wire_body"] += sum(_inside(wire, grow(rect(b), -need)) for b in sheet.bodies)
        for t in texts:
            own = t.node in sheet.anchors and on_wire(sheet.anchors[t.node], wire)
            # A line of text is too low for 0.5 mm on both sides: a third of it is asked for.
            depth = need if loose else min(need, (t.line[3] - t.line[1]) / 3,
                                           (t.line[2] - t.line[0]) / 3)
            n["wire_text"] += not own and _inside(wire, grow(rect(t), -depth))
    n["crossings"] = len(crossings(sheet))
    net = groups(sheet)
    n["wire_overlap"] = sum(
        net[i] != net[j] and _same_line(a, b) and _shared(a, b) > (0.01 if loose else 0.5)
        for (i, a), (j, b) in itertools.combinations(enumerate(sheet.wires), 2))
    return n


class Facts:
    """The facts about one project, each asked of KiCad once and only when needed."""

    def __init__(self, project: Project) -> None:
        self.project = project
        self._kept: dict = {}

    def _keep(self, key, make):
        if key not in self._kept:
            self._kept[key] = make()
        return self._kept[key]

    @property
    def netlist(self) -> Netlist:
        return self._keep("netlist", lambda: netlist(self.project))

    @property
    def erc(self) -> collections.Counter:
        return self._keep("erc", lambda: erc(self.project))

    @property
    def erc_steady(self) -> bool:
        """KiCad names other wires in ``wire_dangling`` from one run to the next on some sheets;
        nothing about ERC can be claimed there."""
        return self._keep("steady", lambda: all(erc(self.project) == self.erc for _ in range(3)))

    @property
    def boxes(self) -> list[Box]:
        return self._keep("boxes", lambda: measure(self.project))

    @property
    def sheets(self) -> dict[str, Sheet]:
        return self._keep("sheets", lambda: sheets(self.project, self.boxes))

    @property
    def pins(self) -> list[Pin]:
        return self._keep("pins", lambda: pins(self.project))

    def sheet_counts(self, name: str, *, loose: bool) -> collections.Counter:
        return self._keep((name, loose), lambda: faults(self.sheets[name], loose=loose))

    def counts(self, *, loose: bool) -> collections.Counter:
        each = [self.sheet_counts(name, loose=loose) for name in self.sheets]
        return collections.Counter({k: sum(n[k] for n in each) for k in KINDS})


def with_wires(sheet: Sheet, wires: list[Wire], dots: tuple = ()) -> Sheet:
    """The sheet with wires added, for a cheap look before KiCad is asked."""
    new = copy.copy(sheet)
    new.wires, new.dots = [*sheet.wires, *wires], [*sheet.dots, *dots]
    return new
