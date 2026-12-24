"""SR-2675 — PWM and SAADC in the nRF Zephyr skeleton.

The two are opposite cases, and the rule (written only with exactly one
candidate) treats them so:

* **PWM** routes to ANY GPIO through PSEL, so the pin says nothing about
  the instance or the channel. Only a net that spells both — ``PWM0_OUT1``
  (or ``PWM0_CH1``) — is written: ``NRF_PSEL(PWM_OUT1, <port>, <pin>)`` in a
  ``pwm0_default`` group and ``&pwm0`` enabled. ``LED_PWM`` is a TODO that
  says the choice is firmware's. A channel past OUT3, an instance the SoC
  lacks, and two pins on one channel are ``check_pinmux`` violations
  (:mod:`pinmux_kind`) and stay TODOs quoting it.
* **SAADC** inputs are FIXED pins: ``AINn`` is one GPIO, and the symbol says
  which (``P0.02/AIN0`` — the Nordic model of :mod:`pin_functions`). A net
  that asks for an analog input (``VBAT_AIN``, ``AIN3``, ``BATT_SENSE``) on
  that pin gives ``&adc { channel@n { zephyr,input-positive =
  <NRF_SAADC_AINn>; }; }``; on a pin with no AIN it is a ``check_pinmux``
  violation and a TODO. The channel index is the AIN number — one choice
  among eight equally valid ones, made so the board is reproducible, and
  the comment says so.

What neither says, and so stays a TODO: the PWM period and polarity (the
consumer's ``pwms`` cells; inversion is ``nordic,invert`` in the psels), the
SAADC gain, reference, acquisition time and resolution.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import zephyr as Z

__all__ = ["from_check", "nodes"]

_PWM = re.compile(r"PWM(\d+)_OUT(\d)")
_AIN = re.compile(r"AIN(\d+)")


def _row_ain(row: dict) -> str | None:
    """The one AINn ``check_pinmux`` leaves this pin, or ``None``."""
    if row["status"] != "ok":
        return None
    one = row.get("resolved")
    if one is None and row.get("required") == "analog input":
        cands = row.get("candidates") or []
        one = cands[0] if len(cands) == 1 else None
    return one if one and _AIN.fullmatch(one) else None


def _saadc_macro_checked(tree, n: int) -> tuple[bool, str]:
    if tree is None:
        return False, ("NRF_SAADC_AIN<n> from zephyr/dt-bindings/adc/nrf-saadc.h; "
                       "not checked (no Zephyr workspace given)")
    hdr = tree.base / "include" / "zephyr" / "dt-bindings" / "adc" / "nrf-saadc.h"
    ok = hdr.is_file() and re.search(rf"^#define NRF_SAADC_AIN{n}\b",
                                     hdr.read_text(errors="replace"), re.MULTILINE)
    return bool(ok), (f"NRF_SAADC_AIN{n} defined in {hdr}" if ok else
                      f"NRF_SAADC_AIN{n} is not defined in {hdr}")


def from_check(derived: list, todo: list, check: dict | None, tree=None) -> None:
    """Move the PWM / SAADC pins ``check_pinmux`` settled from ``todo`` to
    ``derived``; give the others ``check_pinmux``'s reason."""
    if check is None:
        return
    rows = {r["pin"]: r for r in check["pins"]}
    for t in list(todo):
        row = rows.get(t["pin"])
        if row is None:
            continue
        facts = {k: t[k] for k in Z._FACTS}
        pwm = _PWM.fullmatch(row.get("resolved") or "") if row["status"] == "ok" else None
        ain = _row_ain(row)
        if pwm:
            inst, ch = int(pwm.group(1)), int(pwm.group(2))
            port, idx = t["gpio"]
            todo.remove(t)
            derived.append({**facts, "kind": "pwm", "peripheral": f"pwm{inst}",
                            "signal": f"out{ch}", "channel": ch, "complementary": False,
                            "function": f"PWM{inst}_OUT{ch}", "basis": row["basis"],
                            "dts": f"NRF_PSEL(PWM_OUT{ch}, {port}, {idx})",
                            "node_checked": True,
                            "node_basis": "NRF_PSEL(PWM_OUT<m>, <port>, <pin>) from nrf-pinctrl.h"})
        elif ain:
            n = int(_AIN.fullmatch(ain).group(1))
            checked, why = _saadc_macro_checked(tree, n)
            todo.remove(t)
            derived.append({**facts, "kind": "adc", "peripheral": "adc", "signal": f"ain{n}",
                            "channel": n, "function": ain,
                            "basis": f"{row['basis']}; {ain} is fixed on {t['name']} "
                                     f"(Nordic: analog inputs are fixed pins)",
                            "dts": f"NRF_SAADC_AIN{n}", "node_checked": checked,
                            "node_basis": why})
        elif t["reason"].startswith(Z._NO_DIRECTION):     # it names both NRF_PSEL readings
            t["reason"] += f"; {row['note']}" if row.get("note") else ""
        elif row["status"] in ("ok", "not_named") and row.get("note"):
            t["reason"] = row["note"]
        elif row["status"] == "undetermined":
            t["reason"] = str(row.get("reason"))


# --------------------------------------------------------------------------
# devicetree
# --------------------------------------------------------------------------

def _on_nets(ds: list, parts: dict, indent: str) -> list[str]:
    from silkrein.firmware.firmware.zephyr_periph import _on_nets as on_nets
    return on_nets(ds, parts, indent)


def _block(text: str, indent: str) -> list[str]:
    from silkrein.firmware.firmware.zephyr_board import _block as block
    return block(text, indent)


def _note(d: dict, indent: str) -> str:
    return (f"{indent}/* {d['signal']}: pin {d['pin']} {Z._c(d['name'])}, "
            f"net {Z._c(d['net'])} */")


def _pwm(periph: str, ds: list, parts: dict) -> list[str]:
    L = [f"&{periph} {{", f"\tpinctrl-0 = <&{periph}_default>;",
         '\tpinctrl-names = "default";', '\tstatus = "okay";']
    L += [_note(d, "\t") for d in ds]
    chans = ", ".join(str(d["channel"]) for d in ds)
    L += _block(f"TODO: period and polarity are the consumer's, not the board's: "
                f"pwms = <&{periph} <channel> PWM_MSEC(<period>) PWM_POLARITY_NORMAL> "
                f"for channel {chans}; an inverted output is nordic,invert in the "
                f"psels — neither is in the schematic", "\t")
    L += _block("TODO: pinctrl-1 and a <periph>_sleep group if the application uses "
                "device power management", "\t")
    L += _on_nets(ds, parts, "\t")
    return [*L, "};", ""]


def _adc(periph: str, ds: list, parts: dict) -> list[str]:
    L = [f"&{periph} {{", '\tstatus = "okay";', "\t#address-cells = <1>;",
         "\t#size-cells = <0>;"]
    for d in sorted(ds, key=lambda d: d["channel"]):
        n = d["channel"]
        L += ["", f"\tchannel@{n} {{", f"\t\treg = <{n}>;",
              f"\t\tzephyr,input-positive = <NRF_SAADC_AIN{n}>;",
              (f"\t\t/* AIN{n}: pin {d['pin']} {Z._c(d['name'])}, net {Z._c(d['net'])}; "
               f"channel index = AIN number (any 0-7 is valid) */"),
              *_block("TODO: zephyr,gain, zephyr,reference, zephyr,acquisition-time "
                      "(required) and zephyr,resolution — the input range and the "
                      "source impedance are not in the schematic", "\t\t"),
              "\t};"]
    L += _on_nets(ds, parts, "\t")
    return [*L, "};", ""]


def nodes(groups: dict[str, list], parts: dict) -> list[str]:
    """``&pwmN`` then ``&adc`` for the derived nRF pins."""
    L: list[str] = []
    for periph, ds in sorted(groups.items(), key=lambda kv: (kv[1][0]["kind"] != "pwm",
                                                             kv[0])):
        ds.sort(key=lambda d: d["channel"])
        L += (_pwm if ds[0]["kind"] == "pwm" else _adc)(periph, ds, parts)
    return L
