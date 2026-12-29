"""#465 — one MCU's signal pins, grouped by peripheral, for the plain-C and
Linux-devicetree outputs of ``export_pin_map``.

Both writers (:mod:`pin_map_c`, :mod:`pin_map_dts`) read this one grouping,
so a pin cannot sit on ``i2c1`` in the header and on another bus in the
overlay. Which peripheral a pin carries is decided the way the Zephyr
skeleton decides it, and by the same code:

* nRF / STM32 / RP2040 / ESP32, S3, C3 — :func:`zephyr_derive.derive`, so a pin is ``derived`` here
  exactly when it is a ``derived`` line of the Zephyr skeleton (``basis``
  quoted from there);
* any other part with a pin-function table (``pin_data``) —
  :func:`pinmux.check_mcu`'s ``resolved`` function, the ``check_pinmux``
  verdict;
* otherwise the NET NAME alone (:func:`zephyr.net_signal`): a pin is
  ``named`` — kind (and instance, when the name numbers it) as the name says
  it, not checked against what the pin can do;
* a net that names no peripheral is a plain ``gpio`` line.

Port and pin number come from the symbol's pin NAME (:func:`gpio_coords`);
a family whose spelling is not read gets none, and the row says so. A pin
bonded to several pads (``PA9/PA11``) gets the pad of the function it was
derived to, or none and a ``pad_todo`` naming every candidate (#505,
:mod:`shared_pads`).
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware.shared_pads import coords
from silkrein.firmware.firmware.zephyr_flat import FAMILIES as _FLAT
from silkrein.firmware.firmware.zephyr_flat import gpio_number, refusal

__all__ = ["gpio_coords", "gpio_rows", "group_pins", "leaf", "net_stem", "pin_groups"]

_LETTER = re.compile(r"P([A-K])(\d{1,2})(?![A-Z0-9])")    # PA9, PB05 (SAM)
_DOTTED = re.compile(r"P(\d)\.(\d{1,2})")                  # P0.06, P1.0
_NUMBERED = re.compile(r"(?:GPIO|IO)(\d{1,2})(?![0-9])")   # GPIO12, IO4
# GPIO26_ADC0: KiCad's Raspberry Pi Pico symbols, and RP2040 symbols drawn alike
_NUMBERED_ADC = re.compile(r"GPIO(\d{1,2})(?:_ADC\d)?")
_PIC = re.compile(r"R([A-K])(\d{1,2})(?![0-9])")           # RA0, RB15
_LETTER_FAMILIES = frozenset({"stm32", "gd32", "ch32", "avr", "sam", "efm32"})


def gpio_coords(family: str, pin_name: str) -> dict | None:
    """Where a pin sits in the GPIO space, read from its symbol pin name.

    ``{port, port_index, pin, number, spelling}``: ``port`` is the letter
    (``'A'``) or digit (``'0'``) the name gives, ``None`` for a flat GPIO
    numbering (RP2040, ESP32); ``number`` is the flat line number where the
    family defines one (Nordic ``32*port+pin``, ``GPIOn``), else ``None``.
    ``None`` when the name carries no port/pin (NRST, SWCLK on a non-GPIO
    pin, ANT).
    """
    if family in ("nrf", "stm32"):
        return _zephyr_coords(family, pin_name)
    from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments
    spellings = _spellings(family)
    for seg in normalize_pin_segments(pin_name):
        for rx, spelling in spellings:
            m = rx.fullmatch(seg)
            if m is None:
                continue
            if spelling == "GPIOn":
                n = int(m.group(1))
                return {"port": None, "port_index": None, "pin": n, "number": n,
                        "spelling": spelling}
            port = m.group(1)
            return {"port": port, "port_index": int(port) if port.isdigit()
                    else ord(port) - ord("A"), "pin": int(m.group(2)),
                    "number": None, "spelling": spelling}
    return None


def _zephyr_coords(family: str, pin_name: str) -> dict | None:
    """nRF / STM32: :func:`zephyr.gpio_of`, so the header, the overlay and
    the Zephyr skeleton read a pin name the same way."""
    g = Z.gpio_of(family, pin_name)
    if g is None:
        return None
    if family == "nrf":
        port = int(g[0])
        return {"port": g[0], "port_index": port, "pin": g[1],
                "number": 32 * port + g[1], "spelling": "Pn.nn"}
    return {"port": g[0].upper(), "port_index": ord(g[0]) - ord("a"),
            "pin": g[1], "number": None, "spelling": "P<port><pin>"}


def _spellings(family: str) -> list[tuple[re.Pattern, str]]:
    """The pin-name spellings tried for ``family``, in order."""
    if family == "rp2":
        return [(_NUMBERED, "GPIOn"), (_NUMBERED_ADC, "GPIOn")]
    if family == "esp32":
        return [(_NUMBERED, "GPIOn")]
    if family in _LETTER_FAMILIES:
        return [(_LETTER, "P<port><pin>")]
    out = [(_NUMBERED, "GPIOn"), (_LETTER, "P<port><pin>"), (_DOTTED, "Pn.n")]
    if family == "pic":
        out.append((_PIC, "R<port><pin>"))
    if family == "other":        # a Pico is known by its MCU_ library only
        out.append((_NUMBERED_ADC, "GPIOn"))
    return out


def leaf(net: str | None) -> str:
    """The net's own name, without the hierarchical sheet path."""
    return (net or "").rsplit("/", 1)[-1]


def _is_named(net: str | None) -> bool:
    return bool(net) and not net.startswith(("unconnected-(", "Net-("))


def _derived_rows(mcu: dict, pin_map: dict, table, tree) -> tuple[dict[str, dict], list[str]]:
    """``({pin: {peripheral, signal, basis, how}}, warnings)`` for the pins the
    family's own oracle settles."""
    out: dict[str, dict] = {}
    if mcu["family"] in Z.ZEPHYR_FAMILIES and refusal(mcu) is None:
        from silkrein.firmware.firmware.zephyr_derive import derive
        d = derive(mcu, pin_map, table, tree)
        for row in d["derived"]:
            word = re.sub(r"\d+$", "", row["peripheral"]).upper()
            kind = row.get("kind") or Z._KIND.get(word) or "other"
            out[row["pin"]] = {"peripheral": row["peripheral"], "kind": kind,
                               "signal": row["signal"], "basis": row["basis"],
                               "how": "derived", "pad": _pad(mcu["family"], row["gpio"])}
        for row in d["todo"]:
            out.setdefault(row["pin"], {"todo": row["reason"]})
        return out, d["warnings"]
    if table is None:
        return out, []
    from silkrein.firmware.firmware.pinmux import check_mcu
    check = check_mcu(mcu, pin_map, table)
    for row in check["pins"]:
        sig = Z.net_signal(row.get("resolved")) if row["status"] == "ok" else None
        if sig and sig.get("signal") and sig.get("instance") is not None:
            out[row["pin"]] = {
                "peripheral": f"{sig['word'].lower()}{sig['instance']}",
                "kind": sig["kind"], "signal": sig["signal"], "how": "derived",
                "basis": f"{row.get('basis')}; check_pinmux resolved {row['resolved']}",
                "pad": coords(mcu["family"], row["name"], row["resolved"])[0]}
    return out, check["warnings"]


def _pad(family: str, gpio: tuple[str, int] | None) -> str | None:
    """The pad a derived Zephyr row settled on, spelled as in a pin name."""
    if gpio is None:
        return None
    if family in _FLAT:
        return f"GPIO{32 * int(gpio[0]) + gpio[1]}"
    return f"P{gpio[0]}.{gpio[1]:02d}" if family == "nrf" else f"P{gpio[0].upper()}{gpio[1]}"


def _numbered(mcu: dict, name: str) -> str:
    """An RP2040 / ESP32 pin name as ``GPIOn``: ``GP4``, ``SENSOR_VP`` and
    ``MTDI`` name a GPIO by the part's own pad list."""
    if mcu["family"] not in _FLAT or refusal(mcu) is not None:
        return name
    n = gpio_number(mcu, name)
    return name if n is None else f"GPIO{n}"


def _row_gpio(family: str, name: str, hit: dict) -> tuple[dict | None, str | None]:
    """``(gpio_coords, pad_todo)`` for one pin: a shared pin is written only
    at the pad its derived function names (#505)."""
    pad, unshared = coords(family, name)
    if unshared and hit.get("pad"):
        pad, unshared = hit["pad"], None
    if unshared:
        return None, unshared
    return gpio_coords(family, pad if pad and pad != name else name), None


_SIG_TOKENS = frozenset({
    "SCL", "SDA", "SCK", "SCLK", "CLK", "MOSI", "MISO", "COPI", "CIPO", "CS", "CSN",
    "NCS", "NSS", "SS", "SSEL", "DATA", "DIN", "DOUT", "SDI", "SDO", "SI", "SO",
    "TX", "RX", "TXD", "RXD", "RTS", "CTS"})


def net_stem(leaf_name: str) -> str:
    """The bus part of a net name: ``DISPLAY_SPI_CS`` → ``DISPLAY_SPI``."""
    toks = [t for t in re.split(r"[^A-Z0-9]+", leaf_name.upper()) if t]
    while toks and toks[-1] in _SIG_TOKENS:
        toks.pop()
    return "_".join(toks)


def _join_by_stem(groups: dict) -> None:
    """A row whose net names the kind but not the instance (``DISPLAY_SPI_CS``)
    joins the one instance group of that kind whose nets share its stem
    (``DISPLAY_SPI_CLK`` on ``spi2``). Two such groups: it stays put."""
    for kind in ("uart", "i2c", "spi"):
        if kind not in groups:
            continue
        for row in list(groups[kind]):
            stem = net_stem(row["leaf"])
            homes = sorted({k for k, rows in groups.items()
                            if k != kind and stem and re.fullmatch(r"[a-z]+\d+", k)
                            and any(r["kind"] == kind and net_stem(r["leaf"]) == stem
                                    for r in rows)})
            if len(homes) != 1:
                continue
            row["basis"] += (f"; joins {homes[0]} by the net stem {stem!r} it "
                             f"shares with that bus's other pins")
            groups[kind].remove(row)
            groups[homes[0]].append(row)
        if not groups[kind]:
            del groups[kind]


def group_pins(mcu: dict, pin_map: dict, table=None, tree=None) -> dict:
    """``{groups, unnamed, unconnected, warnings}`` for one MCU of ``build_pin_map``.

    ``groups``: ordered ``{key: [row, ...]}``; ``key`` is a peripheral
    (``i2c1``), a kind whose instance is unknown (``spi``), or ``gpio``.
    Each row: ``pin, name, net, leaf, peers, gpio`` (:func:`gpio_coords`),
    ``kind`` (uart | i2c | spi | gpio), ``signal`` (``scl``, ``cs``, ...,
    ``None`` for a plain line), ``how`` (derived | named | gpio), ``basis``
    and, where the oracle declined, ``todo``.
    ``unnamed``: signal pins on an auto-named ``Net-(…)`` net, with their ``gpio``
    (no define is written for them). ``unconnected``: pin names left open or NC-flagged.
    """
    derived, warnings = _derived_rows(mcu, pin_map, table, tree)
    groups: dict[str, list] = {}
    unnamed, unconnected = [], []
    for row in mcu["pins"]:
        if row["kind"] != "signal":
            continue
        if row["status"] in ("unconnected", "no_connect"):
            unconnected.append(row["name"])
            continue
        hit = derived.get(row["pin"], {})
        gpio, pad_todo = _row_gpio(mcu["family"], _numbered(mcu, row["name"]), hit)
        if not _is_named(row["net"]):
            unnamed.append({"pin": row["pin"], "name": row["name"], "net": row["net"],
                            "gpio": gpio, **({"todo": hit["todo"]} if "todo" in hit else {})})
            continue
        base = {"pin": row["pin"], "name": row["name"], "net": row["net"],
                "leaf": leaf(row["net"]), "peers": row["peers"], "gpio": gpio,
                **({"pad_todo": pad_todo} if pad_todo else {})}
        sig = Z.net_signal(row["net"])
        if "peripheral" in hit:
            key = hit["peripheral"]
            entry = {**base, "kind": hit["kind"], "signal": hit["signal"],
                     "how": "derived", "basis": hit["basis"]}
        elif sig is not None and sig.get("kind"):
            signal = sig["signal"]
            if signal is None and sig["kind"] == "spi" and "chip select" in sig.get("why", ""):
                signal = "cs"
            word = sig["word"].lower() if sig["kind"] == "uart" else sig["kind"]
            key = f"{word}{sig['instance']}" if sig["instance"] is not None else sig["kind"]
            entry = {**base, "kind": sig["kind"], "signal": signal, "how": "named",
                     "basis": f"net name {base['leaf']!r}; not checked against "
                              f"the pin's functions"}
        else:
            key = "gpio"
            entry = {**base, "kind": "gpio", "signal": None, "how": "gpio",
                     "basis": f"net name {base['leaf']!r} names no peripheral"}
        if "todo" in hit:
            entry["todo"] = hit["todo"]
        groups.setdefault(key, []).append(entry)
    _join_by_stem(groups)
    order = sorted(groups, key=lambda k: (k == "gpio", k))
    return {"groups": {k: groups[k] for k in order}, "unnamed": unnamed,
            "unconnected": unconnected, "warnings": warnings}


def gpio_rows(g: dict) -> list[dict]:
    """The plain GPIO lines of a :func:`group_pins` entry, auto-named nets too:
    the same pins the Zephyr skeleton reads flags for (:func:`sheet_facts.is_plain_line`)."""
    from silkrein.firmware.firmware.sheet_facts import is_plain_line
    return [r for r in (*g["groups"].get("gpio", ()), *g["unnamed"])
            if r["gpio"] is not None and is_plain_line(r["net"], r.get("todo"))]


def pin_groups(sch, pin_map: dict, pin_data: dict, zephyr_base=None) -> list[dict]:
    """:func:`group_pins` for every MCU of ``pin_map``, each with the
    pin-function table it was read against (``table_source``) or why none
    was found (``table_missing``)."""
    from silkrein.firmware.firmware.pinmux import _source_for
    from silkrein.firmware.firmware.zephyr_vendor import find_tree
    try:
        tree = find_tree(zephyr_base)
    except ValueError:
        tree = None
    out = []
    for mcu in pin_map["mcus"]:
        table, why = _source_for(mcu, sch, pin_data, {}, None, None)
        g = group_pins(mcu, pin_map, table, tree)
        g.update(ref=mcu["ref"], value=mcu["value"], family=mcu["family"],
                 lib_id=mcu["lib_id"])
        if table is not None:
            g["table_source"] = table.kind
        else:
            g["table_missing"] = why
        out.append(g)
    return out
