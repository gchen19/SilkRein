"""#710 — what the netlist says about one GPIO line, for every firmware writer.

:func:`gpio_line` reads three things off the parts on the line's net:

* **active level** — a negation mark on the net name or on a device's pin name
  (``FAULT_N``, ``nRESET``, ``CSn``, ``IRQ#``, ``~{CS}``, ``NRST``), or the way
  an LED or a switch is wired. An unmarked name says nothing: ``INT`` and ``CE``
  are drawn unmarked on parts where they are active low. ``_N`` beside a ``_P``
  twin is a differential leg, not a mark. A plain ``EN`` / ``ON`` pin is never
  enough by itself, but on a net marked active low it is the other reading. A
  mark on a connector's pin is a label for whoever plugs in, so it does not
  decide either;
* **bias** — a resistor from the net to a supply or ground net (one that is named
  like one and has a power pin on it). Such a line is already biased, so its
  ``gpios`` flags need no ``GPIO_PULL_UP`` / ``GPIO_PULL_DOWN``, which turn on
  the MCU's own resistor;
* **use** — an LED with its series resistor to a rail (``gpio-leds``), or a
  switch to a rail (``gpio-keys``), when nothing else that could drive or read
  the net is on it.

Every fact names the part or name it was read from. Where two sources disagree,
or none speaks, the fact is a ``todo`` naming both readings. A part marked
do-not-populate is not on the board and is not read.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware.i2c_known import power_nets, rail
from silkrein.firmware.firmware.series_walk import series_kind
from silkrein.firmware.firmware.uart_direction import is_connector

__all__ = ["FLAGS", "Sheet", "cell_level", "gpio_line", "is_passive", "is_plain_line",
           "low_mark", "settled", "told"]

#: The devicetree flag of each level.
FLAGS = {"low": "GPIO_ACTIVE_LOW", "high": "GPIO_ACTIVE_HIGH"}
NO_SIGNAL = "net name names no peripheral signal"

_PASSIVE = re.compile(r"^(?:R|RN|C|L|FB|D|TP|JP|SW|Y|X|F)\d")
_AUTO = ("Net-(", "unconnected-(")
#: Nets of the debug port: fixed-function pins, no GPIO lines.
_DEBUG = frozenset({"SWDIO", "SWCLK", "SWO", "TCK", "TMS", "TDI", "TDO", "TRST", "NTRST",
                    "JTCK", "JTMS", "JTDI", "JTDO", "NJTRST"})
_N_WORDS = frozenset(w for b in ("RST", "RESET", "CS", "SS", "INT", "IRQ", "SHDN", "FAULT")
                     for w in (f"N{b}", f"{b}N"))
_ENABLES = frozenset({"EN", "ENABLE", "ON"})


def is_passive(ref: str) -> bool:
    return bool(_PASSIVE.match(ref))


class Sheet:
    """A parsed netlist, indexed by part and pin."""

    def __init__(self, netlist: dict) -> None:
        self.components, self.nets = netlist["components"], netlist["nets"]
        self._libparts = netlist["libparts"]
        self.power = power_nets(netlist)
        self.net_of: dict[str, dict[str, str]] = {}
        for name, nodes in self.nets.items():
            for n in nodes:
                self.net_of.setdefault(n["ref"], {})[n["pin"]] = name
        self.leaves = {leaf(n).upper() for n in self.nets}

    def pins(self, ref: str) -> list[dict]:
        c = self.components.get(ref) or {}
        return self._libparts.get((c.get("lib"), c.get("part")), [])

    def pin(self, ref: str, num: str) -> dict:
        return next((p for p in self.pins(ref) if p["num"] == num), {"name": "", "type": ""})

    def value(self, ref: str) -> str:
        c = self.components.get(ref) or {}
        return c.get("value") or c.get("part") or ref

    def lib_id(self, ref: str) -> str:
        c = self.components.get(ref) or {}
        return f"{c.get('lib')}:{c.get('part')}"

    def fitted(self, ref: str) -> bool:
        return not (self.components.get(ref) or {}).get("dnp")

    def connector(self, ref: str) -> bool:
        return is_connector(ref, self.lib_id(ref))

    def device(self, ref: str) -> bool:
        return self.fitted(ref) and not is_passive(ref) and not self.connector(ref)

    def rail(self, net: str | None) -> str | None:
        """``'gnd'`` | ``'vdd'`` for a net that is a rail by name AND power pin."""
        return rail(net, self.power)[0]

    def on(self, net: str, *but: str) -> list[tuple[str, str]]:
        """``(ref, pin)`` of the fitted parts on ``net``, without ``but``."""
        return [(n["ref"], n["pin"]) for n in self.nets.get(net, ())
                if n["ref"] not in but and self.fitted(n["ref"])]

    def series(self, ref: str) -> bool:
        return series_kind(ref, self.components.get(ref) or {}, self.pins(ref)) is not None

    def other_net(self, ref: str, pin: str) -> str | None:
        """The net on the other pin of a two-pin part, ``None`` when open or shorted."""
        far = [p["num"] for p in self.pins(ref) if p["num"] != pin]
        net = self.net_of.get(ref, {}).get(far[0]) if len(far) == 1 else None
        return None if net == self.net_of.get(ref, {}).get(pin) else net

    def reach(self, net: str, *but: str) -> list[tuple[str, str, str | None]]:
        """``(ref, pin, via)`` of what ``net`` touches: on it (``via`` None), and past
        one series resistor or ferrite whose other end is no rail."""
        out = []
        for ref, pin in self.on(net, *but):
            out.append((ref, pin, None))
            far = self.other_net(ref, pin) if self.series(ref) else None
            if far and self.rail(far) is None and far not in self.power:
                out += [(r, p, ref) for r, p in self.on(far, ref, *but)]
        return out


def leaf(net: str | None) -> str:
    return (net or "").rsplit("/", 1)[-1]


def is_plain_line(net: str | None, reason: str | None) -> bool:
    """A pin that carries no peripheral signal by any reading: a GPIO line."""
    if reason not in (None, NO_SIGNAL):
        return False
    return not _DEBUG & set(re.split(r"[^A-Z0-9]+", leaf(net).upper()))


# --------------------------------------------------------------------------
# names
# --------------------------------------------------------------------------

#: ``(shape of the whole name or of its last word, how it is told)``.
_MARKS = ((re.compile(r"~\{(?!(?:Q|Y|O|OUT|QOUT)\d*\})[^{}]+\}", re.IGNORECASE), "has an overbar"),
          (re.compile(r".+#"), "ends in #"),
          (re.compile(r".*[A-Za-z0-9]_[Nn]"), "ends in _N"),
          (re.compile(r"(?:.*_)?[A-Z][A-Z0-9]+n"), "ends in a lower-case n"),
          (re.compile(r"(?:.*_)?n(?!RF)[A-Z][A-Z0-9]+"), "has a lower-case n before its last word"),
          (re.compile(rf"(?:.*_)?(?:{'|'.join(sorted(_N_WORDS))})", re.IGNORECASE),
           "ends in an active-low word"))


def low_mark(name: str, twins: set[str] = frozenset()) -> str | None:
    """How ``name`` marks itself active low (``'ends in _N'``), or ``None``.
    ``twins``: the other names beside it, upper case, to tell ``D_N`` from a mark."""
    if name[-1:] in ("N", "n") and name[:-1].upper() + "P" in twins:
        return None                 # D_N / D_P, TXn / TXp: a differential pair
    return next((how for rx, how in _MARKS if rx.fullmatch(name)), None)


def _pin_reading(name: str, twins: set[str]) -> tuple[str | None, str]:
    """``('low' | 'enable' | None, how)`` for a device's pin name."""
    if re.fullmatch(r"[!/][^/]+", name):
        return "low", f"starts with {name[0]}"
    parts = [p for p in re.split(r"/(?![^{]*\})", name) if p]
    marks = [low_mark(p, twins) for p in parts]
    if parts and all(marks):
        return "low", marks[0]
    if any(marks):
        return None, "only part of the name is marked active low"
    return ("enable" if _ENABLES & {p.upper() for p in parts} else None), ""


# --------------------------------------------------------------------------
# bias
# --------------------------------------------------------------------------

def _bias(sheet: Sheet, net: str, mcu: str) -> dict:
    found: dict[str, list[str]] = {"pull-up": [], "pull-down": []}
    doubt = []
    for ref, pin in sheet.on(net, mcu):
        if series_kind(ref, sheet.components.get(ref) or {}, sheet.pins(ref)) != "resistor":
            continue
        far = sheet.other_net(ref, pin)
        level, why = rail(far, sheet.power)
        said = f"{ref} ({sheet.value(ref)}) to {leaf(far)}"
        if level:
            found["pull-up" if level == "vdd" else "pull-down"].append(said)
        elif why:
            doubt.append(f"{ref} goes to {leaf(far)}, {why}: a pull resistor or not")
    kinds = [k for k, v in found.items() if v]
    if len(kinds) == 2:
        doubt.append(f"pulled up by {', '.join(found['pull-up'])} and down by "
                     f"{', '.join(found['pull-down'])}: a divider, or one of them not fitted")
    if len(kinds) != 1 or doubt:
        return {"bias": None, "evidence": None, "todo": "; ".join(doubt) or None}
    return {"bias": kinds[0], "todo": None, "evidence": (
        f"{kinds[0]} {', '.join(found[kinds[0]])}, so the pin's own is not needed")}


# --------------------------------------------------------------------------
# LEDs and switches
# --------------------------------------------------------------------------

def _is_led(sheet: Sheet, ref: str) -> bool:
    c = sheet.components.get(ref) or {}
    return len(sheet.pins(ref)) == 2 and bool(
        re.search(r"(?:^|[^A-Z])LED(?:[^A-Z]|$)", f"{c.get('part')} {c.get('value')}".upper()))


def _is_switch(sheet: Sheet, ref: str) -> bool:
    c = sheet.components.get(ref) or {}
    return (c.get("lib") or "") == "Switch" or (c.get("part") or "").upper().startswith("SW_") \
        or bool(re.match(r"^SW\d", ref))


def _led(sheet: Sheet, ref: str, pin: str, via: str | None) -> dict:
    """The LED entered at ``pin``: its level, or why none."""
    side = sheet.pin(ref, pin)["name"].upper()
    far = sheet.other_net(ref, pin)
    resistors = [via] if via else []
    if far and sheet.rail(far) is None:
        hop = [(r, p) for r, p in sheet.on(far, ref) if sheet.series(r)]
        if len(hop) == 1 and len(sheet.on(far, ref)) == 1:
            resistors.append(hop[0][0])
            far = sheet.other_net(*hop[0])
    level = {("K", "vdd"): "low", ("A", "gnd"): "high"}.get((side[:1], sheet.rail(far)))
    out = {"kind": "led", "ref": ref, "resistor": resistors[0] if resistors else None,
           "level": level}
    if level is None or not resistors:
        return {**out, "level": None, "why": (
            f"LED {ref} has no series resistor" if level else
            f"LED {ref} is on the net by its {side or 'unnamed'} pin and its far side is on "
            f"{leaf(far) or 'nothing'}: which level lights it is not read")}
    return {**out, "why": (f"LED {ref} ({sheet.value(ref)}) lights when the line is {level}: "
                           f"{'cathode' if side[:1] == 'K' else 'anode'} side here through "
                           f"{resistors[0]}, other side on {leaf(far)}")}


def _switch(sheet: Sheet, ref: str, here: str) -> dict:
    far = {n for n in sheet.net_of.get(ref, {}).values()
           if n != here and not n.startswith("unconnected-(")}
    rails = {sheet.rail(n) for n in far}
    out = {"kind": "key", "ref": ref, "level": None}
    if len(far) != 1 or None in rails:
        return {**out, "why": f"switch {ref} does not go straight to one supply or ground net"}
    level = "low" if rails == {"gnd"} else "high"
    return {**out, "level": level, "why": (
        f"switch {ref} ties the line to {leaf(next(iter(far)))} when it closes")}


def _neutral(sheet: Sheet, ref: str, pin: str) -> bool:
    """A part on the net that neither drives nor reads it."""
    if re.match(r"^(?:C|TP)\d", ref):
        return True
    text = f"{sheet.lib_id(ref)} {sheet.value(ref)}".upper()
    if re.match(r"^D\d", ref) and re.search(r"ESD|TVS|ZENER", text):
        return True
    return sheet.series(ref) and sheet.rail(sheet.other_net(ref, pin)) is not None


def _use(sheet: Sheet, net: str, mcu: str) -> dict | None:
    """The LED or switch this line is for, when it is for nothing else."""
    hits, other = [], []
    for ref, pin in sheet.on(net, mcu):
        if _is_led(sheet, ref):
            hits.append(_led(sheet, ref, pin, None))
        elif _is_switch(sheet, ref):
            hits.append(_switch(sheet, ref, net))
        elif not _neutral(sheet, ref, pin):
            far = sheet.other_net(ref, pin) if sheet.series(ref) else None
            past = sheet.on(far, ref) if far else []
            if len(past) == 1 and _is_led(sheet, past[0][0]):
                hits.append(_led(sheet, *past[0], ref))
            elif len(past) == 1 and _is_switch(sheet, past[0][0]):
                hits.append(_switch(sheet, past[0][0], far))
            else:
                other.append(ref)
    if not hits or other:
        return None            # a status line another part drives, with an LED on it
    if len(hits) > 1:
        return {"kind": None, "ref": None, "level": None, "why": (
            f"{len(hits)} LEDs or switches are on this line "
            f"({', '.join(h['ref'] for h in hits)}): {'; '.join(h['why'] for h in hits)}")}
    return hits[0]


# --------------------------------------------------------------------------
# the line
# --------------------------------------------------------------------------

def _named_levels(sheet: Sheet, net: str, mcu: str) -> tuple[list, list, list]:
    """``(low, high, notes)``: what the net's name and the pins on it say."""
    low, high, notes = [], [], []
    if not net.startswith(_AUTO) and (mark := low_mark(leaf(net), sheet.leaves)):
        low.append(f"net name {leaf(net)} {mark}")
    for ref, pin, via in sheet.reach(net, mcu):
        if is_passive(ref) and not sheet.connector(ref):
            continue
        name = sheet.pin(ref, pin)["name"]
        level, how = _pin_reading(name, {p["name"].upper() for p in sheet.pins(ref)})
        where = f"{ref}.{pin} is named {name}" + (f" (through {via})" if via else "")
        if sheet.connector(ref):
            if level == "low":
                notes.append(f"{where}, but a connector's label does not decide it")
        elif level == "low":
            low.append(f"{where}, which {how}")
        elif level == "enable":
            high.append(f"{where}, not marked, which usually means active high")
        elif how:
            notes.append(f"{where}: {how}")
    return low, high, notes


def _key_bias(use: dict, bias: dict) -> str | None:
    """What is wrong with a key's pull resistor, or ``None``."""
    want = "pull-up" if use["level"] == "low" else "pull-down"
    if bias["todo"] or bias["bias"] == want:
        return None
    if bias["bias"] is None:
        flag = "GPIO_PULL_UP" if want == "pull-up" else "GPIO_PULL_DOWN"
        return (f"no {want} resistor on the net, so the line floats while {use['ref']} is open: "
                f"({flag} | {FLAGS[use['level']]}) if this pin has a {want} of its own, or a "
                f"resistor is missing")
    return f"{bias['evidence'].split(',')[0]} holds the line at the level {use['ref']} closes to"


def gpio_line(sheet: Sheet, mcu: str, net: str) -> dict:
    """``{level, evidence, use, bias, todo}`` of the GPIO line on ``net`` of the
    MCU ``mcu``: ``level`` is ``'low'`` | ``'high'`` | ``None``, ``evidence`` the
    sentences behind each fact, ``todo`` what the sheet does not decide."""
    low, high, notes = _named_levels(sheet, net, mcu)
    use, bias = _use(sheet, net, mcu), _bias(sheet, net, mcu)
    firm = bool(low)
    if use and use["level"]:
        (low if use["level"] == "low" else high).append(use["why"])
        firm = True
    evidence, todo = [], []
    level = None
    if low and high:
        todo.append(f"active level: {FLAGS['low']} by one reading ({'; '.join(low)}), "
                    f"{FLAGS['high']} by another ({'; '.join(high)})")
    elif firm:
        level = "low" if low else "high"
        evidence.append(f"active {level}: {'; '.join(low or high)}")
    else:
        todo.append(f"active level: {FLAGS['low']} or {FLAGS['high']}, nothing on the net is "
                    f"marked" + "".join(f"; {n}" for n in (*high, *notes)))
    if bias["evidence"]:
        evidence.append(bias["evidence"])
    if bias["todo"]:
        todo.append(f"bias: {bias['todo']}")
    if use and use["level"] is None:
        todo.append(use["why"])
    elif use and use["kind"] == "key" and (wrong := _key_bias(use, bias)):
        todo.append(f"bias: {wrong}")
    if bias["bias"] is None and not bias["todo"]:
        todo += [f"bias: {r}.{p} is an open-collector output and no pull resistor is on the net: "
                 f"GPIO_PULL_UP if this pin has a pull-up of its own, or a resistor is missing"
                 for r, p in sheet.on(net, mcu)
                 if sheet.device(r) and sheet.pin(r, p)["type"] == "open_collector"][:1]
    return {"level": level, "evidence": evidence, "bias": bias["bias"], "todo": todo,
            "use": {"kind": use["kind"], "ref": use["ref"]} if use and use["level"] else None}


def settled(line: dict | None) -> bool:
    """Is everything a ``gpios`` cell needs read off the sheet?"""
    return bool(line) and line["level"] is not None and not line["todo"]


def cell_level(line: dict | None) -> str:
    """The flags word of a ``gpios`` cell; ``FLAGS`` where the sheet leaves it open."""
    return FLAGS[line["level"]] if line and settled(line) else "FLAGS"


def told(line: dict) -> str:
    """What the sheet says about the line, in one sentence list."""
    return "; ".join([*line["evidence"], *(f"TODO: {t}" for t in line["todo"])])
