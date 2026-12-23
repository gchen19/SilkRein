"""#465 — RP2040 and ESP32 / ESP32-S3 / ESP32-C3 in the Zephyr skeleton: which
part is covered, which signal each pin carries, and its pinctrl macro.

The two families number their GPIOs flat (``GPIO4``) and write pinctrl as
macros in a group (``<UART0_TX_P0>``, ``<UART0_TX_GPIO1>``). The rule is the
STM32 one (:mod:`zephyr_derive`): a pin is derived when ``check_pinmux`` leaves
it ONE function, and is a TODO otherwise, so the two tools cannot disagree.

* RP2040 — a pin has one UART, one SPI, one I2C and one PWM function
  (:mod:`rp2040_functions`), so ``SENSOR_I2C_SDA`` on GPIO4 is ``I2C0_SDA``
  and ``LED_PWM`` on GPIO25 is ``PWM4_B``.
* ESP32 family — the GPIO matrix carries any signal to any pin that can drive
  it (:mod:`esp32_matrix`), so the unit is the net name's (``UART1_TX``), or the
  only one the chip has (``SENSOR_SDA`` on an ESP32-C3); otherwise it is
  firmware's choice and a TODO that names the candidates.

SPI data nets shared with another MCU stay a TODO on both: which side is the
controller decides the pin's direction, and no schematic says it.

The macro is spelled by the header's own rule. With a Zephyr workspace the
name must be ``#define``\\ d in that header and the peripheral's label must be in
the SoC ``.dtsi``; without one, both are marked not checked.
"""
from __future__ import annotations

import re
from pathlib import Path

from silkrein.firmware.firmware import esp32_matrix, rp2040_functions
from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware import zephyr_periph as ZP
from silkrein.firmware.firmware.zephyr_vendor import ZephyrTree, _grep_one, fact

__all__ = ["COVERED", "FAMILIES", "derive_rows", "facts", "gpio_number", "name_macros",
           "refusal", "table_for"]

FAMILIES = frozenset({"rp2", "esp32"})
COVERED = "Nordic nRF, STM32, RP2040, ESP32, ESP32-S3 and ESP32-C3"

_RP2_GPIO = re.compile(r"(?:GPIO|GP)(\d{1,2})")
_DEFINE = re.compile(r"^#define\s+(\w+)\b", re.MULTILINE)
_LABEL = re.compile(r"^\s*(\w+):\s*[\w-]+(?:@[0-9a-f]+)?\s*\{", re.MULTILINE)


# --------------------------------------------------------------------------
# what is covered
# --------------------------------------------------------------------------

def _is_rp2040(mcu: dict) -> bool:
    return rp2040_functions.builtin_table(mcu) is not None


def refusal(mcu: dict) -> dict | None:
    """``None`` for a part the Zephyr skeleton covers, else ``{reason,
    missing}``: coverage is per PART here, not per family."""
    family = mcu["family"]
    missing: list[str] = []
    if family in ("nrf", "stm32"):
        return None
    if family == "rp2":
        if _is_rp2040(mcu):
            return None
        missing = [("a pin-function table for this part: RP2350 selects functions F0-F11, "
                    "another table than the RP2040's F1-F9, and only the RP2040's is built in"),
                   ("the CPU cluster: Zephyr builds an RP2350 board for the Cortex-M33 or the "
                    "Hazard3 cores of an RP2350A or RP2350B, and has a devicetree per choice")]
    elif family == "esp32":
        chip, name = esp32_matrix.chip_of(mcu)
        if chip is not None:
            return None
        missing = ([f"a Zephyr SoC: Zephyr has none for {name}"]
                   if re.search(r"82(66|85)", name) else
                   [(f"the pin limits of {name} (which pads exist, which the flash runs on, "
                     f"which are sampled at reset, how many units it has); built in are "
                     f"{', '.join(c.title for c in esp32_matrix.CHIPS.values())}")])
    return {"reason": (f"zephyr output covers {COVERED} only; use format='json', "
                       f"'c_header' or 'linux_dts' for this part"),
            **({"missing": missing} if missing else {})}


def table_for(mcu: dict):
    """The built-in pin-function table of a covered part."""
    return rp2040_functions.builtin_table(mcu) or esp32_matrix.builtin_table(mcu)


def gpio_number(mcu: dict, pin_name: str) -> int | None:
    """The flat GPIO number a pin name means on this part."""
    if mcu["family"] == "esp32":
        chip, _name = esp32_matrix.chip_of(mcu)
        return esp32_matrix.gpio_number(chip, pin_name) if chip else None
    for m in _RP2_GPIO.finditer((pin_name or "").upper()):
        if int(m.group(1)) < 30:
            return int(m.group(1))
    return None


def _can_carry(mcu: dict, gpio: int, function: str) -> bool:
    if mcu["family"] == "esp32":
        chip, _name = esp32_matrix.chip_of(mcu)
        return chip is not None and function in esp32_matrix.pin_functions(chip, gpio)
    return function in rp2040_functions.rp2040_entries()[gpio]["functions"]


# --------------------------------------------------------------------------
# rows
# --------------------------------------------------------------------------

def _reason(mcu: dict, row: dict) -> str:
    """:func:`zephyr_derive._todo_reason`, except where the open choice is the
    matrix's: no other pin of the bus could narrow it."""
    from silkrein.firmware.firmware.zephyr_derive import _todo_reason
    cands = row.get("candidates") or []
    if mcu["family"] != "esp32" or row["status"] != "ok" or row.get("resolved") \
            or len(cands) < 2:
        return _todo_reason(row)
    units = sorted({c.rsplit("_", 1)[0] for c in cands})
    if all(c.startswith("LEDC_") for c in cands):
        return (f"the net says PWM and names no channel; any of the "
                f"{len(cands)} LEDC channels can drive this pin, so the channel is "
                f"firmware's choice (a net named LEDC_CH0 would settle it)")
    return (f"{row.get('required')}, but the net name does not number the unit; the GPIO "
            f"matrix lets this pin be {' or '.join(cands)}, so {' / '.join(units)} is "
            f"firmware's choice")


def _settled(mcu: dict, base: dict, row: dict, one: str, gpio: int, others: set,
             table) -> tuple[dict | None, str]:
    """``(derived row, "")`` for a pin with one function, or ``(None, why)``."""
    from silkrein.firmware.firmware.zephyr_derive import _SERIAL_ONLY, _SOURCE_WORDS, _serial
    if not _can_carry(mcu, gpio, one):
        return None, (f"{table.kind} says {one}, which GPIO{gpio} of this chip cannot carry "
                      f"(or a name this tool does not read)")
    source = _SOURCE_WORDS.get(table.kind, table.kind.replace("_", " "))
    said = {"source": table.kind, "function": one,
            "basis": f"{row['basis']}; {source}: {one} on {base['name']}",
            "chip": _soc(mcu)["name"]}
    hit = _serial(one)
    if hit is not None or one.startswith("SPI"):
        from silkrein.firmware.firmware.pinmux import _parse_function
        sig = _parse_function(one)[0]
        shared = sorted({p.rpartition(".")[0] for p in base["peers"]} & others)
        if sig["kind"] == "spi" and shared:
            return None, (f"the SPI bus is shared with another MCU ({', '.join(shared)}): "
                          f"controller or peripheral is not in the schematic, and it "
                          f"decides which data pin sends")
        return {**base, **said, "peripheral": f"{sig['word'].lower()}{sig['instance']}",
                "signal": sig["signal"]}, ""
    periph = ZP.classify(one)
    if periph is None or "problem" in periph:
        return None, f"the pin carries {one} (ok in check_pinmux); {_SERIAL_ONLY}"
    return {**base, **said, **periph}, ""


def derive_rows(mcu: dict, check: dict, table, pin_map: dict) -> tuple[list, list]:
    """``(derived, todo)`` — every GPIO of the MCU that is on a net."""
    from silkrein.firmware.firmware.zephyr_derive import _one_function
    rows = {r["pin"]: r for r in check["pins"]}
    others = set(pin_map.get("mcu_refs", ())) - {mcu["ref"]}
    derived, todo = [], []
    for pin in mcu["pins"]:
        if pin["kind"] != "signal" or pin["status"] in ("unconnected", "no_connect"):
            continue
        gpio = gpio_number(mcu, pin["name"])
        if gpio is None:
            continue                 # QSPI_SCLK, RUN, EN, XTAL_P: no GPIO
        base = {"pin": pin["pin"], "name": pin["name"], "net": pin["net"],
                "peers": pin["peers"], "gpio": (str(gpio // 32), gpio % 32)}
        row = rows.get(pin["pin"])
        if row is None:
            todo.append({**base, "reason": _not_offered(mcu, gpio)})
            continue
        one = _one_function(row)
        got, why = (_settled(mcu, base, row, one, gpio, others, table) if one
                    else (None, _reason(mcu, row)))
        if got is not None:
            derived.append(got)
            continue
        todo.append({**base, "reason": why,
                     **({"candidates": list(row["candidates"])}
                        if row.get("candidates") else {})})
    return derived, todo


def _not_offered(mcu: dict, gpio: int) -> str:
    chip = esp32_matrix.chip_of(mcu)[0] if mcu["family"] == "esp32" else None
    notes = [s for _k, s in esp32_matrix.limit_notes(chip, gpio)] if chip else []
    return "; ".join(notes) or f"GPIO{gpio} is not in the pin-function table"


# --------------------------------------------------------------------------
# the vendor's files
# --------------------------------------------------------------------------

def _soc(mcu: dict) -> dict:
    """Where Zephyr keeps this part's files, and what it calls it."""
    if mcu["family"] == "rp2":
        return {"title": "RP2040", "dtsi": "raspberrypi/rpi_pico/rp2040.dtsi", "arch": "arm",
                "header": "zephyr/dt-bindings/pinctrl/rpi-pico-rp2040-pinctrl.h",
                "symbol": "SOC_RP2040", "name": "rp2040", "vendor": "raspberrypi",
                "cluster": None}
    chip = esp32_matrix.chip_of(mcu)[0].name
    return {"title": esp32_matrix.CHIPS[chip].title, "dtsi": f"espressif/{chip}/{chip}.dtsi",
            "arch": "riscv" if chip == "esp32c3" else "xtensa",
            "header": f"zephyr/dt-bindings/pinctrl/{chip}-pinctrl.h",
            "symbol": f"SOC_{chip.upper()}", "name": chip, "vendor": "espressif",
            # two cores: Zephyr builds one image per core; the skeleton is for
            # the one that boots
            "cluster": None if chip == "esp32c3" else "procpu"}


def _file_fact(rel: str, path: Path | None, what: str) -> dict:
    if path is None:
        return fact(rel, False, f"Zephyr's name for the {what}; no Zephyr workspace to "
                                f"check it against")
    if path.is_file():
        return fact(rel, True, f"{path} exists")
    return fact(None, True, f"{path} does not exist",
                f"#include the {what}: {rel} is not in this Zephyr")


def _header_macros(path: Path) -> set[str]:
    """Every ``#define`` of a pinctrl header and the headers beside it that it
    includes (the RP2040's macros are in ``rpi-pico-pinctrl-common.h``)."""
    out: set[str] = set()
    queue, seen = [path], set()
    while queue:
        p = queue.pop()
        if p in seen or not p.is_file():
            continue
        seen.add(p)
        text = p.read_text(encoding="utf-8", errors="replace")
        out |= set(_DEFINE.findall(text))
        queue += [path.parent / m for m in
                  re.findall(r'^#include\s+[<"](?:[\w./-]*/)?([\w-]+\.h)[">]', text, re.MULTILINE)]
    return out


def facts(mcu: dict, tree: ZephyrTree | None) -> dict:
    """``{part, soc_dtsi, pinctrl_header, kconfig_soc, soc_name, macros,
    labels, cluster, arch}``; ``macros`` and ``labels`` are ``None`` where
    there was no file to read them from."""
    soc = _soc(mcu)
    dts = tree.base / "dts" / soc["arch"] / soc["dtsi"] if tree else None
    hdr = tree.base / "include" / soc["header"] if tree else None
    out = {"part": soc, "soc_dtsi": _file_fact(soc["dtsi"], dts, "SoC .dtsi"),
           "pinctrl_header": _file_fact(soc["header"], hdr, "pinctrl macros"),
           "cluster": soc["cluster"], "macros": None, "labels": None}
    if tree is None:
        rule = "Zephyr's own name for this SoC; no Zephyr workspace to check it against"
        return {**out, "kconfig_soc": fact(soc["symbol"], False, rule),
                "soc_name": fact(soc["name"], False, rule)}
    if hdr.is_file():
        out["macros"] = _header_macros(hdr)
    if dts.is_file():
        out["labels"] = {m for f in dts.parent.glob("*.dtsi")
                         if f.name in (dts.name, f"{soc['name']}_common.dtsi")
                         for m in _LABEL.findall(f.read_text(encoding="utf-8",
                                                             errors="replace"))}
    root = tree.base / "soc" / soc["vendor"]
    found = _grep_one(sorted(root.rglob("Kconfig.soc")), r"^config {}\s*$", [soc["symbol"]])
    out["kconfig_soc"] = (
        fact(soc["symbol"], True, f"config {soc['symbol']} in {root}") if found else
        fact(None, True, f"searched {root}/**/Kconfig.soc",
             f"select the SoC symbol: {soc['symbol']} is not defined in this Zephyr"))
    listed = _grep_one(sorted(root.rglob("soc.yml")), r"^\s*-\s*name:\s*{}\s*$", [soc["name"]])
    out["soc_name"] = (
        fact(soc["name"], True, f"listed in a soc.yml under {root}") if listed else
        fact(None, True, f"searched {root}/**/soc.yml",
             f"socs: - name: {soc['name']} is not in a soc.yml of this Zephyr"))
    return out


# --------------------------------------------------------------------------
# the macro
# --------------------------------------------------------------------------

def macro(family: str, function: str, gpio: int) -> str | None:
    """The pinctrl macro that puts ``function`` on ``gpio``; ``None`` for an
    ESP32 ADC input, which has no pinctrl entry."""
    if family == "rp2":
        m = re.fullmatch(r"PWM(\d)_([AB])", function)
        if m:
            return f"PWM_{m.group(1)}{m.group(2)}_P{gpio}"
        m = re.fullmatch(r"ADC(\d)", function)
        return f"ADC_CH{m.group(1)}_P{gpio}" if m else f"{function}_P{gpio}"
    if function.startswith("ADC"):
        return None
    return f"{re.sub(r'^SPI', 'SPIM', function)}_GPIO{gpio}"


def _problem(d: dict, name: str | None, facts: dict) -> str | None:
    if facts["labels"] is not None and d["peripheral"] not in facts["labels"]:
        return (f"<{facts['soc_dtsi']['value']}> has no node labelled {d['peripheral']} "
                f"for {d['function']}")
    if name is not None and facts["macros"] is not None and name not in facts["macros"]:
        return f"<{facts['pinctrl_header']['value']}> does not define {name}"
    return None


def name_macros(mcu: dict, derived: list, todo: list, facts: dict) -> None:
    """Give every derived pin its macro (``dts``), or move it to ``todo``
    when the given Zephyr does not have the macro or the node."""
    header = facts["pinctrl_header"]
    for d in list(derived):
        gpio = 32 * int(d["gpio"][0]) + d["gpio"][1]
        name = macro(mcu["family"], d["function"], gpio)
        why = _problem(d, name, facts)
        if why is not None:
            derived.remove(d)
            todo.append({k: d[k] for k in Z._FACTS} | {"reason": why,
                                                       "function": d["function"]})
            continue
        d["dts"] = name or f"&{d['peripheral']} channel@{d['channel']}"
        if name is None:
            d["node_checked"] = facts["labels"] is not None
            d["node_basis"] = (f"{d['function']} is a fixed input of GPIO{gpio}; Zephyr numbers "
                               f"the ADC units from 0")
            continue
        d["node_checked"] = facts["macros"] is not None
        d["node_basis"] = (
            f"{name} is defined in <{header['value']}>" if facts["macros"] is not None else
            f"spelled by the rule of <{header['value'] or _soc(mcu)['header']}>; not checked "
            f"against it (no Zephyr workspace given)")
