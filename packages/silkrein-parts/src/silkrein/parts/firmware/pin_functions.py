"""SR-2586 — per-MCU pin-function tables: which peripheral signals each pin can
carry, and where that knowledge came from.

The owner's decision on SR-2586: vendor machine-readable data first, datasheet
extraction through the part pipeline as the fallback, and the result must say
which source each MCU's table came from. Nothing large is vendored into the
repo — every loader here reads a file that is already on the user's disk:

==========================  ================================================
``kind``                    what is read
==========================  ================================================
``stm32_open_pin_data``     an ``STM32_open_pin_data`` ``mcu/<part>.xml`` the
                            caller points at (ST's own pin database)
``zephyr_pinctrl_dtsi``     a Zephyr ``hal_*`` ``<part>-pinctrl.dtsi`` the
                            caller points at (``usart1_tx_pa9`` node names)
``pin_function_table``      this module's own JSON table (what the datasheet
                            extraction writes, or a hand-made one)
``kicad_symbol_alternates`` the ``(alternate "USART1_TX" …)`` lists KiCad's
                            stock ``MCU_ST_STM32*`` symbols carry, embedded in
                            the project's own ``lib_symbols`` — ST's pin data
                            by way of the KiCad library, so *vendor-derived*
``nordic_any_pin_model``    Nordic nRF: digital serial peripherals route to
                            any GPIO, so the table is only the exceptions the
                            symbol spells in the pin name (``P0.02/AIN0``,
                            ``NFC1/P0.09``, ``P0.00/XL1``, ``P0.21/~{RESET}``)
``datasheet_extraction``    :mod:`kicad_mcp.extraction.pin_function_extractor`
==========================  ================================================

:func:`symbol_alternates` is deliberately a plain public reader with no
pinmux logic in it: SR-2597 (completing the Zephyr skeleton from the same
lists) is meant to call it rather than grow a second one.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments

__all__ = [
    "TABLE_FORMAT", "PinFunctionError", "PinFunctionTable", "load_pin_data",
    "load_stm32_open_pin_data", "load_table_json", "load_zephyr_pinctrl",
    "nordic_table", "pad_keys", "project_sheets", "symbol_alternates",
    "symbol_alternates_table", "symbol_pin_functions", "table_json",
]

TABLE_FORMAT = "kicad_mcp.pin_functions/1"


class PinFunctionError(ValueError):
    """A pin-data file this module cannot use, with the reason."""


# --------------------------------------------------------------------------
# the table
# --------------------------------------------------------------------------

# A token that names a pad rather than a function: STM32/AVR ``PA9``, Nordic
# ``P0.09``, RP2040 ``GPIO4`` / ``GP4``, Espressif ``IO4``.
_PAD = re.compile(r"P[A-Z]\d{1,2}|P\d\.\d{2}|GPIO\d+|GP\d+|IO\d+")


def pad_keys(name: str) -> frozenset[str]:
    """The pad identifiers in a pin name: ``'PC14-OSC32_IN (PC14)' → {'PC14'}``,
    ``'NFC1/P0.09' → {'P0.09'}``. A name with none is its own key."""
    up = (name or "").upper().replace("~{", "").replace("}", "")
    keys = {t for t in re.split(r"[^A-Z0-9.]+", up) if _PAD.fullmatch(t)}
    return frozenset(keys or ({up.strip()} if up.strip() else ()))


@dataclass
class PinFunctionTable:
    """One MCU's pin → functions table and its provenance.

    ``entries`` are ``{number, name, functions}``; ``number`` is ``None`` for
    a source that knows pads but not this package's numbering. ``any_pin``
    marks the Nordic model: a serial signal needs no entry to be routable.
    """
    kind: str
    origin: str
    detail: str
    entries: list[dict]
    file: str | None = None
    part: str | None = None
    any_pin: bool = False
    by_number: bool = False
    notes: list[str] = field(default_factory=list)
    # SR-2617: False for an LLM extraction no person has reviewed — its "can
    # carry" is then not trusted (see firmware/extraction_trust.py).
    confirmed: bool = True
    # SR-2668: functions an extraction listed for peripheral instances this
    # package does not have, removed from ``entries`` (see
    # extraction/package_instances.py) — kept so the drop can be audited.
    dropped_instances: list[dict] = field(default_factory=list)
    # SR-2685: the device-feature table's count per peripheral kind for this
    # part ({"USART": 2}), and what they said about the extracted instances
    # (see extraction/feature_counts.py) — a count never names an instance.
    peripheral_counts: dict[str, int] = field(default_factory=dict)
    count_findings: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._num = {str(e["number"]): e for e in self.entries
                     if e.get("number") not in (None, "")}
        self._pad: dict[str, dict] = {}
        for e in self.entries:
            for k in pad_keys(e.get("name") or ""):
                self._pad.setdefault(k, e)

    def functions(self, pin: str, name: str) -> list[str] | None:
        """Functions of the pin, or ``None`` when the table has no such pin.
        A table read off the very symbol on the sheet is matched by pin
        NUMBER; any other source by pad name, because a vendor file may
        describe a different package of the same die."""
        if self.by_number:
            e = self._num.get(str(pin))
            return None if e is None else list(e["functions"])
        for k in sorted(pad_keys(name)):
            if k in self._pad:
                return list(self._pad[k]["functions"])
        return None

    def vocabulary(self) -> list[str]:
        return sorted({f for e in self.entries for f in e["functions"]})

    def describe(self) -> dict:
        out = {"kind": self.kind, "origin": self.origin, "detail": self.detail,
               "pins": len(self.entries),
               "pins_with_functions": sum(1 for e in self.entries if e["functions"]),
               "functions": sum(len(e["functions"]) for e in self.entries)}
        if self.file:
            out["file"] = self.file
        if self.part:
            out["part"] = self.part
        if self.notes:
            out["notes"] = list(self.notes)
        if not self.confirmed:
            out["confirmed"] = False
        if self.dropped_instances:
            out["dropped_instances"] = [dict(d) for d in self.dropped_instances]
        if self.peripheral_counts:
            out["peripheral_counts"] = dict(self.peripheral_counts)
        if self.count_findings:
            out["count_findings"] = [dict(f) for f in self.count_findings]
        return out


# --------------------------------------------------------------------------
# source: the symbol's own (alternate …) lists, embedded in the schematic
# --------------------------------------------------------------------------

def _prop(node: list, key: str) -> str | None:
    for child in node:
        if (isinstance(child, list) and sexpr.tag_of(child) == "property"
                and len(child) >= 3 and child[1] == key):
            return str(child[2])
    return None


def project_sheets(root_sch: Path | str) -> list[Path]:
    """The root schematic and every sheet file reachable from it, root first.
    A sheet file that is missing on disk is skipped, not an error: this is a
    reader of what is there."""
    root = Path(root_sch)
    seen: list[Path] = []
    queue = [root]
    while queue:
        p = queue.pop(0)
        if p in seen or not p.exists():
            continue
        seen.append(p)
        text = p.read_text(encoding="utf-8", errors="replace")
        queue.extend(
            (p.parent / m.group(1)).resolve()
            if not Path(m.group(1)).is_absolute() else Path(m.group(1))
            for m in re.finditer(r'\(property\s+"Sheetfile"\s+"((?:[^"\\]|\\.)*)"', text))
    return seen


def symbol_pin_functions(lib_symbol: list) -> list[dict]:
    """``[{number, name, functions}]`` of a parsed library symbol, ``functions`` from its
    ``(alternate …)`` entries."""
    pins = []
    for pin in sexpr.find_all(lib_symbol, "pin"):
        name, number = sexpr.first(pin, "name"), sexpr.first(pin, "number")
        if number is None:
            continue                 # a placed symbol's (pin "1" (uuid …)), not a library pin
        alts = [str(a[1]) for a in pin
                if isinstance(a, list) and sexpr.tag_of(a) == "alternate" and len(a) > 1]
        pins.append({"number": str(number[1]),
                     "name": str(name[1]) if name and len(name) > 1 else "",
                     "functions": alts})
    return pins


def symbol_alternates(root_sch: Path | str, ref: str | None = None) -> dict:
    """The ``(alternate …)`` lists of the symbols embedded in a project.

    Returns ``{lib_name: {"file": <sheet file>, "refs": [...], "pins":
    [{number, name, functions}, ...]}}`` for every embedded library symbol
    that is placed at least once AND lists an alternate on some pin — every
    pin of that symbol, ``functions`` empty where the pin lists none. A
    symbol with no alternates at all is simply absent. ``ref`` narrows to the
    symbol that reference uses. KiCad's netlist export does not carry these
    lists (0 occurrences on ``solar_charger``), which is why this reads the
    sheet files themselves.
    """
    out: dict[str, dict] = {}
    for path in project_sheets(root_sch):
        text = path.read_text(encoding="utf-8", errors="replace")
        if "(alternate " not in text or (ref is not None and f'"{ref}"' not in text):
            continue
        tree = sexpr.loads(text)
        libs = sexpr.first(tree, "lib_symbols") or []
        by_name = {str(s[1]): s for s in libs
                   if isinstance(s, list) and sexpr.tag_of(s) == "symbol" and len(s) > 1}
        for inst in tree:
            if not (isinstance(inst, list) and sexpr.tag_of(inst) == "symbol"):
                continue
            lib_name = sexpr.value_of(inst, "lib_name") or sexpr.value_of(inst, "lib_id")
            if lib_name is None or str(lib_name) not in by_name:
                continue
            refs = {_prop(inst, "Reference")} | {
                str(r[1]) for r in sexpr.find_all(sexpr.first(inst, "instances") or [],
                                                  "reference") if len(r) > 1}
            refs.discard(None)
            if ref is not None and ref not in refs:
                continue
            if str(lib_name) not in out:
                pins = symbol_pin_functions(by_name[str(lib_name)])
                if not any(p["functions"] for p in pins):
                    continue
                out[str(lib_name)] = {"file": str(path), "refs": set(), "pins": pins}
            out[str(lib_name)]["refs"] |= refs
    for slot in out.values():
        slot["refs"] = sorted(slot["refs"])
    return out


def symbol_alternates_table(root_sch: Path | str, ref: str) -> PinFunctionTable | None:
    """The table for ``ref`` from its embedded symbol, or ``None`` when that
    symbol lists no alternate on any pin (every non-ST stock MCU symbol, and
    every generated or hand-drawn one)."""
    for lib_name, slot in symbol_alternates(root_sch, ref=ref).items():
        lib = lib_name.split(":", 1)[0]
        stock_st = lib.upper().startswith("MCU_ST_")
        return PinFunctionTable(
            kind="kicad_symbol_alternates",
            origin=("vendor-derived" if stock_st else "symbol author"),
            detail=((f"(alternate …) lists of symbol {lib_name} embedded in "
                     f"{Path(slot['file']).name}; KiCad generates its MCU_ST_STM32* "
                     f"symbols from ST's pin data, so this is ST's table as of the "
                     f"KiCad library that placed the symbol")
                    if stock_st else
                    (f"(alternate …) lists of symbol {lib_name} embedded in "
                     f"{Path(slot['file']).name}; not a stock ST symbol, so the "
                     f"list is only as good as whoever drew it")),
            entries=slot["pins"], file=slot["file"], part=lib_name, by_number=True)
    return None


# --------------------------------------------------------------------------
# source: vendor files the caller points at
# --------------------------------------------------------------------------

def load_stm32_open_pin_data(path: Path | str) -> PinFunctionTable:
    """An ``STM32_open_pin_data`` MCU file (``mcu/STM32L451CETx.xml``):
    ``<Pin Name="PA9" Position="30"><Signal Name="USART1_TX"/>…``."""
    try:
        root = ET.parse(str(path)).getroot()
    except ET.ParseError as e:
        msg = f"{Path(path).name} is not well-formed XML: {e}"
        raise PinFunctionError(msg) from e

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    if local(root.tag) != "Mcu":
        msg = (f"{Path(path).name}: root element is <{local(root.tag)}>, not the "
               f"<Mcu> of an STM32_open_pin_data mcu/*.xml file")
        raise PinFunctionError(msg)
    entries = []
    for pin in root:
        if local(pin.tag) != "Pin":
            continue
        entries.append({
            "number": pin.get("Position"), "name": pin.get("Name") or "",
            "functions": [s.get("Name") for s in pin
                          if local(s.tag) == "Signal" and s.get("Name")
                          and s.get("Name") != "GPIO"]})
    if not entries:
        msg = f"{Path(path).name}: <Mcu> holds no <Pin> elements"
        raise PinFunctionError(msg)
    part = root.get("RefName")
    return PinFunctionTable(
        kind="stm32_open_pin_data", origin="vendor file",
        detail=(f"ST STM32_open_pin_data {part or '?'} "
                f"({root.get('Package') or 'package ?'}), read from "
                f"{Path(path).name}"),
        entries=entries, file=str(path), part=part)


_DTSI_NODE = re.compile(
    r"^\s*(?:/omit-if-no-ref/\s*)?([a-z0-9_]+)\s*:\s*\1\s*\{", re.MULTILINE)
_DTSI_NAME = re.compile(r"(.+?)(?:_remap\d+)?_p([a-z])(\d{1,2})")


def load_zephyr_pinctrl(path: Path | str) -> PinFunctionTable:
    """A Zephyr ``hal_stm32``-style ``<part>-pinctrl.dtsi``: every node is
    named ``<signal>_p<port><pin>`` (``usart1_tx_pa9``, ``i2c1_scl_remap1_pb8``).
    The ``analog_pXn`` nodes say only "can be put in analog mode" and are not
    a peripheral signal, so they are left out."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    pads: dict[str, list[str]] = {}
    for m in _DTSI_NODE.finditer(text):
        n = _DTSI_NAME.fullmatch(m.group(1))
        if n is None or n.group(1) == "analog":
            continue
        pad = f"P{n.group(2).upper()}{int(n.group(3))}"
        # F1 spells the remap and the SPI role into the node name
        # (``spi1_sck_master_pa5``); neither is part of the signal.
        fn = re.sub(r"_REMAP\d+|_(?:MASTER|SLAVE)$", "", n.group(1).upper())
        if fn not in pads.setdefault(pad, []):
            pads[pad].append(fn)
    if not pads:
        msg = (f"{Path(path).name}: no pinctrl node named <signal>_p<port><pin> "
               f"(usart1_tx_pa9) found — not an STM32-style -pinctrl.dtsi")
        raise PinFunctionError(msg)
    return PinFunctionTable(
        kind="zephyr_pinctrl_dtsi", origin="vendor file",
        detail=(f"Zephyr HAL pinctrl nodes read from {Path(path).name}; lists "
                f"pads and signals, not this package's pin numbers"),
        entries=[{"number": None, "name": pad, "functions": fns}
                 for pad, fns in sorted(pads.items())],
        file=str(path), part=Path(path).name.removesuffix("-pinctrl.dtsi"))


def table_json(table: PinFunctionTable) -> str:
    """Serialise a table to this module's own JSON — the form a datasheet
    extraction is cached in, and one a user can write by hand."""
    return json.dumps({
        "format": TABLE_FORMAT, "kind": table.kind, "origin": table.origin,
        "detail": table.detail, "part": table.part, "notes": table.notes,
        **({} if table.kind != "datasheet_extraction" else {"reviewed": table.confirmed}),
        **({"dropped_instances": table.dropped_instances} if table.dropped_instances else {}),
        **({"peripheral_counts": table.peripheral_counts} if table.peripheral_counts else {}),
        **({"count_findings": table.count_findings} if table.count_findings else {}),
        "pins": table.entries}, indent=2) + "\n"


def load_table_json(path: Path | str) -> PinFunctionTable:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        msg = f"{Path(path).name} is not JSON: {e}"
        raise PinFunctionError(msg) from e
    if not isinstance(data, dict) or data.get("format") != TABLE_FORMAT:
        msg = (f"{Path(path).name}: expected a pin-function table with "
               f'"format": "{TABLE_FORMAT}" and "pins": [{{"number", "name", '
               f'"functions": [...]}}]')
        raise PinFunctionError(msg)
    entries = []
    for p in data.get("pins") or []:
        fns = p.get("functions")
        if not isinstance(fns, list) or not (p.get("name") or p.get("number")):
            msg = (f"{Path(path).name}: a pin entry needs name or number, and a "
                   f"functions list: {p!r}")
            raise PinFunctionError(msg)
        entries.append({"number": p.get("number"), "name": p.get("name") or "",
                        "functions": [str(f) for f in fns]})
    if not entries:
        msg = f"{Path(path).name}: the table lists no pins"
        raise PinFunctionError(msg)
    origin = str(data.get("origin") or "user table")
    extracted = data.get("kind") == "datasheet_extraction"
    return PinFunctionTable(
        kind=("datasheet_extraction" if extracted else "pin_function_table"),
        confirmed=(not extracted) or data.get("reviewed") is True,
        origin=origin,
        detail=(str(data.get("detail") or "") or f"pin-function table {Path(path).name}"),
        entries=entries, file=str(path), part=data.get("part"),
        notes=[str(n) for n in data.get("notes") or []],
        dropped_instances=[d for d in data.get("dropped_instances") or []
                           if isinstance(d, dict)],
        peripheral_counts=_counts(data.get("peripheral_counts")),
        count_findings=[f for f in data.get("count_findings") or []
                        if isinstance(f, dict)])


def _counts(raw) -> dict[str, int]:
    """SR-2685: a cached table's ``peripheral_counts``; anything that is not a
    ``{kind: non-negative int}`` entry is ignored."""
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items()
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def load_pin_data(path: Path | str) -> PinFunctionTable:
    """Load a pin-data file by what it IS, not by its extension: an ST
    open-pin-data XML, a Zephyr ``-pinctrl.dtsi``, or this module's JSON."""
    p = Path(path)
    if not p.is_file():
        msg = f"pin-data file not found: {p}"
        raise PinFunctionError(msg)
    head = p.read_text(encoding="utf-8", errors="replace")[:4096].lstrip()
    if head.startswith("{"):
        return load_table_json(p)
    if head.startswith("<"):
        return load_stm32_open_pin_data(p)
    if "pinctrl" in head or p.name.endswith(".dtsi"):
        return load_zephyr_pinctrl(p)
    msg = (f"{p.name}: not a recognised pin-data file. Accepted: an "
           f"STM32_open_pin_data mcu/*.xml, a Zephyr <part>-pinctrl.dtsi, or a "
           f"{TABLE_FORMAT} JSON table")
    raise PinFunctionError(msg)


# --------------------------------------------------------------------------
# source: Nordic's any-pin model
# --------------------------------------------------------------------------

_NRF_GPIO = re.compile(r"P\d\.\d{2}")


def nordic_table(mcu: dict) -> PinFunctionTable:
    """Nordic nRF5x/nRF91: UART, TWI and SPI are routed to any GPIO by PSEL
    registers, so there is no per-pin table to look up. What IS fixed is on
    the symbol, in the pin name beside the GPIO (``P0.02/AIN0``,
    ``NFC1/P0.09``, ``P0.00/XL1``, ``P0.21/~{RESET}``) — those are the
    entries. A symbol that names none of them yields an empty exception list,
    and the result says so rather than implying an analog check happened."""
    entries = []
    for row in mcu["pins"]:
        segs = normalize_pin_segments(row["name"])
        if not any(_NRF_GPIO.fullmatch(s) for s in segs):
            continue
        entries.append({"number": row["pin"], "name": row["name"],
                        "functions": [s for s in segs if not _NRF_GPIO.fullmatch(s)]})
    table = PinFunctionTable(
        kind="nordic_any_pin_model", origin="vendor model",
        detail=("Nordic nRF: UART/TWI/SPI signals route to any GPIO (PSEL), so "
                "only the fixed functions are checked — analog inputs, NFC, "
                "32 kHz crystal and reset pins, read from the symbol's own pin "
                "names"),
        entries=entries, part=mcu.get("value"), any_pin=True, by_number=True)
    if not any(e["functions"] for e in entries):
        table.notes.append(
            "this symbol's pin names carry no fixed function (no AINn / NFCn / "
            "XLn / RESET beside a GPIO), so analog and NFC placement could not "
            "be checked")
    return table
