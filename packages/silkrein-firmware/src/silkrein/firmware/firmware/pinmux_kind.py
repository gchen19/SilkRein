"""SR-2675 — a net name that says only the KIND of function: ``MOTOR_PWM``,
``VBAT_SENSE``, ``CAN_TX``.

``check_pinmux`` reads a net that spells a function (``TIM1_CH2``,
``ADC1_IN5``) or says ``AIN`` / ``ADC``. These say less: what kind of
peripheral, not which one. The kind is read from the net and the instance
from the PIN, under the one-candidate rule:

    the pin's functions of that kind  —  one: resolved, "kind from net,
    instance from pin"; several: ``ok`` with the candidates and nothing
    resolved; none: see below

===========  ==============================  ===================================
net token    kind (functions of the pin)     on a pin with none of that kind
===========  ==============================  ===================================
``PWM``      timer channel ``TIMn_CHm[N]``,  ``undetermined`` — software PWM, or
             RP2040 ``PWMn_A`` / ``_B``,     a pin that cannot do it
             ESP32 ``LEDC_CHn``
``CAN``      ``CANn_RX`` / ``CANn_TX``,      ``undetermined``
             ESP32 ``TWAI_RX`` / ``TWAI_TX``
``SENSE``    analog input (``ADCn_INm``)     ``not_named`` with a ``note``: a
                                             sense line is as often digital
                                             (``VBUS_SENSE``), so a pin with no
                                             analog input is no evidence
===========  ==============================  ===================================

``CAN`` with ``TX``/``RX`` keeps only that signal, unless the net ends on a
transceiver pin that says the other (#465, :mod:`pinmux_named`): some boards
name the net from the transceiver's side. Without one the pin's single CAN
function gives the signal too. A number (``CAN2_TX``) has to be a controller
the pin has.
``CAN_H`` / ``CANL`` is the BUS side of a transceiver and is not read.

nRF routes PWM to any pin, so there the instance and channel must come from
the net — ``PWM0_OUT1`` (or ``PWM0_CH1``) — or stay firmware's choice;
nRF52832 has PWM0-2 and four channels per instance (OUT0-OUT3). nRF has no
CAN controller.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import pinmux_named as PN
from silkrein.firmware.firmware import zephyr_periph as ZP

__all__ = ["check", "read"]

_PWM = re.compile(r"PWM(\d*)")
_OUT = re.compile(r"(?:OUT|CH)(\d+)")
_CAN = re.compile(r"(?:FD)?CAN(\d*)")
_CAN_FN = re.compile(r"(?:(?:FD)?CAN\d*|TWAI)_(RX|TX)")   # TWAI: the ESP32's CAN
_SLICE = re.compile(r"PWM\d+_[AB]")              # RP2040: slice and half
_BUS = {"H", "L", "CANH", "CANL", "HI", "LO"}
_SENSE = {"SENSE", "VSENSE", "ISENSE", "SNS", "VSNS", "ISNS"}
_SIG = {"TX": "tx", "TXD": "tx", "RX": "rx", "RXD": "rx"}
_WORD = {"pwm": "PWM (timer channel)", "can": "CAN", "adc": "analog input"}
_WHAT = {"pwm": "timer channel (TIMn_CHm)", "can": "CAN RX/TX function",
         "adc": "analog input"}
# product specifications, "Instances" tables (same source as pinmux's
# _NRF_INSTANCES); the SoC .dtsi of a Zephyr tree has the same pwm0..pwmN.
NRF_PWM = {"NRF52832": {0, 1, 2}, "NRF52833": {0, 1, 2, 3}, "NRF52840": {0, 1, 2, 3}}
NRF_PWM_CHANNELS = 4


def _what(kind: str, funcs: list[str], signal: str | None = None) -> str:
    """The kind in this part's words: an RP2040 or ESP32 has no ``TIMn_CHm``."""
    if kind == "can" and signal is not None:
        return f"CAN {signal.upper()} function"
    if kind == "pwm" and any(f.startswith(("PWM", "LEDC", "TWAI")) for f in funcs):
        return "PWM output"
    return _WHAT[kind]


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^A-Z0-9]+", (text or "").rsplit("/", 1)[-1].upper()) if t]


def read(net: str | None) -> dict | None:
    """``{type: 'kind', kind, token, instance, channel, signal, basis}`` or
    ``None`` when the net names none of these kinds."""
    toks = _tokens(net or "")
    basis = f"net name {net!r} says {{}} (kind from net)"
    for i, t in enumerate(toks):
        m = _PWM.fullmatch(t)
        if m:
            ch = next((int(o.group(1)) for o in (_OUT.fullmatch(x) for x in toks[i + 1:]) if o),
                      None)
            return {"type": "kind", "kind": "pwm", "token": t,
                    "instance": int(m.group(1)) if m.group(1) else None,
                    "channel": ch, "signal": None, "basis": basis.format(t),
                    "half": toks[i + 1] if toks[i + 1:i + 2] in (["A"], ["B"]) else None}
    can = [t for t in toks if _CAN.fullmatch(t)]
    if can and not (_BUS & set(toks)):
        sig = next((_SIG[t] for t in toks if t in _SIG), None)
        digits = _CAN.fullmatch(can[0]).group(1)
        return {"type": "kind", "kind": "can", "token": can[0],
                "instance": int(digits) if digits else None,
                "channel": None, "signal": sig, "basis": basis.format(can[0])}
    sense = [t for t in toks if t in _SENSE]
    if sense:
        return {"type": "kind", "kind": "adc", "token": sense[0], "instance": None,
                "channel": None, "signal": None, "basis": basis.format(sense[0])}
    return None


def _of_kind(fn: str, req: dict) -> bool:
    got = ZP.classify(fn)
    if got is None or got["kind"] != req["kind"]:
        return False
    if req["kind"] == "can" and req["signal"] is not None:
        from silkrein.firmware.firmware.shared_pads import bare
        m = next((_CAN_FN.fullmatch(p) for p in bare(fn).upper().split("/")
                  if _CAN_FN.fullmatch(p)), None)
        return bool(m) and m.group(1).lower() == req["signal"]
    return True


def _misfit(req: dict, cands: list[str]) -> str | None:
    """Why none of the pin's functions is the unit the net numbers: ``CAN2_TX``
    on a one-CAN chip, ``PWM9_A`` on an RP2040. ``MOTOR_PWM2`` numbers no unit
    of this chip: that is the board's own count."""
    if req["kind"] == "can":
        return PN.can_misfit(cands, req["instance"])
    want = f"{req['token']}_{req['half']}" if req.get("half") and req["instance"] is not None \
        else None
    if want is None or want in cands or not any(_SLICE.fullmatch(c) for c in cands):
        return None
    return f"the net asks for {want}; the pin has {', '.join(cands)}"


def _direction(req: dict, funcs: list[str]) -> str:
    """What settled a CAN pin's direction, on a pin that can carry both."""
    if req["kind"] != "can" or req["signal"] is None:
        return ""
    if req.get("far"):
        return f"; direction from the far end ({req['far']})"
    other = {**req, "signal": "rx" if req["signal"] == "tx" else "tx"}
    if not any(_of_kind(f, other) for f in funcs):
        return ""
    return ("; direction from the net name, and this pin can carry CAN RX and TX; "
            "no far-end pin name confirms it")


def _nrf(out: dict, req: dict, funcs: list[str], soc: str | None) -> dict:
    kind = req["kind"]
    if kind == "can":
        return {**out, "status": "not_named", "note": (
            f"net name says {req['token']}, but an nRF has no CAN controller: this "
            f"pin drives an external one (its SPI or GPIO), nothing to check here")}
    if kind == "adc":
        analog = [f for f in funcs if re.fullmatch(r"AIN\d+", f)]
        if analog:
            return {**out, "status": "ok", "candidates": analog,
                    **({"resolved": analog[0]} if len(analog) == 1 else {})}
        return {**out, "status": "not_named", "note": (
            f"net name says {req['token']}, but this pin is no analog input (AINn) "
            f"— read as a digital line; nothing was checked")}
    return _nrf_pwm(out, req, soc)


def _nrf_pwm(out: dict, req: dict, soc: str | None) -> dict:
    inst, ch = req["instance"], req["channel"]
    known = NRF_PWM.get(soc or "")
    if ch is not None and ch >= NRF_PWM_CHANNELS:
        return {**out, "status": "violation", "kind": "function_unavailable",
                "detail": (f"an nRF PWM instance has {NRF_PWM_CHANNELS} channels, "
                           f"OUT0-OUT{NRF_PWM_CHANNELS - 1}; the net asks for OUT{ch}")}
    if inst is not None and known is not None and inst not in known:
        return {**out, "status": "violation", "kind": "function_unavailable",
                "detail": (f"{soc} has no PWM{inst} (it has "
                           f"{', '.join(f'PWM{n}' for n in sorted(known))})")}
    out = {**out, "status": "ok", "basis": out["basis"] + "; Nordic routes PWM to any GPIO"}
    if inst is not None and ch is not None:
        return {**out, "required": f"PWM{inst}_OUT{ch}", "resolved": f"PWM{inst}_OUT{ch}",
                **({} if known is not None else
                   {"note": f"that {soc or 'this part'} has a PWM{inst} was not checked"})}
    return {**out, "note": (
        f"the net says {req['token']} but not "
        + ("which channel" if inst is not None else "which PWM instance and channel")
        + " (PWMn_OUTm): on an nRF any pin can carry any of them, so that is firmware's "
          "choice")}


def check(base: dict, req: dict, funcs: list[str], any_pin: bool,
          soc: str | None = None) -> dict:
    """One pin whose net says only a kind, against the pin's functions."""
    out = {**base, "required": _WORD[req["kind"]], "basis": req["basis"]}
    if any_pin:
        return _nrf(out, req, funcs, soc)
    out["basis"] += _direction(req, funcs)
    cands = [f for f in funcs if _of_kind(f, req)]
    wrong = _misfit(req, cands)
    if wrong is not None:
        return {**out, "status": "violation", "kind": "function_unavailable",
                "available": funcs, "detail": wrong}
    if not cands:
        if req["kind"] == "adc":
            return {**out, "status": "not_named", "note": (
                f"net name says {req['token']}, but {base['name']} has no analog "
                f"input — read as a digital line; nothing was checked")}
        return {**out, "status": "undetermined", "reason": (
            f"net name says {req['token']} but {base['name']} has no "
            f"{_what(req['kind'], funcs)}"
            + (f" for {req['signal'].upper()}" if req["signal"] else "")
            + " — a software PWM, or a net on the wrong pin; not checkable"
            if req["kind"] == "pwm" else
            f"net name says {req['token']} but {base['name']} has no "
            f"{_what(req['kind'], funcs)}"
            + (f" for {req['signal'].upper()}" if req["signal"] else "")
            + (f" ({req['far']})" if req.get("far") else "")
            + "; not checkable")}
    out.update(status="ok", candidates=cands)
    if len(cands) == 1:
        out["resolved"] = cands[0]
        out["basis"] += (f"; instance from pin: {cands[0]} is the only "
                         f"{_what(req['kind'], funcs, req['signal'])} {base['name']} carries")
    return out
