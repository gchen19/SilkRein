"""SR-2341 — promote a different label when the SR-2135 restub cannot clear the one it chose.

``promote_one_label_per_net`` chooses which label of a net becomes the ``global_label`` by
the lex at that step, and the restub moves a power glyph off the widened label at the end.
The choice is made on a sheet the later promotions have not touched yet, so it cannot see
that a glyph which is clear of the narrow plain label will be stuck on the 3.35 mm wider
hex flag with nowhere left to go. On solar_charger_full with ``interior_pin_labels`` on,
ipl moved the pin-tip label of ``Net-(C33-Pad2)`` to a leader end; the pass then promoted
the VERTICAL sibling under the C29/C30 GND pair in J6's cap column, the later C30/C31/C32
promotions filled what room there was, and no restub spot within reach cleared the pair
(eyeball LETHAL 8 -> 10).

So after the restub: a glyph still LETHAL on a ``global_label`` this pass promoted gets
its net's other labels tried as the global instead — the stuck one put back to the plain
label it was, the other promoted, then the same restub on that net alone — and the
cheapest is taken when it strictly beats the sheet as it stands. Which label is global
changes no connection (every label sits where it was), and each restub move is still held
to the sheet's connectivity by the caller's ``keeps_connectivity``. A sheet with no stuck
glyph is never touched, so a build the restub already cleaned is byte-identical.
"""
from __future__ import annotations

import re

from silkroute.core import sexpr

from ..sch_gd import work_bound
from .emit import emit_global_label
from .promoted_glyph_restub import restub_glyphs_off_promoted

_KIND = "power_glyph_on_label"
_GLOBAL = re.compile(
    r'\t\(global_label "((?:[^"\\]|\\.)*)"\n\t\t\(shape (\w+)\)\n(?:\t\t[^\n]*\n)*?'
    r'\t\t\(uuid "([^"]+)"\)\n(?:\t\t[^\n]*\n)*?\t\)\n')
_PLAIN = re.compile(
    r'\t\(label "((?:[^"\\]|\\.)*)"\n'
    r"\t\t\(at ([-\d.]+) ([-\d.]+) (-?\d+)\)\n"
    r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)\)\n"
    r'\t\t\(uuid "([^"]+)"\)\n'
    r"\t\)\n")


_unescape = sexpr.unescape      # KiCad's string reader, the writer's inverse (SR-3585)


def _stuck_globals(text: str, nets: set[str], score) -> list[tuple[str, str]]:
    """``[(net, global uuid)]``: the promoted global labels a rail glyph is still LETHAL on,
    in file order (deterministic)."""
    globals_ = {m[3]: _unescape(m[1]) for m in _GLOBAL.finditer(text)
                if _unescape(m[1]) in nets}
    hit = set()
    for d in score(text):
        for vs in d["violations"].values():
            for v in vs:
                if v["kind"] == _KIND and v["tier"] == "LETHAL" and v["items"][1] in globals_:
                    hit.add(v["items"][1])
    return sorted(((globals_[u], u) for u in hit), key=lambda p: text.find(f'(uuid "{p[1]}")'))


def _swaps(text: str, net: str, uuid: str, plain_blocks: dict[str, str]) -> list[str]:
    """``text`` with the global ``uuid`` of ``net`` put back to its plain label and each
    other plain label of ``net`` promoted in its place, one variant apiece."""
    g = next((m for m in _GLOBAL.finditer(text) if m[3] == uuid), None)
    if g is None or uuid not in plain_blocks:
        return []
    base = text[:g.start()] + plain_blocks[uuid] + text[g.end():]
    out = []
    for m in _PLAIN.finditer(base):
        if _unescape(m[1]) != net or m[6] == uuid:
            continue
        block = emit_global_label(net, (float(m[2]), float(m[3])), m[6], shape=g[2],
                                  rotation_deg=int(m[4]), justify=m[5]) + "\n"
        out.append(base[:m.start()] + block + base[m.end():])
    return out


def repromote_stuck_globals(text: str, original: str, nets: set[str], lex, score,
                            keeps_connectivity=None) -> tuple[str, list[dict]]:
    """``(text, swapped)``: ``text`` with each promoted global label a rail glyph is still
    stuck on (after the restub) swapped for the net's other label when that, restubbed,
    strictly lowers ``lex``. ``original`` is the sheet before any promotion (where each
    label's plain block is read back from); ``swapped`` is ``[{net, was, lex}]``."""
    plain_blocks = {m[6]: m[0] for m in _PLAIN.finditer(original)}
    swapped = []
    cur = lex(text)
    for net, uuid in _stuck_globals(text, nets, score):
        best = None
        for v in work_bound.each("one_global_label", _swaps(text, net, uuid, plain_blocks)):
            if keeps_connectivity is not None and not keeps_connectivity(v):
                continue
            after, _ = restub_glyphs_off_promoted(v, {net}, lex, score, keeps_connectivity)
            got = lex(after)
            if got < cur and (best is None or got < best[0]):
                best = (got, after)
        if best is not None:
            swapped.append({"net": net, "was": list(cur), "lex": list(best[0])})
            cur, text = best
    return text, swapped
