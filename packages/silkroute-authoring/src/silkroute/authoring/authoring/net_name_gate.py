"""SR-3554 — a net name the schematic cannot carry is refused before any file is written.

KiCad keeps a line break in a label's TEXT: a ``global_label`` or ``label`` written
``"A\\nB"`` loads, and ``kicad-cli sch upgrade --force`` saves it back unchanged. The
net NAME it derives from that label does not: ``kicad-cli sch export netlist`` (10.0.0,
both the S-expression and the XML form) drops every line feed and carriage return, so
the label ``"A\\nB"`` names the net ``AB`` and a label that is only a line break names
``<NO NET>``. The board holds the name as it was written (``A\\nB``, SR-3518), so a build
that draws both ships a schematic and a board that disagree on the name of the net —
what ``kicad-cli pcb drc --schematic-parity`` reports as ``net_conflict`` on each pad —
and two spec nets ``"A\\nB"`` and ``"AB"`` would be ONE net to KiCad.

So there is no schematic for such a name, and ``build_project`` says so:
:func:`check_schematic_net_names` raises :class:`NetNameRefusal`, naming each net and
the name KiCad would give it. A board-only build (``schematic=False``) draws no label
and is not refused; :func:`schematic_net_name_warning` is what it reports instead.

A tab is not a line break: KiCad carries it in the net name, and the build is as it was.

SR-3586 — two more kinds of name are refused, on EVERY build, board-only included:

* a character XML 1.0 cannot hold (a C0 control other than tab, line feed and carriage
  return — vertical tab, form feed, ``\\x01`` ...; a lone surrogate; U+FFFE / U+FFFF).
  KiCad 10.0.0 carries U+000B / U+000C in the net name (the schematic loads, the
  S-expression netlist names the net ``"A<VT>B"``, the board loads and DRCs clean), but
  it writes the character raw into every XML file it exports: the ``kicadxml`` netlist
  that ``netlist_partition``, the fab DNP pass and the pin map parse, and the IPC-2581
  board export. None of those is then well-formed XML, so the name has no XML round trip
  in KiCad itself, and even a board-only build would ship a board whose IPC-2581 cannot
  be read. :func:`check_net_names` raises :class:`NetNameRefusal` (gate ``net_names``).
* an empty name. KiCad has no net called ``""``: the schematic's label names nothing
  (``<NO NET>``) and the board writes the pads on net ``""``, which KiCad reads as NO
  net, so the connection the spec asked for is dropped from both files.
"""
from __future__ import annotations

from silkroute.authoring.authoring.emit_scans import EmitBlockRefusal

# The characters KiCad's netlist drops from a label's text (measured, see above).
LINE_BREAKS = "\n\r"


def line_break_net_names(circuit) -> list[dict]:
    """One row per net of ``circuit`` whose name holds a line feed or a carriage return,
    in spec order: ``net`` (the name as given), ``kicad_net`` (the name KiCad derives from
    a label with that text; ``""`` when nothing is left), ``reason`` and ``characters``."""
    rows = []
    for net in circuit.nets:
        name = str(net.name)
        found = sorted({ch for ch in name if ch in LINE_BREAKS})
        if found:
            rows.append({"net": name, "reason": "line_break", "characters": found,
                         "kicad_net": name.translate({ord(ch): None for ch in LINE_BREAKS})})
    return rows


def _xml_illegal(ch: str) -> bool:
    """True for a character outside XML 1.0's ``Char`` production."""
    o = ord(ch)
    return not (o in (0x9, 0xA, 0xD) or 0x20 <= o <= 0xD7FF
                or 0xE000 <= o <= 0xFFFD or 0x10000 <= o <= 0x10FFFF)


def unwritable_net_names(circuit) -> list[dict]:
    """SR-3586 — one row per net of ``circuit`` whose name no KiCad build can carry, in spec
    order: ``net``, ``reason`` (``"xml_illegal"`` or ``"empty"``), ``characters`` (the
    offending characters, sorted) and ``codepoints`` (each as ``U+XXXX``)."""
    rows = []
    for net in circuit.nets:
        name = str(net.name)
        if not name:
            rows.append({"net": name, "reason": "empty", "characters": [], "codepoints": []})
            continue
        found = sorted({ch for ch in name if _xml_illegal(ch)})
        if found:
            rows.append({"net": name, "reason": "xml_illegal", "characters": found,
                         "codepoints": [f"U+{ord(ch):04X}" for ch in found]})
    return rows


def _describe_unwritable(rows: list[dict]) -> str:
    parts = []
    illegal = [r for r in rows if r["reason"] == "xml_illegal"]
    if illegal:
        listed = "; ".join(f"{r['net']!r} ({', '.join(r['codepoints'])})" for r in illegal)
        parts.append(
            f"net name with a character XML cannot hold: {listed}. KiCad writes it raw "
            "into every XML file it exports (the kicadxml netlist, IPC-2581), and none "
            "of them can then be read.")
    empty = [r for r in rows if r["reason"] == "empty"]
    if empty:
        parts.append(
            f"{len(empty)} net(s) with an empty name: KiCad has no net called '', so the "
            "schematic leaves it unnamed and the board puts its pads on no net; the "
            "connection would be dropped.")
    return " ".join(parts)


def _describe(rows: list[dict]) -> str:
    listed = "; ".join(
        f"{r['net']!r} (KiCad would name it {r['kicad_net']!r})" if r["kicad_net"]
        else f"{r['net']!r} (KiCad would leave it unnamed)" for r in rows)
    return (f"net name with a line break: {listed}. KiCad drops line feeds and carriage "
            "returns from the net name a schematic label gives, so the schematic and the "
            "board would disagree on the name of the net.")


class NetNameRefusal(EmitBlockRefusal):
    """The spec names a net the schematic cannot carry. ``items`` is
    :func:`line_break_net_names`' rows; ``nets`` is the offending names. Raised before
    any file is written, so ``files`` stays empty."""

    def __init__(self, rows: list[dict], *, message: str | None = None,
                 gate: str = "schematic_net_names") -> None:
        if message is None:
            message = (f"{_describe(rows)} Rename the net without the line break, or pass "
                       "schematic=False to build the board alone.")
        super().__init__(message, gate=gate, stage="net_names", items=rows)
        self.nets: list[str] = [r["net"] for r in rows]


def check_schematic_net_names(circuit) -> None:
    """Raise :class:`NetNameRefusal` when a net of ``circuit`` has a name KiCad's
    schematic netlist cannot carry; one raise names every such net."""
    rows = line_break_net_names(circuit)
    if rows:
        raise NetNameRefusal(rows)


def check_net_names(circuit) -> None:
    """SR-3586 — raise :class:`NetNameRefusal` (gate ``net_names``) when a net of ``circuit``
    has a name no build can carry (:func:`unwritable_net_names`). Runs on every build, a
    board-only one included; one raise names every such net."""
    rows = unwritable_net_names(circuit)
    if rows:
        raise NetNameRefusal(rows, gate="net_names",
                             message=f"{_describe_unwritable(rows)} Rename the net.")


def schematic_net_name_warning(circuit) -> str | None:
    """What a board-only build says about the same names (no prefix), or ``None``."""
    rows = line_break_net_names(circuit)
    if not rows:
        return None
    return (f"{_describe(rows)} The board carries each name as written; no KiCad "
            "schematic can match it.")
