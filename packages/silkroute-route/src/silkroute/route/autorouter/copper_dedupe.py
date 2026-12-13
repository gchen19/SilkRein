"""Drop copper a routed board carries twice (SR-2105).

Routing a board that already carries copper, Freerouting 2.2.4 hands the
input's wiring back in its ``.ses`` as polylines that OVERLAP — one wire
``A-B-C``, another ``B-C-D`` — and ``pcbnew.ImportSpecctraSES`` lays every
segment of every wire, so the shared ``B-C`` lands twice. Measured on rp2040
(828 tracks and vias in, one locked): the SES held 770 distinct wires and vias
and no repeated entry, yet its 1,086 segments carried 346 repeats, and the
imported board 1,174 items with 328 shapes twice. KiCad also keeps a LOCKED
track and lays the session's copy of it beside it. Same-net doubled copper is
DRC-silent, so nothing downstream flags it. A KRT finish can lay a track
twice as well (4 on the same rp2040 board), so an adopted finish or short
repair board goes through the same pass.

:func:`dedupe_copper` keeps one of each: same kind, net, layer(s), width (via
size and drill), and points to 1 µm — a track's two ends in either order. A
locked copy is the one kept, so the lock the board's owner set survives. Two
nets on the same geometry are a short, not a duplicate, and are left for DRC.
"""
from __future__ import annotations

import re
from pathlib import Path

from .finish_adoption import _block_net, _copper_spans, _drop_spans, _net_names

_UM = 1e-3
_XY = re.compile(r"\((start|mid|end|at)\s+(-?[\d.]+)\s+(-?[\d.]+)")
_LAYERS = re.compile(r"\(layers?\s+([^)]*)\)")
_NUM = {k: re.compile(r"\(" + k + r"\s+(-?[\d.]+)\)") for k in ("width", "size", "drill")}
_LOCKED = re.compile(r"\(locked\s+yes\)")


def _key(block: str, names: dict[str, str]) -> tuple | None:
    """The identity of one copper block, or ``None`` when it cannot be read
    (such a block is never treated as a duplicate)."""
    head = re.match(r"\((\w+)", block)
    pts = {tag: (round(float(x) / _UM), round(float(y) / _UM))
           for tag, x, y in _XY.findall(block)}
    layers = _LAYERS.search(block)
    if head is None or not pts or layers is None:
        return None
    kind = head.group(1)
    if kind == "via":
        if "at" not in pts:
            return None
        where: tuple = (pts["at"],)
    else:
        if "start" not in pts or "end" not in pts:
            return None
        where = (tuple(sorted((pts["start"], pts["end"]))), pts.get("mid"))
    sizes = tuple(round(float(m.group(1)) / _UM) if (m := rx.search(block)) else None
                  for rx in _NUM.values())
    return (kind, _block_net(block, names), " ".join(layers.group(1).split()), sizes, where)


def dedupe_copper(text: str) -> tuple[str, int]:
    """``(text, removed)`` — board ``text`` with every top-level track, arc and
    via that repeats an earlier one taken out (see the module docstring for
    what "repeats" means, and which copy is kept). Unchanged when nothing
    repeats."""
    names = _net_names(text)
    spans = _copper_spans(text)
    keep: dict[tuple, int] = {}               # key -> index of the copy kept
    drop: set[int] = set()
    for i, (a, b) in enumerate(spans):
        k = _key(text[a:b], names)
        if k is None:
            continue
        if k not in keep:
            keep[k] = i
            continue
        j = keep[k]
        if _LOCKED.search(text[a:b]) and not _LOCKED.search(text[spans[j][0]:spans[j][1]]):
            drop.add(j)                       # the locked copy is the owner's
            keep[k] = i
        else:
            drop.add(i)
    if not drop:
        return text, 0
    return _drop_spans(text, [spans[i] for i in sorted(drop)]), len(drop)


def dedupe_copper_file(pcb: Path | str) -> int:
    """:func:`dedupe_copper` in place on ``pcb``; returns how many blocks went.
    The file is rewritten only when something repeats."""
    pcb = Path(pcb)
    text, removed = dedupe_copper(pcb.read_text())
    if removed:
        pcb.write_text(text)
    return removed
