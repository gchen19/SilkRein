"""MCP tools — firmware handoff (SR-2585, SR-2586, SR-2597, SR-2639).

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

import re

from silkrein.firmware.firmware import pin_map as _pin_map
from silkrein.firmware.firmware import pinmux as _pinmux
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import mcp


@mcp.tool()
@records.keeps_pin_map
def export_pin_map(project_path: str, format: str = "json",
                   ref: str | None = None,
                   out_dir: str | None = None,
                   pin_data: dict[str, str] | None = None,
                   zephyr_base: str | None = None,
                   placeholders: bool = False) -> dict:
    """Export the MCU pin assignment for firmware: a pin table, C header,
    Linux DT overlay or Zephyr board skeleton, from kicad-cli's netlist.

    ``project_path``: ``.kicad_pro``, root ``.kicad_sch`` or project dir.
    ``ref``: one MCU (``"U1"``); omitted = every MCU-class part. A non-MCU
    ``ref``, or no MCU, is REFUSED by name, with the coverage.

    ``format="json"``: ``mcus[*].pins``, one row per symbol pin: ``pin``,
    ``name``, ``type``, ``net``, ``peers``,
    ``roles``, ``kind`` (signal | power | no_connect), ``status`` (connected
    | unconnected | no_connect | labelled_only). ``series``: past each
    series resistor. ``format="csv"``: the same rows in ``csv``.

    ``format="c_header"``: ``header``, a ``#define`` block per pin on a
    named net (``U1_<NET>_PORT``/``_PIN``) by peripheral; ``compile_check``.
    ``format="linux_dts"``: per MCU ``dts``: I2C/SPI buses and devices, LEDs,
    keys, ``gpio-line-names``; ``guessed`` lists each GUESSED line;
    ``dtc_check``. No checker: ``ran: false``.

    ``format="zephyr"``: nRF, STM32, RP2040, ESP32, ESP32-S3, ESP32-C3
    (others in ``unsupported``, and why). ``mcus[*].files``
    is ``boards/<board>/``; ``build_target`` is for ``west build -b``
    (null + ``build_target_todo``: choose a CPU cluster).
    A pin is ``derived`` (``basis``) when settled: signal from the net,
    UART direction from the far-end pin, the instance from the pin's
    function table (``check_pinmux``) when ONE function matches; on an ESP32
    from the net (its matrix routes any). ``gpio``: lines whose active level
    is read (``_N``, LED, switch), with ``evidence``. Rest: ``todo`` rows,
    ``TODO`` comments.

    ``zephyr_base`` (or ``$ZEPHYR_BASE``): a Zephyr checkout to READ node
    names, SoC includes, Kconfig symbol and required properties from;
    without it: the vendor naming rule, marked unchecked.
    ``placeholders=True`` (needs ``zephyr_base``): a compiling stand-in
    per missing required property.

    ``out_dir``: write files (``written``) and record them:
    ``check_design_records`` says when a pin change makes them stale.
    """
    return _pin_map.export_pin_map(project_path, format=format, ref=ref,
                                   out_dir=out_dir, pin_data=pin_data,
                                   zephyr_base=zephyr_base,
                                   placeholders=placeholders)


_SIGNAL = re.compile(r"(?:(?:LP)?US?ART\d*|(?:FD)?CAN\d*|TWAI\d*)_(TX|RX)")


def _settled(pin: dict) -> list[str]:
    """The UART or CAN functions of a pin the pin check found ok, when they are all TX or all RX
    and the net's name does not say the other: that one is for the check of the lines to tell."""
    from silkrein.analysis.analysis.bus_lines import uart_word
    found = {f: m.group(1) for f in (pin.get("required") or "", *pin.get("candidates", ()))
             if (m := _SIGNAL.fullmatch(f))} if pin["status"] == "ok" else {}
    ways = set(found.values())
    return list(found) if len(ways) == 1 and uart_word(pin["net"]) in (None, *ways) else []


def _with_bus_lines(got: dict) -> dict:
    """``got`` with what the far parts say (#1315): the ``bus_lines`` of ``enhanced_erc_report``
    on the same schematic. The pin check reads net names and the MCU's own pins, so SDA on SCL at
    a sensor passes it. An exchange makes the verdict ``violations``; a line that no pin settles
    makes a clean one ``incomplete``."""
    from silkrein.analysis.analysis import check_bus_lines
    from silkrein.authoring.authoring.wiring_checks import schematic_pin_functions
    from silkrein.server.mcp_app import NetGraph, annotate, describe_project
    graph = NetGraph.from_describe(describe_project(got["source"]))
    annotate(graph)
    functions = schematic_pin_functions(got["source"], graph)
    for mcu in got["mcus"]:
        for pin in mcu["pins"]:
            # the direction was read from the far pin, also where the MCU's pin says nothing
            key = (mcu["ref"], pin["pin"])
            functions[key] = [*functions.get(key, ()), *_settled(pin)]
    lines = check_bus_lines(graph, functions)
    verdict = got["verdict"]
    if lines["violations"]:
        verdict = "violations"
    elif lines["not_assessed"] and verdict == "clean":
        verdict = "incomplete"
    return {**got, "verdict": verdict, "bus_lines": lines}


# Decisions behind it: SR-2586, SR-2617, SR-2668
@mcp.tool()
def check_pinmux(project_path: str, ref: str | None = None,
                 pin_data: dict[str, str] | None = None,
                 datasheets: dict[str, str] | None = None,
                 cache_dir: str | None = None,
                 allow_datasheet_extraction: bool = True) -> dict:
    """Check that each MCU pin can carry the function its net needs, and that no bus lines
    are exchanged. Read-only.

    ``project_path``: ``.kicad_pro``, root ``.kicad_sch`` or project dir.
    ``ref``: one MCU; omitted = all. No MCU on the sheet is REFUSED.

    Pin-function data per MCU, first that exists; ``mcus[*].data_source``
    (``kind``, ``origin``, ``detail``) names it:
    1. ``pin_data={"U1": path}`` — a vendor file: ST ``STM32_open_pin_data``
    ``mcu/*.xml``, a Zephyr ``*-pinctrl.dtsi``, or a
    ``kicad_mcp.pin_functions/1`` JSON.
    2. the symbol's ``(alternate …)`` lists in the schematic — stock KiCad
    ``MCU_ST_STM32*`` carry ST's (vendor-derived).
    3. RP2040: built-in table (SPI RX/TX = MISO/MOSI as controller). ESP32,
    -S3, -C3: GPIO-matrix limits. Nordic: serial on any GPIO; AINn and nRF52
    instances checked.
    4. ``datasheets={"U1": pdf}``: LLM pass, ON unless
    ``allow_datasheet_extraction=False``. Never ``ok``,
    only undetermined, until its ``cache_dir`` JSON says ``"reviewed": true``.
    An MCU with none is in ``unchecked``, never passed.

    A net's required function is read from its NAME (``USART1_TX``,
    ``SENSOR_I2C_SCL``, ``TIM1_CH2``, ``MOTOR_PWM``); UART
    direction from the far-end pin. ``mcus[*].pins[*].status``: ok | violation |
    undetermined (named but not checkable, e.g. whose TX;
    NOT a pass) | not_named (nothing checked).
    ``resolved``: the function the pin must use.

    ``violations`` rows: ``ref``, ``pin``, ``name``, ``net``, ``detail``,
    ``kind`` = function_unavailable | signal_conflict (two pins claim one
    signal) | bus_split (a bus's pins share no instance) |
    shared_instance (nRF). ``advisories`` (nRF; ESP32 flash,
    strapping, USB pins) never fail.
    ``bus_lines``: SDA on SCL, D+ on D-, TX on TX at any part, also with
    ``ref``: pin against pin, as in ``enhanced_erc_report``. ``verdict``:
    violations (here or there) | incomplete (unchecked, undetermined or
    ``bus_lines.not_assessed`` remain) | clean | not_assessed (all not_named).

    NOT checked: AF numbers, clocks, electrical limits.
    """
    return _with_bus_lines(_pinmux.check_pinmux(
        project_path, ref=ref, pin_data=pin_data, datasheets=datasheets, cache_dir=cache_dir,
        allow_datasheet_extraction=allow_datasheet_extraction))
