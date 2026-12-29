"""What the placement repair loop reads off a board, and how it writes poses back (#908).

:func:`read_repair_board` is :func:`placement_board.read_placed_board` plus what a repair
needs and a placement check does not: the copper that is on the board already
(:mod:`quench_copper`), the board's hole rules, the parts the file itself says not to move,
and the footprints that cannot be told apart by their reference. :func:`write_poses` turns
a part in the file text: the footprint's own ``(at …)``, and the angle of every pad and
text in it, because a board file stores those angles absolute
(:mod:`silkrein.parts.authoring.pcb.text_angle`). A writer that changes only the
footprint's ``(at …)`` leaves the pads of a turned part at the old angle. :func:`without_fills`
takes the fill out of the zones, which a moved part makes wrong.

The text is read by its brackets, so a board that KiCad did not lay out is read the same.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _footprint_ref, _net_tables, _num
from silkrein.core.authoring.hole_room import dru_minima, largest_minima

from .bga_escape import _board_floors
from .placement_board import PlacedBoard, _layer_names, _read_part, read_placed_board_doc
from .quench_copper import Area, Track, draws_copper, read_drawings
from .quench_copper import read_tracks as _tracks

Pose = tuple[float, float, float]        # x mm, y mm, rotation deg

# One piece of the text that can open or close a list, strings taken whole.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')
_HEAD = re.compile(r"\(\s*([^\s()]+)")
_AT = re.compile(r"\(\s*at\s+([^\s()]+)\s+([^\s()]+)(?:\s+([-+.\deE]+))?([^()]*)\)")
_TURNED = ("pad", "property", "fp_text", "gr_text")

# The rules between holes and copper, KiCad's own values (Board Setup).
_FLOORS = {"min_hole_clearance": 0.25, "via_hole_clearance": 0.25,
           "pad_hole_to_hole": 0.25, "via_hole_to_hole": 0.25}


@dataclass
class RepairBoard:
    placed: PlacedBoard
    tracks: list[Track] = field(default_factory=list)
    areas: list[Area] = field(default_factory=list)
    # ref -> why the file itself keeps this part where it is
    pinned: dict[str, str] = field(default_factory=dict)
    # The parts of ``placed`` that no reference leads to -> why. The names are made up
    # here. They stay, and everything else keeps off them.
    obstacles: dict[str, str] = field(default_factory=dict)
    floors: dict[str, float] = field(default_factory=lambda: dict(_FLOORS))
    # the solder mask's: how far an opening reaches past a pad that does not say so itself,
    # and the least web between two openings
    mask_margin_mm: float = 0.0
    mask_web_mm: float = 0.0

    @property
    def poses(self) -> dict[str, Pose]:
        return {r: (*p.at, p.rot % 360.0) for r, p in self.placed.parts.items()}


def read_repair_board(pcb: Path | str) -> RepairBoard:
    """Raises :class:`silkrein.core.escape_plan.BoardUnreadable` as the reader does."""
    placed, doc = read_placed_board_doc(pcb)
    nested = isinstance(doc[0], list) and sexpr.tag_of(doc[0]) == "kicad_pcb"
    root = doc[0] if nested else doc
    nets = _net_tables(doc)
    drawn, areas = read_drawings(root, *nets)
    setup = sexpr.first(root, "setup") or []
    margin, web = (_num(sexpr.value_of(setup, k, 0.0) or 0.0)
                   for k in ("pad_to_mask_clearance", "solder_mask_min_width"))
    return RepairBoard(placed, [*_tracks(root, *nets), *drawn], areas, _pinned(root),
                       _obstacles(placed, root, nets), _hole_floors(placed.path), margin, web)


def _hole_floors(pcb: Path) -> dict[str, float]:
    """The board's hole rules, from its ``.kicad_pro`` and the ``.kicad_dru`` a build
    writes. KiCad has one distance between holes; a rule of the ``.kicad_dru`` can ask more
    of two pads than of a pad and a via."""
    floors = _board_floors(pcb)[0]
    dru, apart = pcb.with_suffix(".kicad_dru"), floors["min_hole_to_hole"]
    text = dru.read_text(errors="replace") if dru.is_file() else ""
    floors["pad_hole_to_hole"] = max(apart, largest_minima(text).get("hole_to_hole", 0.0))
    floors["via_hole_to_hole"] = max(apart, dru_minima(dru)[0].get("hole_to_hole", 0.0))
    return floors


def _footprints(root: list) -> list[list]:
    return [n for n in root if isinstance(n, list) and sexpr.tag_of(n) == "footprint"]


def _obstacles(placed: PlacedBoard, root: list, nets: tuple[dict, dict]) -> dict[str, str]:
    """Adds to ``placed`` the footprints that a table by reference has no room for. A board
    can hold several ``REF**`` or unnamed mounting holes, and each is in the way."""
    footprints = _footprints(root)
    refs = [_footprint_ref(fp) for fp in footprints]
    kept = {ref: i for i, ref in enumerate(refs) if ref}        # the reader keeps the last
    placed.parts.pop("", None)
    out: dict[str, str] = {}
    for i, (fp, ref) in enumerate(zip(footprints, refs, strict=True)):
        if ref and kept[ref] == i:
            continue
        n, base = 1, f"another {ref}" if ref else "footprint without a reference"
        while (name := f"{base} ({n})") in placed.parts:
            n += 1
        placed.parts[name] = _read_part(fp, *nets, name)
        out[name] = "two footprints carry this reference" if ref else "it has no reference"
    return out


def _pinned(root: list) -> dict[str, str]:
    """The parts the file keeps in place: locked in KiCad, or carrying something a move
    of the footprint alone would spoil — part of the board's outline, a zone or rule area
    (the file stores its corners in board coordinates, SR-3511) — or that the legality
    rules do not carry along: copper drawn in the footprint."""
    out: dict[str, str] = {}
    seen: Counter = Counter()
    for fp in _footprints(root):
        ref = _footprint_ref(fp)
        if not ref:
            continue
        seen[ref] += 1
        locked = sexpr.first(fp, "locked")
        if any(sexpr._sym(a) == "locked" for a in fp[1:]) or (
                locked is not None and (len(locked) < 2 or sexpr._sym(locked[1]) != "no")):
            out[ref] = "locked in the board file"
        elif any(isinstance(n, list) and (sexpr.tag_of(n) or "").startswith("fp_")
                 and "Edge.Cuts" in _layer_names(n) for n in fp):
            out[ref] = "draws part of the board outline"
        elif any(isinstance(n, list) and sexpr.tag_of(n) == "zone" for n in fp):
            out[ref] = "carries a zone or rule area of its own"
        elif any(map(draws_copper, fp)):
            out[ref] = "draws copper outside its pads"
    out.update({r: "two footprints carry this reference" for r, n in seen.items() if n > 1})
    return out


# --- the file's text ----------------------------------------------------------

def _children(text: str, start: int = 0, end: int | None = None) -> Iterator[tuple[str, int, int]]:
    """``(tag, start, end)`` of each direct child list of the list ``text[start:end]``."""
    depth, at = 0, start
    for m in _TOKEN.finditer(text, start, len(text) if end is None else end):
        ch = m.group()
        if ch == "(":
            depth += 1
            if depth == 2:
                at = m.start()
        elif ch == ")":
            if depth == 2:
                tag = _HEAD.match(text, at)
                yield (tag.group(1) if tag else ""), at, m.end()
            depth -= 1


def footprint_blocks(text: str) -> Iterator[tuple[str, int, int, list[tuple[str, int, int]]]]:
    """``(ref, start, end, children)`` of each footprint of a board's ``text`` that has a
    reference; ``children`` as :func:`_children` gives them."""
    for tag, start, end in _children(text):
        if tag != "footprint":
            continue
        kids = list(_children(text, start, end))
        ref = next((r for t, s, e in kids if t in ("property", "fp_text")
                    and (r := _footprint_ref([sexpr.loads(text[s:e])]))), None)
        if ref:
            yield ref, start, end, kids


def _own_at(text: str, kids: Iterable[tuple[str, int, int]]) -> re.Match | None:
    """The ``(at …)`` among the children ``kids`` of a list, which is that list's own: one
    in a string, or further down, is not."""
    own = next((k for k in kids if k[0] == "at"), None)
    return _AT.fullmatch(text, own[1], own[2]) if own else None


def text_pose(text: str, kids: list[tuple[str, int, int]]) -> Pose | None:
    """The ``(at …)`` among a footprint's ``kids``, as it is written."""
    at = _own_at(text, kids)
    return (float(at.group(1)), float(at.group(2)), float(at.group(3) or 0.0)) if at else None


# --- writing ----------------------------------------------------------------

def _angle(a: float) -> str:
    a = round(a % 360.0, 6) % 360.0
    return f" {a:g}" if a else ""


def _posed(text: str, start: int, end: int, kids: list, pose: Pose) -> str:
    """The footprint ``text[start:end]`` at ``pose``."""
    was = text_pose(text, kids)
    if was is None:
        msg = "a footprint has no readable (at …)"
        raise ValueError(msg)
    turn = pose[2] - was[2]
    out, last = [], start
    for tag, at, to in kids:
        if tag == "at":
            m = _AT.fullmatch(text, at, to)
            new = f"(at {pose[0]:.4f} {pose[1]:.4f}{_angle(pose[2])}{m.group(4)})"
        elif tag in _TURNED and turn % 360.0 and (m := _own_at(text, _children(text, at, to))):
            ang = _angle(float(m.group(3) or 0.0) + turn)
            new = f"(at {m.group(1)} {m.group(2)}{ang}{m.group(4)})"
        else:
            continue
        out += [text[last:m.start()], new]
        last = m.end()
    return "".join(out) + text[last:end]


def write_poses(text: str, poses: dict[str, Pose]) -> str:
    """The board ``text`` with each part of ``poses`` moved and turned; everything else
    byte for byte. Raises ``KeyError`` for a part the text does not hold."""
    blocks = {ref: rest for ref, *rest in footprint_blocks(text) if ref in poses}
    if missing := sorted(set(poses) - set(blocks)):
        raise KeyError(", ".join(missing))
    out, last = [], 0
    for ref, (start, end, kids) in sorted(blocks.items(), key=lambda kv: kv[1][0]):
        out += [text[last:start], _posed(text, start, end, kids, poses[ref])]
        last = end
    return "".join(out) + text[last:]


def without_fills(text: str) -> tuple[str, int]:
    """The board ``text`` with its zones unfilled, and how many of them were filled. The
    outlines and settings of the zones stay, so that KiCad can fill them again."""
    out, last, zones = [], 0, 0
    for tag, start, end in _children(text):
        fills = [k for k in _children(text, start, end) if k[0] == "filled_polygon"
                 ] if tag == "zone" else []
        zones += bool(fills)
        for _tag, at, to in fills:
            out.append(text[last:at].rstrip())
            last = to
    return "".join(out) + text[last:], zones
