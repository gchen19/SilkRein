"""SR-2607 / SR-2612 — the footprint ``(attr …)`` flags a schematic symbol owns.

KiCad keeps three assembly flags on BOTH sides of a part, and each consumer
reads one side only:

=====================  ==============================  ==========================
symbol (``.kicad_sch``)  footprint ``(attr …)`` token   read by
=====================  ==============================  ==========================
``(dnp yes)``          ``dnp``                         ``sch export bom --exclude-dnp``
                                                       vs ``pcb export pos --exclude-dnp``
``(in_bom no)``        ``exclude_from_bom``            ``sch export bom`` vs board BOM
``(in_pos_files no)``  ``exclude_from_pos_files``      ``pcb export pos``
=====================  ==============================  ==========================

The schematic is the authority — KiCad's own *Update PCB from Schematic*
copies the symbol's flags onto the footprint, and ``kicad-cli pcb drc
--schematic-parity`` reports a ``dnp`` or ``exclude_from_bom`` difference as
``footprint_symbol_mismatch``.

``exclude_from_pos_files`` is ONE-WAY: a symbol excluded from position files
excludes its footprint, but a symbol that is not does not clear the board's
flag. Schematics written before KiCad 9 carry no ``(in_pos_files …)`` token at
all, so "not excluded" there means "never said", and boards routinely exclude
test points and hand-fitted parts on the board side only (solar_charger's
TP1-TP8). KiCad 10.0.0's parity check does not compare this flag either
(measured: a symbol with ``(in_pos_files no)`` over a footprint without the
flag, and the reverse, both report nothing).
A board that was not updated after a symbol was marked DNP therefore ships a
pick-and-place file that places parts the BOM leaves out (solar_charger's
J3/J4/J7/J8, SR-2607).

KiCad's XML netlist spells the three as empty ``<property name="dnp"/>``,
``exclude_from_bom`` and ``exclude_from_pos_files`` on the ``<comp>``
(verified on KiCad 10.0.0); ``exclude_from_board`` is reported too, but a
symbol excluded from the board has no footprint to carry anything to.

This module only reads and rewrites text: :func:`netlist_flags` (schematic
side), :func:`board_flags` (board side), :func:`differences` and
:func:`set_flags`. ``fab_dnp`` (the fab bundle) and ``board_schematic_sync``
(the board update) are its two callers.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from . import schematic_parity_sync as sps

#: The footprint ``(attr …)`` tokens a symbol owns, in KiCad's netlist spelling
#: (identical to the board token).
FLAGS: tuple[str, ...] = ("dnp", "exclude_from_bom", "exclude_from_pos_files")

_FOOTPRINT = re.compile(r"^\t\(footprint\s", re.MULTILINE)
_REFERENCE = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_ATTR = re.compile(r"\(attr\b([^()]*)\)")
_FIRST_PROPERTY = re.compile(r"\n(\s*)\(property\s")


def netlist_flags(root: ET.Element) -> dict[str, dict[str, bool]]:
    """``{ref: {dnp, exclude_from_bom, exclude_from_pos_files,
    exclude_from_board}}`` for every ``<comp>`` of a ``kicadxml`` netlist."""
    out: dict[str, dict[str, bool]] = {}
    for comp in root.iter("comp"):
        names = {p.get("name") for p in comp.findall("property")}
        out[str(comp.get("ref"))] = {f: f in names
                                     for f in (*FLAGS, "exclude_from_board")}
    return out


def _footprint_spans(text: str):
    """``(ref, start, end)`` per footprint block that carries a reference."""
    for m in _FOOTPRINT.finditer(text):
        start = m.start() + 1
        end = sps._block_end(text, start)
        ref = _REFERENCE.search(text, start, end)
        if ref:
            yield sps._unescape(ref.group(1)), start, end


def _own_attr(text: str, start: int, end: int):
    """The footprint's own ``(attr …)`` match (not a pad's or a group's), or
    ``None``. A footprint's ``attr`` is a direct child; pads carry no ``attr``
    node, so the first one inside the block is the footprint's."""
    return _ATTR.search(text, start, end)


def board_flags(text: str) -> dict[str, dict[str, bool]]:
    """``{ref: {flag: bool}}`` for every footprint of a ``.kicad_pcb``."""
    out: dict[str, dict[str, bool]] = {}
    for ref, start, end in _footprint_spans(text):
        m = _own_attr(text, start, end)
        tokens = set(m.group(1).split()) if m else set()
        out[ref] = {f: f in tokens for f in FLAGS}
    return out


def board_only(text: str) -> set[str]:
    """The references whose footprint says "not in schematic" (``board_only``), which
    KiCad's parity test does not look for in the schematic (#1163)."""
    return {ref for ref, start, end in _footprint_spans(text)
            if (m := _own_attr(text, start, end)) and "board_only" in m.group(1).split()}


def mount_types(text: str) -> dict[str, str]:
    """``{ref: "smt" | "tht"}`` from each footprint's own ``(attr …)``; a
    footprint that declares neither ``smd`` nor ``through_hole`` is left out."""
    out: dict[str, str] = {}
    for ref, start, end in _footprint_spans(text):
        m = _own_attr(text, start, end)
        tokens = m.group(1).split() if m else []
        if "smd" in tokens:
            out[ref] = "smt"
        elif "through_hole" in tokens:
            out[ref] = "tht"
    return out


def wanted(board: dict, schematic: dict) -> dict[str, dict[str, bool]]:
    """``{ref: {flag: bool}}`` — what each footprint's flags should be after
    it is brought to its symbol: ``dnp`` and ``exclude_from_bom`` copied,
    ``exclude_from_pos_files`` OR-ed in (one-way, see the module docstring).
    Footprints with no symbol are left out."""
    out = {}
    for ref, have in board.items():
        if ref not in schematic:
            continue
        s = schematic[ref]
        out[ref] = {"dnp": s["dnp"], "exclude_from_bom": s["exclude_from_bom"],
                    "exclude_from_pos_files": have["exclude_from_pos_files"]
                    or s["exclude_from_pos_files"]}
    return out


def differences(board: dict, schematic: dict) -> list[dict]:
    """``[{ref, attr, board, schematic}]`` — every flag :func:`wanted` would
    change. Footprints with no symbol are not compared."""
    want = wanted(board, schematic)
    return [{"ref": ref, "attr": f, "board": board[ref][f],
             "schematic": schematic[ref][f]}
            for ref in sorted(want, key=_ref_key) for f in FLAGS
            if board[ref][f] != want[ref][f]]


def set_flags(text: str, want: dict[str, dict[str, bool]]) -> tuple[str, list]:
    """Rewrite the footprints' ``(attr …)`` so every flag named in
    ``want[ref]`` takes that value; other tokens (``smd``, ``board_only``,
    ``allow_missing_courtyard`` …) are kept in place. A footprint with no
    ``attr`` node gets one before its first property. Returns ``(text,
    [{ref, attr, from, to}])``; ``text`` is the input object itself when
    nothing changed."""
    changes: list[dict] = []
    edits: list[tuple[int, int, str]] = []
    for ref, start, end in _footprint_spans(text):
        flags = want.get(ref)
        if not flags:
            continue
        m = _own_attr(text, start, end)
        tokens = m.group(1).split() if m else []
        new = list(tokens)
        for f in FLAGS:
            if f not in flags:
                continue
            have = f in tokens
            if have == bool(flags[f]):
                continue
            changes.append({"ref": ref, "attr": f, "from": have, "to": bool(flags[f])})
            if flags[f]:
                new.append(f)
            else:
                new = [t for t in new if t != f]
        if new == tokens:
            continue
        if m:
            if new:
                edits.append((m.start(), m.end(), "(attr " + " ".join(new) + ")"))
            else:   # nothing left: drop the node and its line
                a = text.rfind("\n", start, m.start())
                edits.append((a if a >= 0 else m.start(), m.end(), ""))
        else:
            p = _FIRST_PROPERTY.search(text, start, end)
            if p is None:
                continue
            edits.append((p.start(), p.start(),
                          f"\n{p.group(1)}(attr {' '.join(new)})"))
    if not edits:
        return text, []
    for a, b, s in sorted(edits, reverse=True):
        text = text[:a] + s + text[b:]
    return text, changes


def _ref_key(ref: str):
    m = re.match(r"([^\d]*)(\d*)(.*)", ref)
    return (m.group(1), int(m.group(2)) if m.group(2) else -1, m.group(3))
