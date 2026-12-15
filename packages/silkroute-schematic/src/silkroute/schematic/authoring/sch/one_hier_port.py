"""#154 — ONE hierarchical label (the port) per cross-sheet net per sub-sheet.

``serialize`` draws every label of a ``net_style="hierarchical"`` net as a
``hierarchical_label``, and the sheet's router labels a pin it does not wire. So a
net with three pins on a sheet shipped three ports: ``sensor_node``'s sensor sheet had
6 for SDA and SCL, the mcu sheet 4. KiCad joins a sheet's same-named labels whatever
their kind, so the netlist was right, and the drawing said the sheet has six ports.

A sheet has one port per net. This pass keeps one ``hierarchical_label`` of each such
net and re-emits the others as plain ``label`` blocks at the same place: KiCad still
joins them by name, the net still leaves the sheet through the one port, and the plain
label is the narrower glyph (no outline). It is the arrangement ``one_global_label``
(SR-1797, SR-2434) ships for a sheet-local net — one flag, the rest plain.

**Which pins are wired is not decided here.** The sheet's router decides, and it draws
the same pins as labels when the net is not hierarchical at all (measured: the sensor
sheet built as a single sheet has a label on each of the same three pins of SDA and
SCL, two plain and one global). A pin it wires has no label, so nothing to demote; a
pin it labels keeps a label, now a local one. Wiring more of them is the router's
work, not a property of the port.

**Which label is the port.** The one nearest the sheet edge its shape reads from: an
``input`` the left edge of the drawing, an ``output`` the right, anything else the
nearer of the two. The side of the ROOT sheet's pin is not known here (the root is
laid out after its sub-sheets) and does not have to agree: a sheet pin and its
hierarchical label bind by name.

**Guards.** A plain label is anchored on its baseline where the port's outline is
centred on the wire, so a demoted label's text sits about 1 mm higher. Each choice is
scored the way ``one_global_label`` scores its own (the eyeball and production lexes,
summed): the first choice that does not raise the lex is taken, else the cheapest one
that raises neither LETHAL nor HARD, else the net keeps its ports and ``kept`` says so.
Then KiCad is asked for the sheet's netlist before and after; a changed partition puts
the sheet back (``reverted``).

A sheet where no net has two ports is not read past the count: no scoring, no
netlist, no report.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from .emit import emit_label
from .one_global_label import (
    _WIRE,
    REPORT_ONLY_KWARGS,
    _lex,
    _moved_nets,
    _netlist,
    _partition,
    _unescape,
)

_HIER = re.compile(
    r'\t\(hierarchical_label "((?:[^"\\]|\\.)*)"\n'
    r"\t\t\(shape (\w+)\)\n"
    r"\t\t\(at ([-\d.]+) ([-\d.]+) (-?\d+)\)\n"
    # ``bottom``: a label raised off its wire (SR-3146); a plain label carries it too.
    r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+(?: bottom)?)\)\)\n"
    r'\t\t\(uuid "([^"]+)"\)\n'
    r"\t\)\n")
_SYMBOL_AT = re.compile(r'^\t\(symbol\n\t\t\(lib_id "[^"]*"\)\n\t\t\(at ([-\d.]+) ([-\d.]+)',
                        re.MULTILINE)
_LABEL_AT = re.compile(r'^\t\((?:label|global_label|hierarchical_label) "[^\n]*\n'
                       r"(?:\t\t\(shape \w+\)\n)?\t\t\(at ([-\d.]+) ([-\d.]+)", re.MULTILINE)

#: The edge a port of each shape reads from; any other shape takes the nearer edge.
_SIDE = {"input": "left", "output": "right"}


def _ports(text: str) -> dict[str, list[re.Match]]:
    """``{net: [its hierarchical_label blocks, in file order]}``."""
    out: dict[str, list[re.Match]] = {}
    for m in _HIER.finditer(text):
        out.setdefault(_unescape(m.group(1)), []).append(m)
    return out


def _x_extent(text: str) -> tuple[float, float]:
    """The drawing's left and right: symbol origins, wire ends and label anchors."""
    xs = [float(m.group(1)) for rx in (_SYMBOL_AT, _LABEL_AT) for m in rx.finditer(text)]
    for m in _WIRE.finditer(text):
        xs += (float(m.group(1)), float(m.group(3)))
    return (min(xs), max(xs)) if xs else (0.0, 0.0)


def _preference(blocks: list[re.Match], extent: tuple[float, float]) -> tuple[str, list[int]]:
    """``(side, order)``: the edge this net's port reads from and the indices of
    ``blocks`` from the most to the least preferred port — distance to that edge,
    then top-down, then file order."""
    left, right = extent
    side = _SIDE.get(blocks[0].group(2), "nearest")

    def distance(m: re.Match) -> float:
        x = float(m.group(3))
        if side == "left":
            return x - left
        if side == "right":
            return right - x
        return min(x - left, right - x)

    order = sorted(range(len(blocks)),
                   key=lambda i: (round(distance(blocks[i]), 4), float(blocks[i].group(4)), i))
    return side, order


def _demoted(text: str, name: str, keep_uuid: str) -> str:
    """``text`` with every hierarchical label of ``name`` but ``keep_uuid`` re-emitted
    as a plain label: same anchor, rotation, justification and uuid."""
    def plain(m: re.Match) -> str:
        if _unescape(m.group(1)) != name or m.group(7) == keep_uuid:
            return m.group(0)
        return emit_label(name, (float(m.group(3)), float(m.group(4))), m.group(7),
                          justify=m.group(6), rotation_deg=int(m.group(5))) + "\n"
    return _HIER.sub(plain, text)


def _unread(text: str, wanted: set) -> list[dict]:
    """``kept`` rows for the nets of ``wanted`` that still have several ports because a
    ``hierarchical_label`` block is not in the emitter's form (a hand edit kept by the
    lock, say), so :data:`_HIER` did not read it and nothing demoted it."""
    raw: dict[str, int] = {}
    for m in re.finditer(r'^\t\(hierarchical_label "((?:[^"\\]|\\.)*)"', text, re.MULTILINE):
        raw[_unescape(m.group(1))] = raw.get(_unescape(m.group(1)), 0) + 1
    read = {n: len(b) for n, b in _ports(text).items()}
    return [{"net": n, "labels": c, "why": "a hierarchical_label block is not in the "
             "emitter's form and was not read"}
            for n, c in sorted(raw.items()) if n in wanted and c > 1 and read.get(n, 0) < c]


def _choose(text: str, name: str, blocks: list[re.Match], order: list[int], cur: tuple,
            scratch: Path, score_kw: tuple) -> tuple[tuple, str, re.Match] | None:
    """``(lex, text, port)`` for ``name``: the first preferred port whose demotions do
    not raise the lex, else the cheapest that raises neither LETHAL nor HARD, else
    ``None`` (the net keeps its ports)."""
    scored = []
    for i in order:
        variant = _demoted(text, name, blocks[i].group(7))
        lex = _lex(variant, scratch, score_kw)
        if lex <= cur:
            return lex, variant, blocks[i]
        scored.append((lex, variant, blocks[i]))
    best = min(scored, key=lambda s: s[0])
    if best[0][0] <= cur[0] and best[0][1] <= cur[1]:
        return best
    return None


def one_port_per_net(sch_path: Path | str, nets, *, lens: str = "eyeball") -> dict | None:
    """Rewrite ``sch_path`` so each net of ``nets`` carries one ``hierarchical_label``
    and its other labels are plain. ``None`` when no net of ``nets`` has two (the file
    is not touched).

    Returns ``{ports, kept, lex_before, lex_after, lens, guard}``: ``ports`` is
    ``[{net, side, at, shape, demoted}]`` — the port kept, the edge it was chosen for
    and how many labels became plain; ``kept`` is ``[{net, labels, why}]`` for a net
    that still has several ports (also the only content when its extra ports are
    blocks this pass cannot read). ``guard`` is ``passed``, ``unverified`` (kicad-cli
    could not produce a netlist; the demotion stays) or ``failed`` — then the sheet is
    put back, ``reverted`` is true, ``guard_nets`` names the nets KiCad saw change and
    every net is in ``kept``."""
    from ...schematic_inspect import _lens_kwargs
    sch_path = Path(sch_path)
    text = original = sch_path.read_text()
    wanted = set(nets or ())
    several = {n: b for n, b in _ports(text).items() if n in wanted and len(b) > 1}
    if not several:
        unread = _unread(text, wanted)
        return {"ports": [], "kept": unread, "lens": lens} if unread else None
    score_kw = tuple({**_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False),
                      **REPORT_ONLY_KWARGS}
                     for ln in dict.fromkeys((lens, "production")))
    report: dict = {"ports": [], "kept": [], "lens": lens}
    before = _netlist(sch_path)
    extent = _x_extent(text)
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_onehierport_") as td:
        scratch = Path(td) / sch_path.name
        cur = _lex(text, scratch, score_kw)
        report["lex_before"] = list(cur)
        for name in sorted(several):
            blocks = _ports(text)[name]
            side, order = _preference(blocks, extent)
            chosen = _choose(text, name, blocks, order, cur, scratch, score_kw)
            if chosen is None:
                report["kept"].append({
                    "net": name, "labels": len(blocks),
                    "why": "every choice of port raises LETHAL or HARD when the "
                           "other labels become plain"})
                continue
            cur, text, port = chosen
            report["ports"].append({
                "net": name, "side": side, "shape": port.group(2),
                "at": [float(port.group(3)), float(port.group(4))],
                "demoted": len(blocks) - 1})
        report["lex_after"] = list(cur)
    report["kept"] += _unread(text, wanted)
    if not report["ports"]:
        return report
    sch_path.write_text(text)
    # A label is a connection (as in one_global_label): KiCad says whether the sheet's
    # connectivity moved, and a tidier port is never worth a split net.
    after = _netlist(sch_path) if before is not None else None
    report["guard"] = "passed" if after is not None else "unverified"
    if after is not None and _partition(after) != _partition(before):
        sch_path.write_text(original)
        report["kept"] += [{"net": p["net"], "labels": p["demoted"] + 1,
                            "why": "KiCad's netlist of the sheet changed"}
                           for p in report["ports"]]
        report.update(reverted=True, guard="failed", ports=[],
                      guard_nets=_moved_nets(_partition(before), after),
                      lex_after=report["lex_before"])
    return report
