"""Residual-net guide-corridor routing helpers (research / scratch support).

Two small, side-effect-light helpers for the "FR routes everything, KRT
closes the one residual" flow:

* :func:`add_guide_corridor` appends a User-layer ``gr_line`` polyline to a
  ``.kicad_pcb`` so KiCadRoutingTools' ``--guide-corridor`` can steer a
  single net along it.
* :func:`lock_routed_copper` marks every ``(segment ...)`` / ``(arc ...)`` /
  ``(via ...)`` on a board as ``(locked yes)``, optionally excluding the net we still want
  KRT to (re)route. KRT now parses ``(locked yes)`` copper as a real
  obstacle, so this makes Freerouting's committed copper immovable from
  KRT's point of view.

These are deliberately text-level edits on the S-expr file (the project's
stable interface) so they compose with the rest of the bench harness without
needing a live pcbnew session. Nothing here mutates KRT's own modules.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Sequence

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_name_of, _net_tables


def add_guide_corridor(
    pcb_path: Path,
    points: Sequence[tuple[float, float]],
    layer: str = "User.1",
    *,
    width: float = 0.05,
) -> int:
    """Append a guide-corridor polyline as connected ``gr_line`` segments.

    KRT's ``parse_guide_paths`` stitches consecutive ``gr_line`` segments on
    ``layer`` whose endpoints coincide into one polyline, so we emit the
    polyline as N-1 two-point ``gr_line`` graphics. Returns the number of
    ``gr_line`` segments written.

    The lines are inserted just before the final closing paren of the board
    file. Coordinates are mm.
    """
    lines = _guide_lines(points, layer, width)
    text = pcb_path.read_text()
    last = text.rstrip().rfind(")")
    if last < 0:
        raise ValueError(f"{pcb_path} has no closing paren")
    pcb_path.write_text(text[:last] + "".join(lines) + text[last:])
    return len(lines)


def _guide_lines(points, layer: str, width: float) -> list[str]:
    """The ``gr_line`` text :func:`add_guide_corridor` writes, one per segment."""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 2:
        raise ValueError("guide corridor needs >= 2 points")
    return [f'  (gr_line (start {x1:.4f} {y1:.4f}) (end {x2:.4f} {y2:.4f})'
            f' (stroke (width {width}) (type solid)) (layer "{layer}"))\n'
            for (x1, y1), (x2, y2) in zip(pts, pts[1:])]


def erase_guide_corridor(
    pcb_path: Path,
    points: Sequence[tuple[float, float]],
    layer: str = "User.1",
    *,
    width: float = 0.05,
) -> int:
    """Take out the lines one :func:`add_guide_corridor` call drew, and only those
    (#632): what the board's author drew on ``layer`` stays, which
    :func:`remove_guide_corridors` would strip too. Returns how many went.

    Matched as text, so call it before anything re-saves the board through
    KiCad; KRT copies graphics through as they are."""
    text = pcb_path.read_text()
    gone = 0
    for line in _guide_lines(points, layer, width):
        at = text.rfind(line)           # ours are the last ones in the file
        if at >= 0:
            text = text[:at] + text[at + len(line):]
            gone += 1
    if gone:
        pcb_path.write_text(text)
    return gone


def remove_guide_corridors(pcb_path: Path, layer: str = "User.1") -> int:
    """Strip every ``gr_line`` on ``layer`` (undo :func:`add_guide_corridor`).

    Returns the count removed. Lets a single board be reused across corridor
    variants without re-running Freerouting.
    """
    text = pcb_path.read_text()
    layer_re = re.escape(layer)
    pat = re.compile(
        r'[ \t]*\(gr_line\s+\(start[^)]*\)\s+\(end[^)]*\)'
        r'(?:\s+\(stroke[^)]*\([^)]*\)[^)]*\))?'
        r'\s+\(layer\s+"' + layer_re + r'"\)\)\n?',
        re.DOTALL,
    )
    new_text, n = pat.subn("", text)
    if n:
        pcb_path.write_text(new_text)
    return n


def lock_routed_copper(
    pcb_path: Path,
    exclude_nets: Iterable[str] = (),
) -> dict:
    """Mark every track, arc and via on the board ``(locked yes)``, except excluded nets.

    KRT reads ``(locked yes)`` copper as an immovable obstacle. Freerouting
    emits copper without a lock flag, so after FR routes we call this to pin
    its committed copper before handing the board to KRT for the residual.

    ``exclude_nets`` (net names) are left unlocked so KRT can still rip/extend
    that net's existing stub. Every form a copper block's net takes is matched:
    id-only ``(net 9)`` (our emitter — resolved through the board's net table;
    SR-1931: it was not, so ``exclude_nets`` did nothing on a tabled board),
    ``(net 9 "PMID")`` and KiCad-10 name-only ``(net "PMID")``.

    Each block is read and edited by its S-expression structure, so it may be on
    one line or on many (#1060). A block with no ``uuid`` is left as it is: a lock
    on it could not be taken off again (:func:`unlock_copper` goes by uuid).

    Returns counts: ``{"segments": n, "arcs": n, "vias": n, "skipped_excluded": n}``.
    Idempotent: copper that is already locked is left as-is.
    """
    from .finish_adoption import _copper_spans
    text = pcb_path.read_text()
    exclude = {n.upper() for n in exclude_nets}
    id_to_name = _net_tables(_loads_board_text(text))[0] if exclude else {}

    counts = {"segments": 0, "arcs": 0, "vias": 0, "skipped_excluded": 0}
    out: list[str] = []
    pos = 0
    for a, b in _copper_spans(text):
        block = text[a:b]
        node = sexpr.loads(block)
        locked = _with_lock(block, node)
        if locked is None or not _BLOCK_UUID.search(block):
            continue
        if exclude and _net_name_of(node, id_to_name).upper() in exclude:
            counts["skipped_excluded"] += 1
            continue
        counts[f"{sexpr.tag_of(node)}s"] += 1
        out += (text[pos:a], locked)
        pos = b
    pcb_path.write_text("".join(out) + text[pos:])
    return counts


def _with_lock(block: str, node: list) -> str | None:
    """One track, arc or via ``block`` (``node`` is it parsed) with ``(locked yes)``
    put in, or ``None`` when it is locked already or names no layer."""
    if any(sexpr._sym(x) == "locked" for x in node[1:]):
        return None                     # the bare flag older KiCad files carry
    children = {tag: (start, end) for tag, start, end in sexpr.child_spans(block)}
    if "locked" in children:
        if sexpr._sym(sexpr.value_of(node, "locked")) != "no":
            return None
        start, end = children["locked"]
        return f"{block[:start]}(locked yes){block[end:]}"
    span = children.get("layers") or children.get("layer")
    if span is None:
        return None
    # KRT's strict copper regex expects (locked yes) BETWEEN the (layers ..) /
    # (layer ..) token and (net ..). On its own line where the layer token ends
    # one, as KiCad writes a block; beside it on a one-line block.
    end = span[1]
    gap = "\n\t\t" if re.match(r"[ \t]*\n", block[end:]) else " "
    return f"{block[:end]}{gap}(locked yes){block[end:]}"


_LOCKED_FLAG = re.compile(r'\s*\(locked\s+yes\)')
_BLOCK_UUID = re.compile(r'\(uuid\s+"([^"]+)"\)')


def locked_copper_uuids(text: str) -> set[str]:
    """uuids of the top-level tracks, arcs and vias in board ``text`` that
    carry ``(locked yes)``."""
    from .finish_adoption import _copper_spans
    out: set[str] = set()
    for a, b in _copper_spans(text):
        block = text[a:b]
        if _LOCKED_FLAG.search(block) and (u := _BLOCK_UUID.search(block)):
            out.add(u.group(1))
    return out


def unlock_copper(pcb_path: Path, uuids: Iterable[str]) -> int:
    """Take ``(locked yes)`` off the top-level tracks, arcs and vias of
    ``pcb_path`` whose uuid is in ``uuids``; everything else is left byte for
    byte. Returns how many blocks were unlocked (SR-2106).

    The undo of :func:`lock_routed_copper` for a caller that locked copper
    only so a router would route around it: the board that ships has the lock
    state its input had, not the router's."""
    from .finish_adoption import _copper_spans
    uuids = set(uuids)
    if not uuids:
        return 0
    pcb_path = Path(pcb_path)
    text = pcb_path.read_text()
    out: list[str] = []
    pos = n = 0
    for a, b in _copper_spans(text):
        block = text[a:b]
        u = _BLOCK_UUID.search(block)
        if u is None or u.group(1) not in uuids or not _LOCKED_FLAG.search(block):
            continue
        out.append(text[pos:a])
        out.append(_LOCKED_FLAG.sub("", block, count=1))
        pos = b
        n += 1
    if n:
        out.append(text[pos:])
        pcb_path.write_text("".join(out))
    return n


def lock_for_router(pcb_path: Path, exclude_nets: Iterable[str] = ()) -> set[str]:
    """:func:`lock_routed_copper` on ``pcb_path``, returning the uuids THIS
    call locked — the copper the board already had locked is not among them.

    SR-2106: a lock put on only so a router routes around the copper is the
    router's business. Hand the returned set to :func:`unlock_copper` on the
    routed board and it ships with the lock state its input had (the
    cooperative finish shipped 393-538 router-locked items per rp2040 board,
    which the edge nudge then refused to move and a second ``autoroute``
    treated as fixed)."""
    pcb_path = Path(pcb_path)
    had = locked_copper_uuids(pcb_path.read_text())
    lock_routed_copper(pcb_path, exclude_nets=list(exclude_nets or []))
    return locked_copper_uuids(pcb_path.read_text()) - had
