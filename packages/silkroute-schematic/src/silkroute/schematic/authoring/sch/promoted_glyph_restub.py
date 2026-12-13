"""SR-2135 — move a power glyph off a label that SR-1797's promotion just widened onto it.

``promote_one_label_per_net`` runs on the emitted file, after the solve. A net with one
label has no choice of which label to promote, so that label becomes a ``global_label``,
3.35 mm wider with the hex chevron. Every glyph pass sized it as plain text, so a GND
triangle they placed clear of the label's end can be on it now — ``power_glyph_on_label``,
LETHAL. On the SR-1814 arm-E specs that was 7 of the 9 such LETHALs.

Re-sizing the solve for the wide label (``hex_label_nets``) was measured and rejected
(SR-2135: LETHAL unchanged, +4 HARD), and so was adding a new global label in place of the
promotion (lex better, render clearly worse). This pass moves the GLYPH, on the file,
after the promotion it answers to:

* only a glyph the scorer finds LETHAL on a label of a net the pass promoted — the
  ``global_label`` it widened, or a plain label of that net it left standing (SR-2249: when
  every promotion of a net is costly the pass may take a NEW flag and keep the plain
  labels; on lt3045 the PG promotion's whole cost was the GND glyph it widened onto, the
  free flag left that glyph on PGFB's plain label beside it, and the two LETHALs the
  promotion-then-restub used to clear stayed);
* only a glyph whose anchor is a dead end — no wire, or exactly one wire, ending there and
  no junction — so moving it cannot pull a trunk with it. Any other power symbol on the
  same anchor (a ``PWR_FLAG``) moves with it, and is turned with it: on tinytapeout a
  +3V3 arrow and its flag both stood on ``mio33``, and with only the arrow free to turn
  no spot near the anchor cleared both;
* each spot is the anchor itself or 2.54-10.16 mm from it in a grid direction, at each
  combination of rotations, fewest symbols turned first. Along the stub's own direction
  the stub is lengthened; any other way a new segment is drawn from the old anchor (which
  becomes a corner). A glyph on a bare
  pin tip is not turned where it stands: the file does not say which way the pin runs,
  and the scorer does not price a glyph drawn back over its own pin;
* the scorer decides, summed over the same lenses the promotion was chosen with: the
  cheapest spot, first of equals, and only when it strictly beats where the glyph is;
* an anchor moves once. Its second stuck symbol is not offered a second move from where
  the first left it: on tinytapeout that walked the +3V3 pair two moves away to point at
  the ``+5V`` text of the next pin, which the scorer does not price.

Whatever a spot connects is KiCad's to judge, move by move (SR-2265). The scorer does not
see every join: on solar_charger_pd it priced a GND trio moved 7.62 mm left, stub drawn,
onto the pin tip of J2.S1 — the one pin of ``Net-(J2-PadS1)`` — as the cheapest spot,
and the promotion's sheet-wide netlist guard then sent all 62 promotions back with it.
With ``keeps_connectivity`` the strictly-better spots are tried cheapest first and the
first one KiCad says connects nothing new is taken; a glyph none of whose first
the first :data:`_GUARD_TRIES` such anchors passes stays where it is, and the promotions ship.

KiCad's verdict is not the reader's (SR-2753). A stub drawn straight THROUGH a foreign pin
tip joins nothing in KiCad (no junction, no wire end there), so the guard passes it — and
on solar_charger_full the same GND trio, refused J2.S1's tip, took the next spot 2.54 mm
further on: its stub ran through the tip and under the SHIELD flag anchored on it. The
netlist was right and the sheet read as SHIELD tied to GND. A spot that adds a LETHAL of a
kind that draws such a short (:data:`_DRAWN_SHORT`) is therefore never taken, however much
cheaper the lex makes it: the next strictly-better spot is tried instead.
"""
from __future__ import annotations

import itertools
import re

from silkroute.core import sexpr

from ..sch_gd import work_bound
from .emit import emit_wire_segment
from .uuids import deterministic_uuid

_KIND = "power_glyph_on_label"
_PITCH = 2.54
_REACH = (0, 1, 2, 3, 4)                       # pitches from the anchor
_DIRS = ((1, 0), (0, -1), (-1, 0), (0, 1))
_ROTS = (0, 90, 180, 270)
_EPS = 0.01
_GUARD_TRIES = 4                               # spots (anchors) KiCad is asked about
#: SR-2753: LETHAL kinds a move may not ADD — a wire drawn through another net's pin tip,
#: a label left anchored on another net's wire. Trading a glyph-on-label for one of these
#: lowers the lex and draws a short.
_DRAWN_SHORT = frozenset({"wire_through_foreign_pin", "label_anchor_on_foreign_wire"})

_SYM_AT = re.compile(r'\t\t\(lib_id "power:[^"]+"\)\n\t\t\(at ([-\d.]+) ([-\d.]+) (\d+)\)\n')
_PROP_AT = re.compile(r"(\t\t\t\(at )([-\d.]+) ([-\d.]+)( -?\d+\))")
_WIRE = re.compile(r"\t\(wire\n\t\t\(pts \(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)\)\n"
                   r"(?:\t\t[^\n]*\n)*?\t\)\n")
_JUNCTION = re.compile(r"\t\(junction\n\t\t\(at ([-\d.]+) ([-\d.]+)\)")
_GLOBAL = re.compile(r'\t\(global_label "((?:[^"\\]|\\.)*)"\n(?:\t\t[^\n]*\n)*?'
                     r'\t\t\(uuid "([^"]+)"\)\n')
_PLAIN = re.compile(r'\t\(label "((?:[^"\\]|\\.)*)"\n(?:\t\t[^\n]*\n)*?'
                    r'\t\t\(uuid "([^"]+)"\)\n')


def _same(p, q) -> bool:
    return abs(p[0] - q[0]) < _EPS and abs(p[1] - q[1]) < _EPS


def _block(text: str, uuid: str) -> tuple[int, int] | None:
    """``(start, end)`` of the top-level symbol block whose own uuid is ``uuid``."""
    i = text.find(f'\t\t(uuid "{uuid}")\n')
    if i < 0:
        return None
    start = text.rfind("\t(symbol\n", 0, i)
    end = text.find("\n\t)\n", i)
    return (start, end + 4) if start >= 0 and end >= 0 else None


def _power_symbols(text: str) -> list[tuple[int, int, tuple[float, float], int]]:
    """Every power symbol: ``(start, end, anchor, rotation)``."""
    out = []
    for m in re.finditer(r"\t\(symbol\n", text):
        end = text.find("\n\t)\n", m.end()) + 4
        a = _SYM_AT.match(text, m.end())
        if a:
            out.append((m.start(), end, (float(a[1]), float(a[2])), int(a[3])))
    return out


def _moved(block: str, d: tuple[float, float], rot: int) -> str:
    """``block`` translated by ``d`` and turned to ``rot``. The fields (hidden on a power
    symbol) translate with it."""
    def sym(m):
        return m[0].replace(f"(at {m[1]} {m[2]} {m[3]})",
                            f"(at {float(m[1]) + d[0]:.4f} {float(m[2]) + d[1]:.4f} {rot})")
    block = _SYM_AT.sub(sym, block, count=1)
    return _PROP_AT.sub(lambda m: f"{m[1]}{float(m[2]) + d[0]:.4f} {float(m[3]) + d[1]:.4f}{m[4]}",
                        block)


def _anchor(text: str, uuid: str) -> tuple[float, float]:
    span = _block(text, uuid)
    m = _SYM_AT.match(text, text.find("\n", span[0]) + 1) if span else None
    return (float(m[1]), float(m[2])) if m else (float("nan"), float("nan"))


def _variants(text: str, uuid: str) -> list[str]:
    """``text`` with the glyph ``uuid`` at each spot, best guesses first; ``[]`` when its
    anchor is not a dead end."""
    syms = _power_symbols(text)
    me = next((s for s in syms if text[s[0]:s[1]].find(f'(uuid "{uuid}")') >= 0), None)
    if me is None:
        return []
    anchor = me[2]
    if any(_same((float(m[1]), float(m[2])), anchor) for m in _JUNCTION.finditer(text)):
        return []
    wires = [m for m in _WIRE.finditer(text)
             if _same((float(m[1]), float(m[2])), anchor)
             or _same((float(m[3]), float(m[4])), anchor)]
    if len(wires) > 1:
        return []
    along = None
    if wires:
        w = wires[0]
        a, b = (float(w[1]), float(w[2])), (float(w[3]), float(w[4]))
        far = b if _same(a, anchor) else a
        dx, dy = anchor[0] - far[0], anchor[1] - far[1]
        n = max(abs(dx), abs(dy))
        if n < _EPS or (abs(dx) > _EPS and abs(dy) > _EPS):
            return []
        along = (round(dx / n), round(dy / n))
    group = sorted((s for s in syms if _same(s[2], anchor)), key=lambda s: -s[0])
    was = tuple(s[3] for s in group)
    turns = sorted(itertools.product(_ROTS, repeat=len(group)),
                   key=lambda c: sum(a != b for a, b in zip(c, was, strict=True)))
    dirs = sorted(_DIRS, key=lambda v: v != along)
    out = []
    for k in _REACH:
        for v in (dirs if k else dirs[:1]):
            if along is not None and v == (-along[0], -along[1]):
                continue                         # back over its own stub
            d = (v[0] * k * _PITCH, v[1] * k * _PITCH)
            new = (anchor[0] + d[0], anchor[1] + d[1])
            for rots in turns:
                if k == 0 and (rots == was or along is None):
                    # Where it is now; or turned on a bare pin tip, where nothing says which
                    # way the pin runs and the scorer does not price a glyph drawn back
                    # over its own pin (tinytapeout: a GND turned across header pin 19).
                    continue
                t = text
                for s, r in zip(group, rots, strict=True):  # highest offset first
                    t = t[:s[0]] + _moved(t[s[0]:s[1]], d, r) + t[s[1]:]
                if k and v == along:
                    w = wires[0]
                    t = t.replace(w[0], w[0].replace(
                        f"(xy {w[1]} {w[2]})" if _same((float(w[1]), float(w[2])), anchor)
                        else f"(xy {w[3]} {w[4]})", f"(xy {new[0]:.4f} {new[1]:.4f})"), 1)
                elif k:
                    end = _block(t, uuid)[1]
                    seg = emit_wire_segment(anchor, new, deterministic_uuid(
                        f"glyph_restub/{uuid}/{new[0]:.2f}/{new[1]:.2f}")) + "\n"
                    t = t[:end] + seg + t[end:]
                out.append(t)
    return out


def _stuck(text: str, nets: set[str], score) -> list[str]:
    """The power symbols the scorer finds LETHAL on a label — global or plain — of
    ``nets``, in file order (deterministic)."""
    promoted = {m[2] for pat in (_GLOBAL, _PLAIN) for m in pat.finditer(text)
                if sexpr.unescape(m[1]) in nets}
    found = set()
    for d in score(text):
        for vs in d["violations"].values():
            for v in vs:
                if v["kind"] == _KIND and v["tier"] == "LETHAL":
                    sym, label = v["items"][0], v["items"][1]
                    if label in promoted:
                        found.add(sym)
    return sorted(found, key=lambda u: text.find(f'(uuid "{u}")'))


def _first_connected(scored, uuid: str, keeps_connectivity) -> list:
    """``[the first of scored]`` whose spot KiCad passes, or ``[]``. What a spot connects
    is its anchor and the stub to it, never the turn, so a refused anchor's other turns are
    skipped unasked; at most :data:`_GUARD_TRIES` anchors are asked about."""
    refused, asked = [], 0
    for s in scored:
        at = _anchor(s[2], uuid)
        if any(_same(at, r) for r in refused):
            continue
        if asked == _GUARD_TRIES:
            break
        asked += 1
        if keeps_connectivity(s[2]):
            return [s]
        refused.append(at)
    return []


def _drawn_shorts(reports: list[dict]) -> int:
    """How many LETHAL :data:`_DRAWN_SHORT` findings ``reports`` (one per lens) carry."""
    return sum(1 for d in reports for vs in d.get("violations", {}).values() for v in vs
               if v.get("kind") in _DRAWN_SHORT and str(v.get("tier", "")).upper() == "LETHAL")


def _without_new_drawn_shorts(scored: list, text: str, score):
    """SR-2753: ``scored`` in order, minus the spots that add a drawn short to ``text``.
    Lazy — a spot is scored again only when it is about to be offered."""
    base = None
    for s in scored:
        if base is None:
            base = _drawn_shorts(score(text))
        if _drawn_shorts(score(s[2])) <= base:
            yield s


def restub_glyphs_off_promoted(text: str, nets: set[str], lex, score,
                               keeps_connectivity=None) -> tuple[str, list[str]]:
    """``(text, moved)``: ``text`` with each power glyph that sits LETHAL on a label of a
    promoted net (``nets``) moved to the cheapest spot that beats where it is. ``lex(text)`` is the
    promotion's own lex; ``score(text)`` yields the per-lens ``to_dict()`` reports.
    ``keeps_connectivity(text) -> bool`` (SR-2265), when given, vetoes a spot that changes
    what is connected to what: the next cheapest strictly-better spot is tried instead."""
    moved, done = [], []
    cur = lex(text)
    for uuid in _stuck(text, nets, score):
        if any(_same(_anchor(text, uuid), a) for a in done):
            continue                             # its anchor has had its one move
        scored = []
        for i, v in enumerate(work_bound.each("one_global_label", _variants(text, uuid))):
            got = lex(v)
            if got < cur:
                scored.append((got, i, v))
        scored.sort(key=lambda s: s[:2])         # cheapest, first of equals
        offered = _without_new_drawn_shorts(scored, text, score)
        scored = (list(itertools.islice(offered, 1)) if keeps_connectivity is None
                  else _first_connected(offered, uuid, keeps_connectivity))
        if scored:
            cur, _, text = scored[0]
            moved.append(uuid)
            done.append(_anchor(text, uuid))
    return text, moved
