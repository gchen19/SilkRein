"""A finished drawing of a USB power switch whose capacitors were taken off it, for the tests of the
step that hangs a capacitor at its pin (#1219, #1228)."""
from __future__ import annotations

import itertools

from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import block
from silkrein.schematic.authoring.block_sheets.moving import stand_up
from silkrein.schematic.authoring.block_sheets.verdict import faults_of
from silkrein.schematic.authoring.block_sheets.wiring import free_end, piece_at
from silkrein.schematic.authoring.rule_layout.outside import Outside

from tests._circuits_366 import written

_SIGNALS = {"USB1_EN": "U1.4", "USB2_EN": "U1.5", "FAULT2": "U1.6", "VBUS2": "U1.8",
            "VBUS1": "U1.9", "FAULT1": "U1.10"}


def missing() -> str:
    """What this machine lacks for these tests."""
    try:
        KiCadCli()
    except FileNotFoundError:
        return "kicad-cli is not installed"
    if "Interface_USB:TPS2561" not in stock_index():
        return "KiCad's symbol libraries are not installed"
    return ""


def with_pin_2(d) -> set:
    """The pins that wires join to the first supply pin of the switch."""
    pin = next(q for q in d.pins("U1") if q.num == "2")
    return {(q.ref, q.num) for q in piece_at(d, "+5V", pin.at)[1]}


def _taken_off(d, ref):
    for q in d.pins(ref):
        d.powers = [g for g in d.powers if g[0] != q.net or g[1] != q.at]
        free_end(d, q, {ref})


def switch(monkeypatch, tmp_path, capacitors, connector=""):
    """The two supply pins of the switch stand one below the other, joined by a wire. The
    capacitors stand far to the left: each alone on symbols of its own, or all of them on the wire
    of a ``connector``, a header of ``x2`` or more pins. ``capacitors``: names, or ``{name: size}``
    where they are not all 100 nF."""
    sizes = dict.fromkeys(capacitors, "100nF") | (
        capacitors if isinstance(capacitors, dict) else {})
    spec = written(
        "U1 | TPS2561 | Interface_USB:TPS2561 | "
        "Package_SON:VSON-10-1EP_3x3mm_P0.5mm_EP1.65x2.4mm\nR1 | 47k\n"
        + "\n".join(f"{c} | {v}" for c, v in sizes.items())
        + (f"\nJ1 | 5V | {connector}" if connector else ""),
        "+5V: U1.2 U1.3 " + " ".join(f"{c}.1" for c in capacitors) + " J1.1" * bool(connector)
        + "\nGND: U1.1 U1.11 R1.2 " + " ".join(f"{c}.2" for c in capacitors)
        + "\nILIM: U1.7 R1.1\n" + "\n".join(f"{n}: {q}" for n, q in _SIGNALS.items()))
    rails, seen = frozenset({"+5V", "GND"}), []
    whole = block.finished

    def finished(d, facts):
        seen.append(whole(d, facts))
        return seen[-1]

    monkeypatch.setattr(block, "finished", finished)
    row = block.draw_block(
        block.Block("main", "Switch", spec,
                    Outside(dict.fromkeys(_SIGNALS, "input"), rails | set(_SIGNALS), rails),
                    max_evals=40),
        tmp_path / "block.kicad_sch")
    assert row["result"] == "drawn", row
    d = seen[-1][0]
    left = min(q.at[0] for r in d.parts for q in d.pins(r)) - 101.6
    for ref in (*capacitors, *["J1"] * bool(connector)):
        _taken_off(d, ref)
    tops = [(round(left - 25.4 * i, 2), 101.6) for i in range(len(capacitors))]
    for ref, at in zip(capacitors, tops, strict=True):
        assert stand_up(d, ref, "1", at)
        d.powers.append(("GND", next(q.at for q in d.pins(ref) if q.num == "2"), 0))
    if connector:
        _connect(d, tops)
    else:
        d.powers += [("+5V", at, 0) for at in tops]
    pin = next(q for q in d.pins("U1") if q.num == "2")
    assert with_pin_2(d) == {("U1", "2"), ("U1", "3")}
    reach = piece_at(d, "+5V", pin.at)[0]
    if not any(g[0] == "+5V" and g[1] in reach for g in d.powers):
        d.powers.append(("+5V", min(reach), 0))
    assert not any(faults_of(d).values()), faults_of(d)
    return d


def _connect(d, tops):
    """The connector at the left end of a wire over the capacitors, with a symbol at the right."""
    way = sorted(tops)
    for turn in (0, 180):
        d.place("J1", (0, 0), turn)
        pin = next(q for q in d.pins("J1") if q.num == "1")
        if pin.out == (1, 0):
            break
    x, y = way[0]
    d.place("J1", (round(x - 12.7 - pin.at[0], 2), round(y - pin.at[1], 2)), turn)
    x0, y0, *_ = d.body("J1")
    d.text["J1"] = (x0, y0 - 3.0, "left"), (x0, y0 - 1.2, "left")
    way.insert(0, next(q for q in d.pins("J1") if q.num == "1").at)
    d.wires += [("+5V", a, b) for a, b in itertools.pairwise(way)]
    d.powers.append(("+5V", way[-1], 0))
