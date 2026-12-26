"""#465 — two readings ``check_pinmux`` needs on a chip whose pins can carry
almost anything, and that guard a fixed-function chip as well.

**The unit or channel a net names** (:func:`adc_misfit`, :func:`can_misfit`).
``ADC1_CH1`` on a pad whose input is ``ADC1_CH4`` used to be an analog net like
any other, so the pin was given channel 4. Now the numbers are compared:

* a channel, or a CAN controller, that the pin does not have is a violation;
* a bare converter number (``ADC3``) that does not match is left open: many
  boards number their analog nets that way, and the name does not say which.

``ADC_CS``, ``ADC_DRDY``, ``CAN_STBY`` (:func:`digital_line`) are lines of the
external converter or transceiver. They are no analog input and no CAN signal.

**Which way a data line runs** (:func:`can_far_end`, :func:`spi_far_end`). A
CAN net may be named from the transceiver's side, as a UART net may, so the
pin at the far end decides there too: a transceiver's ``TXD`` is driven by the
controller's TX. ``MOSI`` / ``MISO`` mean the same from both ends, so there a far
end that disagrees (a ``MISO`` net on a flash's ``DI``) is a contradiction and
nothing is picked.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments
from silkrein.firmware.firmware.shared_pads import bare

__all__ = ["adc_demand", "adc_misfit", "can_far_end", "can_misfit", "digital_line",
           "spi_far_end"]

_ADC = re.compile(r"ADC(\d*)")
_CHANNEL = re.compile(r"(?:CH|IN[NP]?)(\d+)")
_FN = re.compile(r"ADC(\d+)_(?:IN[NP]?|CH)(\d+)")
_BARE_FN = re.compile(r"ADC(\d)")            # RP2040: the digit is the input
_CAN_WORD = re.compile(r"(?:FD)?CAN\d*")
_CAN_FN = re.compile(r"(?:(?:FD)?CAN(\d*)|TWAI)_(?:RX|TX)")
#: Words that make an ``ADC`` / ``CAN`` net a control or bus line of an external part.
_DIGITAL = frozenset((
    "CS", "CSN", "NCS", "NSS", "SS", "DRDY", "NDRDY", "RDY", "READY", "INT", "INTN", "NINT",
    "IRQ", "NIRQ", "ALERT", "ALRT", "EOC", "BUSY", "CONV", "CNV", "CONVST", "START", "SYNC", "EN",
    "NEN", "ENABLE", "RST", "RESET", "NRST", "NRESET", "PD", "PDN", "PWDN", "PWRDN", "SHDN",
    "SLEEP", "STB", "STBY", "NSTB", "NSTBY", "STANDBY", "SILENT", "WAKE", "FAULT", "FLT",
    "NFAULT", "ERR", "NERR", "CLK", "SCLK", "SCK", "MCLK", "BCLK", "BCK", "LRCK", "DIN", "DOUT",
    "SDI", "SDO"))


def digital_line(toks: list[str]) -> str | None:
    """``'ADC and DRDY'`` for a net that names an external ADC's or CAN
    transceiver's own digital line, else ``None``. A net that numbers an ADC
    channel, or says TX / RX, is about that signal."""
    word = next((t for t in toks if _ADC.fullmatch(t) or _CAN_WORD.fullmatch(t)), None)
    if word is None:
        return None
    lines = _DIGITAL | {"S", "RS"} if _CAN_WORD.fullmatch(word) else _DIGITAL
    line = next((t for t in toks if t in lines), None)
    if line is None:
        return None
    if any(_CHANNEL.fullmatch(t) for t in toks) or {"TX", "TXD", "RX", "RXD"} & set(toks):
        return None
    return f"{word} and {line}"


# --------------------------------------------------------------------------
# the numbers in the name
# --------------------------------------------------------------------------

def adc_demand(toks: list[str]) -> dict | None:
    """``ADC1_CH4`` → ``{unit: '1', channel: 4, said: 'ADC1 channel 4'}``;
    ``None`` when the name numbers neither."""
    at = next((i for i, t in enumerate(toks) if _ADC.fullmatch(t)), None)
    if at is None:
        return None
    unit = _ADC.fullmatch(toks[at]).group(1) or None
    channel = next((int(m.group(1)) for m in map(_CHANNEL.fullmatch, toks[at + 1:]) if m), None)
    if unit is None and channel is None:
        return None
    return {"unit": unit, "channel": channel,
            "said": toks[at] + ("" if channel is None else f" channel {channel}")}


def _adc_fits(fn: str, demand: dict) -> bool:
    for part in bare(fn).upper().split("/"):
        m = _FN.fullmatch(part)
        if m:                         # ADC12_IN5 is an input of ADC1 and of ADC2
            return ((demand["unit"] is None or bool(set(demand["unit"]) & set(m.group(1))))
                    and demand["channel"] in (None, int(m.group(2))))
        m = _BARE_FN.fullmatch(part)
        if m and demand["channel"] is not None:      # one converter: ADC0 or ADC1
            return (int(demand["unit"] or 0) < 2
                    and demand["channel"] == int(m.group(1)))
        if m:
            return int(demand["unit"]) == int(m.group(1))
    return True                       # an nRF AINn: its number is no ADC channel


def adc_misfit(analog: list[str], demand: dict | None) -> tuple[list[str], str | None, str]:
    """``(inputs that fit, status, sentence)`` for a pin's analog inputs;
    ``status`` is ``None`` when one fits."""
    if demand is None or not analog:
        return analog, None, ""
    fit = [f for f in analog if _adc_fits(f, demand)]
    if fit:
        return fit, None, ""
    has = ", ".join(analog)
    if demand["channel"] is not None or all(_BARE_FN.fullmatch(bare(f)) for f in analog):
        return [], "violation", (
            f"the net asks for {demand['said']}; the pin's analog input is {has}")
    return [], "undetermined", (
        f"the net says {demand['said']} and the pin's analog input is {has}: whether the "
        f"number means the converter or is the board's own count is not in the schematic")


def can_misfit(functions: list[str], instance: int | None) -> str | None:
    """Why none of a pin's CAN functions is controller ``instance``. A chip
    whose one controller has no number is CAN0 or CAN1 to a schematic."""
    if instance is None or not functions:
        return None
    for fn in functions:
        for m in filter(None, map(_CAN_FN.fullmatch, bare(fn).upper().split("/"))):
            if (int(m.group(1)) == instance) if m.group(1) else instance < 2:
                return None
    return f"the net asks for CAN{instance}; the pin has {', '.join(functions)}"


# --------------------------------------------------------------------------
# the far end
# --------------------------------------------------------------------------

_CAN_PIN = {"TXD": "tx", "RXD": "rx"}
#: Names a part has to be a CAN part (by its library or value) to mean this.
_CAN_SHORT = {"TX": "tx", "D": "tx", "DI": "tx", "RX": "rx", "R": "rx", "RO": "rx"}
#: The device's data input is the bus's MOSI, its output MISO.
_SPI_PIN = {**dict.fromkeys(("MOSI", "COPI", "SDI", "SI", "DI", "DIN"), "mosi"),
            **dict.fromkeys(("MISO", "CIPO", "SDO", "SO", "DO", "DOUT"), "miso")}


def _peers(peers: list[str], parts: dict, series: dict | None):
    """``(pin, name, part text, how)`` of every pin on the net, then of the
    pins past one series resistor."""
    for peer in peers:
        ref, _, num = peer.rpartition(".")
        part = parts.get(ref) or {}
        yield peer, (part.get("pins") or {}).get(num, ""), (
            f"{part.get('lib_id') or ''} {part.get('value') or ''}".upper()), ""
        hop = ((series or {}).get(ref) or {}).get("through", {}).get(num) or {}
        for far in hop.get("pins", ()):
            yield far["pin"], far["name"], "", f", through {ref}"


def _words(name: str) -> set[str]:
    return {t for seg in normalize_pin_segments(name)
            for t in re.split(r"[^A-Z0-9]+", seg.upper()) if t}


def _read(peers: list[str], parts: dict, series: dict | None, names) -> tuple[set, str]:
    seen: set[str] = set()
    said = []
    for pin, name, part, how in _peers(peers, parts, series):
        got = {names(part)[w] for w in _words(name) if w in names(part)}
        if len(got) == 1:             # SDI/SDO on one pin says nothing
            seen |= got
            said.append(f"{pin} is named {name}{how}")
    return seen, "; ".join(said)


def can_far_end(peers: list[str], parts: dict, series: dict | None = None) -> tuple[set, str]:
    """``({'tx'}, 'U6.1 is named TXD')`` — the CONTROLLER's signal on a net
    that ends on a transceiver — or an empty set."""
    return _read(peers, parts, series,
                 lambda part: {**_CAN_PIN, **_CAN_SHORT} if "CAN" in part else _CAN_PIN)


def spi_far_end(peers: list[str], parts: dict, series: dict | None = None) -> tuple[set, str]:
    """``({'mosi'}, 'U3.5 is named DI')`` — the bus signal a device's pin
    takes part in — or an empty set."""
    return _read(peers, parts, series, lambda _part: _SPI_PIN)
