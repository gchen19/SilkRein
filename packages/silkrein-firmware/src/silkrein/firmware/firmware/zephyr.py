"""SR-2585 — a Zephyr board DTS / pinctrl SKELETON from one MCU's pin table.

Two targets here: Nordic nRF (``NRF_PSEL(<FUNC>, <port>, <pin>)`` groups under
``&pinctrl``) and STM32 (references to the SoC's predefined pinctrl nodes,
``usart1_tx_pa9``). RP2040 and ESP32 / S3 / C3 (#465) are
:mod:`zephyr_flat`. The rule the whole module is built on:

    a line of real devicetree is emitted only when every part of it is read
    off the schematic; everything else is a ``TODO`` comment that states the
    facts and says what is missing. Nothing is guessed.

What the schematic can say, and where it says it:

* **port and pin number** — the symbol's pin NAME (``P0.06``, ``PA9``).
* **peripheral, instance and signal** — the NET name, when it spells them
  (``USART1_TX``, ``I2C0_SDA``, ``SPI1_MOSI``). ``SDA`` alone names the signal
  but not the instance, so it stays a TODO: on an nRF the instance is the
  firmware's choice, on an STM32 it is fixed by the alternate function.
* **UART direction** — NOT the net name alone. ``UART1_TX`` is somebody's TX;
  whose is read from a device's pin name at the other end of the net (a peer
  pin named ``RXD`` makes this end the transmitter), through one series
  resistor or ferrite bead if the net ends on one (SR-2597). A bus transceiver
  is the exception: its ``RXD`` makes this end the receiver (#1367). No such peer, a
  connector's label, or a peer that contradicts the net name: no direction
  (:mod:`uart_direction`).

What the schematic alone cannot say is whether the SoC can put that signal on
that pin. Since SR-2597 that is asked of the MCU's pin-function table
(:mod:`zephyr_derive`, the ``check_pinmux`` code path) whenever there is one,
and it also supplies the instance a net name leaves out: ``BQ25622_I2C_SCL``
on a pin whose only I2C SCL function is ``I2C1_SCL`` is ``i2c1``. This module
keeps the readers and SR-2585's table-less resolver; the files are written by
:mod:`zephyr_board`.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments
from silkrein.firmware.firmware.shared_pads import unshared
from silkrein.firmware.firmware.uart_direction import OPPOSITE, label_warning, read_direction

__all__ = ["ZEPHYR_FAMILIES", "gpio_of", "net_signal", "zephyr_skeleton"]

#: Families with a writer. Within ``rp2`` and ``esp32`` coverage is per part
#: (RP2350, ESP32-C6 are not covered): :func:`zephyr_flat.refusal`.
ZEPHYR_FAMILIES = frozenset({"nrf", "stm32", "rp2", "esp32"})

_NRF_PIN = re.compile(r"P([0-9])\.(\d{2})")
_STM_PIN = re.compile(r"P([A-K])(\d{1,2})(?![A-Z0-9])")

_KIND_TOKEN = re.compile(r"(LPUART|USART|UART|I2C|TWI|SPI)(\d+)?")
_KIND = {"LPUART": "uart", "USART": "uart", "UART": "uart",
         "I2C": "i2c", "TWI": "i2c", "SPI": "spi"}
_SIGNALS = {
    "uart": {"TX": "tx", "TXD": "tx", "RX": "rx", "RXD": "rx",
             "RTS": "rts", "CTS": "cts"},
    "i2c": {"SDA": "sda", "SCL": "scl"},
    "spi": {"SCK": "sck", "SCLK": "sck", "CLK": "sck", "MOSI": "mosi",
            "MISO": "miso", "COPI": "mosi", "CIPO": "miso"},
}
# Signals a bare net name (no peripheral word) still names without doubt.
_BARE = {"SDA": ("i2c", "sda"), "SCL": ("i2c", "scl"),
         "MOSI": ("spi", "mosi"), "MISO": ("spi", "miso"),
         "COPI": ("spi", "mosi"), "CIPO": ("spi", "miso")}
_SPI_CS = {"CS", "CSN", "NCS", "NSS", "SS", "SSEL"}
_ORDER = ("tx", "rx", "rts", "cts", "scl", "sda", "sck", "mosi", "miso")
_NRF_FUNC = {"tx": "UART_TX", "rx": "UART_RX", "rts": "UART_RTS",
             "cts": "UART_CTS", "sda": "TWIM_SDA", "scl": "TWIM_SCL",
             "sck": "SPIM_SCK", "mosi": "SPIM_MOSI", "miso": "SPIM_MISO"}


def gpio_of(family: str, pin_name: str) -> tuple[str, int] | None:
    """``('nrf', 'NFC1/P0.09') → ('0', 9)``; ``('stm32', 'PA9') → ('a', 9)``;
    ``None`` for a pin whose name carries no port/pin (supplies, SWDIO, ANT)."""
    for seg in normalize_pin_segments(pin_name):
        m = _NRF_PIN.fullmatch(seg) if family == "nrf" else _STM_PIN.match(seg)
        if m:
            return m.group(1).lower(), int(m.group(2))
    return None


def net_signal(net: str | None) -> dict | None:
    """What a net NAME says about the peripheral signal on it.

    ``{kind, word, instance, signal}`` — ``instance`` and ``signal`` are
    ``None`` where the name does not give them, with ``why`` saying so.
    ``None`` when the name mentions no peripheral at all. The hierarchical
    sheet path is ignored; only the leaf name is read.
    """
    if not net or net.startswith(("unconnected-(", "Net-(")):
        return None
    tokens = [t for t in re.split(r"[^A-Z0-9]+", net.rsplit("/", 1)[-1].upper()) if t]
    if not tokens:
        return None
    last = tokens[-1]
    kinds = [m for m in (_KIND_TOKEN.fullmatch(t) for t in tokens) if m]
    if not kinds:
        if last in _BARE:
            kind, sig = _BARE[last]
            return {"kind": kind, "word": kind.upper(), "instance": None,
                    "signal": sig}
        return None
    if len({m.group(0) for m in kinds}) > 1:
        return {"kind": None, "word": None, "instance": None, "signal": None,
                "why": f"net name names more than one peripheral "
                       f"({', '.join(m.group(0) for m in kinds)})"}
    word, inst = kinds[-1].group(1), kinds[-1].group(2)
    kind = _KIND[word]
    out = {"kind": kind, "word": word,
           "instance": int(inst) if inst is not None else None,
           "signal": _SIGNALS[kind].get(last)}
    if out["signal"] is None:
        if kind == "spi" and last in _SPI_CS:
            out["why"] = ("SPI chip select is a GPIO (cs-gpios) in Zephyr, "
                          "not a pinctrl signal")
        else:
            out["why"] = (f"net name says {word} but {last!r} is not a signal "
                          f"this tool can read without guessing")
    return out


def _c(text: str) -> str:
    """Make ``text`` safe inside a C block comment."""
    return str(text).replace("*/", "* /").replace("/*", "/ *")


_NO_SIGNAL = "net name names no peripheral signal"
_NO_DIRECTION = "UART direction unknown"
_FACTS = ("pin", "name", "net", "peers", "gpio")


def _both_readings(family: str, named: str, gpio: tuple[str, int]) -> str:
    """The two pinctrl entries a UART net of unknown direction can mean."""
    ours, theirs = (
        f"NRF_PSEL({_NRF_FUNC[s]}, {gpio[0]}, {gpio[1]})" if family == "nrf" else s.upper()
        for s in (named, OPPOSITE[named]))
    return (f"{ours} if the net is named from this MCU's side, {theirs} if from "
            f"the far end's")


def _resolve(family: str, mcu: dict, pin_map: dict) -> tuple[list, list]:
    """Split the MCU's signal pins into ``derived`` (every field read off the
    schematic) and ``todo`` (the facts, and the one that is missing)."""
    parts, series = pin_map.get("parts", {}), pin_map.get("series")
    other_mcus = set(pin_map.get("mcu_refs", ())) - {mcu["ref"]}
    derived, todo = [], []
    for row in mcu["pins"]:
        if row["kind"] != "signal" or row["status"] in ("unconnected", "no_connect"):
            continue
        gpio, shared = gpio_of(family, row["name"]), unshared(family, row["name"])
        base = {"pin": row["pin"], "name": row["name"], "net": row["net"],
                "peers": row["peers"], "gpio": gpio}
        if gpio is None:
            continue          # SWDIO, ANT, XC1 ...: fixed-function, no pinctrl
        if shared:            # #505: no table says which pad carries the net
            todo.append({**base, **shared})
            continue
        sig = net_signal(row["net"])
        if sig is None:
            todo.append({**base, "reason": _NO_SIGNAL})
            continue
        if sig["signal"] is None:
            todo.append({**base, "reason": sig["why"]})
            continue
        signal, basis = sig["signal"], f"net name {row['net']!r}"
        if sig["kind"] == "uart":
            way = read_direction(signal, row["peers"], parts, series)
            if way["signal"] is None:
                todo.append({**base, "reason": (
                    f"{_NO_DIRECTION}: the net is called {signal.upper()} "
                    f"but not whose; {way['why']}; "
                    + _both_readings(family, signal, gpio)),
                    **({"warning": label_warning(
                        row, signal, way["label"], "the pin can carry either"
                        if family == "nrf" else "what the pin can carry is not known "
                        "(no pin-function table)")} if "label" in way else {})})
                continue
            basis += f"; direction from the far end ({way['evidence']})"
        shared = sorted({p.rpartition(".")[0] for p in row["peers"]} & other_mcus)
        if family == "nrf" and sig["kind"] in ("i2c", "spi") and shared:
            todo.append({**base, "reason": (
                f"{sig['word']} bus is shared with another MCU ({', '.join(shared)}): "
                f"controller or target (TWIM/TWIS, SPIM/SPIS) is not in the schematic")})
            continue
        if sig["instance"] is None:
            hint = (f"NRF_PSEL({_NRF_FUNC[signal]}, {gpio[0]}, {gpio[1]}) once you pick it"
                    if family == "nrf" else
                    "on STM32 it follows from the pin's alternate function, and "
                    "this symbol lists none — pass pin_data (the sources "
                    "check_pinmux reads)")
            todo.append({**base, "reason": (
                f"{sig['word']} {signal.upper()}, but the net name does not number "
                f"the instance; {hint}")})
            continue
        if family == "stm32" and sig["word"] == "UART":
            n = sig["instance"]
            todo.append({**base, "reason": (
                f"net says UART{n}; STM32 has both USARTn and UARTn peripherals — "
                f"usart{n}_{signal}_p{gpio[0]}{gpio[1]} or "
                f"uart{n}_{signal}_p{gpio[0]}{gpio[1]}")})
            continue
        word = "uart" if family == "nrf" and sig["kind"] == "uart" else (
            sig["word"].lower() if sig["kind"] == "uart" else sig["kind"])
        derived.append({**base, "peripheral": f"{word}{sig['instance']}",
                        "signal": signal, "basis": basis})
    # Two pins claiming one signal of one peripheral: neither is derivable.
    claims: dict[tuple, list] = {}
    for d in derived:
        claims.setdefault((d["peripheral"], d["signal"]), []).append(d)
    for (periph, signal), ds in claims.items():
        if len(ds) > 1:
            for d in ds:
                derived.remove(d)
                todo.append({k: d[k] for k in _FACTS} | {"reason": (
                    f"{periph} {signal.upper()} is claimed by "
                    f"{len(ds)} pins ({', '.join(x['name'] for x in ds)})")})
    key = {r["pin"]: i for i, r in enumerate(mcu["pins"])}
    todo.sort(key=lambda t: key[t["pin"]])
    return derived, todo


def _gpio_spec(gpio: tuple[str, int] | None, flags: str = "FLAGS") -> str:
    if gpio is None:             # a shared pin whose pad is not derived (#505)
        return "<no GPIO spec: shared pin, pad not derived>"
    return f"<&gpio{gpio[0]} {gpio[1]} {flags}>"


def zephyr_skeleton(mcu: dict, pin_map: dict, board: str, table=None,
                    tree=None, placeholders: bool = False) -> dict:
    """One MCU entry of :func:`pin_map.build_pin_map` → the board skeleton:
    ``{ref, value, family, board, file, dts, files, derived, todo, soc, ...}``.

    ``table`` is the MCU's :class:`pin_functions.PinFunctionTable` (SR-2597):
    with one, which function a pin carries is ``check_pinmux``'s verdict, so
    the two tools cannot disagree. Without one this is SR-2585's reading — the
    net name has to spell the instance. ``tree`` is a
    :class:`zephyr_vendor.ZephyrTree` to read the vendor's spellings from.
    """
    from silkrein.firmware.firmware.zephyr_flat import COVERED, refusal
    refused = refusal(mcu)
    if refused is not None:
        msg = (f"{mcu['ref']} ({mcu['value']}) is family {mcu['family']!r}; the Zephyr "
               f"skeleton covers {COVERED} only"
               + "".join(f"; missing: {m}" for m in refused.get("missing", ())))
        raise ValueError(msg)
    from silkrein.firmware.firmware import zephyr_board, zephyr_derive
    d = zephyr_derive.derive(mcu, pin_map, table, tree)
    return {**zephyr_board.board_skeleton(mcu, board, d, placeholders),
            "warnings": d["warnings"]}
