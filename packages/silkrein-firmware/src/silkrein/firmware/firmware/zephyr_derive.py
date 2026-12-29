"""SR-2597 — which peripheral signal each MCU pin carries, for the Zephyr
skeleton, and the devicetree spelling of it.

SR-2585 derived a pin only when the NET NAME spelled peripheral, instance and
signal. A real board rarely does (``BQ25622_I2C_SCL``); on ``solar_charger``
that left 34 TODO rows and nothing derived. The instance is not the
schematic's to name on an STM32 — it follows from the pin — so it is read
from the MCU's pin-function table instead:

    what the net name / far-end pin asks for  ∩  what the pin can do

One candidate left: derived, with the evidence. Two: a TODO that names both.
The intersection is not computed here. It is ``pinmux.check_mcu`` — the code
``check_pinmux`` runs — so a pin this module derives is ``ok`` there by
construction, and a pin that is a violation or undetermined there is a TODO
here that quotes the reason.

The second half is the spelling (:func:`_name_nodes`): an STM32 pinctrl node
label is read from the SoC's ``-pinctrl.dtsi`` when a Zephyr workspace was
given (:mod:`zephyr_vendor`), spelled by ``genpinctrl``'s rule and marked
unchecked when not, and left as a TODO where that rule does not decide
(an F1 SPI node carries ``_master`` / ``_slave``).
"""
from __future__ import annotations

from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware import zephyr_flat
from silkrein.firmware.firmware import zephyr_periph as ZP
from silkrein.firmware.firmware.shared_pads import bare, coords
from silkrein.firmware.firmware.zephyr_vendor import is_stm32f1, nrf_facts, stm32_facts

__all__ = ["derive"]

_SOURCE_WORDS = {"kicad_symbol_alternates": "symbol alternate",
                 "stm32_open_pin_data": "ST open pin data",
                 "zephyr_pinctrl_dtsi": "Zephyr pinctrl node",
                 "pin_function_table": "pin-function table",
                 "datasheet_extraction": "datasheet extraction",
                 "builtin_rp2040_function_select": "RP2040 function-select table",
                 "builtin_esp32_gpio_matrix": "GPIO matrix"}
_SERIAL_ONLY = ("this skeleton writes UART / I2C / SPI, timer-channel PWM, ADC "
                "and CAN nodes only")


def _serial(function: str) -> tuple[str, dict] | None:
    """The UART/I2C/SPI reading of a table function (``'I2S2_CK/SPI2_SCK'`` →
    ``('SPI2_SCK', {...})``), or ``None`` for a timer, an ADC input, ..."""
    for part in bare(function).split("/"):
        sig = Z.net_signal(part)
        if sig and sig.get("kind") and sig.get("signal") and sig["instance"] is not None:
            return part, sig
    return None


def _ok_reason(row: dict) -> str:
    """An ``ok`` row that is still not written: a chip select, a timer, an
    analog input, or two candidates."""
    if row.get("required") == "GPIO":
        return str(row.get("basis"))
    resolved, candidates = row.get("resolved"), row.get("candidates") or []
    if resolved:
        return f"the pin carries {resolved} (ok in check_pinmux); {_SERIAL_ONLY}"
    if len(candidates) > 1:
        return (f"{len(candidates)} functions of this pin match {row.get('required')}: "
                f"{', '.join(candidates)} — the net name does not number the "
                f"instance and no other pin of the bus narrows it")
    if candidates:
        return f"the pin can be {candidates[0]} (ok in check_pinmux); {_SERIAL_ONLY}"
    return f"{row.get('required')}: ok in check_pinmux, but no single function was resolved"


def _todo_reason(row: dict) -> str:
    """Why a checked pin is not derived, in ``check_pinmux``'s own words."""
    status = row["status"]
    if status == "violation":
        return f"check_pinmux violation ({row.get('kind')}): {row.get('detail')}"
    return {"not_named": row.get("note") or Z._NO_SIGNAL,
            "undetermined": str(row.get("reason"))}.get(status) or _ok_reason(row)


def _one_function(row: dict) -> str | None:
    """The one function ``check_pinmux`` leaves this pin: its ``resolved``,
    or — for an analog input, which it lists as candidates — the only one."""
    if row["status"] != "ok":
        return None
    if row.get("resolved"):
        return row["resolved"]
    cands = row.get("candidates") or []
    if row.get("required") == "analog input" and len(cands) == 1:
        return cands[0]
    return None


def _from_check(mcu: dict, check: dict, table) -> tuple[list, list]:
    """STM32 with a pin-function table: every row is ``check_mcu``'s row."""
    rows = {r["pin"]: r for r in check["pins"]}
    source = _SOURCE_WORDS.get(table.kind, table.kind.replace("_", " "))
    derived, todo = [], []
    for pin in mcu["pins"]:
        row = rows.get(pin["pin"])
        gpio = Z.gpio_of("stm32", pin["name"])
        if row is None or gpio is None:
            continue                 # power, unconnected, fixed-function
        base = {"pin": pin["pin"], "name": pin["name"], "net": pin["net"],
                "peers": pin["peers"], "gpio": gpio}
        one = _one_function(row)
        pad, unshared = coords("stm32", pin["name"], one)
        if unshared:                 # #505: a shared pin, its pad not derived
            said = _todo_reason(row) if one is None else f"the pin carries {one}"
            todo.append({**base, "gpio": None, "reason": f"{said}; {unshared}",
                         **({"candidates": list(row["candidates"])}
                            if row.get("candidates") else {})})
            continue
        base["gpio"] = Z.gpio_of("stm32", pad)
        on = pin["name"] if pad == pin["name"] else f"{pad} (package pin {pin['name']})"
        hit = _serial(one) if one else None
        if hit is None:
            periph = ZP.classify(one) if one else None
            if periph is not None and "problem" not in periph:
                derived.append({**base, **periph, "source": table.kind, "basis": (
                    f"{row['basis']}; {source} {periph['function']} on {on}")})
                continue
            entry = {**base, "reason": periph["problem"] if periph else _todo_reason(row)}
            if row.get("candidates"):
                entry["candidates"] = list(row["candidates"])
            todo.append(entry)
            continue
        function, sig = hit
        derived.append({
            **base, "peripheral": f"{sig['word'].lower()}{sig['instance']}",
            "signal": sig["signal"], "function": function, "source": table.kind,
            "basis": f"{row['basis']}; {source} {function} on {on}"})
    return derived, todo


def _demote_unchecked(derived: list, todo: list, check: dict) -> None:
    """nRF: SR-2585's reading stands (the instance is the firmware's choice, so
    the net name has to give it) — minus whatever ``check_pinmux`` rejects,
    e.g. ``UART1`` on an nRF52832, which has one UART."""
    rows = {r["pin"]: r for r in check["pins"]}
    for d in list(derived):
        row = rows.get(d["pin"])
        if row is None or row["status"] == "ok":
            continue
        derived.remove(d)
        todo.append({k: d[k] for k in Z._FACTS} | {"reason": _todo_reason(row)})
    for t in todo:                   # a violation outranks "direction unknown"
        row = rows.get(t["pin"])
        if row is not None and row["status"] == "violation":
            t["reason"] = _todo_reason(row)


def _node_key(d: dict, f1: bool) -> tuple[str, str]:
    """``(function, pinctrl key)``; SR-2675: an F1 timer output's node carries
    its role (``tim1_ch1_pwm_out_pa8``), so its key is ``TIM1_CH1_PWM_OUT``."""
    function = d.setdefault(
        "function", f"{d['peripheral'].upper()}_{d['signal'].upper()}")
    return function, function + ("_PWM_OUT" if f1 and d.get("kind") == "pwm" else "")


def _f1_remaps(derived: list, nodes: dict) -> dict:
    """SR-2703: :func:`zephyr_f1_remap.agree` over every derived F1 pin."""
    from silkrein.firmware.firmware.zephyr_f1_remap import agree
    pins = []
    for d in derived:
        port, idx = d["gpio"]
        function, key = _node_key(d, True)
        pins.append({"pin": d["pin"], "name": d["name"], "function": function,
                     "names": nodes.get((f"P{port.upper()}{idx}", key), [])})
    return agree(pins)


def _name_nodes(family: str, mcu: dict, derived: list, todo: list, facts: dict) -> None:
    """Give every derived pin its devicetree spelling (``dts``), or move it
    to ``todo`` when the spelling is not decided."""
    nodes = facts.get("nodes")
    pinctrl_file = (facts.get("pinctrl_dtsi") or {}).get("value")
    f1 = family == "stm32" and is_stm32f1(mcu)
    remap = _f1_remaps(derived, nodes) if f1 and nodes is not None else {}
    for d in list(derived):
        port, idx = d["gpio"]
        if family == "nrf" and "dts" in d:
            continue                 # PWM / SAADC (SR-2675) spell their own
        if family == "nrf":
            d["dts"] = f"NRF_PSEL({Z._NRF_FUNC[d['signal']]}, {port}, {idx})"
            d["node_checked"] = True
            d["node_basis"] = "NRF_PSEL(<function>, <port>, <pin>) from nrf-pinctrl.h"
            continue
        function, key = _node_key(d, f1)
        pad, lower = f"P{port.upper()}{idx}", key.lower()
        problem, pick = None, remap.get(d["pin"], {})
        if "problem" in pick:
            problem = f"<{pinctrl_file}>: {pick['problem']}"
        elif nodes is not None:
            names = pick.get("names", nodes.get((pad, key), []))
            if len(names) == 1:
                d.update(dts=f"&{names[0]}", node_checked=True,
                         node_basis=f"node {names[0]} in <{pinctrl_file}>"
                         + (f"; {pick['note']}" if "note" in pick else ""))
                continue
            problem = (
                f"<{pinctrl_file}> has {len(names)} nodes for {function} on {pad}: "
                f"{', '.join(names)} — which one ("
                + ("plain or remapped: the timer's AFIO remap must agree across its "
                   "pins" if d.get("kind") == "pwm" else "SPI master or slave")
                + ") is not in the schematic" if names else
                f"<{pinctrl_file}> has no node for {function} on {pad}")
        elif f1 and (Z.net_signal(function) or {}).get("kind") == "spi":
            problem = (
                f"{function} on {pad}: STM32F1 spells the SPI role into the node — "
                f"{lower}_master_p{port}{idx} or {lower}_slave_p{port}{idx} "
                f"(with _remapN before the role on a remapped pad); master or "
                f"slave is not in the schematic")
        if problem is not None:
            derived.remove(d)
            todo.append({k: d[k] for k in Z._FACTS} | {
                "reason": problem, "function": function}
                | ({"violation": pick["violation"]} if "violation" in pick else {}))
            continue
        d.update(dts=f"&{lower}_p{port}{idx}", node_checked=False, node_basis=(
            "spelled by hal_stm32 genpinctrl's rule <signal>_p<port><pin>; not "
            "checked against the SoC's -pinctrl.dtsi (no Zephyr workspace given)"
            + ("; on STM32F1 a remapped pad's node carries _remapN" if f1 else "")))


def _derive_flat(mcu: dict, pin_map: dict, table, tree) -> dict:
    """RP2040 / ESP32 (#465): the built-in table stands in when none is given."""
    from silkrein.firmware.firmware.pinmux import check_mcu
    table = table if table is not None else zephyr_flat.table_for(mcu)
    check = check_mcu(mcu, pin_map, table)
    derived, todo = zephyr_flat.derive_rows(mcu, check, table, pin_map)
    facts = zephyr_flat.facts(mcu, tree)
    zephyr_flat.name_macros(mcu, derived, todo, facts)
    return _result(mcu, pin_map, derived, todo, facts, check, table, tree)


def _result(mcu: dict, pin_map: dict, derived: list, todo: list, facts: dict,
            check: dict | None, table, tree) -> dict:
    order = {r["pin"]: i for i, r in enumerate(mcu["pins"])}
    todo.sort(key=lambda t: order[t["pin"]])
    derived.sort(key=lambda d: order[d["pin"]])
    # check_pinmux's warnings; the net-name reader's own where no table was read
    warnings = check["warnings"] if check is not None else [
        f"{mcu['ref']} {t['warning']}" for t in todo if "warning" in t]
    return {"family": mcu["family"], "warnings": warnings, "derived": derived,
            "todo": todo, "facts": facts,
            "check": check, "table": table, "tree": tree,
            "parts": pin_map.get("parts", {}), "netlist": pin_map.get("netlist"),
            "mcu_refs": pin_map.get("mcu_refs", ())}


def derive(mcu: dict, pin_map: dict, table=None, tree=None) -> dict:
    """``{family, derived, todo, facts, check, table, tree}`` for one MCU.

    ``derived`` rows: ``pin, name, net, peers, gpio, peripheral, signal,
    function, basis, dts, node_checked, node_basis``. ``todo`` rows: the same
    facts and ``reason``.
    """
    family = mcu["family"]
    if family in zephyr_flat.FAMILIES:
        return _derive_flat(mcu, pin_map, table, tree)
    check = None
    if table is None:
        derived, todo = Z._resolve(family, mcu, pin_map)
    else:
        from silkrein.firmware.firmware.pinmux import check_mcu
        check = check_mcu(mcu, pin_map, table)
        if family == "stm32":
            derived, todo = _from_check(mcu, check, table)
        else:
            derived, todo = Z._resolve(family, mcu, pin_map)
            _demote_unchecked(derived, todo, check)
            from silkrein.firmware.firmware.zephyr_nrf_periph import from_check
            from_check(derived, todo, check, tree)
    facts = stm32_facts(mcu, tree) if family == "stm32" else nrf_facts(mcu, tree)
    _name_nodes(family, mcu, derived, todo, facts)
    if family == "stm32":
        from silkrein.firmware.firmware.zephyr_f1_can import resolve
        resolve(mcu, derived, todo, facts, tree, check)
    return _result(mcu, pin_map, derived, todo, facts, check, table, tree)
