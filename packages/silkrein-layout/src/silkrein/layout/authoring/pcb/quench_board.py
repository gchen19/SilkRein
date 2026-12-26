"""What the placement repair loop reads off a board, and how it writes poses back (#908).

:func:`read_repair_board` is :func:`placement_board.read_placed_board` plus the three
things a repair needs that a placement check does not: the tracks and vias already on
the board, the parts the file itself says not to move, and which footprint names occur
twice. :func:`write_poses` turns a part in the file text: the footprint's own ``(at …)``,
and the angle of every pad and text in it, because a board file stores those angles
absolute (:mod:`silkrein.parts.authoring.pcb.text_angle`). A writer that changes only
the footprint's ``(at …)`` leaves the pads of a turned part at the old angle.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import (
    _extract_net_id,
    _footprint_ref,
    _net_tables,
    _num,
)

from .footprint_attrs import _footprint_spans
from .placement_board import PlacedBoard, _layer_names, read_placed_board_doc

Pose = tuple[float, float, float]        # x mm, y mm, rotation deg

# One piece of the text that can open or close a list, strings taken whole.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')
_AT = re.compile(r"\(at\s+([^\s()]+)\s+([^\s()]+)(?:\s+([-+.\d]+))?([^()]*)\)")
_TURNED = ("pad", "property", "fp_text", "gr_text")


@dataclass(frozen=True)
class Track:
    """A track or a via on the board: a line grown by ``half_width``."""
    net: str
    start: tuple[float, float]
    end: tuple[float, float]
    half_width: float
    layers: tuple[str, ...]              # ("*.Cu",) for a via through the board


@dataclass
class RepairBoard:
    placed: PlacedBoard
    tracks: list[Track] = field(default_factory=list)
    # ref -> why the file itself keeps this part where it is
    pinned: dict[str, str] = field(default_factory=dict)

    @property
    def poses(self) -> dict[str, Pose]:
        return {r: (*p.at, p.rot % 360.0) for r, p in self.placed.parts.items()}


def read_repair_board(pcb: Path | str) -> RepairBoard:
    """Raises :class:`silkrein.core.escape_plan.BoardUnreadable` as the reader does."""
    placed, doc = read_placed_board_doc(pcb)
    nested = isinstance(doc[0], list) and sexpr.tag_of(doc[0]) == "kicad_pcb"
    root = doc[0] if nested else doc
    return RepairBoard(placed, _tracks(root, *_net_tables(doc)), _pinned(root))


def _tracks(root: list, net_names: dict, name_to_id: dict) -> list[Track]:
    out: list[Track] = []
    for node in root:
        tag = sexpr.tag_of(node) if isinstance(node, list) else None
        if tag not in ("segment", "arc", "via"):
            continue
        nid = _extract_net_id(node, name_to_id)
        net = net_names.get(nid or 0, "") if nid else ""
        if tag == "via":
            at = _xy(node, "at")
            size = _num(sexpr.value_of(node, "size", 0.0))
            ends = tuple(ly for ly in _layer_names(node) if ly.endswith(".Cu"))
            # a blind via names its two ends; what lies between is not worth guessing
            through = not ends or {"F.Cu", "B.Cu"} <= set(ends)
            if at:
                out.append(Track(net, at, at, size / 2, ("*.Cu",) if through else ends))
            continue
        width = _num(sexpr.value_of(node, "width", 0.0))
        # an arc is taken as its two chords
        pts = [p for k in ("start", "mid", "end") if (p := _xy(node, k))]
        layers = tuple(_layer_names(node))
        out.extend(Track(net, a, b, width / 2, layers)
                   for a, b in pairwise(pts))
    return out


def _xy(node: list, key: str) -> tuple[float, float] | None:
    v = sexpr.first(node, key)
    return (_num(v[1]), _num(v[2])) if v is not None and len(v) >= 3 else None


def _pinned(root: list) -> dict[str, str]:
    """The parts the file keeps in place: locked in KiCad, or carrying something a move
    of the footprint alone would spoil — part of the board's outline, or a zone or rule
    area (the file stores its corners in board coordinates, SR-3511)."""
    out: dict[str, str] = {}
    seen: Counter = Counter()
    for fp in root:
        if not isinstance(fp, list) or sexpr.tag_of(fp) != "footprint":
            continue
        ref = _footprint_ref(fp)
        if ref is None:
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
    out.update({r: "two footprints carry this reference" for r, n in seen.items() if n > 1})
    return out


# --- writing ----------------------------------------------------------------

def _children(block: str):
    """``(tag, start, end)`` of each direct child list of the footprint ``block``."""
    depth, start = 0, 0
    for m in _TOKEN.finditer(block):
        ch = m.group()
        if ch == "(":
            depth += 1
            if depth == 2:
                start = m.start()
        elif ch == ")":
            if depth == 2:
                tag = re.match(r"\(\s*([^\s()]+)", block[start:m.end()])
                yield (tag.group(1) if tag else ""), start, m.end()
            depth -= 1


def _angle(a: float) -> str:
    a = round(a % 360.0, 6) % 360.0
    return f" {a:g}" if a else ""


def _posed(block: str, pose: Pose) -> str:
    kids = list(_children(block))
    own = next((k for k in kids if k[0] == "at"), None)
    at = _AT.fullmatch(block, own[1], own[2]) if own else None
    if at is None:
        msg = "a footprint has no readable (at …)"
        raise ValueError(msg)
    turn = pose[2] - float(at.group(3) or 0.0)
    out, last = [], 0
    for tag, start, end in kids:
        if tag == "at":
            m, new = at, f"(at {pose[0]:.4f} {pose[1]:.4f}{_angle(pose[2])}{at.group(4)})"
        elif tag in _TURNED and turn % 360.0 and (m := _AT.search(block, start, end)):
            ang = _angle(float(m.group(3) or 0.0) + turn)
            new = f"(at {m.group(1)} {m.group(2)}{ang}{m.group(4)})"
        else:
            continue
        out += [block[last:m.start()], new]
        last = m.end()
    return "".join(out) + block[last:]


def write_poses(text: str, poses: dict[str, Pose]) -> str:
    """The board ``text`` with each part of ``poses`` moved and turned; everything else
    byte for byte. Raises ``KeyError`` for a part the text does not hold."""
    spans = {ref: (s, e) for ref, s, e in _footprint_spans(text) if ref in poses}
    if missing := sorted(set(poses) - set(spans)):
        raise KeyError(", ".join(missing))
    for ref, (s, e) in sorted(spans.items(), key=lambda kv: -kv[1][0]):
        text = text[:s] + _posed(text[s:e], poses[ref]) + text[e:]
    return text
