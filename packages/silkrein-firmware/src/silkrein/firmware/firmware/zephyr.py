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
* **UART direction** — NOT the net name. ``UART1_TX`` is somebody's TX; whose
  is read from the pin name at the other end of the net (a peer pin named
  ``RXD`` makes this end the transmitter), through one series resistor or
  ferrite bead if the net ends on one (SR-2597). No such peer, no direction.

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
_OPPOSITE = {"tx": "rx", "rx": "tx", "rts": "cts", "cts": "rts"}
_PEER_UART = re.compile(r"U?\d?(TX|RX|RTS|CTS)D?\d*")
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


def _uart_names(pin_name: str) -> list[str]:
    return [m.group(1).lower()
            for seg in normalize_pin_segments(pin_name)
            for m in (_PEER_UART.fullmatch(tok) for tok in re.split(r"[^A-Z0-9]+", seg))
            if m]


def _peer_uart_signal(peers: list[str], parts: dict,
                      series: dict | None = None) -> tuple[set, list[str]]:
    """UART signal names carried by the PEER pins of a net, and the evidence.

    A pin on the net itself is read first. Only when none of them says TX or
    RX is the net followed through ONE series resistor / ferrite bead
    (``series``, :mod:`series_walk`) to the pins on its other side (SR-2597).
    """
    seen, evidence = set(), []
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        name = (parts.get(ref, {}).get("pins") or {}).get(num, "")
        for sig in _uart_names(name):
            seen.add(sig)
            evidence.append(f"{peer} is named {name}")
    if seen or not series:
        return seen, evidence
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        hop = (series.get(ref) or {}).get("through", {}).get(num)
        for far in (hop or {}).get("pins", ()):
            for sig in _uart_names(far["name"]):
                seen.add(sig)
                evidence.append(f"{far['pin']} is named {far['name']}, through "
                                f"{series[ref]['kind']} {ref} ({series[ref]['value']})")
    return seen, evidence


def far_note(peers: list[str], series: dict | None) -> str:
    """What a walk through the net's series parts reached, for a TODO that
    could not read a direction: ``'; past R34 (22) the net reaches J8.5
    (Pin_5)'`` — or ``''`` when there is nothing to walk."""
    notes = []
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        hop = ((series or {}).get(ref) or {}).get("through", {}).get(num)
        if hop is None:
            continue
        far = ", ".join(f"{f['pin']} ({f['name'] or 'unnamed'})" for f in hop["pins"])
        notes.append(f"past {ref} ({series[ref]['value']}) the net reaches "
                     f"{far or 'nothing'}")
    return "".join(f"; {n}" for n in notes)


def _c(text: str) -> str:
    """Make ``text`` safe inside a C block comment."""
    return str(text).replace("*/", "* /").replace("/*", "/ *")


_NO_SIGNAL = "net name names no peripheral signal"
_FACTS = ("pin", "name", "net", "peers", "gpio")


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
            seen, evidence = _peer_uart_signal(row["peers"], parts, series)
            if len(seen) != 1 or next(iter(seen)) not in _OPPOSITE:
                said = (f"peers disagree ({'; '.join(evidence)})" if seen else
                        "no pin at the other end is named TX/RX/RTS/CTS"
                        + far_note(row["peers"], series))
                todo.append({**base, "reason": (
                    f"UART direction unknown: the net is called {signal.upper()} "
                    f"but not whose; {said}")})
                continue
            signal = _OPPOSITE[next(iter(seen))]
            basis += f"; direction from the far end ({evidence[0]})"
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


def _gpio_spec(gpio: tuple[str, int] | None) -> str:
    if gpio is None:             # a shared pin whose pad is not derived (#505)
        return "<no GPIO spec: shared pin, pad not derived>"
    return f"<&gpio{gpio[0]} {gpio[1]} FLAGS>"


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
    return zephyr_board.board_skeleton(
        mcu, board, zephyr_derive.derive(mcu, pin_map, table, tree), placeholders)
