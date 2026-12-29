"""Scorer of the schematic-regeneration benchmark (PROTOCOL.md section 3).

    python scorer.py measure SHEET.kicad_sch                # absolute numbers for one project
    python scorer.py compare ORIGINAL.kicad_sch CANDIDATE.kicad_sch
    python scorer.py boxes SHEET.kicad_sch                  # every box used, for checking (G1)

Standard library and `kicad-cli` only. The circuit and the rule check are KiCad's own (its netlist
and its ERC, run on copies). The drawing is read by the small S-expression reader below. The width
and height of every text are measured by KiCad: the strings are plotted once on a scratch sheet and
their strokes are read back, so no font table is kept here.

One JSON object goes to stdout (`boxes`: a list of them). Exit code 0: every check was made. Exit
code 2: at least one was not; it then says `"checked": false` and `"why"`, and carries no counts. A
project with a sheet file that KiCad cannot load is not checked at all.

How a count is made
- A box is an upright rectangle round the ink KiCad plots, the width of the pen included. Global and
  hierarchical labels, sheet pins and netclass flags are as large as the outline KiCad draws.
- Two boxes overlap when they share more than 0.25 mm in both directions.
- A wire is a run: the collinear pieces of one net that touch, joined. It goes through a box when it
  reaches deeper than 0.25 mm into it (a quarter of the box where that is less).
- A few parts have a pin that ends as deep inside their box (an LED with its arrows). A wire that
  leaves such a pin straight on, the way the pin points, is held against the part's single shapes, for
  no drawing can avoid it. In any other direction it is held against the box, like every wire.
- A label's own wire is held only against the letters, not against the outline at the anchor.
- "Net as drawn" is what one sheet shows: shared wire ends, junctions, and equal names, whatever kind
  of label or power symbol carries them.
- Two symbols that show one unit of one reference are two parts, though KiCad's netlist lists one.
- A part may repeat a pin number, and KiCad does not tell which of the pins is on which net. Nets are
  then paired so that equal circuits agree; one net too few is a short, one too many an open, also
  where the original net shows only that number (it held several pins, listed as one).
- For the ERC each use of a sheet file is a file of its own: KiCad makes some checks once per file. An
  item is put down to the part on the sheet it is listed under. Where uuids repeat, KiCad can name the
  part of another sheet; the printed text is then corrected too.

What this scorer cannot see
- Pin names, pin numbers and pin lines; text that is part of a symbol's graphics (a symbol of nothing
  else has no body); junction dots, no-connect crosses, buses, bus entries; pictures, frames, lines
  and the title block. Nothing that lies over one of these is counted.
- Shape inside a box: a wire through the empty corner of an op-amp's box is a wire through its body.
- The body of a symbol that the sheet's `lib_symbols` do not define. `notes` names it, and the drawing
  still counts as checked; KiCad's netlist lacks the part, so the project is not equivalent.
- Sheet blocks are not symbols, so they are no `body`. What lies over one is counted apart in
  `sheet_block`, which is not a kind of the protocol and enters no verdict.
- Taste: alignment, flow, spacing, whether a part stands beside the part it serves.
- A sheet file used several times is drawn once, with the references of its first use.
- Inter-sheet references of global labels; text variables it cannot resolve (listed in `notes`).
- A text box's line breaks are recomputed from KiCad's word lengths, not read from KiCad.
- An ERC item that KiCad reports in fewer than half of its runs. KiCad's ERC is not repeatable, and it
  loses single items at certain places on the sheet, so it is run five times at five places; `unstable`
  names the types whose number varied.
- That KiCad's ERC can depend on the order of a file, in ways the matching by net does not cover: of
  127 hosts, none changed when moved, and one had one other warning when its nodes were shuffled.
- Text of a netclass flag itself (KiCad writes none).
- Electrical errors KiCad's ERC does not report, and rules KiCad ignores by default (`ignored`).
- Which of two pins with one number in one part is on which net: exchanging them is no difference.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import pairwise, product
from pathlib import Path

SHARE = 0.25  # mm two boxes must share, and a wire must reach into a box
NEAR = 0.01  # mm within which two drawn points are the same point
ERC_RUNS = 5
ERC_STEP = 2.54  # mm between the places the runs put a sheet at: whole steps of KiCad's 50 mil grid
ERC_UNITS = (1, 100)  # mm in one unit of a position in an ERC report: see `erc_unit`
MACHINE_TYPES = ("lib_symbol_issues", "lib_symbol_mismatch", "footprint_link_issues")
KINDS = ("body_body", "text_body", "text_text", "wire_text", "wire_body", "crossings", "wire_overlap")
PAD = 3  # widths of the pen that `textLength` adds to the advance of the letters
MIL = 0.0254
DEFAULT_PEN = 6.0  # mil: KiCad's own default line width
MAC_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

Box = tuple[float, float, float, float]
Point = tuple[float, float]
Extent = tuple[float, float, float, float, float, float]  # a line of text: length, then its ink from
# the start of the baseline (left end, right end, above, below), then the width of the pen


class NotCheckedError(Exception):
    """A check could not be made. Its message becomes the `why` of the output."""


class Groups:
    """Things that were said to be the same, directly or through others (union-find)."""

    def __init__(self) -> None:
        self.parent: dict = {}

    def find(self, x: object) -> object:
        while self.parent.setdefault(x, x) != x:
            x = self.parent[x]
        return x

    def join(self, x: object, y: object) -> None:
        self.parent[self.find(x)] = self.find(y)


# --------------------------------------------------------------------------- S-expressions

TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', re.DOTALL)
ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}


def parse_sexpr(text: str) -> list:
    """Nested lists of strings. Raises when brackets do not balance: half a file is no sheet."""
    top: list = []
    stack = [top]
    for match in TOKEN.finditer(text):
        quoted, bracket, atom = match.groups()
        if bracket == "(":
            node: list = []
            stack[-1].append(node)
            stack.append(node)
        elif bracket == ")":
            if len(stack) == 1:
                raise NotCheckedError("unbalanced brackets")
            stack.pop()
        elif atom is not None:
            stack[-1].append(atom)
        else:
            stack[-1].append(re.sub(r"\\(.)", lambda m: ESCAPES.get(m[1], m[1]), quoted, flags=re.DOTALL))
    if len(stack) != 1 or len(top) != 1 or not isinstance(top[0], list):
        raise NotCheckedError("not one complete S-expression")
    return top[0]


def kids(node: list, *names: str) -> Iterator[list]:
    """Child lists with one of these heads."""
    return (c for c in node if isinstance(c, list) and c and c[0] in names)


def kid(node: list, name: str) -> list:
    """The first such child, or an empty list."""
    return next(kids(node, name), [])


def val(node: list, name: str, default: str = "") -> str:
    """The first argument of a child."""
    child = kid(node, name)
    return child[1] if len(child) > 1 and isinstance(child[1], str) else default


def nums(node: list) -> list[float]:
    """The numeric arguments of a node."""
    out = []
    for item in node[1:]:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            break
    return out


def flag(node: list, name: str) -> bool:
    """`(hide yes)` of KiCad 8 and later, or the bare `hide` of 6 and 7."""
    child = kid(node, name)
    return (len(child) < 2 or child[1] == "yes") if child else name in node[1:]


def moved(text: str, by: float) -> str:
    """A sheet file with every object `by` mm further right; `lib_symbols` keep their own frame."""
    depth, start, end = 0, len(text), len(text)
    for match in TOKEN.finditer(text):
        if match[2] == "(":
            depth += 1
            if depth == 2 and text.startswith("(lib_symbols", match.start()):
                start = match.start()
        elif match[2] == ")":
            depth -= 1
            if depth == 1 and start < end == len(text):
                end = match.end()
    place_x = re.compile(r'("(?:[^"\\]|\\.)*")|(\((?:at|xy|start|mid|end|center)\s+)(-?[\d.]+)', re.DOTALL)
    parts = [place_x.sub(lambda m: m[0] if m[1] else f"{m[2]}{float(m[3]) + by:.6f}", part)
             for part in (text[:start], text[end:])]
    return parts[0] + text[start:end] + parts[1]


# --------------------------------------------------------------------------- the project on disk

SHEET_FILE = re.compile(r'(\(property\s+"Sheet ?file"\s+")((?:[^"\\]|\\.)*)"')


@dataclass
class Project:
    """Every sheet file below a root, each parsed once, with the places where it is used."""

    root: Path
    trees: dict[Path, list] = field(default_factory=dict)
    uses: dict[Path, list[tuple[str, str]]] = field(default_factory=dict)  # uuid path, name path
    settings: dict = field(default_factory=dict)

    def drawing(self, key: str, default: float) -> float:
        return float(self.settings.get("schematic", {}).get("drawing", {}).get(key, default))

    def instance(self, node: list, path: str) -> tuple[str, int]:
        """A symbol's reference and unit where its sheet has this uuid path (KiCad 7 and later keep
        them in the symbol, 6 in the root)."""
        own = [p for q in kids(kid(node, "instances"), "project") for p in kids(q, "path")
               if q[1] == self.root.stem or len(kid(node, "instances")) == 2]
        found = next((p for p in own if p[1] == path), None)
        if found is None:
            old = "/" + "/".join([*path.split("/")[2:], val(node, "uuid")])
            table = kid(self.trees[self.root], "symbol_instances")
            found = next((p for p in kids(table, "path") if p[1] == old), [])
        return (val(found, "reference", prop(node, "Reference")),
                int(val(found, "unit", val(node, "unit", "1"))))

    def unfolded(self) -> Iterator[tuple[Path, Path, str]]:
        """Source, new path and text of one file for each use of each sheet.

        KiCad's ERC makes some checks once for a sheet file, however often it is used, and can name the
        part of another use. Where every use has a file of its own it reports the same circuit the same
        way as if it had been drawn as separate sheets. Without a repeated use nothing is changed.
        """
        files = {uuids: path.with_stem(f"{path.stem}~{i}") if i else path
                 for path, uses in self.uses.items() for i, (uuids, _) in enumerate(uses)}
        for path, uses in self.uses.items():
            text = path.read_text(encoding="utf-8")
            for uuids, _ in uses:
                names = [files[f"{uuids}/{val(s, 'uuid')}"].name for s in kids(self.trees[path], "sheet")]
                left = iter(names if len(files) > len(self.uses) else ())
                yield path, files[uuids], SHEET_FILE.sub(
                    lambda m, left=left: m[1] + re.sub(r"[^/\\]+$", lambda n: next(left, n[0]), m[2]) + '"', text)

    def placed(self) -> Iterator[tuple[list, str, str, int]]:
        """Every symbol at every use of its sheet: node, uuid path, reference, unit."""
        try:
            for path, tree in self.trees.items():
                for node in kids(tree, "symbol"):
                    for uuids, _ in self.uses[path]:
                        yield (node, uuids, *self.instance(node, uuids))
        except (ValueError, IndexError) as exc:
            raise NotCheckedError(f"a symbol has a form this reader does not know: {exc!r}") from exc


def prop(node: list, *names: str) -> str:
    """The value of a property (its two strings may follow a bare `private`)."""
    return next((p[1] for p in map(property_pair, kids(node, "property")) if p[0] in names), "")


def property_pair(node: list) -> tuple[str, str]:
    strings = [c for c in node[1:4] if isinstance(c, str)]
    return (strings[-2], strings[-1]) if len(strings) > 1 else ("", "")


def load_project(root: Path) -> Project:
    """Read a root sheet and all sheets below it. A missing sheet file is an error, not a gap."""
    project = Project(root.resolve())
    settings = root.with_suffix(".kicad_pro")
    if settings.is_file():
        try:
            project.settings = json.loads(settings.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise NotCheckedError(f"{settings.name}: not JSON ({exc})") from exc

    def walk(path: Path, uuids: str, names: str, above: tuple[Path, ...]) -> None:
        if path in above:
            raise NotCheckedError(f"{path.name} contains itself")
        if path not in project.trees:
            try:
                tree = parse_sexpr(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, NotCheckedError) as exc:
                raise NotCheckedError(f"cannot read sheet {path.name}: {type(exc).__name__}: {exc}") from exc
            if tree[0] != "kicad_sch":
                raise NotCheckedError(f"{path.name} is not a KiCad 6+ schematic")
            project.trees[path] = tree
        here = uuids or "/" + val(project.trees[path], "uuid")
        project.uses.setdefault(path, []).append((here, names))
        for sheet in kids(project.trees[path], "sheet"):
            name = prop(sheet, "Sheetfile", "Sheet file")
            target = next((p for p in (path.parent / name, project.root.parent / name) if p.is_file()), None)
            if not name or target is None:
                raise NotCheckedError(f"{path.name} refers to a sheet file that is not there: {name!r}")
            title = prop(sheet, "Sheetname", "Sheet name")
            walk(target.resolve(), f"{here}/{val(sheet, 'uuid')}", f"{names}{title}/", (*above, path))

    walk(project.root, "", "/", ())
    return project


# --------------------------------------------------------------------------- kicad-cli

class KiCad:
    """Runs `kicad-cli` on scratch copies and refuses to pass a failed run off as an empty result."""

    def __init__(self, binary: str, timeout: float, scratch: Path) -> None:
        self.binary, self.timeout, self.scratch = binary, timeout, scratch
        self.metrics: dict[tuple, Extent] = {}
        self.wanted: set[tuple] = set()

    def run(self, args: list[str], output: Path) -> Path:
        try:
            done = subprocess.run([self.binary, *args], capture_output=True, text=True, errors="replace",
                                  timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise NotCheckedError(f"kicad-cli {' '.join(args[:3])} timed out after {self.timeout:g} s") from exc
        except OSError as exc:
            raise NotCheckedError(f"kicad-cli could not be started: {exc.strerror}") from exc
        if done.returncode or not output.is_file() or not output.stat().st_size:
            said = " ".join((done.stderr or done.stdout).split())[-300:]
            said = said.replace(str(self.scratch.resolve()), "").replace(str(self.scratch), "")
            raise NotCheckedError(f"kicad-cli {' '.join(args[:3])} failed, exit {done.returncode}: {said}")
        return output

    def folder(self) -> Path:
        return Path(tempfile.mkdtemp(dir=self.scratch))

    def stage(self, project: Project, neutral: bool, by: float = 0.0) -> Path:
        """Copy the sheets, keeping every file name: KiCad finds references by the project's name.

        `neutral` replaces the project file by one that keeps only what belongs to the circuit (text
        variables, bus aliases), so that every ERC setting is KiCad's default, and gives each use of a
        sheet its own file. `by` moves everything on the sheets that far to the right.
        """
        base = Path(os.path.commonpath([str(p.parent) for p in project.trees]))
        out = self.folder()
        files = project.unfolded() if neutral else ((p, p, "") for p in project.trees)
        for source, path, text in files:
            target = out / path.relative_to(base)
            target.parent.mkdir(parents=True, exist_ok=True)
            if neutral:
                target.write_text(moved(text, by) if by else text, encoding="utf-8")
            else:
                shutil.copyfile(source, target)
        root = out / project.root.relative_to(base)
        settings = project.settings
        if neutral:
            aliases = settings.get("schematic", {}).get("bus_aliases")
            settings = {k: settings[k] for k in ("text_variables",) if k in settings}
            if aliases:
                settings["schematic"] = {"bus_aliases": aliases}
        if settings or neutral:
            root.with_suffix(".kicad_pro").write_text(json.dumps(settings), encoding="utf-8")
        return root

    def load_each(self, project: Project, root: Path) -> None:
        """Open every sub-sheet by itself. KiCad leaves out a sub-sheet it cannot load, says nothing
        and exits with 0; only as a root does such a file fail."""
        def one(path: Path) -> None:
            sheet, out = root.parent / os.path.relpath(path, project.root.parent), self.folder() / "n.xml"
            try:
                self.run(["sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(sheet)], out)
            except NotCheckedError as exc:
                raise NotCheckedError(f"sheet {path.name}: {exc}") from exc

        with ThreadPoolExecutor(ERC_RUNS) as pool:
            list(pool.map(one, (p for p in project.trees if p != project.root)))

    # ---- text lengths

    def text(self, string: str, font: tuple) -> Extent:
        """The extent of one line; zeros until it is measured."""
        if not string.strip():
            return (0.0,) * 6
        if (string, font) not in self.metrics:
            self.wanted.add((string, font))
        return self.metrics.get((string, font), (0.0,) * 6)

    def measure_wanted(self) -> None:
        """Plot the wanted strings, one free text per 40 mm row, and read KiCad's numbers back."""
        rows = sorted(self.wanted)
        self.wanted.clear()
        head = '(kicad_sch (version 20250114) (generator "scorer") (generator_version "9.0") (uuid "%s")'
        out = [head % "00000000-0000-4000-8000-000000000000" + ' (paper "A4") (lib_symbols)']
        for i, (string, (high, wide, bold, italic, face, thick, _)) in enumerate(rows):
            style = (f'(face {json.dumps(face)}) ' if face else "") + f"(size {high} {wide})"
            style += f" (thickness {thick})" if thick else ""
            style += (" (bold yes)" if bold else "") + (" (italic yes)" if italic else "")
            quoted = string.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\r", "")
            out.append(f'(text "{quoted}" (exclude_from_sim no) (at 0 {40 * i} 0) (effects (font {style})'
                       f' (justify left bottom)) (uuid "00000000-0000-4000-8001-{i:012d}"))')
        out.append('(sheet_instances (path "/" (page "1"))))')
        folder = self.folder()
        (folder / "m.kicad_sch").write_text("\n".join(out), encoding="utf-8")
        svg = self.run(["sch", "export", "svg", "-e", "-o", str(folder), str(folder / "m.kicad_sch")],
                       folder / "m.svg").read_text(encoding="utf-8")
        found = {}
        pen = 0.0
        for match in re.finditer(r"stroke-width:([\d.]+)|<text ([^>]*)>.*?</text>(.*?)(?=<text |stroke-width:|\Z)",
                                 svg, re.DOTALL):
            if match[1]:  # written only where it changes
                pen = float(match[1])
                continue
            attr = dict(re.findall(r'([\w-]+)="([^"]*)"', match[2]))
            row, base, length = round(float(attr["y"]) / 40), float(attr["y"]), float(attr["textLength"])
            # the letters of an outline font are filled, without a pen; `d` follows a space or a new line
            half = 0.0 if "stroke:none" in match[3] else pen / 2
            ink = [(float(x), float(y)) for d in re.findall(r'\sd="([^"]*)"', match[3])
                   for x, y in re.findall(r"(-?[\d.]+)[ ,](-?[\d.]+)", d)]
            if row < len(rows) and row not in found:
                left, top, right, bottom = grown(box_of(ink), half) if ink else (
                    0.0, base - rows[row][1][0], length, base)
                found[row] = (length, left, right, base - top, bottom - base, pen)
        for i, key in enumerate(rows):
            if i not in found:
                raise NotCheckedError(f"KiCad plotted no text for {key[0]!r}")
            self.metrics[key] = found[i]


# --------------------------------------------------------------------------- netlist

@dataclass
class Netlist:
    """KiCad's netlist without `#` references."""

    parts: Counter
    values: dict[str, str]
    nets: list[tuple[str, frozenset[str]]]  # name, pins as "REF.NUMBER"

    def where(self) -> dict[str, set[int]]:
        """Pin -> the nets it is on: more than one only if a part repeats a pin number."""
        out = defaultdict(set)
        for i, (_, pins) in enumerate(self.nets):
            for pin in pins:
                out[pin].add(i)
        return out

    def key(self) -> tuple:
        """The circuit. Net names stay out: KiCad makes some of them up anew in each run."""
        return (sorted(self.parts.items()), self.values, sorted(sorted(p) for _, p in self.nets))


def read_netlist(kicad: KiCad, root: Path, project: Project) -> Netlist:
    out = kicad.folder() / "n.xml"
    kicad.run(["sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(root)], out)
    try:
        tree = ET.parse(out)
    except ET.ParseError as exc:
        raise NotCheckedError(f"KiCad's netlist is not XML: {exc}") from exc
    # KiCad lists two symbols of one reference as one part, so they are counted on the sheets.
    units = Counter((ref, unit) for _, _, ref, unit in project.placed())
    drawn = Counter()
    for (ref, _), times in units.items():
        drawn[ref] = max(drawn[ref], times)
    parts, values, nets = Counter(), {}, []
    for comp in tree.iter("comp"):
        ref = comp.get("ref", "")
        if not ref.startswith("#"):
            parts[ref] = max(drawn[ref], 1)
            values[ref] = comp.findtext("value", "")
    for net in tree.iter("net"):
        pins = frozenset(f"{n.get('ref')}.{n.get('pin')}" for n in net.iter("node")
                         if not n.get("ref", "").startswith("#"))
        if pins:
            nets.append((net.get("name", ""), pins))
    real = sum(not ref.startswith("#") for ref in drawn)
    if real and not parts:
        raise NotCheckedError(f"KiCad's netlist is empty although {real} parts are drawn")
    return Netlist(parts, values, nets)


def became(old: Netlist, new: Netlist) -> set[tuple[int, int]]:
    """Which original net lives on in which candidate net: (index, index) for every pin on both sides.

    A pin number that a part has once says so itself. Where a part repeats a number, KiCad does not
    tell which of the pins is on which net. Nets that hold the same pins then go together, the rest by
    what they share; but each net of that number gets a partner, on both sides, so that one net too few
    or too many always shows. There is a net with two partners exactly when the groups differ.
    """
    old_at, new_at = old.where(), new.where()
    both = old_at.keys() & new_at.keys()
    alike = defaultdict(list)
    for j, (_, pins) in enumerate(new.nets):
        alike[pins & both].append(j)
    twin = {i: alike[pins & both].pop() for i, (_, pins) in enumerate(old.nets) if alike[pins & both]}
    links: Counter = Counter()

    def fit(pair: tuple[int, int]) -> tuple:
        ours, theirs = old.nets[pair[0]][1], new.nets[pair[1]][1]
        return (links[pair], len(ours & theirs), sorted(ours), sorted(theirs))

    for pin in sorted(both, key=lambda p: (len(old_at[p]) + len(new_at[p]), p)):
        pairs = {(i, twin[i]) for i in old_at[pin] if twin.get(i) in new_at[pin]}
        ours, theirs = old_at[pin] - {i for i, _ in pairs}, new_at[pin] - {j for _, j in pairs}
        while ours or theirs:
            best = max(product(ours or old_at[pin], theirs or new_at[pin]), key=fit)
            pairs.add(best)
            ours, theirs = ours - {best[0]}, theirs - {best[1]}
        links.update(pairs)
    return set(links)


def compare_netlists(old: Netlist, new: Netlist) -> dict:
    """Same parts, same pins, and the pins joined in the same groups. Names are only reported.

    An original net of one pin can be open only if the part repeats that pin's number: then the net
    held several pins, which KiCad lists as one.
    """
    old_at, new_at = old.where(), new.where()
    shorts, opens = [], []
    links = became(old, new)
    for j, (name, pins) in enumerate(new.nets):
        hit = [i for i, k in links if k == j]
        if len(hit) > 1:
            shorts.append({"candidate_net": name, "original_nets": sorted(old.nets[i][0] for i in hit),
                           "pins": sorted(pins)})
    for i, (name, pins) in enumerate(old.nets):
        hit = [k for h, k in links if h == i]
        if len(hit) > 1:
            opens.append({"original_net": name, "candidate_nets": sorted(new.nets[k][0] for k in hit),
                          "pins": sorted(pins)})
    new_names = defaultdict(set)
    for name, pins in new.nets:
        new_names[pins].add(name)
    renamed = [{"original": n, "candidate": sorted(new_names[p])} for n, p in old.nets
               if p in new_names and n not in new_names[p]]
    changed = [r for r in sorted(old.values) if r in new.values and old.values[r] != new.values[r]]
    out = {
        "checked": True, "equivalent": False,
        "parts_missing": sorted((old.parts - new.parts).elements()),
        "parts_extra": sorted((new.parts - old.parts).elements()),
        "pins_missing": sorted(set(old_at) - set(new_at)), "pins_extra": sorted(set(new_at) - set(old_at)),
        "shorts": sum(len(s["original_nets"]) - 1 for s in shorts),
        "opens": sum(len(o["candidate_nets"]) - 1 for o in opens),
        "short_detail": shorts, "open_detail": opens, "values_changed": changed,
        "value_detail": [{"ref": r, "original": old.values[r], "candidate": new.values[r]} for r in changed],
        "net_names_changed": len(renamed), "net_name_detail": renamed,
    }
    out["equivalent"] = not any(out[k] for k in ("parts_missing", "parts_extra", "pins_missing",
                                                 "pins_extra", "shorts", "opens"))
    return out


# --------------------------------------------------------------------------- ERC

PIN_ITEM = re.compile(r"^Symbol (.+?) (?:Hidden )?[Pp]in (\[[^\]]*\]|\S*) ?\[")


def place_said(item: dict) -> Point:
    """An ERC item's position as the report has it, in the report's own unit."""
    return tuple(item.get("pos", {}).get(k, 0) for k in ("x", "y"))


def anchors(project: Project) -> list[Point]:
    """The places a sheet gives its objects: symbols, labels, sheet pins, both ends of wires."""
    found = [nums(at)[:2] for tree in project.trees.values() for node in tree
             if isinstance(node, list) and node[0] != "lib_symbols"
             for at in (*kids(node, "at"), *kids(kid(node, "pts"), "xy"),
                        *(kid(p, "at") for p in kids(node, "pin") if kid(p, "at")))]
    return [(at[0], at[1]) for at in found if len(at) == 2]


def erc_unit(said: list[Point], known: list[Point], by: float) -> int:
    """The millimetres in one unit of a report's positions: 100 up to KiCad 10.0.1, 1 in 10.0.9.

    Both reports say "mm", so the sheet has to tell: the unit is the one that puts the items beside
    things that are drawn there. `said` are the positions as reported, `known` the `anchors` of a sheet
    that stood `by` mm further right. When the better unit still leaves the items half as far from
    everything as the worse one does, or half as far as they are from the sheet's corner, it is neither.
    """
    said = [p for p in said if p != (0, 0)]  # an item without a place says nothing
    if not said:
        return 1
    if not known:
        raise NotCheckedError("the unit of the places in KiCad's ERC report cannot be told: nothing is drawn")

    def off(unit: int) -> float:
        return sum(min(math.dist((x * unit - by, y * unit), k) for k in known) for x, y in said)

    best, other = sorted(ERC_UNITS, key=off)
    if off(best) >= min(off(other), sum(math.hypot(x, y) * best for x, y in said)) / 2:
        raise NotCheckedError("the unit of the places in KiCad's ERC report cannot be told: "
                              "they fit the sheet neither in mm nor in hundredths")
    return best


def read_erc(kicad: KiCad, project: Project, in_place: Netlist) -> dict:
    """KiCad's ERC under its default settings, run ERC_RUNS times.

    KiCad 10.0.1 does not answer alike each time: on one unchanged file an item can be missing from,
    or extra in, a tenth of the runs. It also loses single items each time a sheet stands at certain
    places, others for each item; a part whose x equals its y is one case. One run, or five at one
    place, would hide an error or invent one, so each run gets a copy moved a step further right.
    """
    symbols, known = Symbols(project), anchors(project)

    def once(by: float) -> tuple[list[dict], list[str]]:
        root = kicad.stage(project, neutral=True, by=by)
        if read_netlist(kicad, root, project).key() != in_place.key():
            raise NotCheckedError("the netlist changes under KiCad's default project settings")
        out = kicad.folder() / "e.json"
        kicad.run(["sch", "erc", "--format", "json", "--severity-all", "--units", "mm", "-o", str(out),
                   str(root)], out)
        found = []
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
            unit = erc_unit([place_said(i) for s in report["sheets"] for v in s["violations"] for i in v["items"]],
                            known, by)
            for path, uuids, item in ((s["path"], s.get("uuid_path", ""), v)
                                      for s in report["sheets"] for v in s["violations"]):
                for part in item["items"]:
                    x, y = place_said(part)
                    part["at"] = (x * unit - by, y * unit)
                    part["description"] = symbols.right_reference(part, uuids)
                found.append({"type": item["type"], "severity": item["severity"], "sheet": path,
                              "says": item["description"], "items": [i["description"] for i in item["items"]],
                              "at": [round(v, 3) for v in (item["items"] or [{"at": (0, 0)}])[0]["at"]],
                              "names": sorted(filter(None, (erc_name(i, symbols, uuids) for i in item["items"])))})
        except (ValueError, KeyError) as exc:
            raise NotCheckedError(f"KiCad's ERC report cannot be read: {exc!r}") from exc
        return found, sorted(c.get("key", "") for c in report.get("ignored_checks", []))

    with ThreadPoolExecutor(ERC_RUNS) as pool:
        done = [f.result() for f in [pool.submit(once, i * ERC_STEP) for i in range(ERC_RUNS)]]
    runs = [[i for i in found if i["type"] not in MACHINE_TYPES] for found, _ in done]
    kinds = [Counter(i["type"] for i in run) for run in runs]
    typical = {t: sorted(k[t] for k in kinds)[ERC_RUNS // 2] for t in set().union(*kinds)}
    usual = min(range(ERC_RUNS), key=lambda i: sum(abs(kinds[i][t] - n) for t, n in typical.items()))
    left_out = Counter(i["type"] for i in done[usual][0] if i["type"] in MACHINE_TYPES)
    return {"runs": runs, "kept": runs[usual], "types": dict(sorted(kinds[usual].items())),
            "left_out": dict(left_out), "ignored": done[0][1],
            "unstable": sorted({t for k in kinds for t in k | kinds[0] if k[t] != kinds[0][t]})}


class Symbols:
    """Finds the symbol that an ERC item is about.

    No single mark in the report will do: uuids may be absent or repeated, `#` references too, and
    where two sheets share uuids (two uses of one file) KiCad 10.0.1 can name the part of the other.
    """

    def __init__(self, project: Project) -> None:
        self.all = [(path, ref, nums(kid(node, "at"))[:2], node, {val(n, "uuid") for n in (node, *kids(node, "pin"))})
                    for node, path, ref, _ in project.placed()]

    def find(self, item: dict, path: str) -> tuple[str, list] | None:
        """Reference and node. The sheet counts most, then the uuid, the reference, the distance."""
        said, uuid = re.match(r"Symbol (\S+)", item["description"]), item.get("uuid")
        fits = [s for s in self.all if said and (uuid in s[4] or said[1] == s[1])]
        best = min(fits, default=None, key=lambda s: (
            path != s[0], uuid not in s[4], said[1] != s[1], math.dist(item["at"], s[2])))
        return best and (best[1], best[3])

    def right_reference(self, item: dict, path: str) -> str:
        """The item's text, with the reference the part has on the sheet the item is listed under."""
        found, says = self.find(item, path), item["description"]
        return re.sub(r"^Symbol \S+", lambda _: f"Symbol {found[0]}", says) if found else says


def erc_name(item: dict, symbols: Symbols, path: str) -> tuple[str, ...] | None:
    """What an ERC item names: a pin, a part, a power symbol's value or a label's text.

    Pins stacked under one number, `[1-3]`, are in the netlist one by one: the first stands for all.
    """
    says = item["description"]
    pin = PIN_ITEM.match(says)
    symbol = re.match(r"^Symbol (\S+)", says)
    if symbol and symbol[1].startswith("#"):
        found = symbols.find(item, path)
        return ("power", unescape(prop(found[1], "Value")) if found else "")
    if pin:
        return ("pin", f"{pin[1]}." + re.sub(r"^\[\s*([^\s,\]-]+).*", r"\1", pin[2]))
    if symbol:
        return ("symbol", symbol[1])
    quoted = re.search(r"'(.*)'", says, re.DOTALL)
    if quoted:
        return ("label", unescape(quoted[1]))
    return None  # wires, junctions, markers: only their place and length could tell them apart


def short_name(net: str) -> str:
    """The label behind a net name: `/sheet/SDA` -> `SDA`."""
    return unescape(net.rsplit("/", 1)[-1])


def compare_erc(old: dict, new: dict, old_net: Netlist, new_net: Netlist) -> dict:
    """Count the violations that only one side has.

    Two violations are the same when type, severity and the names in them agree, or type, severity and
    the nets of the named pins and labels: KiCad names one pin of a net at fault, and which one depends
    on the order of the file. A net that holds the same pins under another name is the same net, so its
    label text is translated first. Because KiCad's answer varies between runs, an item is new when the
    candidate shows more of it in most runs than the original does in any; `fixed` is the mirror image.
    """
    rename: dict[str, set[str]] = defaultdict(set)
    old_names = {pins: name for name, pins in old_net.nets}
    for name, pins in new_net.nets:
        if pins in old_names:
            rename[short_name(name)].add(short_name(old_names[pins]))
    same = Groups()

    def exact(item: dict, side: Netlist) -> tuple:
        names = [(kind, next(iter(rename[text])) if side is new_net and kind in ("label", "power")
                  and len(rename.get(text, ())) == 1 else text) for kind, text in item["names"]]
        return (item["type"], item["severity"], tuple(sorted(names)))

    def by_net(item: dict, by_pin: dict, by_name: dict) -> tuple | None:
        nets, rest = set(), []
        for kind, text in item["names"]:
            here = by_pin.get(text) if kind == "pin" else by_name.get(text) if kind != "symbol" else None
            if here:
                nets |= here
            elif kind != "power" and item["type"] != "multiple_net_names":  # that one names any two labels
                rest.append((kind, text))
        says = item["says"] if item["type"] == "pin_to_pin" else ""  # it names the two pin types
        return (item["type"], item["severity"], frozenset(nets), says, tuple(rest)) if nets else None

    keyed = []
    for side, net in ((old, old_net), (new, new_net)):
        by_pin, by_name = defaultdict(set), defaultdict(set)
        for name, pins in net.nets:
            by_name[short_name(name)].add(pins)
            for pin in pins:
                by_pin[pin].add(pins)
        for item in (i for run in side["runs"] for i in run):
            key = exact(item, net)
            same.join(key, by_net(item, by_pin, by_name) or key)
        keyed.append([[(exact(i, net), i) for i in run] for run in side["runs"]])

    def surplus(runs: list, others: list) -> list[dict]:
        counts, ceiling = ([Counter(same.find(k) for k, _ in run) for run in r] for r in (runs, others))
        known = {k for run in others for k, _ in run}
        out = []
        for group in dict.fromkeys(g for c in counts for g in c):
            usual = sorted(c[group] for c in counts)[len(counts) // 2]
            extra = usual - max(c[group] for c in ceiling)
            if extra > 0:
                run = runs[next(i for i, c in enumerate(counts) if c[group] == usual)]
                items = sorted((i for i in run if same.find(i[0]) == group), key=lambda i: i[0] in known)
                out += [i for _, i in items[:extra]]
        return out

    added, gone = surplus(keyed[1], keyed[0]), surplus(keyed[0], keyed[1])
    errors = [sum(i["severity"] == "error" for i in items) for items in (added, gone)]
    return {"checked": True, "new_errors": errors[0], "new_warnings": len(added) - errors[0],
            "fixed_errors": errors[1], "fixed_warnings": len(gone) - errors[1],
            "new_detail": public(added), "fixed_detail": public(gone),
            "original": old["types"], "candidate": new["types"], "left_out_types": list(MACHINE_TYPES),
            "left_out": {"original": old["left_out"], "candidate": new["left_out"]},
            "ignored": new["ignored"], "erc_runs": ERC_RUNS,
            "unstable": {"original": old["unstable"], "candidate": new["unstable"]}}


# --------------------------------------------------------------------------- geometry

# How the sheet (y down) turns by 90 degrees counter-clockwise steps: x' = ax + by, y' = cx + dy.
TURN = {0: (1, 0, 0, 1), 90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}


def apply(m: tuple, p: Point) -> Point:
    return (m[0] * p[0] + m[1] * p[1], m[2] * p[0] + m[3] * p[1])


def pose(node: list) -> tuple:
    """A symbol's matrix: KiCad turns it first, then mirrors it on the sheet."""
    a, b, c, d = TURN[round((nums(kid(node, "at")) + [0, 0, 0])[2]) % 360]
    axis = val(node, "mirror")
    if "x" in axis:
        c, d = -c, -d
    if "y" in axis:
        a, b = -a, -b
    return (a, b, c, d)


def box_of(points: Iterable[Point]) -> Box:
    xs, ys = zip(*points, strict=True)
    return (min(xs), min(ys), max(xs), max(ys))


def grown(box: Box, by: float) -> Box:
    return (box[0] - by, box[1] - by, box[2] + by, box[3] + by)


def place(box: Box, matrix: tuple, at: Point) -> Box:
    """Turn a box about its anchor and put the anchor on the sheet."""
    corners = [apply(matrix, p) for p in ((box[0], box[1]), (box[2], box[3]))]
    return box_of([(x + at[0], y + at[1]) for x, y in corners])


def union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def arc_points(start: Point, mid: Point, end: Point) -> list[Point]:
    """The ends of an arc and each of its circle's four extreme points that lies on it."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    det = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(det) < 1e-9:
        return [start, mid, end]
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ox = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / det
    oy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / det
    radius = math.hypot(ax - ox, ay - oy)

    def turn(p: Point) -> float:
        return (math.atan2(p[1] - oy, p[0] - ox) - math.atan2(ay - oy, ax - ox)) % math.tau

    backwards = turn(mid) > turn(end)
    out = [start, mid, end]
    for x, y in ((1, 0), (0, 1), (-1, 0), (0, -1)):
        point = (ox + radius * x, oy + radius * y)
        if (turn(point) > turn(end)) if backwards else (turn(point) < turn(end)):
            out.append(point)
    return out


def graphic_points(shape: list) -> list[Point]:
    """Points whose box is the box of a lib symbol's graphic (pen width not included)."""
    def xy(name: str) -> Point:
        return tuple((nums(kid(shape, name)) + [0, 0])[:2])

    if shape[0] == "rectangle":
        return [xy("start"), xy("end")]
    if shape[0] == "circle":
        (x, y), r = xy("center"), float(val(shape, "radius", "0"))
        return [(x - r, y - r), (x + r, y + r)]
    if shape[0] == "arc":
        if not kid(shape, "mid"):
            raise NotCheckedError("a symbol has an arc without a middle point")
        return arc_points(xy("start"), xy("mid"), xy("end"))
    points = [tuple(nums(p)[:2]) for p in kids(kid(shape, "pts"), "xy")]
    if shape[0] == "bezier" and len(points) == 4:
        steps = [i / 32 for i in range(33)]
        weights = [((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3) for t in steps]
        points = [tuple(sum(w * p[k] for w, p in zip(ws, points, strict=True)) for k in (0, 1)) for ws in weights]
    return points


# --------------------------------------------------------------------------- the drawing

@dataclass
class Item:
    """One object with a box. `letters` is the text alone where `box` also holds a label's outline."""

    kind: str  # body, sheet, or a text kind
    name: str
    box: Box
    letters: Box
    owner: int = 0  # id() of the node it belongs to: a file may give one uuid to several
    text: str | None = None  # what a text says
    ref: str | None = None  # the part a body or a field belongs to
    anchor: Point | None = None  # where a label meets its wire
    pins: list[tuple[Point, Point]] = field(default_factory=list)  # ends, and a point 1 mm further out
    shapes: list[Box] = field(default_factory=list)  # a body's graphics one by one, without the pen

    def show(self) -> str:
        return f"{self.kind} {self.name}"


@dataclass
class Drawing:
    """What one sheet file shows."""

    bodies: list[Item] = field(default_factory=list)
    texts: list[Item] = field(default_factory=list)
    sheets: list[Item] = field(default_factory=list)
    segments: list[tuple[Point, Point]] = field(default_factory=list)
    junctions: list[Point] = field(default_factory=list)
    names: list[tuple[str, Point, bool]] = field(default_factory=list)  # net name, place, pin only
    symbols: int = 0
    notes: set[str] = field(default_factory=set)


BRACES = {"slash": "/", "backslash": "\\", "space": " ", "colon": ":", "lt": "<", "gt": ">",
          "dblquote": '"', "brace": "{", "tab": "\t", "return": "\n", "bar": "|"}


def unescape(text: str) -> str:
    """KiCad writes `/` in a name as `{slash}` and so on."""
    return re.sub(r"\{(\w+)\}", lambda m: BRACES.get(m[1], m[0]), text)


def font_of(node: list) -> tuple:
    """(height, width, bold, italic, face, thickness, weight) of a text's `effects`. The weight is the
    pen KiCad reckons with when it places a text; it draws a text of no stated weight with another."""
    font = kid(kid(node, "effects"), "font")
    size = nums(kid(font, "size")) or [1.27, 1.27]
    bold, thick = flag(font, "bold"), float(val(font, "thickness", "0"))
    return (size[0], size[-1], bold, flag(font, "italic"), val(font, "face"), thick,
            min(thick or size[-1] / (5 if bold else 8), min(size) / 4))


def justify_of(node: list) -> tuple[str, str]:
    words = kid(kid(node, "effects"), "justify")
    return (next((w for w in ("left", "right") if w in words), "center"),
            next((w for w in ("top", "bottom") if w in words), "center"))


class SheetReader:
    """Turns one parsed sheet file into boxes, texts and wires. All constants below were read off
    KiCad 10's own SVG plots of probe sheets; `boxes` lets anyone check them again."""

    def __init__(self, kicad: KiCad, project: Project, path: Path) -> None:
        self.kicad, self.project, self.tree = kicad, project, project.trees[path]
        self.uuids, self.sheet_path = project.uses[path][0]
        self.lib = {s[1]: s for s in kids(kid(self.tree, "lib_symbols"), "symbol")}
        self.gap = project.drawing("text_offset_ratio", 0.15)
        self.margin = project.drawing("label_size_ratio", 0.375)
        self.pen = project.drawing("default_line_thickness", DEFAULT_PEN) * MIL
        title = kid(self.tree, "title_block")
        names = self.sheet_path.strip("/").split("/")
        self.scope = {**project.settings.get("text_variables", {}), "SHEETNAME": names[-1] or "Root",
                      "SHEETPATH": self.sheet_path, "SHEETFILE": path.name, "FILENAME": path.name,
                      "PROJECTNAME": project.root.stem, "TITLE": val(title, "title"),
                      "REVISION": val(title, "rev"), "ISSUE_DATE": val(title, "date"),
                      "COMPANY": val(title, "company"), "##": str(len(project.uses)),
                      **{f"COMMENT{c[1]}": c[2] for c in kids(title, "comment") if len(c) > 2}}
        self.out = Drawing()

    def read(self) -> Drawing:
        out = self.out
        for node in kids(self.tree, "symbol"):
            self.symbol(node)
        for node in kids(self.tree, "sheet"):
            self.sheet(node)
        for node in kids(self.tree, "label", "global_label", "hierarchical_label", "netclass_flag",
                         "directive_label"):
            self.label(node)
        for node in kids(self.tree, "text"):
            font, (h, v), (x, y, angle) = self.font(node), justify_of(node), (nums(kid(node, "at")) + [0])[:3]
            box = self.block(self.resolve(node[1]), font, h, v)
            # KiCad draws free text 0.25 mm above its anchor, whichever way it reads
            self.add_text("text", node[1], place(box, TURN[round(angle) % 180], (x, y - 0.25)), 0)
        cells = [c for t in kids(self.tree, "table") for c in kids(kid(t, "cells"), "table_cell")]
        for node in (*kids(self.tree, "text_box"), *cells):
            self.text_box(node)
        for node in kids(self.tree, "wire"):
            points = [tuple(nums(p)[:2]) for p in kids(kid(node, "pts"), "xy")]
            out.segments += [(a, b) for a, b in pairwise(points) if math.dist(a, b) > 1e-6]
        out.junctions = [tuple(nums(kid(j, "at"))[:2]) for j in kids(self.tree, "junction")]
        return out

    # ---- texts

    def resolve(self, text: str, scope: dict[str, str] | None = None) -> str:
        """Replace `${NAME}`; one that is not known stays as it is and is noted."""
        known = {k.upper(): v for k, v in {**self.scope, **(scope or {})}.items()}
        for _ in range(3):
            text = re.sub(r"\$\{([^${}]*)\}", lambda m: known.get(m[1].upper(), m[0]), text)
        if "${" in text:
            self.out.notes.add(f"text variable not resolved: {text!r}")
        return text

    def add_text(self, kind: str, text: str, box: Box, owner: int, letters: Box | None = None,
                 anchor: Point | None = None, ref: str | None = None) -> None:
        if box[2] - box[0] > 1e-6 and box[3] - box[1] > 1e-6:
            self.out.texts.append(Item(kind, repr(text), box, letters or box, owner, text, ref, anchor))

    def font(self, node: list) -> tuple:
        """`font_of`, with the project's pen written out where it is not KiCad's default: strings are
        measured on a sheet without a project."""
        font = font_of(node)
        plain = font[5] or font[2] or abs(self.pen - DEFAULT_PEN * MIL) < 1e-6
        return font if plain else (*font[:5], self.pen, font[6])

    def block(self, text: str, font: tuple, h: str, v: str) -> Box:
        """The box of a text that reads to the right, its anchor at (0, 0)."""
        size, lines = font[0], text.split("\n")
        sizes = [self.kicad.text(line, font) for line in lines]
        # KiCad does not set a text back by the whole of its `textLength`
        backs = [s[0] - 1.685 * s[5] + 0.2 * font[1] for s in sizes]
        shift, pitch = {"left": 0.0, "center": -0.5, "right": -1.0}[h], 1.61 * size
        base = {"bottom": 1 - len(lines), "center": (1 - len(lines)) / 2, "top": 0}[v] * pitch
        base += {"bottom": 0.0, "center": 0.585, "top": 1.17}[v] * size
        rows = [(shift * back + s[1], base + i * pitch - s[3], shift * back + s[2], base + i * pitch + s[4])
                for i, (s, back) in enumerate(zip(sizes, backs, strict=True)) if s[0]]
        return box_of([p for r in rows for p in (r[:2], r[2:])]) if rows else (0.0, 0.0, 0.0, 0.0)

    def fields(self, node: list, owner: int, kinds: dict[str, str], scope: dict[str, str],
               symbol_pose: tuple | None = None, ref: str | None = None) -> None:
        """Visible fields of a symbol, a sheet or a label.

        KiCad keeps a symbol field's angle and justification in the symbol's own frame and then writes
        the text upright about the centre of the box that results; elsewhere they apply directly.
        """
        for item in kids(node, "property"):
            name, raw = property_pair(item)
            if flag(kid(item, "effects"), "hide") or val(item, "hide") == "yes" or raw in ("", "~"):
                continue
            if name == "Intersheetrefs":
                if self.project.drawing("intersheets_ref_show", 0):
                    self.out.notes.add("inter-sheet references are shown and not measured")
                continue
            text = scope.get(name.upper(), unescape(self.resolve(raw, scope)))
            if name in ("Sheetfile", "Sheet file"):
                text = f"File: {text}"
            elif flag(item, "show_name"):
                text = f"{name}: {text}"
            font, (h, v) = self.font(item), justify_of(item)
            x, y, angle = (nums(kid(item, "at")) + [0, 0, 0])[:3]
            turned = round(angle) % 180
            if symbol_pose is None:
                box = place(self.block(text, font, h, v), TURN[turned], (x, y))
            else:
                box = self.block(text, font, "center", "center")
                half = 0.415 * font[0] + 1.245 * font[6] + (text.count("\n") * 1.61 * font[0]) / 2
                length, *_, pen = max(self.kicad.text(line, font) for line in text.split("\n"))
                reach = (length - PAD * pen + 3 * font[6]) / 2 if length else 0.0
                centre = ({"left": 1, "center": 0, "right": -1}[h] * reach,
                          {"bottom": -1, "center": 0, "top": 1}[v] * half)
                dx, dy = apply(symbol_pose, apply(TURN[turned], centre))
                upright = (turned == 0) == (symbol_pose[0] != 0)
                box = place(box, TURN[0 if upright else 90], (x + dx, y + dy))
            self.add_text(kinds.get(name, "field"), text, box, owner, ref=ref)

    def text_box(self, node: list) -> None:
        """Wrap the words as KiCad does, then set them inside the frame's margins."""
        x, y, angle = (nums(kid(node, "at")) + [0, 0, 0])[:3]
        wide, high = (nums(kid(node, "size")) + [0, 0])[:2]
        font, (h, v) = self.font(node), justify_of(node)
        left, top, right, bottom = (nums(kid(node, "margins")) + [0.75 * font[0]] * 4)[:4]
        upright = round(angle) % 180 == 0
        across, down = (wide, high) if upright else (high, wide)

        def length(string: str) -> float:
            return self.kicad.text(string, font)[0]

        space, pad = length("n n") - length("nn"), 2 * length("n") - length("nn")
        lines = []
        for paragraph in self.resolve(node[1]).split("\n"):
            line, used = "", 0.0
            for word in paragraph.split(" "):
                add = max(length(word) - pad, 0.0)
                if line and used + space + add > across - left - right:
                    lines.append(line)
                    line, used = word, add
                else:
                    line, used = (f"{line} {word}", used + space + add) if line else (word, add)
            lines.append(line)
        box = self.block("\n".join(lines), font, h, v)
        dx = {"left": left, "center": (left + across - right) / 2, "right": across - right}[h]
        dy = {"top": top, "center": (top + down - bottom) / 2, "bottom": down - bottom}[v]
        box = (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
        self.add_text("text_box", node[1], place(box, TURN[0 if upright else 90], (x, y if upright else y + high)), 0)

    def label(self, node: list, sheet: int = 0) -> None:
        """A label of any kind, or a sheet pin (`sheet` is then its block): letters plus outline.

        KiCad takes only "level or upright" from the angle; which way the label runs from its anchor
        is its justification. Lengths scale with the text size.
        """
        kind, text = "sheet_pin" if sheet else node[0], unescape(self.resolve(node[1]))
        x, y, angle = (nums(kid(node, "at")) + [0, 0, 0])[:3]
        at, font, (h, v) = (x, y), self.font(node), justify_of(node)
        size, shape, owner = font[0], val(node, "shape"), sheet or id(node)
        turn, backwards = round(angle) % 180, h == "right"
        if kind in ("netclass_flag", "directive_label"):
            reach, half = {"dot": (0.3556, 0.3556), "diamond": (0.508, 1.016),
                           "rectangle": (0.4064, 0.8128)}.get(shape, (0.508, 0.508))
            box = (-half, -float(val(node, "length", "2.54")) - reach, half, 0.0)
            self.add_text(kind, text or prop(node, "Netclass", "Net Class"),
                          place(box, TURN[turn + 180 * backwards], at), owner, anchor=at)
        else:
            start, lift, outline = 0.0, -self.gap * size - font[6], None
            if kind == "global_label":
                tips = {"input": 1, "output": 1, "bidirectional": 2, "tri_state": 2}.get(shape, 0)
                tail = shape in ("input", "bidirectional", "tri_state")
                start, lift = (self.margin + (0.75 if tail else 0)) * size, 0.0715 * size
                length, *_, pen = self.kicad.text(text, font)
                letters, tip = length - PAD * pen, (0.5 + self.margin) * size
                outline = (letters + 2 * self.margin * size + 4 * font[6] + tips * tip, tip + font[6])
            elif kind != "label":  # hierarchical label, sheet pin
                start, lift, outline = font[1] + self.gap * size, 0.0, (font[1], size / 2)
            way = -1 if backwards else 1
            box = self.block(text, font, h, v)
            box = letter_box = place((box[0] + way * start, box[1] + lift, box[2] + way * start, box[3] + lift),
                                     TURN[turn], at)
            if outline:
                flag_box = box_of([(0, -outline[1]), (way * outline[0], outline[1])])
                box = union(box, place(grown(flag_box, self.kicad.text(text, font)[-1] / 2), TURN[turn], at))
            self.add_text(kind, text, box, owner, letter_box, at)
            if not sheet:
                self.out.names.append((text, at, False))
        if not sheet:
            self.fields(node, owner, {}, {})

    # ---- symbols and sheet blocks

    def lib_parts(self, name: str, seen: tuple[str, ...] = ()) -> list[tuple[int, int, list]]:
        """(unit, body style, contents) of a lib symbol, its parent's included when it extends one."""
        symbol = self.lib.get(name)
        if symbol is None or name in seen:
            return []
        parent = val(symbol, "extends")
        out = []
        if parent:
            full = parent if parent in self.lib else f"{name.rpartition(':')[0]}:{parent}"
            out = self.lib_parts(full, (*seen, name))
        for sub in kids(symbol, "symbol"):
            unit, style = sub[1].rsplit("_", 2)[1:]
            out.append((int(unit), int(style), sub))
        return out

    def pen_of(self, shape: list) -> float:
        """The width of a graphic's outline: 0 stands for the default, less than 0 for no outline."""
        width = (nums(kid(kid(shape, "stroke"), "width")) or [0.0])[0]
        return max(width or self.pen, 0.0)

    def symbol(self, node: list) -> None:
        self.out.symbols += 1
        matrix, at = pose(node), tuple(nums(kid(node, "at"))[:2])
        reference, unit = self.project.instance(node, self.uuids)
        style = int(val(node, "body_style", val(node, "convert", "1")))
        lib_name = val(node, "lib_name") or val(node, "lib_id")
        parts = self.lib_parts(lib_name)
        if not parts:
            self.out.notes.add(f"{reference}: symbol {lib_name} is not in the sheet's lib_symbols; no body")
        drawn = [s for u, b, s in parts if u in (0, unit) and b in (0, style)]
        units = len({u for u, _, _ in parts if u})
        shown = reference + (chr(64 + unit) if units > 1 else "")  # U1A, U1B ...

        def on_sheet(p: Point) -> Point:
            x, y = apply(matrix, (p[0], -p[1]))  # y points up in lib_symbols, down on the sheet
            return (x + at[0], y + at[1])

        drawn_with = [(box_of(map(on_sheet, points)), self.pen_of(g)) for s in drawn
                      for g in kids(s, "rectangle", "circle", "arc", "polyline", "bezier")
                      if "private" not in g[1:3] and (points := graphic_points(g))]
        shapes = [box for box, _ in drawn_with]
        ends = [(nums(kid(p, "at")) + [0])[:3] for s in drawn for p in kids(s, "pin")]
        pins = [(on_sheet((x, y)), on_sheet((x - math.cos(math.radians(a)), y - math.sin(math.radians(a)))))
                for x, y, a in ends]
        owner = id(node)
        value = prop(node, "Value")
        name = f"{shown} ({value})" if reference.startswith("#") else shown
        if shapes:
            box = box_of([c for s, pen in drawn_with for c in (grown(s, pen / 2)[:2], grown(s, pen / 2)[2:])])
            self.out.bodies.append(Item("body", name, box, box, owner, ref=reference, pins=pins, shapes=shapes))
        if kid(self.lib.get(lib_name, []), "power"):
            self.out.names += [(unescape(value), end, True) for end, _ in pins]
        scope = {n.upper(): v for n, v in map(property_pair, kids(node, "property"))}
        scope = {k: v for k, v in scope.items() if k not in ("REFERENCE", "VALUE")}
        scope |= {"REFERENCE": shown, "UNIT": str(unit), "SYMBOL_NAME": lib_name.rpartition(":")[2],
                  "DNP": "DNP" if val(node, "dnp") == "yes" else ""}
        scope["VALUE"] = unescape(self.resolve(value, scope))
        plain = {k: v for k, v in scope.items() if "${" not in v}
        self.fields(node, owner, {"Reference": "reference", "Value": "value"}, plain, matrix, reference)

    def sheet(self, node: list) -> None:
        (x, y), (w, h), owner = nums(kid(node, "at"))[:2], nums(kid(node, "size"))[:2], id(node)
        box = (x, y, x + w, y + h)
        self.out.sheets.append(Item("sheet", repr(prop(node, "Sheetname", "Sheet name")), box, box, owner))
        self.fields(node, owner, {"Sheetname": "sheet_name", "Sheetfile": "sheet_file"}, {})
        for pin in kids(node, "pin"):
            self.label(pin, sheet=owner)


# --------------------------------------------------------------------------- wires

@dataclass
class Run:
    """A wire as drawn: collinear pieces of one net that touch, joined."""

    a: Point
    b: Point
    net: int

    def show(self) -> str:
        return f"wire ({self.a[0]:g}, {self.a[1]:g})-({self.b[0]:g}, {self.b[1]:g})"


def off_line(p: Point, a: Point, b: Point) -> float:
    """Distance of a point from the line through a and b."""
    return abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / math.dist(a, b)


def on_segment(p: Point, a: Point, b: Point) -> bool:
    t = (p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])
    return off_line(p, a, b) < NEAR and -1e-6 <= t <= math.dist(a, b) ** 2 + 1e-6


def shared_length(a: tuple[Point, Point], b: tuple[Point, Point]) -> float | None:
    """How far two collinear segments run together (negative: the gap); None if not collinear."""
    long, short = (a, b) if math.dist(*a) >= math.dist(*b) else (b, a)
    if max(off_line(p, *long) for p in short) > NEAR:
        return None
    size = math.dist(*long)
    ux, uy = (long[1][0] - long[0][0]) / size, (long[1][1] - long[0][1]) / size
    t = sorted((p[0] - long[0][0]) * ux + (p[1] - long[0][1]) * uy for p in short)
    return min(size, t[1]) - max(0.0, t[0])


def wire_runs(drawing: Drawing) -> list[Run]:
    """Find the nets as drawn, then join each net's collinear pieces.

    KiCad joins wires at shared ends and under junction dots only: a wire end on the middle of another
    wire, or two wires lying on each other, are not connected. Checked against its netlist.
    """
    segments = drawing.segments
    nets = Groups()
    for i, ends in enumerate(segments):
        for x, y in ends:
            nets.join(i, ("point", round(x, 3), round(y, 3)))
    for dot in drawing.junctions:
        for i, ends in enumerate(segments):
            if on_segment(dot, *ends):
                nets.join(i, ("dot", dot))
    for name, at, ends_only in drawing.names:
        for i, ends in enumerate(segments):
            if min(math.dist(at, e) for e in ends) < NEAR if ends_only else on_segment(at, *ends):
                nets.join(i, ("name", name))
    numbers: dict = {}
    groups = defaultdict(list)
    for i, ends in enumerate(segments):
        groups[numbers.setdefault(nets.find(i), len(numbers))].append(ends)
    runs = []
    for net, pieces in groups.items():
        todo = list(pieces)
        while todo:
            piece = todo.pop()
            for i, other in enumerate(todo):
                shared = shared_length(piece, other)
                if shared is not None and shared > -NEAR:
                    ends = (*piece, *other)
                    todo[i] = max(((p, q) for p in ends for q in ends), key=lambda pq: math.dist(*pq))
                    break
            else:
                a, b = sorted(piece)
                runs.append(Run(a, b, net))
    return sorted(runs, key=lambda r: (r.a, r.b, r.net))


def crossing(p: Run, q: Run) -> Point | None:
    """Where two wires cross with each going on past the point; None at corners, tees and ends."""
    px, py, qx, qy = p.b[0] - p.a[0], p.b[1] - p.a[1], q.b[0] - q.a[0], q.b[1] - q.a[1]
    det = px * qy - py * qx
    lp, lq = math.hypot(px, py), math.hypot(qx, qy)
    if abs(det) < 1e-6 * lp * lq:
        return None
    dx, dy = q.a[0] - p.a[0], q.a[1] - p.a[1]
    t, u = (dx * qy - dy * qx) / det * lp, (dx * py - dy * px) / det * lq  # mm along each wire
    if not (NEAR < t < lp - NEAR and NEAR < u < lq - NEAR):
        return None
    return (p.a[0] + px * t / lp, p.a[1] + py * t / lp)


def leads_out(run: Run, end: Point, out: Point) -> bool:
    """Does a wire start at a pin and go straight on, the way the pin points?"""
    for near, far in ((run.a, run.b), (run.b, run.a)):
        if math.dist(near, end) < NEAR and off_line(far, end, out) < NEAR:
            return (far[0] - end[0]) * (out[0] - end[0]) + (far[1] - end[1]) * (out[1] - end[1]) > 0
    return False


def goes_through(run: Run, box: Box) -> Point | None:
    """The middle of the part of a wire that lies deeper than SHARE inside a box."""
    wide, high = box[2] - box[0], box[3] - box[1]
    if min(wide, high) < 1e-6:
        return None
    mx, my = min(SHARE, wide / 4) + 1e-6, min(SHARE, high / 4) + 1e-6
    low, high_t = 0.0, 1.0
    for start, step, near, far in ((run.a[0], run.b[0] - run.a[0], box[0] + mx, box[2] - mx),
                                   (run.a[1], run.b[1] - run.a[1], box[1] + my, box[3] - my)):
        if abs(step) < 1e-9:
            if not near <= start <= far:
                return None
        else:
            t0, t1 = sorted(((near - start) / step, (far - start) / step))
            low, high_t = max(low, t0), min(high_t, t1)
    if low > high_t:
        return None
    t = (low + high_t) / 2
    return (run.a[0] + t * (run.b[0] - run.a[0]), run.a[1] + t * (run.b[1] - run.a[1]))


def shared_box(a: Box, b: Box) -> Box | None:
    """What two boxes share, if it is more than SHARE in both directions."""
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return box if min(box[2] - box[0], box[3] - box[1]) > SHARE + 1e-6 else None


def score_sheet(drawing: Drawing, sheet: str) -> list[dict]:
    """Every counted item of one sheet."""
    found = []

    def add(kind: str, a: str, b: str, at: Point, **more: object) -> None:
        found.append({"kind": kind, "sheet": sheet, "a": a, "b": b,
                      "at": [round(at[0], 3), round(at[1], 3)], **more})

    def pair(kind: str, a: Item, b: Item) -> None:
        box = shared_box(a.box, b.box)
        if box:
            add(kind, a.show(), b.show(), ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                shared=[round(box[2] - box[0], 3), round(box[3] - box[1], 3)])

    bodies, texts, blocks, runs = drawing.bodies, drawing.texts, drawing.sheets, wire_runs(drawing)
    for i, body in enumerate(bodies):
        for other in bodies[i + 1:]:
            pair("body_body", body, other)
        for text in texts:
            if text.owner != body.owner:
                pair("text_body", text, body)
        for run in runs:
            at = goes_through(run, body.box)
            if at and any(goes_through(Run(end, end, 0), body.box) and leads_out(run, end, out)
                          for end, out in body.pins):
                at = next(filter(None, (goes_through(run, s) for s in body.shapes)), None)
            if at:
                add("wire_body", run.show(), body.show(), at)
    for i, text in enumerate(texts):
        for other in texts[i + 1:]:
            if not (text.owner == other.owner and "netclass_flag" in (text.kind, other.kind)):
                pair("text_text", text, other)
        for run in runs:
            own = text.anchor is not None and on_segment(text.anchor, run.a, run.b)
            at = goes_through(run, text.letters if own else text.box)
            if at:
                add("wire_text", run.show(), text.show(), at)
    for i, block in enumerate(blocks):
        for other in (*blocks[i + 1:], *bodies, *(t for t in texts if t.owner != block.owner)):
            pair("sheet_block", other, block)
        for run in runs:
            at = goes_through(run, block.box)
            if at:
                add("sheet_block", run.show(), block.show(), at)
    points: list[Point] = list(drawing.junctions)
    for i, run in enumerate(runs):
        for other in runs[i + 1:]:
            at = crossing(run, other)
            if at and all(math.dist(at, p) > NEAR for p in points):
                points.append(at)
                add("crossings", run.show(), other.show(), at)
            shared = shared_length((run.a, run.b), (other.a, other.b)) if run.net != other.net else None
            if shared is not None and shared > SHARE + 1e-6:
                ends = sorted((run.a, run.b, other.a, other.b))[1:3]
                add("wire_overlap", run.show(), other.show(),
                    ((ends[0][0] + ends[1][0]) / 2, (ends[0][1] + ends[1][1]) / 2), shared=round(shared, 3))
    return found


def read_drawings(kicad: KiCad, project: Project) -> dict[str, Drawing]:
    """Read each sheet file once. Repeats until KiCad has measured every text the reading asks for."""
    base = os.path.commonpath([str(p.parent) for p in project.trees])
    for _ in range(5):
        try:
            out = {os.path.relpath(p, base): SheetReader(kicad, project, p).read() for p in project.trees}
        except (ValueError, IndexError, KeyError, TypeError) as exc:
            raise NotCheckedError(f"a sheet has a form this reader does not know: {exc!r}") from exc
        if not kicad.wanted:
            return out
        kicad.measure_wanted()
    raise NotCheckedError("text lengths did not settle")


def score_drawing(kicad: KiCad, project: Project) -> dict:
    """The D of the protocol."""
    drawings = read_drawings(kicad, project)
    detail = [item for name, drawing in drawings.items() for item in score_sheet(drawing, name)]
    counts = Counter(item["kind"] for item in detail)
    return {"sheets": len(drawings), "symbols": sum(d.symbols for d in drawings.values()),
            **{kind: counts[kind] for kind in KINDS}, "sheet_block": counts["sheet_block"], "detail": detail,
            "notes": sorted(f"{name}: {note}" for name, d in drawings.items() for note in d.notes)}


# --------------------------------------------------------------------------- commands

class Side:
    """The three readings of one project, each with the reason if it could not be made."""

    def __init__(self, kicad: KiCad, root: Path) -> None:
        self.why: dict[str, str] = {}
        project = self.attempt("project", load_project, root)
        self.netlist = project and self.attempt("netlist", self.read_circuit, kicad, project)
        # What KiCad does not open is no schematic: nothing is counted on it.
        self.erc = self.netlist and self.attempt("erc", read_erc, kicad, project, self.netlist)
        self.drawing = self.netlist and self.attempt("drawing", score_drawing, kicad, project)

    def read_circuit(self, kicad: KiCad, project: Project) -> Netlist:
        root = kicad.stage(project, neutral=False)
        kicad.load_each(project, root)
        return read_netlist(kicad, root, project)

    def attempt(self, name: str, work: Callable, *args: object) -> object:
        try:
            return work(*args)
        except NotCheckedError as exc:
            self.why[name] = str(exc)
            return None

    def reason(self, name: str) -> str:
        return self.why.get("project") or self.why.get("netlist") or self.why.get(name, "")


def unchecked(name: str, **sides: Side) -> dict:
    why = {label: side.reason(name) for label, side in sides.items()}
    return {"checked": False, "why": "; ".join(f"{label}: {text}" for label, text in why.items() if text)}


def public(items: list[dict]) -> list[dict]:
    """ERC items as they are printed: without the key they were matched by."""
    return [{k: v for k, v in item.items() if k != "names"} for item in items]


def measure(kicad: KiCad, sheet: Path) -> dict:
    side = Side(kicad, sheet)
    out = {name: unchecked(name, sheet=side) for name in ("netlist", "erc", "drawing")}
    if side.netlist:
        out["netlist"] = {"checked": True, "parts": side.netlist.parts.total(),
                          "pins": len(side.netlist.where()), "nets": len(side.netlist.nets)}
    if side.erc:
        kept = side.erc["kept"]
        errors = sum(i["severity"] == "error" for i in kept)
        out["erc"] = {"checked": True, "errors": errors, "warnings": len(kept) - errors,
                      "types": side.erc["types"], "erc_runs": ERC_RUNS, "unstable": side.erc["unstable"],
                      "left_out_types": list(MACHINE_TYPES), "left_out": side.erc["left_out"],
                      "ignored": side.erc["ignored"], "detail": public(kept)}
    if side.drawing:
        out["drawing"] = {"checked": True, **side.drawing}
    return out


def compare(kicad: KiCad, original: Path, candidate: Path) -> dict:
    old, new = Side(kicad, original), Side(kicad, candidate)
    out = {name: unchecked(name, original=old, candidate=new) for name in ("netlist", "erc", "drawing")}
    if old.netlist and new.netlist:
        out["netlist"] = compare_netlists(old.netlist, new.netlist)
    if old.erc and new.erc:
        out["erc"] = compare_erc(old.erc, new.erc, old.netlist, new.netlist)
    if old.drawing and new.drawing:
        delta = {k: new.drawing[k] - v for k, v in old.drawing.items() if isinstance(v, int)}
        out["drawing"] = {"checked": True, "original": old.drawing, "candidate": new.drawing, "delta": delta}
    return out


def boxes(kicad: KiCad, sheet: Path) -> list[dict] | dict:
    """The very items the counts are made with, for G1: a list, or the reason why there is none.

    `box` is to be held against the <text> elements of KiCad's plot or against a body's graphics;
    `outer`, the same but for a label's outline, is what the overlaps are counted with. The kind is
    `text`, `body` or `sheet` (a sheet block, which is neither).
    """
    try:
        result = read_drawings(kicad, load_project(sheet))
    except NotCheckedError as exc:
        return {"boxes": {"checked": False, "why": str(exc)}}
    return [{"sheet": name, "kind": i.kind if i.kind in ("body", "sheet") else "text", "sort": i.kind,
             "name": i.name, "owner": i.ref, "text": i.text, "box": [round(v, 4) for v in i.letters],
             "outer": [round(v, 4) for v in i.box]}
            for name, d in result.items() for i in (*d.bodies, *d.texts, *d.sheets)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scorer of the schematic-regeneration benchmark.")
    parser.add_argument("--kicad-cli", default=os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or MAC_CLI)
    parser.add_argument("--timeout", type=float, default=180.0, help="seconds for one kicad-cli call")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, files in (("measure", ("sheet",)), ("compare", ("original", "candidate")), ("boxes", ("sheet",))):
        sub = commands.add_parser(name)
        for file in files:
            sub.add_argument(file, type=Path)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="scorer_") as scratch:
        kicad = KiCad(args.kicad_cli, args.timeout, Path(scratch))
        if args.command == "compare":
            result = compare(kicad, args.original, args.candidate)
        else:
            result = (measure if args.command == "measure" else boxes)(kicad, args.sheet)
    print(json.dumps(result, indent=1, ensure_ascii=False))
    return 0 if isinstance(result, list) or all(part["checked"] for part in result.values()) else 2


if __name__ == "__main__":
    sys.exit(main())
