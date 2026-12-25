"""SR-2597 — the Zephyr board directory, written from one MCU's derived pins.

The file set is Zephyr's hardware-model-v2 board layout (the one Nordic's own
``west ncs-create-board`` templates fill in, minus what a schematic cannot
know):

==========================  ===============================================
``<board>.dts``             includes, ``/ { model; chosen }``, one node per
                            derived peripheral with its pinctrl and
                            ``status = "okay"``, the bus devices, LEDs, keys
                            and marked GPIO lines (:mod:`zephyr_lines`), then
                            the TODO list and the full pin table as comments
``<board>-pinctrl.dtsi``    nRF, RP2040, ESP32: the pin groups (an STM32
                            board references the SoC's predefined nodes)
``<board>_defconfig``       ``CONFIG_GPIO`` / ``CONFIG_SERIAL``
``board.yml``               board name and SoC
``Kconfig.<board>``         ``config BOARD_<BOARD>`` selecting the SoC
``Kconfig``                 RP2040: the boot code for its flash chip; ESP32:
                            the kernel heap its HAL needs
``Kconfig.defconfig``       RP2040: the clock its I2C driver divides
==========================  ===============================================

ESP32 and ESP32-S3 have two cores and Zephyr builds one image per core: the
files are ``<board>_procpu.dts`` / ``<board>_procpu_defconfig``, for the core that
boots (#465, :mod:`zephyr_flat_dts`).

Every line is either read off the schematic, read from the vendor's files
(:mod:`zephyr_vendor`), or a ``TODO`` comment that states what is missing.
``board.cmake`` (flash runner), any other ``Kconfig.defconfig`` and the twister
``<board>.yaml`` are not written: nothing in a schematic fills them.
"""
from __future__ import annotations

import re
import textwrap

from silkrein.firmware.firmware import zephyr as Z
from silkrein.firmware.firmware import zephyr_flat_dts as flat_dts
from silkrein.firmware.firmware import zephyr_lines as lines
from silkrein.firmware.firmware import zephyr_periph as ZP
from silkrein.firmware.firmware.zephyr_clusters import build_target
from silkrein.firmware.firmware.zephyr_flash import boot_flash
from silkrein.firmware.firmware.zephyr_flat import FAMILIES as FLAT

__all__ = ["board_name", "board_skeleton"]


def board_name(stem: str, ref: str | None = None) -> str:
    """A Zephyr board name (``[a-z0-9_]``, not starting with a digit) from
    the schematic's file stem, with the reference when a sheet has two MCUs."""
    name = re.sub(r"[^a-z0-9]+", "_", f"{stem}_{ref}".lower() if ref else stem.lower())
    name = name.strip("_") or "board"
    return f"board_{name}" if name[0].isdigit() else name


def _block(text: str, indent: str = "") -> list[str]:
    """``text`` as a C block comment wrapped to the page."""
    lines = textwrap.wrap(Z._c(text), 76 - len(indent)) or [""]
    if len(lines) == 1:
        return [f"{indent}/* {lines[0]} */"]
    return [f"{indent}/*"] + [f"{indent} * {ln}" for ln in lines] + [f"{indent} */"]


def _include(fact: dict, lead: str = "TODO: ") -> list[str]:
    if fact["value"] is None:
        return _block(lead + str(fact["todo"]))
    out = [f"#include <{fact['value']}>"]
    if not fact["checked"]:
        out += _block(f"^ not checked: {fact['basis']}")
    return out


def _stem(net: str | None) -> tuple | None:
    """What makes two nets one bus: sheet path, the name minus its last word,
    and the peripheral kind (``DISPLAY_SPI_CLK`` / ``DISPLAY_SPI_CS``)."""
    sig = Z.net_signal(net)
    if not sig or not sig.get("kind"):
        return None
    path, _, leaf = (net or "").rpartition("/")
    toks = [t for t in re.split(r"[^A-Z0-9]+", leaf.upper()) if t]
    return path, "_".join(toks[:-1]), sig["kind"]


def _siblings(groups: dict[str, list], todo: list) -> dict[str, list]:
    """TODO pins that belong to a derived peripheral's bus by name — the chip
    select and the data line the name does not settle."""
    owner: dict[tuple, set] = {}
    for periph, ds in groups.items():
        for d in ds:
            stem = _stem(d["net"])
            if stem is not None:
                owner.setdefault(stem, set()).add(periph)
    out: dict[str, list] = {}
    for t in todo:
        periphs = owner.get(_stem(t["net"]) or ())
        if periphs and len(periphs) == 1:
            out.setdefault(next(iter(periphs)), []).append(t)
    return out


_NODE_TODO = {
    "uart": ("TODO: current-speed = <BAUD>; — the binding requires it, and the "
             "baud rate is not in the schematic"),
    "i2c": ("TODO: clock-frequency = <I2C_BITRATE_STANDARD or _FAST>; — the bus speed "
            "is not in the schematic"),
    "spi": "TODO: a child node per device, each with its reg (chip-select index)",
}


def _node_todo(family: str, periph: str, ds: list, parts: dict,
               has_devices: bool) -> list[str]:
    """What the node still needs, and who is on its nets."""
    kind = Z.net_signal(f"{periph.upper()}_{ds[0]['signal'].upper()}")["kind"]
    refs: list[str] = []
    for d in ds:
        for peer in d["peers"]:
            ref = peer.rpartition(".")[0]
            if ref not in refs:
                refs.append(ref)
    L = _block("On these nets: " + (", ".join(
        f"{r} ({parts.get(r, {}).get('value') or '?'})" for r in refs) or "nothing else"),
        "\t")
    if kind != "spi" or not has_devices:
        L += _block(_NODE_TODO[kind], "\t")
    if family == "nrf":
        L += _block("TODO: pinctrl-1 and a <periph>_sleep group if the application "
                    "uses device power management", "\t")
    return L


def _peripheral_nodes(family: str, groups: dict[str, list], res: dict,
                      others: dict[str, list] | None = None) -> list[str]:
    """Serial nodes from ``groups``, with their devices (:mod:`zephyr_lines`);
    timer / ADC / CAN nodes from ``others`` (SR-2639, :mod:`zephyr_periph`)."""
    L: list[str] = []
    others, parts = others or {}, res.get("parts") or {}
    siblings, plan = res["siblings"], res["plan"]
    if family == "stm32" and any(not d["node_checked"] for g in (groups, others)
                                 for ds in g.values() for d in ds):
        L += [*_block("NOTE: the pinctrl node names below are spelled by hal_stm32 "
                      "genpinctrl's rule (<signal>_p<port><pin>), not read from "
                      "the SoC's -pinctrl.dtsi — no Zephyr workspace was given. "
                      "An undefined label fails the build; it cannot misroute a pin."),
              ""]
    for periph, ds in groups.items():
        L.append(f"&{periph} {{")
        if family != "stm32":
            L.append(f"\tpinctrl-0 = <&{periph}_default>;")
        else:
            L.append(f"\tpinctrl-0 = <{' '.join(d['dts'] for d in ds)}>;")
            L += [f"\t/* {d['dts'][1:]}: pin {d['pin']} {Z._c(d['name'])}, "
                  f"net {Z._c(d['net'])} */" for d in ds]
        L += ['\tpinctrl-names = "default";', '\tstatus = "okay";']
        if family in FLAT:
            L += flat_dts.serial_extra(periph, ds)
        L += lines.bus_lines(periph, plan, siblings.get(periph, []))
        devices = lines.children(periph, plan)
        L += _node_todo(family, periph, ds, parts, bool(devices))
        L += [*devices, "};", ""]
    L += ZP.nodes(others, parts, family)
    if not groups and not others:
        L += ["/* No peripheral could be derived in full; see the TODO list. */", ""]
    return L


def _nrf_pinctrl(board: str, mcu: dict, groups: dict[str, list]) -> str:
    L = ["/*", f" * {Z._c(board)} — pin groups for {mcu['ref']} {Z._c(mcu['value'])}",
         " * Written by kicad_mcp export_pin_map; NRF_PSEL() is nrf-pinctrl.h's.",
         " */", "", "&pinctrl {"]
    for periph, ds in groups.items():
        L += [f"\t{periph}_default: {periph}_default {{", "\t\tgroup1 {"]
        for i, d in enumerate(ds):
            lead = "\t\t\tpsels = " if i == 0 else "\t\t\t\t"
            end = ";" if i == len(ds) - 1 else ","
            L.append(f"{lead}<{d['dts']}>{end}"
                     f"\t/* pin {d['pin']} {Z._c(d['name'])}, net {Z._c(d['net'])} */")
        L += ["\t\t};", "\t};"]
    if not groups:
        L.append("\t/* No pin group could be derived; see the TODO list in "
                 f"{Z._c(board)}.dts. */")
    L += ["};", ""]
    return "\n".join(L)


def _clock_todo(mcu: dict, table) -> list[str]:
    L = ["/*",
         " * TODO: clocks. &rcc needs clocks, clock-frequency and the bus prescalers,",
         " * and the oscillator it names must be enabled (&clk_hsi, &clk_hse, &pll).",
         " * Which source firmware runs from is not in the schematic. What is on the",
         " * oscillator pins:"]
    found = False
    for r in mcu["pins"]:
        funcs = (table.functions(r["pin"], r["name"]) or []) if table is not None else []
        osc = sorted(f for f in funcs if "OSC" in f.upper())
        if not osc and "OSC" not in r["name"].upper():
            continue
        found = True
        L.append(f" *   pin {r['pin']:>3} {Z._c(r['name'])}"
                 + (f" ({', '.join(osc)})" if osc else "") + f"  {r['status']}"
                 + (f"  net {Z._c(r['net'])}  -> {' '.join(r['peers'])}"
                    if r["peers"] else ""))
    if not found:
        L.append(" *   (no pin of this symbol is named or listed as an oscillator pin)")
    return [*L, " */", ""]


def _dts(mcu: dict, board: str, res: dict, groups: dict, files: list[str],
         others: dict | None = None) -> str:
    family, facts, todo = res["family"], res["facts"], res["plan"]["todo"]
    table, tree = res["table"], res["tree"]
    instance = (f"the pin's function table ({table.kind}: {table.origin})"
                if table is not None and family in ("stm32", "rp2") else
                "the net name, or the only such unit the chip has; an ESP32 GPIO "
                "matrix lets any pin that can drive a signal carry it"
                if family == "esp32" else
                "the net name — on an nRF it is firmware's choice"
                if family == "nrf" else
                "the net name only: this symbol lists no alternate functions")
    spellings = (f"Zephyr {tree.describe()['version'] or '?'} at {tree.base}"
                 if tree is not None else
                 "the vendor's naming rules, NOT checked (no Zephyr workspace given)")
    L: list[str] = [
        "/*",
        f" * {Z._c(board)} — {mcu['ref']} {Z._c(mcu['value'])} ({Z._c(mcu['lib_id'])})",
        " *",
        " * Zephyr board SKELETON, written by kicad_mcp export_pin_map from",
        " * KiCad's own netlist of the schematic. Files of this board:",
        *[f" *   {Z._c(f)}" for f in files],
        " *",
        " * Where each thing comes from:",
        " *   port/pin numbers    <- the symbol's pin names",
        " *   peripheral + signal <- the net name; UART direction from the pin",
        " *                          name at the far end of the net (through one",
        " *                          series resistor / ferrite bead)",
        " *   GPIO flags          <- a mark on the net or device pin name, or how",
        " *                          an LED or a switch is wired",
        " *   device addresses    <- a built-in table and the strap pins' nets",
        *[f" *   {'instance' if i == 0 else '':<19} {'<-' if i == 0 else '  '} {ln}"
          for i, ln in enumerate(textwrap.wrap(Z._c(instance), 50))],
        *[f" *   {'node / file names' if i == 0 else '':<19} {'<-' if i == 0 else '  '} {ln}"
          for i, ln in enumerate(textwrap.wrap(Z._c(spellings), 50))],
        " * Every TODO is something those sources do not say. "
        + ("Nothing is guessed." if family not in FLAT else "A line marked"),
        *([" * GUESSED or TODO placeholder is a stand-in."] if family in FLAT else []),
        " */",
        "",
        "/dts-v1/;",
        *_include(facts["soc_dtsi"]),
    ]
    if family in FLAT:
        L += flat_dts.includes(mcu, res, board)
    elif family == "stm32":
        L += _include(facts["pinctrl_dtsi"])
    else:
        L.append(f'#include "{board}-pinctrl.dtsi"')
    L += lines.includes(res["plan"])
    uarts = [p for p, ds in groups.items()
             if Z.net_signal(f"{p.upper()}_{ds[0]['signal'].upper()}")["kind"] == "uart"]
    model = f"{board} ({mcu['ref']} {mcu['value']})".replace('"', "'").replace("\\", "/")
    L += ["", "/ {", f'\tmodel = "{model}";',
          *_block(f'TODO: compatible = "<vendor>,{board.replace("_", "-")}"; — the '
                  "vendor prefix is not in the schematic", "\t"),
          "", "\tchosen {",
          *(flat_dts.chosen(mcu, res) if family in FLAT else
            ["\t\tzephyr,sram = &sram0;", "\t\tzephyr,flash = &flash0;"]),
          *_block("TODO: zephyr,console / zephyr,shell-uart — which UART is the "
                  "console is not in the schematic"
                  + (f"; derived: {', '.join('&' + u for u in uarts)}" if uarts else
                     "; no UART could be derived"), "\t\t"),
          "\t};", "};", ""]
    if family == "stm32":
        L += _clock_todo(mcu, table)
    elif family in FLAT:
        L += flat_dts.after_root(mcu, res)
    L += _peripheral_nodes(family, groups, res, others)
    L += lines.nodes(family, res["plan"])
    L += ["/*", (f" * TODO — {len(todo)} connected GPIO-capable pin(s) not written as "
                 "devicetree above."),
          " * As a plain GPIO each one is the spec shown; FLAGS is yours to choose, and what",
          " * the sheet says about it (a mark, a pull resistor) is on the lines under it.",
          " * A pin with no TODO line under it is on a net whose name names no",
          " * peripheral signal at all."]
    for t in todo:
        L.append(f" *   pin {t['pin']:>3} {Z._c(t['name'])}  {Z._gpio_spec(t['gpio'])}"
                 f"  net {Z._c(t['net'])}"
                 f"  -> {' '.join(t['peers']) or '(nothing else on the net)'}")
        if t["reason"] != Z._NO_SIGNAL:
            L.append(f" *       TODO: {Z._c(t['reason'])}")
        L += [f" *       {Z._c(text)}" for text in lines.report(t)]
    L += [" */", "", "/*", " * Pin table (every pin of the symbol, as the netlist has it)",
          " *   pin  name                kind        status         net"]
    for row in mcu["pins"]:
        L.append(f" *   {row['pin']:>3}  {Z._c(row['name']):<18}  {row['kind']:<10}  "
                 f"{row['status']:<13}  {Z._c(row['net'] or '-')}")
    L += [" */", ""]
    return "\n".join(L)


def _hash_todo(fact: dict) -> list[str]:
    return [f"# {ln}" for ln in textwrap.wrap(f"TODO: {fact['todo']}", 76)]


def _small_files(mcu: dict, board: str, res: dict, groups: dict,
                 others: dict | None = None) -> dict[str, str]:
    facts = res["facts"]
    head = (f"# {board} — {mcu['ref']} {mcu['value']}. Skeleton written by kicad_mcp\n"
            f"# export_pin_map from the schematic's netlist.\n")
    kinds = {p: Z.net_signal(f"{p.upper()}_{ds[0]['signal'].upper()}")["kind"]
             for p, ds in groups.items()}

    k = facts["kconfig_soc"]
    kconfig = [head, f"config BOARD_{board.upper()}"]
    if k["value"]:
        kconfig.append(f"\tselect {k['value']}"
                       + ("" if k["checked"] else f"  # not checked: {k['basis']}"))
    else:
        kconfig += [f"\t{ln}" for ln in _hash_todo(k)]
    core = facts.get("cluster")
    if core and k["value"]:
        kconfig.append(f"\tselect {k['value']}_{core.upper()} if BOARD_{board.upper()}_"
                       f"{k['value'].removeprefix('SOC_')}_{core.upper()}")

    s = facts["soc_name"]
    yml = [head, "board:", f"  name: {board}", f'  full_name: "{board}"',
           '  # TODO: vendor: <a prefix from dts/bindings/vendor-prefixes.txt, or "others">',
           "  socs:"]
    if s["value"]:
        yml.append(f"    - name: {s['value']}"
                   + ("" if s["checked"] else f"  # not checked: {s['basis']}"))
    else:
        yml += [f"    {ln}" for ln in _hash_todo(s)]

    if res["target"][1]:
        yml += [f"    {ln}" for ln in _hash_todo({"todo": res["target"][1]})]

    uarts = sorted(p for p, kind in kinds.items() if kind == "uart")
    buses = sorted(p for p, kind in kinds.items() if kind != "uart")
    defconfig = [head, "CONFIG_GPIO=y"]
    if uarts:
        defconfig += [f"# {', '.join(uarts)} derived from the schematic", "CONFIG_SERIAL=y"]
    else:
        defconfig.append("# TODO: CONFIG_SERIAL=y — no UART could be derived from the schematic")
    defconfig += ["# TODO: CONFIG_CONSOLE=y and CONFIG_UART_CONSOLE=y once zephyr,console",
                  f"# is chosen in {board}.dts"]
    if buses:
        defconfig.append(
            f"# {', '.join(buses)}: CONFIG_I2C / CONFIG_SPI are the application's "
            f"(prj.conf), not the board's")
    words = {"pwm": "CONFIG_PWM", "adc": "CONFIG_ADC", "can": "CONFIG_CAN"}
    extra = sorted({ds[0]["kind"] for ds in (others or {}).values()})
    if extra:
        defconfig.append(
            f"# {', '.join(sorted(others))}: {' / '.join(words[k] for k in extra)} "
            f"{'is' if len(extra) == 1 else 'are'} the application's (prj.conf), not "
            f"the board's")
    if res["family"] in FLAT:
        defconfig += flat_dts.defconfig(res)
    out = {f"Kconfig.{board}": "\n".join(kconfig) + "\n",
           "board.yml": "\n".join(yml) + "\n",
           f"{_stem_of(board, res)}_defconfig": "\n".join(defconfig) + "\n"}
    if res["family"] in FLAT:
        out["Kconfig"] = f"{head}\n{flat_dts.kconfig_board(board, res)}"
    if res["family"] == "rp2":
        out["Kconfig.defconfig"] = f"{head}\n{flat_dts.kconfig_defaults(board)}"
    return out


def _target(board: str, mcu: dict, res: dict) -> tuple[str | None, str | None]:
    """What ``west build -b`` takes (``brd``, ``brd/esp32/procpu``), or
    ``None`` and what has to be chosen first."""
    facts, tree = res["facts"], res["tree"]
    if res["family"] not in FLAT:
        return build_target(board, mcu, facts["soc_name"]["value"], tree and tree.base)
    core = facts.get("cluster")
    return (f"{board}/{facts['part']['name']}/{core}" if core else board), None


def _stem_of(board: str, res: dict) -> str:
    """The stem of the .dts and defconfig: Zephyr wants the CPU cluster in it
    on a SoC that has more than one."""
    core = res["facts"].get("cluster")
    return f"{board}_{core}" if core else board


def _count_flash(required: dict, flash: dict) -> None:
    """``&flash0``'s size in the required-properties report: no binding asks
    for it, but Zephyr's Kconfig and the partitions do (#465)."""
    n = flash["mbyte"]
    row = {"node": "&flash0", "compatible": "soc-nv-flash", "binding": None,
           "required": ["reg"], "set": {}, "missing": ["reg"], "placeholder": {}, "todo": []}
    if n is None:
        row["todo"] = ["reg"]
        required["todo"] += 1
    elif flash["placeholder"]:
        row["placeholder"] = {"reg": {"value": f"DT_SIZE_M({n})", "why": flash["todo"]}}
        required["placeholder"] += 1
    else:
        row.update(set={"reg": "board"}, missing=[])
    required["nodes"].append(row)


def board_skeleton(mcu: dict, board: str, res: dict, placeholders: bool = False) -> dict:
    """:func:`zephyr_derive.derive`'s result → the skeleton ``export_pin_map``
    returns for one MCU. ``files`` maps a path under ``boards/<board>/`` to
    its text, so an ``out_dir`` it is written to is a Zephyr ``BOARD_ROOT``."""
    family, derived = res["family"], res["derived"]
    groups: dict[str, list] = {}
    others: dict[str, list] = {}
    for d in derived:
        (others if d.get("kind") in ZP.KINDS else groups).setdefault(
            d["peripheral"], []).append(d)
    for ds in groups.values():
        ds.sort(key=lambda d: Z._ORDER.index(d["signal"]))
    res["siblings"] = _siblings(groups, res["todo"])
    res["plan"] = plan = lines.plan(mcu["ref"], res, groups, res["siblings"])
    todo = plan["todo"]
    if family in FLAT:
        res["flash"] = boot_flash(mcu, res.get("parts") or {},
                                  placeholders and res["tree"] is not None)
    res["target"] = _target(board, mcu, res)
    small = _small_files(mcu, board, res, groups, others)
    main = f"{_stem_of(board, res)}.dts"
    names = [main]
    if family != "stm32":
        names.append(f"{board}-pinctrl.dtsi")
    names += list(small)
    root = f"boards/{board}"
    dts = _dts(mcu, board, res, groups, names, others)
    files = {f"{root}/{main}": dts}
    if family == "nrf":
        pwm = {p: ds for p, ds in others.items() if ds[0]["kind"] == "pwm"}
        files[f"{root}/{board}-pinctrl.dtsi"] = _nrf_pinctrl(board, mcu, {**groups, **pwm})
    elif family in FLAT:
        files[f"{root}/{board}-pinctrl.dtsi"] = flat_dts.pinctrl(
            board, mcu, res, {**groups, **others})
    files.update({f"{root}/{name}": text for name, text in small.items()})
    from silkrein.firmware.firmware.zephyr_required import apply
    files, required = apply(files, board, family, res["tree"], placeholders)
    if "flash" in res and required["checked"]:
        _count_flash(required, res["flash"])
    dts = files[f"{root}/{main}"]

    for row in (*todo, *derived):
        row["gpio"] = Z._gpio_spec(row["gpio"])
    for row in plan["gpio"]:
        row["gpio"] = Z._gpio_spec(row["gpio"], row["flags"])
    facts, table, tree, check = res["facts"], res["table"], res["tree"], res["check"]
    return {
        "ref": mcu["ref"], "value": mcu["value"], "lib_id": mcu["lib_id"],
        "family": family, "recognised_by": mcu["recognised_by"],
        "board": board, "build_target": res["target"][0],
        **({"build_target_todo": res["target"][1]} if res["target"][1] else {}),
        "dir": root, "file": f"{root}/{main}", "dts": dts,
        "files": files, "derived": derived, "gpio": plan["gpio"], "todo": todo,
        "soc": {k: facts[k] for k in ("soc_dtsi", "pinctrl_dtsi", "kconfig_soc",
                                      "soc_name", "pinctrl_header") if k in facts},
        **({"boot_flash": res["flash"]} if "flash" in res else {}),
        "pin_functions": table.describe() if table is not None else None,
        "pinmux": dict(check["summary"]) if check is not None else None,
        "zephyr_tree": tree.describe() if tree is not None else None,
        "required": required,
        "summary": mcu["summary"]}
