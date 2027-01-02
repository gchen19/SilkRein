"""SR-2586 — check_pinmux: is the function each MCU net needs available on the
pin it was given?

Input is SR-2585's pin table (KiCad's own netlist of the schematic). What a net
REQUIRES is read the way SR-2585 reads it — :func:`zephyr.net_signal` on the net
name, UART direction from the pin name at the far end — and what a pin can
CARRY comes from a :class:`pin_functions.PinFunctionTable`, whose provenance
is reported per MCU. The function names in a table are parsed with that same
``net_signal``: one reader for both sides, so ``USART1_TX`` means one thing.

Every checked pin gets exactly one status:

``ok``            the required function is determined and the pin has it
``violation``     it is determined and the pin does not have it, or two pins
                  claim one peripheral signal, or one bus is split across
                  peripheral instances
``undetermined``  the net names a peripheral but not enough to check, or the
                  table cannot answer — NEVER counted as passing
``not_named``     the net name names no peripheral signal (``LED1``); nothing
                  was checked, and that is what the row says

Two things ``net_signal`` does not read are added here, both without
guessing: a net that spells one of THIS MCU's own function names token for
token (``TIM1_CH2``, ``ADC1_IN5``, ``AIN3``), and an analog input (``AIN``).
Since SR-2675 a third (:mod:`pinmux_kind`): a net that names only the KIND
(``MOTOR_PWM``, ``VBAT_SENSE``, ``CAN_TX``) is checked against the pin's
functions of that kind, and resolved when the pin has exactly one.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from silkrein.firmware.firmware import esp32_matrix
from silkrein.firmware.firmware import pinmux_named as PN
from silkrein.firmware.firmware.extraction_trust import WARNING as _EXTRACTION_WARNING
from silkrein.firmware.firmware.extraction_trust import demote_unconfirmed, gated_reason
from silkrein.firmware.firmware.pin_map import (
    _FAMILY_PATTERNS,
    PinMapError,
    _natural,
    build_pin_map,
    load_netlist,
    root_schematic,
)
from silkrein.firmware.firmware.rp2040_functions import builtin_table
from silkrein.firmware.firmware.shared_pads import bare, shared_note
from silkrein.firmware.firmware.uart_direction import OPPOSITE, label_warning, read_direction
from silkrein.firmware.firmware.zephyr import gpio_of, net_signal
from silkrein.parts.firmware import pin_functions as PF

__all__ = ["check_mcu", "check_pinmux", "required_function"]

_UART_WORDS = {"UART": ("UART", "USART", "LPUART"), "USART": ("USART",),
               "LPUART": ("LPUART",)}
_ANALOG_FN = re.compile(r"AIN\d+|ADC\d*(?:_(?:IN[NP]?|CH)\d+)?|AN\d+")
_CAN_NAME = re.compile(r"(?:(?:FD)?CAN\d*|TWAI)_(RX|TX)")
_AIN_TOKEN = re.compile(r"AIN\d*")
_ADC_TOKEN = re.compile(r"ADC\d*")

# Nordic serial instances per SoC (product specification, "Instances" tables).
# Only the parts transcribed here are checked; any other nRF reports the
# instance as not checked rather than assuming it exists.
_NRF_INSTANCES = {
    "NRF52832": {"uart": {0}, "i2c": {0, 1}, "spi": {0, 1, 2}},
    "NRF52833": {"uart": {0, 1}, "i2c": {0, 1}, "spi": {0, 1, 2, 3}},
    "NRF52840": {"uart": {0, 1}, "i2c": {0, 1}, "spi": {0, 1, 2, 3}},
}
# nRF52: SPIn and TWIn share one peripheral ID for n = 0, 1 — only one of the
# two can be enabled. nRF53 / nRF91: UARTEn, SPIMn and TWIMn all share.
_NRF_SHARED = ((re.compile(r"NRF52"), ("i2c", "spi"), (0, 1)),
               (re.compile(r"NRF(53|54L|91)"), ("uart", "i2c", "spi"), (0, 1, 2, 3)))
# "GPIO located near the radio" / "low frequency I/O only" (≤ 10 kHz) in the
# product specifications' pin tables (docs.nordicsemi.com ps_nrf52832 and
# ps_nrf52840, "Pin assignments"; read 2026-11-10). A recommendation, hence
# an advisory and never a violation — and raised for SPI only: Nordic's own
# DK puts I2C on P0.26/P0.27.
_NRF_LOW_FREQ = {
    "NRF52832": {f"P0.{n:02d}" for n in range(22, 32)},
    "NRF52840": ({"P0.02", "P0.03", "P0.09", "P0.10", "P0.28", "P0.29", "P0.30",
                  "P0.31"} | {f"P1.{n:02d}" for n in (1, 2, 3, 4, 5, 6, 7, 10, 11,
                                                      12, 13, 14, 15)}),
}


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^A-Z0-9]+", text.rsplit("/", 1)[-1].upper()) if t]


def _parse_function(fn: str) -> list[dict]:
    """A table's function name read with the net-name reader; ``a/b`` is two.
    ST datasheets print the shared RTS / driver-enable pin as
    ``USART2_RTS_DE`` (SR-2617), which the net reader does not see as RTS.

    Two readings only a TABLE's name gets (SR-2667), never a net's:
    ``SPIn_RX`` / ``SPIn_TX`` (RP2040's PL022 data pins) are MISO / MOSI —
    true with the MCU as SPI controller, so the reading carries
    ``controller_mode`` — and a chip select (``SPIn_CSn``, ``SPIn_NSS``) is
    signal ``cs``, which no net requirement asks for (a CS net is a GPIO).
    A net called ``SPI_TX`` stays unread: whose TX it is, is not in the name.
    A shared pin's pad qualifier (``I2C2_SCL (PA11)``, #505) is not read."""
    out = []
    for part in re.sub(r"_RTS_DE(?:_CK)?\b", "_RTS", bare(fn)).split("/"):
        sig = net_signal(part)
        if not sig or not sig.get("kind"):
            continue
        if sig.get("signal") is None and sig["kind"] == "spi":
            last = _tokens(part)[-1]
            role = {"RX": "miso", "TX": "mosi"}.get(last)
            if role:
                sig = {**sig, "signal": role, "controller_mode": last}
            elif "chip select" in sig.get("why", ""):
                sig = {**sig, "signal": "cs"}
            sig.pop("why", None)
        if sig.get("signal"):
            out.append(sig)
    return out


def _soc(mcu: dict) -> str | None:
    m = re.search(r"NRF\d{2}[0-9L]\d{2,3}|NRF\d{4}", (mcu.get("value") or "").upper()
                  + " " + (mcu.get("lib_id") or "").upper())
    return m.group(0) if m else None


# --------------------------------------------------------------------------
# what the net requires
# --------------------------------------------------------------------------

def _literal(net: str, vocabulary: list[str]) -> list[str]:
    """Function names of this MCU that the net name spells token for token.
    A one-token name must carry a digit (``AIN3``), so ``RESET`` or ``GPIO``
    in a net name is not read as a demand for that function. Longest wins."""
    toks = _tokens(net)
    best: list[str] = []
    size = 0
    for fn in vocabulary:
        ft = [t for t in re.split(r"[^A-Z0-9]+", bare(fn).upper()) if t]
        if not ft or (len(ft) == 1 and not any(c.isdigit() for c in ft[0])):
            continue
        if any(toks[i:i + len(ft)] == ft for i in range(len(toks) - len(ft) + 1)):
            if len(ft) > size:
                best, size = [fn], len(ft)
            elif len(ft) == size:
                best.append(fn)
    return best


def required_function(row: dict, parts: dict, vocabulary: list[str],
                      series: dict | None = None) -> dict | None:
    """What the net on this pin row needs from the pin, or ``None`` when its
    name names no peripheral signal. ``type`` is ``serial`` | ``literal`` |
    ``analog`` | ``gpio`` | ``undetermined``. ``series`` (SR-2597) lets a UART's
    far end be read through one series resistor."""
    net = row["net"]
    sig = net_signal(net)
    if sig is not None and sig["kind"] is None:
        return {"type": "undetermined", "reason": sig["why"]}
    if sig is not None and sig["signal"] is not None:
        req = {"type": "serial", "kind": sig["kind"], "word": sig["word"],
               "instance": sig["instance"], "named": sig["signal"],
               "signals": [sig["signal"]], "basis": f"net name {net!r}"}
        if sig["kind"] == "uart":
            way = read_direction(sig["signal"], row["peers"], parts, series)
            if way["signal"] is None:
                req["signals"] = sorted({sig["signal"], OPPOSITE[sig["signal"]]})
                req["direction_unknown"] = way["why"]
                req.update({k: way[k] for k in ("far_signal", "evidence", "label", "unsettled")
                            if k in way})
            else:
                req["basis"] += f"; direction from the far end ({way['evidence']})"
            if "transceiver" in way:
                req["transceiver"] = way["transceiver"]
        elif sig["signal"] in ("mosi", "miso"):
            seen, req["far"] = PN.spi_far_end(row["peers"], parts, series)
            if seen and sig["signal"] not in seen:
                req["contradicted"] = _contradicted(net, sig["signal"], seen, req["far"])
        return req
    if sig is not None and "chip select" in sig.get("why", ""):
        return {"type": "gpio", "basis": sig["why"]}
    req = _required_non_serial(net, sig, vocabulary)
    if req is None or req["type"] not in ("kind", "literal"):
        return req
    return _can_direction(req, net, *PN.can_far_end(row["peers"], parts, series))


def _contradicted(net: str, named: str, seen: set, far: str) -> str:
    return (f"net name {net!r} says {named.upper()} and the far end says "
            f"{' and '.join(sorted(seen)).upper()} ({far}): the wire or the name is wrong")


def _can_direction(req: dict, net: str, seen: set, far: str) -> dict:
    """#465: a CAN net's signal, from the transceiver pin it ends on when one
    says so — as for a UART, the name may be from either side. A net that
    spells the chip's own function (``TWAI_TX``) is not turned round; it is
    refused when the far end says the other."""
    if req["type"] == "literal":
        named = {m.group(1).lower() for n in req["names"]
                 if (m := _CAN_NAME.fullmatch(bare(n).upper()))}
        if len(named) == 1 and seen and not named & seen:
            return {"type": "undetermined",
                    "reason": _contradicted(net, next(iter(named)), seen, far)}
        return req
    if req["kind"] != "can" or not seen:
        return req
    if len(seen) > 1:
        return {"type": "undetermined", "reason": (
            f"net name {net!r} says {req['token']}, and the pins at the far end disagree "
            f"on the direction ({far})")}
    return {**req, "signal": next(iter(seen)), "far": far}


def _required_non_serial(net: str | None, sig: dict | None,
                         vocabulary: list[str]) -> dict | None:
    """The two readings ``net_signal`` does not make: this MCU's own function
    name spelled in the net, and an analog input."""
    toks = _tokens(net or "")
    line = PN.digital_line(toks) if sig is None else None
    if line is not None:
        return {"type": "undetermined", "reason": (
            f"net name {net!r} says {line}: a digital line of an external ADC or CAN part, "
            f"not this chip's own; nothing was checked")}
    demand = PN.adc_demand(toks) if sig is None else None
    numbered = demand is not None and demand["channel"] is not None
    names = _literal(net or "", vocabulary) if net else []
    if names and not (numbered and all(re.fullmatch(r"ADC\d", n) for n in names)):
        return {"type": "literal", "names": names,
                "basis": f"net name {net!r} spells this MCU's function name"}
    ain = [t for t in toks if _AIN_TOKEN.fullmatch(t)]
    if ain:
        return {"type": "analog", "hard": True,
                "channel": ain[0] if any(c.isdigit() for c in ain[0]) else None,
                "basis": f"net name {net!r} says {ain[0]} (analog input)"}
    if sig is None and any(_ADC_TOKEN.fullmatch(t) for t in toks):
        return {"type": "analog", "hard": numbered, "demand": demand,
                "basis": f"net name {net!r} says ADC"}
    if sig is not None:
        return {"type": "undetermined", "reason": sig["why"]}
    return _kind_only(net)


def _kind_only(net: str | None) -> dict | None:
    """SR-2675: ``MOTOR_PWM``, ``VBAT_SENSE``, ``CAN_TX`` — the kind only."""
    from silkrein.firmware.firmware.pinmux_kind import read
    return read(net)


# --------------------------------------------------------------------------
# one pin against the table
# --------------------------------------------------------------------------

def _word_ok(req: dict, parsed: dict) -> bool:
    if req["kind"] != "uart":
        return True
    return parsed["word"] in _UART_WORDS.get(req["word"], (req["word"],))


def _candidates(req: dict, signal: str, funcs: list[str]) -> list[str]:
    out = []
    for fn in funcs:
        for p in _parse_function(fn):
            if (p["kind"] == req["kind"] and p["signal"] == signal and _word_ok(req, p)
                    and (req["instance"] is None or p["instance"] == req["instance"])):
                out.append(fn)
                break
    return out


def _settle_direction(req: dict, funcs: list[str], any_pin: bool) -> dict:
    """A net name and a far-end device pin that disagree on a UART's direction
    (#709), on a pin that can carry at most one of the two: the pin is the
    third witness. The far end's reading then stands, to be met or violated.
    A pin that can carry both (a GPIO matrix, an nRF) settles nothing."""
    far = req.get("far_signal")
    if any_pin and (far is not None or "unsettled" in req):
        return {**req, "contradicted": (
            f"{req['direction_unknown']}, and Nordic routes either to any GPIO: "
            f"{_spell(req)} or {_spell(req, far or OPPOSITE[req['named']])}")}
    if far is None or all(_candidates(req, s, funcs) for s in req["signals"]):
        return req
    out = {k: v for k, v in req.items() if k not in ("direction_unknown", "far_signal")}
    return {**out, "signals": [far], "basis": (
        f"{req['basis']}; direction from the far end ({req['evidence']}); the net name "
        f"reads the other way from this side, and this pin cannot be both")}


def _weigh_label(req: dict, funcs: list[str], any_pin: bool, row: dict) -> dict:
    """A connector's label (#709) settles a UART's direction when the net name
    agrees with it and the pin can carry that signal and not the other; in any
    other case the direction stays open and ``warning`` says who disagrees."""
    label, named = req.get("label"), req["named"]
    if label is None:
        return req
    can = {s: _candidates(req, s, funcs) for s in req["signals"]}
    if label["agrees"] and not any_pin and [s for s in can if can[s]] == [named]:
        out = {k: v for k, v in req.items() if k != "direction_unknown"}
        return {**out, "signals": [named], "basis": (
            f"{req['basis']}; direction from the connector label ({label['evidence']}), "
            f"which the net name and the pin's functions both agree with")}
    fits = ", ".join(sorted(f for fns in can.values() for f in fns))
    pin_says = ("the pin can carry either" if any_pin or all(can.values()) else
                f"the pin can only be {fits}" if fits else "the pin can carry neither")
    return {**req, "warning": label_warning(row, named, label, pin_says)}


def _spell(req: dict, signal: str | None = None) -> str:
    inst = "" if req["instance"] is None else str(req["instance"])
    return f"{req['word']}{inst}_{(signal or req['named']).upper()}"


def _spi_direction(req: dict, per_signal: dict, funcs: list[str]) -> str:
    """#465: on a pin that can carry MOSI and MISO of one SPI unit (a GPIO
    matrix) the pin settles no direction; say what does."""
    if "far" not in req:
        return ""
    other = "miso" if req["named"] == "mosi" else "mosi"
    units = {_instance_of(c, req) for c in per_signal[req["named"]]}
    if not units & {_instance_of(c, req) for c in _candidates(req, other, funcs)}:
        return ""
    return ("; direction from the net name, and this pin can carry MOSI and MISO; "
            + (req["far"] or "no far-end pin name confirms it"))


def _check_serial(req: dict, funcs: list[str], table: PF.PinFunctionTable,
                  mcu: dict) -> dict:
    out: dict = {"required": _spell(req, req["signals"][0] if len(req["signals"]) == 1
                                    else None), "basis": req["basis"]}
    if table.any_pin:
        soc = _soc(mcu)
        known = _NRF_INSTANCES.get(soc or "")
        if req["instance"] is not None and known is not None \
                and req["instance"] not in known[req["kind"]]:
            have = ", ".join(f"{req['word']}{n}" for n in sorted(known[req["kind"]]))
            return {**out, "status": "violation", "kind": "function_unavailable",
                    "detail": (f"{soc} has no {req['word']}{req['instance']} "
                               f"(it has {have}); no pin can carry it")}
        out["status"] = "ok"
        out["basis"] += "; Nordic routes this signal to any GPIO"
        if req["instance"] is not None and known is None:
            out["note"] = (f"that {soc or 'this part'} has a "
                           f"{req['word']}{req['instance']} was not checked")
        if req["instance"] is not None and "direction_unknown" not in req:
            out["resolved"] = _spell(req, req["signals"][0])
        return out
    vocab_kind = [p for fn in table.vocabulary() for p in _parse_function(fn)
                  if p["kind"] == req["kind"]]
    if not vocab_kind:
        return {**out, "status": "undetermined", "reason": (
            f"the table names no {req['kind'].upper()} signal on any pin in a form "
            f"this tool reads (e.g. {_spell(req)}); its vocabulary differs")}
    per_signal = {s: _candidates(req, s, funcs) for s in req["signals"]}
    out["basis"] += _spi_direction(req, per_signal, funcs)
    serial_here = sorted(fn for fn in funcs if _parse_function(fn))
    if not any(per_signal.values()):
        wanted = " or ".join(_spell(req, s) for s in req["signals"])
        return {**out, "status": "violation", "kind": "function_unavailable",
                "available": serial_here, "detail": (
                    f"pin cannot carry {wanted}"
                    + (f"; serial functions it has: {', '.join(serial_here)}"
                       if serial_here else "; it has no UART/I2C/SPI function at all")
                    + (f". {req['transceiver']}" if "transceiver" in req else ""))}
    if "direction_unknown" in req:
        can = sorted(fn for fns in per_signal.values() for fn in fns)
        as_named = bool(per_signal[req["named"]])
        return {**out, "status": "undetermined", "candidates": can,
                "as_named_from_the_mcu": "available" if as_named else "unavailable",
                "reason": (
                    f"the net is called {req['named'].upper()} but not whose: "
                    f"{req['direction_unknown']}. The pin can be {', '.join(can)}"
                    + ("" if as_named else
                       f" and NOT {_spell(req)} — a mismatch if the net is named "
                         f"from the MCU's side")
                    + "; which end the name describes is not in the schematic")}
    cands = per_signal[req["signals"][0]]
    out.update(status="ok", candidates=cands)
    if len(cands) == 1:
        out["resolved"] = cands[0]
        if req["instance"] is None:
            out["basis"] += "; instance read from the pin's only matching function"
    return out


def _check_row(row: dict, mcu: dict, parts: dict, table: PF.PinFunctionTable,
               vocabulary: list[str], series: dict | None = None) -> dict:
    base = {"pin": row["pin"], "name": row["name"], "net": row["net"],
            "peers": row["peers"]}
    funcs = table.functions(row["pin"], row["name"])
    req = required_function(row, parts, vocabulary, series)
    without_table = {
        None: {"status": "not_named"},
        "undetermined": {"status": "undetermined", "reason": (req or {}).get("reason")},
        "gpio": {"status": "ok", "required": "GPIO", "basis": (req or {}).get("basis")},
    }.get(req and req["type"])
    if without_table is not None:
        return {**base, **without_table}
    if funcs is None:
        return {**base, "status": "undetermined",
                "reason": f"pin {row['name']} is not in the pin-function table"}
    if req["type"] == "serial":
        req = _weigh_label(_settle_direction(req, funcs, table.any_pin), funcs,
                           table.any_pin, row)
        got = _refuse_contradiction(_check_serial(req, funcs, table, mcu), req)
        if "warning" in req:
            got["warning"] = req["warning"]
        return _spi_role_caveat({**base, "_req": req, **got}, req, funcs)
    if req["type"] == "literal":
        return _check_literal(base, req, funcs)
    if req["type"] == "kind":
        from silkrein.firmware.firmware.pinmux_kind import check
        return check(base, req, funcs, table.any_pin, _soc(mcu))
    return _check_analog(base, req, funcs, vocabulary)


def _refuse_contradiction(out: dict, req: dict) -> dict:
    """#465: a MOSI / MISO net (#709: or a UART's on an nRF) whose far end is
    named the other way is not ``ok``; that the pin cannot carry the signal at all
    is the stronger verdict."""
    if out["status"] != "ok" or "contradicted" not in req:
        return out
    return {**{k: v for k, v in out.items() if k != "resolved"},
            "status": "undetermined", "reason": req["contradicted"]}


def _spi_role_caveat(out: dict, req: dict, funcs: list[str]) -> dict:
    """A MISO / MOSI verdict read off ``SPIn_RX`` / ``SPIn_TX`` names (SR-2667)
    holds for the MCU as SPI controller; say so on the row."""
    if req["kind"] != "spi" or not {"miso", "mosi"} & set(req["signals"]):
        return out
    named = sorted({f for f in funcs for p in _parse_function(f)
                    if p.get("controller_mode")})
    if named:
        note = (f"this table names SPI data pins RX / TX ({', '.join(named)} here); "
                f"read as RX = MISO, TX = MOSI, which holds with this MCU as the "
                f"SPI controller — as a peripheral RX is MOSI and TX is MISO")
        out["note"] = f"{out['note']}; {note}" if out.get("note") else note
    return out


def _check_literal(base: dict, req: dict, funcs: list[str]) -> dict:
    hit = [f for n in req["names"] for f in funcs if bare(f) == bare(n)]
    if hit:
        return {**base, "status": "ok", "required": hit[0], "resolved": hit[0],
                "basis": req["basis"]}
    return {**base, "status": "violation", "kind": "function_unavailable",
            "required": " or ".join(req["names"]), "available": funcs,
            "basis": req["basis"],
            "detail": (f"pin does not carry {' / '.join(req['names'])}; it has "
                       f"{', '.join(funcs) or 'no listed function'}")}


def _check_analog(base: dict, req: dict, funcs: list[str],
                  vocabulary: list[str]) -> dict:
    analog = [f for f in funcs if any(_ANALOG_FN.fullmatch(p) for p in bare(f).split("/"))]
    out = {**base, "required": "analog input", "basis": req["basis"]}
    channel = req.get("channel")
    if channel and any(_AIN_TOKEN.fullmatch(f) for f in vocabulary):
        # The table numbers its inputs AINn and the net asks for one that is
        # not on this pin (were it on this pin, the literal reading had it).
        return {**out, "required": channel, "status": "violation",
                "kind": "function_unavailable", "available": funcs,
                "detail": (f"pin does not carry {channel}; it has "
                           f"{', '.join(funcs) or 'no listed function'}")}
    fit, status, why = PN.adc_misfit(analog, req.get("demand"))
    if status is not None:
        return {**out, "status": status, **(
            {"kind": "function_unavailable", "available": funcs, "detail": why}
            if status == "violation" else {"candidates": analog, "reason": why})}
    if fit:
        return {**out, "status": "ok", "candidates": fit}
    if not any(_ANALOG_FN.fullmatch(p) for f in vocabulary for p in bare(f).split("/")):
        return {**out, "status": "undetermined", "reason": (
            "the table lists no analog input on any pin, so it cannot say this "
            "pin lacks one")}
    if req["hard"]:
        return {**out, "status": "violation", "kind": "function_unavailable",
                "available": funcs,
                "detail": "pin has no analog input (AINn / ADCn_INm)"}
    return {**out, "status": "undetermined", "reason": (
        "net name says ADC and the pin has no analog input, but the name does "
        "not say whether this is an analog input or a digital line of an "
        "external ADC")}


# --------------------------------------------------------------------------
# across pins: split buses, double claims, Nordic's extras
# --------------------------------------------------------------------------

def _instance_of(fn: str, req: dict) -> str | None:
    for p in _parse_function(fn):
        if p["kind"] == req["kind"] and p["instance"] is not None:
            return f"{p['word']}{p['instance']}"
    return None


def _violate(row: dict, kind: str, detail: str) -> None:
    row.update(status="violation", kind=kind, detail=detail)
    row.pop("resolved", None)


def _bus_groups(rows: list[dict]) -> None:
    """Nets that name one bus without numbering it (``SENSOR_I2C_SCL`` /
    ``SENSOR_I2C_SDA``) must land on ONE peripheral instance."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        req = r.get("_req")
        if (r["status"] != "ok" or req is None or req["instance"] is not None
                or "candidates" not in r):
            continue
        toks = _tokens(r["net"])
        stem = "_".join(toks[:-1]) if len(toks) > 1 else ""
        groups.setdefault((r["net"].rsplit("/", 1)[0] if "/" in r["net"] else "",
                           stem, req["kind"]), []).append(r)
    for (_, stem, kind), members in groups.items():
        if len(members) < 2:
            continue
        per = [{i for i in (_instance_of(c, m["_req"]) for c in m["candidates"]) if i}
               for m in members]
        if not all(per):
            continue
        common = set.intersection(*per)
        if not common:
            said = "; ".join(f"{m['name']} ({m['net']}) can be {', '.join(m['candidates'])}"
                             for m in members)
            for m in members:
                _violate(m, "bus_split", (
                    f"the {kind.upper()} bus {stem or '(bare signal names)'} is spread "
                    f"over pins with no peripheral instance in common: {said}"))
        elif len(common) == 1:
            inst = next(iter(common))
            for m in members:
                keep = [c for c in m["candidates"] if _instance_of(c, m["_req"]) == inst]
                if len(keep) == 1 and m.get("resolved") != keep[0]:
                    m["resolved"] = keep[0]
                    m["basis"] += f"; instance {inst} is the only one the whole bus shares"


def _conflicts(rows: list[dict]) -> None:
    """Two pins claiming one peripheral signal. A UART claim whose direction
    is unknown is compared only with other such claims, by the name the net
    gives it — mixing the two classes would invent conflicts."""
    claims: dict[tuple, list[dict]] = {}
    for r in rows:
        req = r.get("_req")
        if r["status"] == "ok" and r.get("resolved"):
            claims.setdefault(("resolved", bare(r["resolved"])), []).append(r)
        elif (r["status"] in ("ok", "undetermined") and req
              and req["instance"] is not None and "direction_unknown" in req):
            claims.setdefault(("as named", _spell(req)), []).append(r)
    for (how, name), members in claims.items():
        if len(members) < 2:
            continue
        for m in members:
            others = [o for o in members if o is not m]
            _violate(m, "signal_conflict", (
                f"{name} is claimed by {len(members)} pins: this one and "
                + ", ".join(f"pin {o['pin']} {o['name']} (net {o['net']})" for o in others)
                + ("" if how == "resolved" else
                   " — by net name; whose TX/RX each is is not in the schematic")))
            m["conflicts_with"] = [{"pin": o["pin"], "name": o["name"], "net": o["net"]}
                                   for o in others]
            m["required"] = name


def _nordic_extras(rows: list[dict], mcu: dict, parts: dict) -> list[dict]:
    """Shared peripheral IDs (a violation) and the pins that are a GPIO only
    under a condition (advisories)."""
    soc = _soc(mcu) or ""
    for rx, kinds, numbers in _NRF_SHARED:
        if not rx.match(soc):
            continue
        used: dict[int, dict[str, list[dict]]] = {}
        for r in rows:
            req = r.get("_req")
            if (r["status"] == "ok" and req and req["kind"] in kinds
                    and req["instance"] in numbers):
                used.setdefault(req["instance"], {}).setdefault(req["kind"], []).append(r)
        for n, by_kind in used.items():
            if len(by_kind) < 2:
                continue
            names = " and ".join(f"{k.upper()}{n}" for k in sorted(by_kind))
            for members in by_kind.values():
                for m in members:
                    _violate(m, "shared_instance", (
                        f"{names} are one peripheral on {soc} (shared ID): only one "
                        f"of them can be enabled, and both are wired"))
        break
    advisories = []
    low = _NRF_LOW_FREQ.get(soc, set())
    for r in rows:
        segs = {s for s in re.split(r"[^A-Z0-9.]+", r["name"].upper()) if s}
        toks = set(_tokens(r["net"] or ""))

        def note(kind: str, detail: str, r=r) -> None:
            advisories.append({"kind": kind, "pin": r["pin"], "name": r["name"],
                               "net": r["net"], "detail": detail})

        if segs & {"NFC1", "NFC2"} and not any(t.startswith(("NFC", "ANT")) for t in toks):
            note("nfc_pin_as_gpio", (
                "an NFC antenna pin by default: GPIO use needs the NFC pins "
                "released in UICR (Zephyr: nfct-pins-as-gpios) and is low "
                "frequency only"))
        if segs & {"XL1", "XL2"}:
            crystal = any(
                p.rpartition(".")[0][:1] in ("Y", "X")
                or "crystal" in (parts.get(p.rpartition(".")[0], {}).get("lib_id") or "").lower()
                for p in r["peers"])
            if not crystal:
                note("lfxo_pin_as_gpio", (
                    "a 32.768 kHz crystal pin: usable as GPIO only when the "
                    "LFXO is not used (LFCLK from RC or synth)"))
        if "RESET" in segs and not toks & {"RESET", "RST", "NRST", "NRESET", "RESETN"}:
            note("reset_pin_as_gpio", (
                "the pin-reset pin: GPIO use requires pin reset to be left "
                "unconfigured (UICR PSELRESET)"))
        req = r.get("_req")
        if req and req["kind"] == "spi" and _pad_low(r["name"], low):
            note("low_frequency_pin", (
                f"{soc} lists this GPIO as low drive, low frequency I/O only "
                f"(near the radio); an SPI signal on it may cost sensitivity"))
    return advisories


def _pad_low(name: str, low: set[str]) -> bool:
    return bool(PF.pad_keys(name) & low)


# --------------------------------------------------------------------------
# one MCU, then the project
# --------------------------------------------------------------------------

_ROW_KEYS = ("pin", "name", "net", "peers", "status", "kind", "required",
             "resolved", "candidates", "available", "conflicts_with",
             "as_named_from_the_mcu", "basis",
             "detail", "reason", "note", "warning")


def is_gpio(family: str, row: dict, table: PF.PinFunctionTable) -> bool:
    """A general-purpose pin: by its name on nRF / STM32, else by the table."""
    if family in ("nrf", "stm32"):
        return gpio_of(family, row["name"]) is not None
    return table.functions(row["pin"], row["name"]) is not None


def check_mcu(mcu: dict, pin_map: dict, table: PF.PinFunctionTable) -> dict:
    """Check one MCU entry of :func:`pin_map.build_pin_map` against a table."""
    parts = pin_map.get("parts", {})
    vocabulary = table.vocabulary()
    family = mcu["family"]
    rows, skipped = [], {"unconnected": 0, "power": 0, "fixed_function": []}
    for row in mcu["pins"]:
        if row["kind"] != "signal":
            skipped["power"] += 1
            continue
        if row["status"] in ("unconnected", "no_connect"):
            skipped["unconnected"] += 1
            continue
        if not is_gpio(family, row, table):
            skipped["fixed_function"].append(f"{row['pin']} {row['name']}")
            continue
        rows.append(_check_row(row, mcu, parts, table, vocabulary,
                               pin_map.get("series")))
    _bus_groups(rows)
    _conflicts(rows)
    demote_unconfirmed(rows, table)
    for r in rows:
        note = shared_note(family, r["name"], r.get("resolved"))
        if note:
            r["note"] = f"{r['note']}; {note}" if r.get("note") else note
    advisories = _nordic_extras(rows, mcu, parts) if table.any_pin else []
    if family == "esp32":            # #465: strapping, USB and flash pins
        advisories += esp32_matrix.advisories(mcu)
    summary = {"checked_pins": len(rows)}
    for r in rows:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    clean = [{k: r[k] for k in _ROW_KEYS if k in r} for r in rows]
    ref = mcu["ref"]
    return {
        "ref": ref, "value": mcu["value"], "lib_id": mcu["lib_id"],
        "family": family, "checked": True, "data_source": table.describe(),
        "summary": summary,
        "violations": [{"ref": ref, **r} for r in clean if r["status"] == "violation"],
        "undetermined": [{"ref": ref, **r} for r in clean
                         if r["status"] == "undetermined"],
        "advisories": [{"ref": ref, **a} for a in advisories],
        "warnings": [f"{ref} {r['warning']}" for r in clean if "warning" in r],
        "pins": clean, "skipped": skipped,
    }


_STM_LINE = re.compile(r"STM32[A-Z]{1,2}\d[0-9A-Z]{2}")


def _table_fits(table: PF.PinFunctionTable, mcu: dict) -> str | None:
    """Why a caller-supplied file cannot be this MCU's table, or ``None``.

    Pad names alone cannot tell: every STM32 LQFP48 has a PA9. So the part
    the file names is compared first — the vendor family, and for STM32 the
    product line (``STM32F103`` vs ``STM32L451``); a file for another package
    of the same line is fine, since pins are matched by pad name."""
    file_name = Path(table.file or "?").name
    named = (table.part or "").upper()
    mine = f"{mcu.get('value') or ''} {mcu.get('lib_id') or ''}".upper()
    for family, rx in _FAMILY_PATTERNS:
        if rx.search(named) and family != mcu["family"]:
            return (f"{file_name} is for {table.part} (family {family}); "
                    f"{mcu['ref']} is {mcu['value']} (family {mcu['family']})")
    theirs, ours = _STM_LINE.search(named), _STM_LINE.search(mine)
    if theirs and ours and theirs.group(0) != ours.group(0):
        return (f"{file_name} is for {table.part} ({theirs.group(0)}); "
                f"{mcu['ref']} is {mcu['value']} ({ours.group(0)}) — a different "
                f"product line has different alternate functions on the same pads")
    gpios = [r for r in mcu["pins"] if r["kind"] == "signal"
             and PF._PAD.fullmatch(next(iter(sorted(PF.pad_keys(r["name"]))), ""))]
    if not gpios:
        return None
    hit = sum(1 for r in gpios if table.functions(r["pin"], r["name"]) is not None)
    if hit * 2 < len(gpios):
        return (f"{Path(table.file or '?').name} ({table.part or 'part ?'}) names "
                f"only {hit} of this symbol's {len(gpios)} GPIO pads — it "
                f"describes a different part")
    return None


def _vendor_file(path, mcu: dict) -> tuple:
    try:
        table = PF.load_pin_data(path)
    except PF.PinFunctionError as e:
        return None, f"pin_data file refused: {e}"
    misfit = _table_fits(table, mcu)
    return (None, f"pin_data file refused: {misfit}") if misfit else (table, None)


def _source_for(mcu: dict, sch: Path, pin_data: dict, datasheets: dict,
                cache_dir: Path | None, extractor,
                allow_extraction: bool = True) -> tuple:
    """``(table, None)`` or ``(None, reason)`` — vendor file the caller names,
    then the symbol's own alternates, then a built-in table (RP2040, SR-2667),
    then Nordic's model, then a datasheet extraction the caller asked for.
    An ESP32 family chip goes to its built-in GPIO matrix first (#465): the few
    alternates Espressif's stock symbols list (``USB_D-`` on IO19) are not what
    the matrix can route there."""
    ref = mcu["ref"]
    tried = []
    if ref in pin_data:
        return _vendor_file(pin_data[ref], mcu)
    table = esp32_matrix.builtin_table(mcu) or PF.symbol_alternates_table(sch, ref)
    if table is not None:
        return table, None
    tried.append("its symbol carries no (alternate …) function list")
    table = builtin_table(mcu)
    if table is not None:
        return table, None
    if mcu["family"] == "nrf":
        return PF.nordic_table(mcu), None
    if ref in datasheets and not allow_extraction:
        tried.append(gated_reason(ref))
    elif ref in datasheets:
        from silkrein.parts.extraction.pin_function_extractor import datasheet_table
        table, err = datasheet_table(datasheets[ref], part=mcu["value"],
                                     cache_dir=cache_dir, extractor=extractor)
        if table is not None:
            return table, None
        tried.append(f"datasheet extraction failed: {err}")
    else:
        tried.append("no datasheet was given for extraction")
    return None, (
        "; ".join(tried) + f". To check it, pass pin_data={{'{ref}': <vendor "
        f"file or pin-function JSON>}} or datasheets={{'{ref}': <datasheet PDF>}}")


def _no_name_reason(pins: int) -> str:
    """Why nothing was judged on a board whose every pin was read."""
    if not pins:
        return "no signal pin of an MCU is connected, so there was nothing to check"
    return (f"0 of {pins} signal pins checked: no net name says which peripheral it carries. "
            "Name the nets (USART1_TX, I2C1_SCL, ...)")


def check_pinmux(project_path: Path | str, ref: str | None = None,
                 pin_data: dict | None = None, datasheets: dict | None = None,
                 cache_dir: Path | str | None = None, cli=None,
                 extractor=None, allow_datasheet_extraction: bool = True) -> dict:
    """See the ``check_pinmux`` MCP tool for the contract."""
    pin_data, datasheets = dict(pin_data or {}), dict(datasheets or {})
    sch = root_schematic(project_path)
    pin_map = build_pin_map(load_netlist(sch, cli=cli), ref=ref)
    known = {m["ref"] for m in pin_map["mcus"]}
    for label, given in (("pin_data", pin_data), ("datasheets", datasheets)):
        stray = sorted(set(given) - known, key=_natural)
        if stray:
            msg = (f"{label} names {', '.join(stray)}, which "
                   f"{'is' if len(stray) == 1 else 'are'} not among the MCUs "
                   f"checked ({', '.join(sorted(known, key=_natural))})")
            raise PinMapError(msg)
    mcus, unchecked = [], []
    for mcu in pin_map["mcus"]:
        table, why = _source_for(mcu, sch, pin_data, datasheets,
                                 Path(cache_dir) if cache_dir else None, extractor,
                                 allow_datasheet_extraction)
        if table is None:
            unchecked.append({"ref": mcu["ref"], "value": mcu["value"],
                              "lib_id": mcu["lib_id"], "family": mcu["family"],
                              "checked": False, "reason": why})
            continue
        mcus.append(check_mcu(mcu, pin_map, table))
    violations = [v for m in mcus for v in m["violations"]]
    undetermined = sum(len(m["undetermined"]) for m in mcus)
    named = Counter(r["status"] for m in mcus for r in m["pins"])
    verdict = ("violations" if violations else
               "incomplete" if unchecked or undetermined else
               "clean" if named["ok"] else "not_assessed")
    unconfirmed = any(m["data_source"].get("confirmed") is False for m in mcus)
    warnings = [*([_EXTRACTION_WARNING] if unconfirmed else []),
                *(w for m in mcus for w in m["warnings"])]
    return {
        "ok": True, "verdict": verdict, "source": str(sch),
        **({"reason": _no_name_reason(named["not_named"])} if verdict == "not_assessed" else {}),
        **({"warnings": warnings} if warnings else {}),
        "netlist": "kicad-cli sch export netlist --format kicadxml",
        "summary": {"mcus_checked": len(mcus), "mcus_unchecked": len(unchecked),
                    "pins_checked": sum(named.values()) - named["not_named"],
                    "ok": named["ok"], "not_named": named["not_named"],
                    "violations": len(violations), "undetermined": undetermined,
                    "advisories": sum(len(m["advisories"]) for m in mcus)},
        "violations": violations, "unchecked": unchecked, "mcus": mcus,
    }
