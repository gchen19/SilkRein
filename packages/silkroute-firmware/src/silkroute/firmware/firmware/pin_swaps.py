"""#466 — which MCU pins could two nets trade, and what would break if they did?

The firmware half of ``suggest_pin_swaps``: pin functions only, no geometry.
A :class:`Swap` moves one net to a free pin, or exchanges the nets of two
pins. :meth:`SwapRules.candidates` yields a swap only when the net it starts
from is VERIFIED on its target pin, by the reader ``check_pinmux`` uses:

* a net whose function is known keeps that very function (``USART1_TX`` stays
  ``USART1_TX``, whatever pad carries it), so the net's name stays true;
* a UART whose direction the schematic does not say (a plain header) keeps
  every function it could be using now;
* an analog input or a PWM output, whose net names only the kind, may take
  another channel; the swap then says which;
* a net that names no function (``LED1``) is never a source: there is nothing
  to verify on the target.

:meth:`SwapRules.conflicts` applies the swap to the pin table, runs
``check_mcu`` on the result and reports everything that got worse, plus what
that check does not grade: a pin bonded to several pads, a debug / reset /
boot / crystal pin, and STM32F1's one-remap-per-peripheral rule.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from silkroute.firmware.firmware.pinmux import _check_row, check_mcu, is_gpio
from silkroute.firmware.firmware.shared_pads import bare, pads, shared_note
from silkroute.firmware.firmware.zephyr_f1_remap import group_of
from silkroute.firmware.firmware.zephyr_vendor import is_stm32f1

__all__ = ["Move", "Swap", "SwapRules"]

_FREE = ("unconnected", "no_connect")
#: ``required`` of a net that names a kind only: any function of it will do.
_ANY_OF_KIND = ("analog input", "PWM (timer channel)")
_SPECIAL = re.compile(r"SWDIO|SWCLK|NRST|RESET|BOOT\d?|OSC(?:32)?_?(?:IN|OUT)|XTAL\d?")
_JTAG = re.compile(r"JTDI|JTDO|JTRST")
_TIMER = re.compile(r"(TIM\d+_CH\d+)N?")


@dataclass(frozen=True)
class Move:
    """One net leaving one pin for another (pin numbers of the MCU)."""
    net: str
    source: str
    target: str


@dataclass(frozen=True)
class Swap:
    """One move to a free pin, or the two moves of an exchange. The first
    move is the verified one."""
    ref: str
    moves: tuple[Move, ...]

    @property
    def kind(self) -> str:
        return "exchange" if len(self.moves) > 1 else "move"


def _functions(row: dict) -> set[str]:
    """What a checked row's net uses: its one function, or all it could be."""
    if row.get("resolved"):
        return {bare(row["resolved"])}
    return {bare(c) for c in row.get("candidates") or []}


def _wire(target: dict, carrier: dict) -> dict:
    """``target``'s pin carrying ``carrier``'s net."""
    return {**target, **{k: carrier[k] for k in ("net", "peers", "status")}}


def _channels(functions: set[str]) -> set[str]:
    """Timer channels; ``TIM1_CH2N`` is the complement of ``TIM1_CH2``, not
    a second output, so the two are one channel here."""
    return {m.group(1) for f in functions if (m := _TIMER.fullmatch(f))}


class SwapRules:
    """The swaps of one MCU of ``build_pin_map``, against its function table."""

    def __init__(self, mcu: dict, pin_map: dict, table) -> None:
        self.mcu, self.pin_map, self.table = mcu, pin_map, table
        self._vocabulary = table.vocabulary()
        self._checked = check_mcu(mcu, pin_map, table)
        self._before = {r["pin"]: r for r in self._checked["pins"]}
        self.pins = {r["pin"]: r for r in mcu["pins"]
                     if r["kind"] == "signal" and is_gpio(mcu["family"], r, table)}
        self.not_considered: list[dict] = []
        self.sources: list[str] = []
        for pin, row in self._before.items():
            why = self._unverifiable(row)
            if why is None:
                self.sources.append(pin)
            else:
                self.not_considered.append({
                    "ref": mcu["ref"], "pin": pin, "name": row["name"],
                    "net": row["net"], "reason": why})

    def _unverifiable(self, row: dict) -> str | None:
        """Why no target can be verified for the net on this pin, or ``None``."""
        status = row["status"]
        if status == "not_named":
            return ("the net's name names no peripheral function, so there is "
                    "nothing to verify on another pin")
        if status == "violation":
            return f"check_pinmux already fails this pin: {row['detail']}"
        if status == "undetermined" and not row.get("candidates"):
            return f"check_pinmux cannot tell the function: {row.get('reason')}"
        return None

    def _carries(self, source: str, target: str) -> str | None:
        """``None`` when ``target`` verifiably carries what ``source``'s net
        needs, else why not."""
        before = self._before.get(source)
        if before is None:
            return "the net's function was not checked on its own pin"
        why = self._unverifiable(before)
        if why is not None:
            return why
        row = _wire(self.pins[target], self.pins[source])
        after = _check_row(row, self.mcu, self.pin_map.get("parts", {}), self.table,
                           self._vocabulary, self.pin_map.get("series"))
        name = self.pins[target]["name"]
        if after["status"] not in ("ok", before["status"]):
            return after.get("detail") or after.get("reason") or f"{name} was not verified"
        if (self.table.any_pin or before.get("required") == "GPIO"
                or before.get("required") in _ANY_OF_KIND):
            return None
        missing = _functions(before) - _functions(after)
        if missing or not _functions(before):
            return f"{name} does not carry {', '.join(sorted(missing)) or 'a known function'}"
        return None

    def candidates(self) -> Iterator[Swap]:
        """Every swap whose first net is verified on its target, each once."""
        seen: set[frozenset] = set()
        for source in self.sources:
            net = self.pins[source]["net"]
            for target, row in self.pins.items():
                if target == source or row["net"] == net or frozenset((source, target)) in seen:
                    continue
                if self._carries(source, target) is not None:
                    continue
                moves = [Move(net, source, target)]
                if row["status"] not in _FREE:
                    moves.append(Move(row["net"], target, source))
                    seen.add(frozenset((source, target)))
                yield Swap(self.mcu["ref"], tuple(moves))

    # -- what the swap would break ------------------------------------------

    def _recheck(self, swap: Swap) -> dict:
        """``check_mcu`` of the pin table with the swap made."""
        rows = {r["pin"]: r for r in self.mcu["pins"]}
        new = dict(rows)
        for m in swap.moves:
            new[m.target] = _wire(rows[m.target], rows[m.source])
        if swap.kind == "move":
            (m,) = swap.moves
            new[m.source] = _wire(rows[m.source], rows[m.target])
        return check_mcu({**self.mcu, "pins": list(new.values())}, self.pin_map, self.table)

    def conflicts(self, swap: Swap) -> tuple[list[dict], dict[str, dict]]:
        """``(conflicts, rows)``: every conflict the swap would create, and
        the checked row of each target pin after it, by pin number."""
        after = self._recheck(swap)
        rows = {r["pin"]: r for r in after["pins"]}
        out = self._displaced(swap)
        out += self._worse(swap, after, reported={c["net"] for c in out})
        for m in swap.moves:
            out += self._pin_conflicts(m, rows)
        return out, rows

    def _row(self, kind: str, m: Move, detail: str) -> dict:
        return {"kind": kind, "pin": m.target, "name": self.pins[m.target]["name"],
                "net": m.net, "detail": detail}

    def _displaced(self, swap: Swap) -> list[dict]:
        """A used target is fine only when its own net verifiably fits the
        pin the swap vacates."""
        if swap.kind == "move":
            return []
        first, back = swap.moves
        why = self._carries(back.source, back.target)
        if why is None:
            return []
        name = self.pins[back.target]["name"]
        used = self._row("pin_in_use", first, (
            f"pin {first.target} {self.pins[first.target]['name']} already carries "
            f"{back.net}, which cannot take pin {back.target} {name} in return"))
        return [{**used, "net": back.net},
                self._row("function_unavailable", back,
                          f"{back.net} is not verified on {name}: {why}")]

    def _worse(self, swap: Swap, after: dict, reported: set) -> list[dict]:
        """Rows ``check_mcu`` grades worse than before the swap."""
        origin = {m.target: m.source for m in swap.moves}
        out = []
        for r in after["pins"]:
            was = self._before[origin.get(r["pin"], r["pin"])]["status"]
            if (r["net"] in reported or r["status"] not in ("violation", "undetermined")
                    or was in ("violation", r["status"])):
                continue
            out.append({"kind": r.get("kind") or "function_unavailable", "pin": r["pin"],
                        "name": r["name"], "net": r["net"],
                        "detail": r.get("detail") or r.get("reason")})
        known = {(a["pin"], a["kind"]) for a in self._checked["advisories"]}
        out.extend({k: a[k] for k in ("kind", "pin", "name", "net", "detail")}
                   for a in after["advisories"] if (a["pin"], a["kind"]) not in known)
        return out

    def _pin_conflicts(self, m: Move, rows: dict[str, dict]) -> list[dict]:
        """What ``check_mcu`` does not grade, for one target pin."""
        family, row = self.mcu["family"], self.pins[m.target]
        out = []
        bonded = pads(family, row["name"])
        if len(bonded) > 1:
            note = shared_note(family, row["name"], rows[m.target].get("resolved"))
            out.append(self._row("shared_pad", m, note or (
                f"package pin {row['name']} is bonded to {' and '.join(bonded)}")))
        twin = sorted(o for o, r in rows.items()
                      if o != m.target and set(pads(family, r["name"])) & set(bonded))
        if twin:
            out.append(self._row("shared_pad", m, (
                f"a pad of {row['name']} is also bonded to pin {', '.join(twin)}, "
                f"which carries another net")))
        special = sorted(set(_SPECIAL.findall(self._spelled(m.target))))
        if family != "nrf" and special:     # an nRF's are check_mcu advisories
            out.append(self._row("special_pin", m, (
                f"{row['name']} is a debug, reset, boot or crystal pin "
                f"({', '.join(special)}); using it as I/O is not checked here")))
        mine = _functions(rows[m.target])
        others = [r for p, r in rows.items() if p != m.target]
        if is_stm32f1(self.mcu):
            out += self._f1_remap(m, mine, others)
        taken = {c for r in others if r.get("resolved") for c in _channels(_functions(r))}
        if _channels(mine) and not _channels(mine) - taken \
                and rows[m.target]["status"] != "violation":
            out.append(self._row("signal_conflict", m, (
                f"every timer channel of {row['name']} ({', '.join(sorted(mine))}) "
                f"already drives another net")))
        return out

    def _f1_remap(self, m: Move, mine: set[str], others: list[dict]) -> list[dict]:
        """An F1's AFIO remap is one field per PERIPHERAL, and the pin tables
        do not say which remap a pad belongs to."""
        groups = {group_of(f) for f in mine if not f.startswith("ADC")}
        with_it = sorted({r["net"] for r in others for f in _functions(r)
                          if group_of(f) in groups})
        if not with_it:
            return []
        return [self._row("f1_remap", m, (
            f"an STM32F1 remaps {', '.join(sorted(groups))} as a whole, and "
            f"{', '.join(with_it)} would stay on the old pins; whether one remap "
            f"covers both is not in the pin table"))]

    def _spelled(self, pin: str) -> str:
        """The pin's name and functions, as one upper-case text."""
        row = self.pins[pin]
        return " ".join([row["name"], *(self.table.functions(pin, row["name"]) or [])]).upper()

    def notes(self, swap: Swap) -> list[str]:
        """What is worth knowing about a target and is no conflict."""
        return [(f"{self.pins[m.target]['name']} is a JTAG pin after reset; SWD-only "
                 f"debugging leaves it free")
                for m in swap.moves if _JTAG.search(self._spelled(m.target))]

    def function(self, m: Move, rows: dict[str, dict]) -> dict:
        """The function(s) of the moved net before and after."""
        def said(row: dict) -> str:
            if row.get("resolved"):
                return row["resolved"]
            return " or ".join(row.get("candidates") or []) or row.get("required") or "not verified"
        return {"before": said(self._before[m.source]), "after": said(rows[m.target])}
