"""Show KRT the inner-layer copper of an ``F&B.Cu`` through-hole pad (SR-1756).

For a plated through-hole pad KiCad writes the copper layer set as ``*.Cu`` or
``F&B.Cu`` interchangeably, and the token does not decide the inner layers:
``remove_unused_layers`` does. With it off (the default) the pad is flashed on
EVERY copper layer. Measured with kicad-cli DRC on a 4-layer toy (a 0.85 mm pad,
an In2.Cu track 0.6 mm off it): ``clearance ... actual 0.0750 mm`` -- the gap to
the full pad on In2.Cu -- identically for both tokens, and nothing for either
once ``remove_unused_layers yes``.

KRT 0.22 expands ``F&B.Cu`` to front+back only, so such a pad is invisible to it
on the inner layers and it routes foreign copper straight through it:
solar_charger J7 (a 1.00 mm header, both pads ``F&B.Cu``) took a +3V0 track on
In2.Cu, 5 ``shorting_items``. KRT 0.25.0 fixed this in its parser: on a 4-layer toy
it puts such a pad on all four layers, where 0.22.1 does not (#908). So there the
rewrite changes nothing KRT sees; it stays for older checkouts. The backend does
it on the copy KRT routes:

* :func:`normalize` rewrites the token to ``*.Cu`` on exactly those pads -- a
  change KiCad itself reads identically -- and returns what it changed;
* :func:`restore` puts the original token back on the routed output, so the
  caller's footprints come back byte-for-byte as they went in.

Measured on solar_charger (stripped, fills dropped, KRT 0.22, refill + DRC):
net-new errors 70 -> 33, ``shorting_items`` 5 -> 0, ``hole_clearance`` 41 -> 15,
``clearance`` 1 -> 0, unconnected 5 -> 5.
"""
from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator
from pathlib import Path

from silkrein.core.keepout_zone_flags import shut_during

#: The head of a PLATED through-hole pad block: ``(pad "1" thru_hole ...``.
_PTH_HEAD = re.compile(r'\(pad\s+(?:"((?:[^"\\]|\\.)*)"|(\S+))\s+thru_hole\b')
#: The front+back token as the pad's first copper layer, quoted or bare (v5/v6).
_FB = re.compile(r'\(layers\s+("F&B\.Cu"|F&B\.Cu)')
_ALL = '(layers "*.Cu"'
#: ``(remove_unused_layers)`` bare (KiCad 7) or ``yes`` (8+); ``no`` does not match.
_REMOVE_YES = re.compile(r'\(remove_unused_layers(?:\s+yes)?\s*\)')


def _pth_blocks(text: str):
    """``(ordinal, pad_number, start, end)`` for every PTH pad block, in file order."""
    for k, m in enumerate(_PTH_HEAD.finditer(text)):
        start, depth, i, in_str = m.start(), 0, m.start(), False
        while i < len(text):
            c = text[i]
            if in_str:
                if c == "\\":
                    i += 1
                elif c == '"':
                    in_str = False
            elif c == '"':
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        yield k, m.group(1) if m.group(1) is not None else m.group(2), start, i + 1


def normalize(pcb: Path | str) -> list[tuple[int, str, str]]:
    """Rewrite ``F&B.Cu`` -> ``*.Cu`` in place on every PTH pad that keeps its
    unused layers. Returns ``[(ordinal, pad_number, original_token)]``, which
    :func:`restore` needs; an empty list means the file was not touched."""
    pcb = Path(pcb)
    text = pcb.read_text()
    changed: list[tuple[int, str, str]] = []
    parts, last = [], 0
    for k, num, s, e in _pth_blocks(text):
        blk = text[s:e]
        m = _FB.search(blk)
        if m is None or _REMOVE_YES.search(blk):
            continue
        parts += [text[last:s], blk[:m.start()], _ALL, blk[m.end():]]
        last = e
        changed.append((k, num, m.group(1)))
    if changed:
        parts.append(text[last:])
        pcb.write_text("".join(parts))
    return changed


def restore(pcb: Path | str, changed: list[tuple[int, str, str]]) -> int:
    """Undo :func:`normalize` on ``pcb`` (the routed copy). Pads are matched by
    PTH ordinal AND pad number -- the router adds tracks and vias, never pads --
    and a pad that no longer matches is left alone rather than guessed at.
    Returns how many pads were restored."""
    if not changed:
        return 0
    pcb = Path(pcb)
    text = pcb.read_text()
    want = {k: (num, tok) for k, num, tok in changed}
    parts, last, done = [], 0, 0
    for k, num, s, e in _pth_blocks(text):
        if k not in want or want[k][0] != num:
            continue
        blk = text[s:e]
        i = blk.find(_ALL)
        if i < 0:
            continue
        parts += [text[last:s], blk[:i], "(layers " + want[k][1],
                  blk[i + len(_ALL):]]
        last = e
        done += 1
    if done:
        parts.append(text[last:])
        pcb.write_text("".join(parts))
    return done


@contextlib.contextmanager
def as_krt_reads_it(pcb_out: Path | str, rules_from: Path | str | None = None) -> Iterator[int]:
    """``pcb_out``, which a KRT script edits in place, as KRT has to be shown it: these pads
    normalised, and shut the keep-outs only some nets may enter, by the rules beside it and
    beside ``rules_from`` (:mod:`silkrein.core.keepout_zone_flags`). Both are put back on the
    way out. Yields how many pads were normalised."""
    changed = normalize(pcb_out) if Path(pcb_out).exists() else []
    try:
        with shut_during(pcb_out, rules_from):
            yield len(changed)
    finally:
        if changed and Path(pcb_out).exists():
            restore(pcb_out, changed)
