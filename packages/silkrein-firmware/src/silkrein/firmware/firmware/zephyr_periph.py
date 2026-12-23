"""SR-2639 — timer (PWM), ADC and CAN pins in the STM32 Zephyr skeleton.

SR-2597 wrote UART / I2C / SPI only; a pin ``check_pinmux`` resolved to
``TIM1_CH2``, ``ADC1_IN5`` or ``CAN1_RX`` came out as a TODO naming the
function. The rule does not change: a pin is written only when the pin's
function table leaves exactly ONE function (``check_pinmux``'s ``resolved``,
or the single analog candidate), and that function's NAME fixes the
devicetree node. What the name fixes, per kind:

==========  =========================  ======================================
function    node                       pinctrl node (hal_stm32 genpinctrl)
==========  =========================  ======================================
TIMn_CHm    ``&timersn { pwmn: pwm }`` ``timn_chm_p<port><pin>`` (``chmn`` for
                                       the complementary output)
ADCn_INm    ``&adcn { channel@m }``    ``adcn_inm_p<port><pin>`` (``inpm`` on H7)
CANn_RX/TX  ``&cann``                  ``cann_rx_p<port><pin>``
FDCANn_…    ``&fdcann``                ``fdcann_rx_p<port><pin>``
==========  =========================  ======================================

What the name does NOT fix stays a TODO and says so: the timer prescaler
and every PWM period / polarity (the consumer's ``pwms`` cells), the ADC
clock source, prescaler, gain, reference and acquisition time, the CAN
bitrate and transceiver. A function the name leaves open is never written:
``ADC12_IN5`` (an input shared by ADC1 and ADC2 — which converter samples it
is firmware's choice), ``ADC1_INN5`` (the negative leg of a differential
pair), ``CAN_RX`` with no instance (STM32F1 spells it so; with a workspace
:mod:`zephyr_f1_can` reads ``can_rx_pa11`` and ``can1`` from it, SR-2675),
``LPTIMn_OUT``, ``TIMn_ETR`` / ``_BKIN``.

nRF PWM and SAADC are :mod:`zephyr_nrf_periph` (SR-2675); a net that names only
the kind (``MOTOR_PWM``) is read by :mod:`pinmux_kind`.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import zephyr as Z

__all__ = ["KINDS", "classify", "nodes"]

KINDS = ("pwm", "adc", "can")

_PWM = re.compile(r"TIM(\d+)_CH(\d)(N?)")
_ADC = re.compile(r"ADC(\d+)_IN([PN]?)(\d+)")
_CAN = re.compile(r"(FD)?CAN(\d*)_(RX|TX)")
# #465 — the RP2040's PWM slices and bare ADC inputs; the ESP32 family's LEDC
# channels, ADC units (1-based, Zephyr labels them from adc0) and CAN controller
_SLICE = re.compile(r"PWM(\d+)_([AB])")
_BARE_ADC = re.compile(r"ADC(\d)")
_LEDC = re.compile(r"LEDC_CH(\d+)")
_ESP_ADC = re.compile(r"ADC([12])_CH(\d+)")
_TWAI = re.compile(r"TWAI_(RX|TX)")
_OTHER_TIMER = re.compile(r"(LP)?TIM\d*_(ETR|BKIN\d?|BKIN\d?_COMP\d|OUT|IN\d)")


def _pwm_fn(m: re.Match, part: str) -> dict:
    inst, ch, comp = int(m.group(1)), int(m.group(2)), bool(m.group(3))
    return {"kind": "pwm", "peripheral": f"timers{inst}", "label": f"pwm{inst}",
            "signal": f"ch{ch}{'n' if comp else ''}", "channel": ch,
            "complementary": comp, "function": part}


def _adc_fn(m: re.Match, part: str) -> dict:
    digits, leg, ch = m.group(1), m.group(2), int(m.group(3))
    problem = None
    if len(digits) > 1:
        problem = (f"{part} is one input shared by "
                   f"{', '.join('ADC' + d for d in digits)}; which converter "
                   f"samples it is firmware's choice, not the schematic's")
    elif leg == "N":
        problem = (f"{part} is the negative leg of a differential input; this "
                   f"skeleton writes single-ended channels only")
    if problem:
        return {"kind": "adc", "function": part, "problem": problem}
    return {"kind": "adc", "peripheral": f"adc{digits}", "signal": f"in{ch}",
            "channel": ch, "function": part}


def _can_fn(m: re.Match, part: str) -> dict:
    fd, inst, sig = m.group(1), m.group(2), m.group(3).lower()
    if not inst:
        return {"kind": "can", "function": part, "problem": (
            f"{part} names no CAN instance; the node label (can1?) and the "
            f"pinctrl node are in the SoC's files, not in this name")}
    return {"kind": "can", "peripheral": f"{'fdcan' if fd else 'can'}{inst}",
            "signal": sig, "function": part}


def _timer_fn(_m: re.Match, part: str) -> dict:
    return {"kind": "timer", "function": part, "problem": (
        f"the pin carries {part}, which is not a PWM output; this "
        f"skeleton writes timer channels (TIMn_CHm) only")}


def _slice_fn(m: re.Match, part: str) -> dict:
    ch = 2 * int(m.group(1)) + "AB".index(m.group(2))
    return {"kind": "pwm", "peripheral": "pwm", "signal": f"ch{ch}", "channel": ch,
            "complementary": False, "function": part}


def _bare_adc_fn(m: re.Match, part: str) -> dict:
    ch = int(m.group(1))
    return {"kind": "adc", "peripheral": "adc", "signal": f"in{ch}", "channel": ch,
            "function": part}


def _ledc_fn(m: re.Match, part: str) -> dict:
    ch = int(m.group(1))
    return {"kind": "pwm", "peripheral": "ledc0", "signal": f"ch{ch}", "channel": ch,
            "complementary": False, "function": part}


def _esp_adc_fn(m: re.Match, part: str) -> dict:
    ch = int(m.group(2))
    return {"kind": "adc", "peripheral": f"adc{int(m.group(1)) - 1}", "signal": f"in{ch}",
            "channel": ch, "function": part}


def _twai_fn(m: re.Match, part: str) -> dict:
    return {"kind": "can", "peripheral": "twai", "signal": m.group(1).lower(),
            "function": part}


_READERS = ((_PWM, _pwm_fn), (_ADC, _adc_fn), (_CAN, _can_fn), (_OTHER_TIMER, _timer_fn),
            (_SLICE, _slice_fn), (_BARE_ADC, _bare_adc_fn), (_LEDC, _ledc_fn),
            (_ESP_ADC, _esp_adc_fn), (_TWAI, _twai_fn))


def classify(function: str) -> dict | None:
    """``'TIM1_CH2'`` → ``{kind: 'pwm', peripheral: 'timers1', signal: 'ch2',
    channel: 2, function: 'TIM1_CH2'}``; a recognised function the name
    leaves open → ``{kind, function, problem}``; anything else → ``None``.
    ``a/b`` table entries are read part by part; a shared pin's pad
    qualifier (``TIM1_CH2 (PA9)``) is not read."""
    from silkrein.firmware.firmware.shared_pads import bare
    for part in bare(function).upper().split("/"):
        for rx, read in _READERS:
            m = rx.fullmatch(part)
            if m:
                return read(m, part)
    return None


# --------------------------------------------------------------------------
# devicetree
# --------------------------------------------------------------------------

def _block(text: str, indent: str) -> list[str]:
    from silkrein.firmware.firmware.zephyr_board import _block as block
    return block(text, indent)


def _pin_note(d: dict, indent: str, extra: str = "") -> str:
    return (f"{indent}/* {d['dts'][1:]}: pin {d['pin']} {Z._c(d['name'])}, "
            f"net {Z._c(d['net'])}{extra} */")


def _on_nets(ds: list, parts: dict, indent: str) -> list[str]:
    refs: list[str] = []
    for d in ds:
        for peer in d["peers"]:
            ref = peer.rpartition(".")[0]
            if ref not in refs:
                refs.append(ref)
    return _block("On these nets: " + (", ".join(
        f"{r} ({parts.get(r, {}).get('value') or '?'})" for r in refs) or "nothing else"),
        indent)


def _pwm(periph: str, ds: list, parts: dict) -> list[str]:
    label = ds[0]["label"]
    L = [f"&{periph} {{",
         *_block("TODO: st,prescaler = <N>; — the timer's input clock divider is "
                 "firmware's choice; the SoC .dtsi sets 0", "\t"),
         '\tstatus = "okay";', "", f"\t{label}: pwm {{",
         f"\t\tpinctrl-0 = <{' '.join(d['dts'] for d in ds)}>;"]
    L += [_pin_note(d, "\t\t", f" — channel {d['channel']}"
                    + (" (complementary output)" if d["complementary"] else ""))
          for d in ds]
    L += ['\t\tpinctrl-names = "default";', '\t\tstatus = "okay";']
    chans = ", ".join(str(d["channel"]) for d in ds)
    L += _block(f"TODO: period and polarity are the consumer's, not the board's: "
                f"pwms = <&{label} <channel> PWM_MSEC(<period>) PWM_POLARITY_NORMAL> "
                f"for channel {chans} — neither is in the schematic", "\t\t")
    if any(d["complementary"] for d in ds):
        L += _block("a complementary output (CHxN) also needs STM32_PWM_COMPLEMENTARY "
                    "in the consumer's flags", "\t\t")
    L += _on_nets(ds, parts, "\t\t")
    return [*L, "\t};", "};", ""]


def _adc(periph: str, ds: list, parts: dict) -> list[str]:
    L = [f"&{periph} {{", f"\tpinctrl-0 = <{' '.join(d['dts'] for d in ds)}>;"]
    L += [_pin_note(d, "\t", f" — channel {d['channel']}") for d in ds]
    L += ['\tpinctrl-names = "default";',
          *_block("TODO: st,adc-clock-source and st,adc-prescaler — the ADC clock "
                  "is firmware's choice; the binding requires both", "\t"),
          '\tstatus = "okay";', "\t#address-cells = <1>;", "\t#size-cells = <0>;"]
    for d in sorted(ds, key=lambda d: d["channel"]):
        L += ["", f"\tchannel@{d['channel']} {{", f"\t\treg = <{d['channel']}>;",
              *_block(f"TODO: zephyr,gain, zephyr,reference, zephyr,acquisition-time "
                      f"(required) and zephyr,resolution — pin {d['pin']} {d['name']}, "
                      f"net {d['net']}; what is connected says nothing about them",
                      "\t\t"),
              "\t};"]
    L += _on_nets(ds, parts, "\t")
    return [*L, "};", ""]


def _can(periph: str, ds: list, parts: dict) -> list[str]:
    L = [f"&{periph} {{", f"\tpinctrl-0 = <{' '.join(d['dts'] for d in ds)}>;"]
    L += [_pin_note(d, "\t") for d in ds]
    L += ['\tpinctrl-names = "default";', '\tstatus = "okay";']
    have = {d["signal"] for d in ds}
    if have != {"rx", "tx"}:
        miss = ({"rx", "tx"} - have).pop().upper()
        L += _block(f"TODO: {periph} {miss} was not derived (see the TODO list); a "
                    f"CAN controller needs both pins", "\t")
    L += _block("TODO: bitrate = <N>; (and sample-point) — not in the schematic; and "
                "phys = <&transceiver> if the transceiver has a standby or enable "
                "pin", "\t")
    L += _on_nets(ds, parts, "\t")
    return [*L, "};", ""]


_ORDER = {"pwm": 0, "adc": 1, "can": 2}
_WRITERS = {"pwm": _pwm, "adc": _adc, "can": _can}


def nodes(groups: dict[str, list], parts: dict, family: str = "stm32") -> list[str]:
    """The devicetree for every derived timer / ADC / CAN peripheral, in
    peripheral-kind then instance order. nRF PWM / SAADC: SR-2675; RP2040 and
    ESP32: #465."""
    if family in ("rp2", "esp32"):
        from silkrein.firmware.firmware.zephyr_flat_dts import nodes as flat_nodes
        return flat_nodes(groups, parts, family)
    if family == "nrf":
        from silkrein.firmware.firmware.zephyr_nrf_periph import nodes as nrf_nodes
        return nrf_nodes(groups, parts)
    def key(item):
        periph, ds = item
        return (_ORDER[ds[0]["kind"]], int(re.sub(r"\D", "", periph) or 0), periph)
    L: list[str] = []
    for periph, ds in sorted(groups.items(), key=key):
        ds.sort(key=lambda d: (d.get("channel", 0), d["signal"]))
        L += _WRITERS[ds[0]["kind"]](periph, ds, parts)
    return L
