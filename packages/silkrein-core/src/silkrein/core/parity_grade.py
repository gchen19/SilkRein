"""How the items of ``kicad-cli pcb drc --schematic-parity`` are graded (#847, #972).

KiCad calls every difference between a board and its schematic a ``warning``, a reversed LED
as well as a missing description. So severity says nothing here, and the type does:

* **a finding**: a pad on another net, a missing, extra or duplicate footprint, a wrong
  footprint or value, a DNP or BOM flag that differs. So is any item whose type this module
  does not know, and any the project itself raised to ``error``;
* **counted, no finding**: a field of the symbol that the footprint lacks or has with another
  text (``footprint_symbol_field_mismatch``), a footprint where the symbol names none
  (nothing says it is the wrong one), and a net that only has another NAME on the board.

**What is only a name** is read from the pads, never from the names: two nets crossed on the
board have a name each, too. The board's nets are compared with KiCad's netlist of the
schematic (:meth:`_Nets.only_a_name`): a pad that ``net_conflict`` names is a rename when the
pads joined to it on the board are the pins joined to it in the schematic. Two cases look
like one and are findings:

* the name the board uses is another net's in the schematic (``SWDIO`` and ``SWCLK`` exchanged
  over the whole board). The same pads are joined, but every rule, class and limit given
  to one net by name is then applied to the other, and a probe on ``SWDIO`` reads ``SWCLK``.
  A board may have a part of the sheet path KiCad puts before a local label, or none: the
  name is then the net's it fits best (``SWDIO`` is ``/SWDIO``, ``CH2/IN`` is ``/CH2/IN``);
* a net that is renamed and has one pad more or less than in the schematic: the pad is a
  finding, the rest of the net is not.

``design_review``, ``verify``, its command, the fab package's verdict and the design records
all ask :func:`grade`. KiCad writes an empty list also when it compared nothing, so the
caller hands over the run and :func:`not_compared` says so: not assessed, never a pass.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import sexpr

#: Differences that change no connection and no part.
NOT_A_FINDING = ("footprint_symbol_field_mismatch",)
#: What KiCad 10 writes, at the end of a ``footprint_symbol_mismatch``, for a symbol whose
#: Footprint field is empty. In another wording it is a finding.
_NO_FOOTPRINT_NAMED = "footprint given by symbol ()"


@dataclass(frozen=True)
class Parity:
    """What one DRC run says about the board against its schematic."""

    total: int = 0
    #: the items that are findings, as KiCad wrote them
    findings: tuple[dict, ...] = ()
    #: ``net_conflict`` items where only the name differs
    renamed: int = 0
    #: why nothing was compared; the counts then mean nothing
    gap: str | None = None
    #: why ``net_conflict`` items could not be told from a rename, and how many
    unjudged: str | None = None
    undecided: int = 0

    def fields(self) -> dict[str, Any]:
        """The counts under the keys every result has them. Nothing compared is ``null``."""
        if self.gap:
            return {"parity": None}
        return {"parity": self.total, "parity_findings": len(self.findings),
                "parity_renamed": self.renamed,
                "parity_warnings": self.total - len(self.findings),
                **({"parity_unjudged": self.open} if self.unjudged else {})}

    @property
    def open(self) -> str | None:
        """Why this is no pass although it has no finding, in one line."""
        if self.gap:
            return f"the board was not compared with a schematic: {self.gap}"
        if self.unjudged:
            return (f"{self.undecided} pad(s) carry another net name than in the schematic, and "
                    f"it is not known if they are only renamed: {self.unjudged}")
        return None


def said(item: dict) -> str:
    """One item in one line, with the pad or part it is about."""
    where = ", ".join(str(i.get("description")) for i in item.get("items") or ())
    return ": ".join(filter(None, (where, str(item.get("description") or item.get("type")))))


def not_compared(res: Any, sch: Path | None, cannot: str | None = None,
                 pcb: Path | None = None) -> str | None:
    """Why the DRC run ``res`` compared the board with no schematic; None when it did.
    kicad-cli then writes an empty parity list and ends with exit code 0, the same as for a
    board that matches; only its text output says so. ``cannot`` is what
    :func:`silkrein.core.schematic.parity_schematic` gave."""
    if why := cannot or getattr(res, "parity_skipped", None):
        return why
    if sch is None:
        beside = f" (put {pcb.stem}.kicad_sch beside the board)" if pcb else ""
        return f"no schematic found{beside}"
    text = f"{getattr(res, 'stdout', '')}{getattr(res, 'stderr', '')}"
    if "Schematic parity tests require" in text or "Failed to fetch schematic netlist" in text:
        return "kicad-cli could not read a fully annotated schematic"
    return None


def grade(report: dict | None, pcb: Path | str | None, sch: Path | str | None = None, *,
          gap: str | None = None) -> Parity:
    """Grade the ``schematic_parity`` list of a DRC ``report`` of ``pcb``. ``sch`` is its root
    schematic (found from the board's name when not given), ``gap`` is
    :func:`not_compared`'s answer. Reads the board and the netlist only when a net conflicts,
    and never raises for a file it cannot read: those items are then ``unjudged``."""
    if gap:
        return Parity(gap=gap)
    items = (report or {}).get("schematic_parity") or []
    findings, conflicts = [], []
    for item in items:
        if item.get("severity") == "error":
            findings.append(item)
        elif item.get("type") == "net_conflict":
            conflicts.append(item)
        elif item.get("type") not in NOT_A_FINDING and not str(
                item.get("description")).endswith(_NO_FOOTPRINT_NAMED):
            findings.append(item)
    if not conflicts:
        return Parity(len(items), tuple(findings))
    try:
        nets = _Nets.read(pcb, sch)
    except Exception as exc:     # any: a file nobody can read must not read as a pass
        return Parity(len(items), tuple(findings), undecided=len(conflicts),
                      unjudged=f"{type(exc).__name__}: {exc}"[:300])
    wrong = [c for c in conflicts if not nets.only_a_name(c)]
    return Parity(len(items), (*findings, *wrong), renamed=len(conflicts) - len(wrong))


def _plain(name: str) -> str:
    """A net name without the one escape a board may leave out (``P0{slash}0``)."""
    return name.replace("{slash}", "/")


def _tails(name: str) -> list[str]:
    """What a board may leave of a net name, the longest first: the label with all, a part or
    none of the sheet path before it (``/IO/SDA``, ``IO/SDA``, ``SDA``)."""
    parts = name.split("/")
    return [_plain("/".join(parts[i:])) for i in range(len(parts))]


class _Nets:
    """Which pads are joined, on the board and in the schematic.

    ``pads`` has one ``(id, reference, number, net)`` per pad on the board. A number that a
    footprint repeats (the legs of a shield) is that many pads, and each has to be on the net.
    ``pins`` is ``{(reference, number): net}`` of the schematic."""

    def __init__(self, pads: list[tuple[str, str, str, str]], refs: dict[str, str],
                 pins: dict[tuple[str, str], str]):
        self.pads, self.refs, self.pins = pads, refs, pins
        self.by_id: dict[str, set[int]] = defaultdict(set)
        self.on_board: dict[str, set[int]] = defaultdict(set)    # net -> every pad on it
        self.in_sheet: dict[str, set[int]] = defaultdict(set)    # net -> the pads of its pins
        self.differs: set[int] = set()                           # pads with two names
        for i, (own, ref, number, net) in enumerate(pads):
            self.by_id[own].add(i)
            if net:
                self.on_board[net].add(i)
            pin = pins.get((ref, number))
            if pin is not None:
                self.in_sheet[pin].add(i)
                if _plain(pin) != _plain(net):
                    self.differs.add(i)
        self.with_pin = {i for found in self.in_sheet.values() for i in found}
        self.pins_on = Counter(pins.values())
        self.by_tail: dict[str, set[str]] = defaultdict(set)     # what is left of a name -> nets
        for name in self.pins_on:
            for tail in _tails(name):
                self.by_tail[tail].add(name)

    @classmethod
    def read(cls, pcb: Path | str | None, sch: Path | str | None) -> _Nets:
        from .analysis.pdn_parse import _declared_nets, _net_name_of
        from .authoring.netlist_partition import export_netlist
        from .kicad_files import load_board
        from .schematic import origin_schematic
        sch = sch or (origin_schematic(pcb) if pcb else None)
        if pcb is None or sch is None:
            msg = "no board file" if pcb is None else "no schematic found"
            raise FileNotFoundError(msg)
        pins = {(str(n.get("ref")), str(n.get("pin"))): str(net.get("name"))
                for net in export_netlist(sch).findall(".//net") for n in net.findall("node")}
        root = load_board(pcb)
        declared = _declared_nets(root)
        pads: list[tuple[str, str, str, str]] = []
        refs: dict[str, str] = {}
        for fp in sexpr.find_all(root, "footprint"):
            ref = _reference(fp)
            refs[_id(fp)] = ref
            pads += [(_id(pad), ref, _text(pad[1]), _net_name_of(pad, declared))
                     for pad in sexpr.find_all(fp, "pad")]
        return cls(pads, refs, pins)

    def only_a_name(self, item: dict) -> bool:
        """Whether the ``net_conflict`` ``item`` is a net with another name and nothing else."""
        said_of = [(str(i.get("uuid")), str(i.get("description")))
                   for i in item.get("items") or ()]
        named = {i for uid, text in said_of for i in self._pads_of(uid, text)}
        if named:
            return all(map(self._renamed, named))
        return any(self._idle_pin(ref, item) for uid, text in said_of
                   for ref in ({self.refs[uid]} if uid in self.refs else set(text.split())))

    def _pads_of(self, uid: str, text: str) -> set[int]:
        """The pad with the id ``uid``. A pad the file gives no id gets a new one at each
        load: it is found by what KiCad calls it, ``Pad 1 [GND] of C1 on F.Cu``."""
        if uid in self.by_id:
            return self.by_id[uid]
        words, same = set(text.split()), set()
        for i in self.by_id.get("", ()):
            _own, ref, number, net = self.pads[i]
            if ref in words and number in words and (not net or f"[{net}]" in text):
                same.add(i)
        return same

    def _renamed(self, pad: int) -> bool:
        _own, ref, number, net = self.pads[pad]
        pin = self.pins.get((ref, number))
        if pin is None:             # no such pin: a finding when the pad is joined to another
            return len(self.on_board[net]) == 1 if net else True
        if net and self._is_name_of_another(net, pin):
            return False            # the schematic has given that name to other pins
        here = self.on_board[net] & self.with_pin if net else {pad}
        there = self.in_sheet[pin]
        # The two are one net when each has most of its pads in the other. A pad that only one
        # of them has is a finding itself, unless its two names agree: KiCad then says nothing
        # about it, and this item is the only word of the fault.
        return (2 * len(here & there) > max(len(here), len(there))
                and (here ^ there) <= self.differs)

    def _is_name_of_another(self, net: str, pin: str) -> bool:
        """Whether the board's name ``net`` fits another net of the schematic better than
        ``pin``, the net it is on there. The more of the path agrees the better (#1342:
        ``CH2/IN`` is ``/CH2/IN`` and not ``/CH1/IN``), then a name that is whole but for the
        first slash, then the name itself. Two that fit alike say nothing (``IN``)."""
        fits = next(filter(None, map(self.by_tail.get, _tails(net))), None)
        if not fits:
            return False
        name = _plain(net)
        whole = {n for n in fits if _plain(n).removeprefix("/") == name.removeprefix("/")}
        return any(found and pin not in found
                   for found in (fits, whole, {n for n in whole if _plain(n) == name}))

    def _idle_pin(self, ref: str | None, item: dict) -> bool:
        """``item`` says that a pin of ``ref`` has no pad: no matter when nothing else is on
        its net. The number is found among the words of KiCad's sentence."""
        drawn = {number for _own, r, number, _net in self.pads if r == ref}
        named = {p for r, p in self.pins if r == ref and p not in drawn} & set(
            str(item.get("description")).split())
        return bool(named) and all(self.pins_on[self.pins[ref, p]] == 1 for p in named)


def _text(node: Any) -> str:
    return str(sexpr._sym(node) or node)


def _id(node: list) -> str:
    found = sexpr.value_of(node, "uuid") or sexpr.value_of(node, "tstamp")
    return _text(found) if found else ""


def _reference(footprint: list) -> str:
    for node in footprint:
        if sexpr.tag_of(node) in ("property", "fp_text") and len(node) > 2 and _text(
                node[1]) in ("Reference", "reference"):
            return _text(node[2])
    return ""
