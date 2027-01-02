"""SR-2585 — the MCU pin table, read from KiCad's netlist of the schematic.

The source of truth is ``kicad-cli sch export netlist`` on the file on disk,
the same oracle ``netlist_partition`` (SR-1868) uses: not the spec, not a
geometric reading of the sheet. Three things come out of that one XML file:

* ``<libparts>`` — every pin the symbol HAS (number, name, electrical type),
  which is what lets an unconnected pin be listed instead of silently missing;
* ``<nets>`` — which net each pin is on, and who else is on it;
* ``<components>`` — which symbol a reference is, to decide whether it is an
  MCU at all.

A row never claims more than the netlist shows. The ``roles`` column is
:func:`kicad_mcp.authoring.sch.pin_roles.pin_name_roles` (SR-385) applied to the
pin NAME — the shared vocabulary, used as is. It is empty for a plain GPIO
name such as ``PA9``; that is the DON'T-FIRE contract, not a gap to fill here.
"""
from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments, pin_name_roles
from silkrein.core.authoring.sch.transceiver_pins import read_transceiver
from silkrein.core.schematic import origin_schematic, schematic_not_found
from silkrein.firmware.firmware.processors import processor_name
from silkrein.firmware.firmware.uart_direction import is_connector

__all__ = [
    "FORMATS", "PinMapError", "build_pin_map", "classify_mcu",
    "export_pin_map", "load_netlist", "parse_netlist_xml", "pin_map_csv",
    "root_schematic",
]

FORMATS = ("json", "csv", "zephyr", "c_header", "linux_dts")

CSV_COLUMNS = ("ref", "pin", "name", "type", "kind", "status", "net",
               "peers", "roles")


class PinMapError(ValueError):
    """A request this tool refuses. A ``ValueError`` so the MCP boundary
    reports it as an input error with the message intact."""


# --------------------------------------------------------------------------
# netlist
# --------------------------------------------------------------------------

def root_schematic(project_path: Path | str) -> Path:
    """``.kicad_pro`` / ``.kicad_sch`` / project directory → root schematic.

    A ``.kicad_pro`` reads the schematic ``origin_schematic`` finds (#194): the
    same-stem sheet, else for a routed ``<stem>.routed.kicad_pro`` the sheet it
    was routed from, or the one its origin record names."""
    p = Path(project_path)
    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if len(pros) != 1:
            msg = (f"{p} holds {len(pros)} .kicad_pro files; pass the project "
                   f"or its root .kicad_sch explicitly")
            raise PinMapError(msg)
        p = pros[0]
    pro = None
    if p.suffix == ".kicad_pro":
        pro, p = p, origin_schematic(p) or p.with_suffix(".kicad_sch")
    elif p.suffix != ".kicad_sch":
        msg = f"expected a .kicad_pro, a .kicad_sch or a project directory, got {p.name}"
        raise PinMapError(msg)
    if not p.exists():
        msg = f"root schematic not found: {p}" + (f" — {schematic_not_found(pro)}" if pro else "")
        raise FileNotFoundError(msg)
    return p


def parse_netlist_xml(xml_path: Path | str) -> dict:
    """KiCad's ``kicadxml`` netlist → ``{components, libparts, nets}``.

    ``components``: ``{ref: {value, lib, part, description, keywords, dnp}}``.
    ``libparts``: ``{(lib, part): [{num, name, type}, ...]}`` in symbol order.
    ``nets``: ``{name: [{ref, pin, pinfunction, pintype}, ...]}``.
    """
    root = ET.parse(str(xml_path)).getroot()
    components: dict[str, dict] = {}
    for comp in root.findall("./components/comp"):
        src = comp.find("libsource")
        props = {p.get("name"): p.get("value") or "" for p in comp.findall("property")}
        components[str(comp.get("ref"))] = {
            "value": (comp.findtext("value") or "").strip(),
            "lib": src.get("lib") if src is not None else None,
            "part": src.get("part") if src is not None else None,
            "description": (comp.findtext("description")
                            or (src.get("description") if src is not None else "")
                            or ""),
            "keywords": props.get("ki_keywords", ""),
            "dnp": "dnp" in props,
        }
    libparts: dict[tuple, list] = {}
    for lp in root.findall("./libparts/libpart"):
        libparts[(lp.get("lib"), lp.get("part"))] = [
            {"num": str(pin.get("num")), "name": pin.get("name") or "",
             "type": pin.get("type") or ""}
            for pin in lp.findall("./pins/pin")]
    nets: dict[str, list] = {}
    for net in root.findall("./nets/net"):
        name = net.get("name") or f"<code {net.get('code')}>"
        nets.setdefault(name, []).extend(
            {"ref": str(n.get("ref")), "pin": str(n.get("pin")),
             "pinfunction": n.get("pinfunction") or "",
             "pintype": n.get("pintype") or ""}
            for n in net.findall("node"))
    return {"components": components, "libparts": libparts, "nets": nets}


def load_netlist(sch_path: Path | str, cli=None) -> dict:
    """Export the netlist of ``sch_path`` with kicad-cli and parse it.
    Raises ``RuntimeError`` when the export fails — never an empty table."""
    from silkrein.core.cli import KiCadCli
    cli = cli or KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_pinmap_") as td:
        xml = Path(td) / "netlist.xml"
        res = cli.export_netlist(sch_path, xml, fmt="kicadxml")
        if not res.ok or not xml.exists():
            tail = (res.stderr or res.stdout or "").strip().splitlines()[-1:]
            msg = (f"kicad-cli wrote no netlist for {Path(sch_path).name} "
                   f"(rc {res.returncode}) {' '.join(tail)}")
            raise RuntimeError(msg)
        return parse_netlist_xml(xml)


# --------------------------------------------------------------------------
# is it an MCU?
# --------------------------------------------------------------------------

# Vendor part-number shapes. A match names the family; anything else has to be
# recognised by its library or its pin names below.
_FAMILY_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    ("nrf", re.compile(r"NRF(?:5[1-4]|91)[0-9X]{2,3}")),
    ("stm32", re.compile(r"STM32[A-Z]{1,2}\d")),
    ("rp2", re.compile(r"RP2(?:040|35\d)")),
    ("esp32", re.compile(r"ESP(?:32|8266|8285)")),
    ("avr", re.compile(r"AT(?:MEGA|TINY|XMEGA)\d|AVR\d{2,3}[DE][A-D]")),
    ("sam", re.compile(r"AT?SAM[A-Z]?\d")),
    ("pic", re.compile(r"(?:DS)?PIC(?:1[0268]|24|3[023])[A-Z]")),
    ("msp430", re.compile(r"MSP43[02]")),
    ("gd32", re.compile(r"GD32[A-Z]{1,2}\d")),
    ("ch32", re.compile(r"CH32[A-Z]\d")),
    ("imxrt", re.compile(r"MIMXRT\d")),
    ("lpc", re.compile(r"LPC\d{3,4}")),
    ("efm32", re.compile(r"EF[MR]32")),
    ("coldfire", re.compile(r"MCF5\d{3}")),
)
# ``P0.06`` — Nordic's GPIO spelling, two digits, as the stock symbols and the
# nRF-based module symbols both write it.
_NRF_PIN = re.compile(r"P([0-9])\.(\d{2})")
# How many nRF-style GPIO names make a part "an nRF by its pins". A header
# breaking out a handful of labelled nets must not qualify.
_NRF_PIN_FLOOR = 8


def classify_mcu(comp: dict, pins: list[dict]) -> dict | None:
    """``{family, recognised_by}`` when ``comp`` is recognisably an MCU, else
    ``None``. Evidence is tried strongest first and the winning one is named,
    so a reader can see WHY a part was taken for an MCU.

    ``family`` is a vendor family from the part number (``nrf``, ``stm32``,
    ``rp2``, ...), ``nrf`` for a module whose pins carry Nordic GPIO names, or
    ``other`` for a part known to be an MCU by its library only.

    Free text is deliberately NOT evidence: "MCU" in a description or keyword
    list also describes reset supervisors and USB bridges, and taking one of
    those for the MCU is the worse failure.
    """
    for field in ("part", "value"):
        text = (comp.get(field) or "").upper()
        for family, rx in _FAMILY_PATTERNS:
            if rx.search(text):
                return {"family": family, "recognised_by": f"{field} {comp[field]!r}"}
    lib = comp.get("lib") or ""
    if lib.upper().startswith("MCU_"):
        return {"family": "other", "recognised_by": f"library {lib!r}"}
    nrf = sum(1 for p in pins
              if any(_NRF_PIN.fullmatch(s) for s in normalize_pin_segments(p["name"])))
    if nrf >= _NRF_PIN_FLOOR:
        return {"family": "nrf",
                "recognised_by": f"{nrf} pins named like Nordic GPIOs (Pn.nn)"}
    return None


def transceiver_mark(ref: str, comp: dict, pins: list[dict]) -> dict | None:
    """``{bus, settled}`` when ``comp`` is a bus transceiver, whose ``RXD`` is its output to the
    MCU (#1367). It takes ALL the part's pins: the bus side is never on an MCU's net. An MCU
    with a transceiver of its own and a connector are none."""
    found = read_transceiver((p["name"], p["type"]) for p in pins)
    if (found is None or is_connector(ref, f"{comp['lib']}:{comp['part']}")
            or classify_mcu(comp, pins) is not None):
        return None
    return found._asdict()


def _coverage(candidates: list[tuple[str, dict, list[dict]]]) -> str:
    """The end of a refusal: which of ``(ref, comp, pins)`` is an application
    processor, by name, and what is supported (read off the tables above)."""
    said = []
    for ref, comp, pins in candidates:
        name = processor_name(comp, pins)
        if name:
            said.append(f"{_describe(ref, comp)} is recognised as an application "
                        f"processor ({name}), which is not covered: its pin "
                        f"multiplexing data is not built in.")
    families = ", ".join(family for family, _rx in _FAMILY_PATTERNS)
    said.append(f"Supported: a part number or value of the families {families}; "
                f"any symbol from an MCU_ library; a module with at least "
                f"{_NRF_PIN_FLOOR} Nordic-style GPIO pin names (Pn.nn).")
    return " ".join(said)


# --------------------------------------------------------------------------
# rows
# --------------------------------------------------------------------------

#: SR-385 roles that mark a pin as part of the supply, whatever its drawn type.
_SUPPLY_ROLES = frozenset({"analog_supply", "vref", "int_reg"})


def _natural(s: str) -> tuple:
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s))


def _describe(ref: str, comp: dict) -> str:
    return f"{ref} ({comp.get('value') or comp.get('part') or '?'})"


def _pin_rows(ref: str, pins: list[dict], nets: dict[str, list]) -> list[dict]:
    where: dict[str, tuple[str, dict]] = {}
    for name, nodes in nets.items():
        for node in nodes:
            if node["ref"] == ref:
                where[node["pin"]] = (name, node)
    power_names = {p["name"] for p in pins if p["type"].startswith("power")}
    rows = []
    for pin in pins:
        net_name, node = where.get(pin["num"], (None, None))
        roles = pin_name_roles(pin["name"])
        pintype = (node or {}).get("pintype", "")
        peers = sorted(
            (f"{n['ref']}.{n['pin']}" for n in nets.get(net_name, ())
             if n["ref"] != ref),
            key=_natural) if net_name else []
        if pin["type"] == "no_connect":
            kind = "no_connect"
        elif (pin["type"].startswith("power") or pin["name"] in power_names
              or roles & _SUPPLY_ROLES):
            # A stacked supply pin is drawn ``passive`` behind its visible
            # ``power_in`` twin (STM32 VSS): the shared NAME is the evidence.
            # A decoupling-only pin (nRF DEC1, STM32 VCAP) is ``passive`` too
            # and is no signal: its SR-385 role says so.
            kind = "power"
        else:
            kind = "signal"
        if "no_connect" in pintype.split("+")[1:]:
            status = "no_connect"        # the sheet carries an NC flag here
        elif node is None or (not peers and net_name.startswith("unconnected-(")):
            status = "unconnected"
        elif not peers:
            status = "labelled_only"     # a named net with nothing else on it
        else:
            status = "connected"
        rows.append({
            "pin": pin["num"], "name": pin["name"], "type": pin["type"],
            "kind": kind, "status": status, "net": net_name, "peers": peers,
            "roles": sorted(roles),
        })
    return rows


def build_pin_map(netlist: dict, ref: str | None = None) -> dict:
    """The pin table for ``ref``, or for every MCU-class part when ``ref`` is
    ``None``. A part that is not recognisably an MCU is refused by name
    (:class:`PinMapError`); so is a sheet with no MCU on it."""
    comps, libparts, nets = netlist["components"], netlist["libparts"], netlist["nets"]

    def pins_of(r: str) -> list[dict]:
        c = comps[r]
        return libparts.get((c["lib"], c["part"]), [])

    if ref is not None:
        if ref not in comps:
            msg = f"{ref!r} is not a part of this schematic"
            raise PinMapError(msg)
        verdict = classify_mcu(comps[ref], pins_of(ref))
        if verdict is None:
            c = comps[ref]
            msg = (f"{_describe(ref, c)} is not recognisably an MCU: symbol "
                   f"{c['lib']}:{c['part']} matches no MCU part number, is not "
                   f"from an MCU_ library, and has no Nordic-style GPIO pin "
                   f"names. export_pin_map tabulates MCU-class "
                   f"parts only. {_coverage([(ref, c, pins_of(ref))])}")
            raise PinMapError(msg)
        chosen = {ref: verdict}
    else:
        chosen = {}
        for r in sorted(comps, key=_natural):
            verdict = classify_mcu(comps[r], pins_of(r))
            if verdict is not None:
                chosen[r] = verdict
        if not chosen:
            ics = [_describe(r, comps[r]) for r in sorted(comps, key=_natural)
                   if len(pins_of(r)) >= 4]
            msg = ("no part of this schematic is recognisably an MCU; "
                   f"examined {', '.join(ics) or 'no multi-pin parts'}. "
                   + _coverage([(r, comps[r], pins_of(r))
                                for r in sorted(comps, key=_natural)]))
            raise PinMapError(msg)

    mcus, mentioned = [], {}
    for r, verdict in chosen.items():
        c = comps[r]
        rows = _pin_rows(r, pins_of(r), nets)
        if not rows:
            msg = (f"{_describe(r, c)}: the netlist carries no pin list for "
                   f"symbol {c['lib']}:{c['part']}")
            raise PinMapError(msg)
        for row in rows:
            for peer in row["peers"]:
                peer_ref, _, num = peer.rpartition(".")
                mentioned.setdefault(peer_ref, set()).add(num)
        summary = {"pins": len(rows)}
        for key in ("kind", "status"):
            for row in rows:
                k = f"{key}:{row[key]}"
                summary[k] = summary.get(k, 0) + 1
        mcus.append({
            "ref": r, "value": c["value"], "lib_id": f"{c['lib']}:{c['part']}",
            "family": verdict["family"], "recognised_by": verdict["recognised_by"],
            "summary": summary, "pins": rows,
        })
    # Every part a row names, with the NAME of each of its pins that a row
    # mentions — "U4.7" alone does not say that pin 7 is RXD.
    parts = {}
    for r in sorted(mentioned, key=_natural):
        if r not in comps:
            continue
        names = {p["num"]: p["name"] for p in pins_of(r)}
        mark = transceiver_mark(r, comps[r], pins_of(r))
        parts[r] = {"value": comps[r]["value"],
                    "lib_id": f"{comps[r]['lib']}:{comps[r]['part']}",
                    "pins": {n: names.get(n, "")
                             for n in sorted(mentioned[r], key=_natural)},
                    **({"transceiver": mark} if mark else {})}
    from silkrein.firmware.firmware.series_walk import series_parts
    return {"mcus": mcus, "parts": parts, "mcu_refs": sorted(
        (r for r in comps if classify_mcu(comps[r], pins_of(r)) is not None),
        key=_natural),
        "series": series_parts(netlist, sorted(mentioned, key=_natural)),
        "netlist": netlist}


def pin_map_csv(pin_map: dict) -> str:
    """One row per pin, :data:`CSV_COLUMNS`; list cells are space-joined."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_COLUMNS)
    for mcu in pin_map["mcus"]:
        for row in mcu["pins"]:
            w.writerow([mcu["ref"], row["pin"], row["name"], row["type"],
                        row["kind"], row["status"], row["net"] or "",
                        " ".join(row["peers"]), " ".join(row["roles"])])
    return buf.getvalue()


# --------------------------------------------------------------------------
# the tool body
# --------------------------------------------------------------------------


def _warned(per_mcu: list[dict]) -> dict:
    """``{"warnings": [...]}`` over every MCU, or nothing when there is none."""
    said = [w for m in per_mcu for w in m.get("warnings", ())]
    return {"warnings": said} if said else {}


def _zephyr(sch: Path, pin_map: dict, pin_data: dict, zephyr_base,
            placeholders: bool = False) -> tuple[dict, dict]:
    """The ``format="zephyr"`` half: one board directory per covered MCU."""
    from silkrein.firmware.firmware.pinmux import _source_for
    from silkrein.firmware.firmware.zephyr import zephyr_skeleton
    from silkrein.firmware.firmware.zephyr_board import board_name
    from silkrein.firmware.firmware.zephyr_flat import COVERED, refusal
    from silkrein.firmware.firmware.zephyr_vendor import find_tree
    try:
        tree = find_tree(zephyr_base)
    except ValueError as e:
        raise PinMapError(str(e)) from e
    known = {m["ref"] for m in pin_map["mcus"]}
    stray = sorted(set(pin_data) - known, key=_natural)
    if stray:
        msg = (f"pin_data names {', '.join(stray)}, not among the MCUs exported "
               f"({', '.join(sorted(known, key=_natural))})")
        raise PinMapError(msg)
    refused = {m["ref"]: refusal(m) for m in pin_map["mcus"]}
    several = len([r for r in refused.values() if r is None]) > 1
    skeletons, unsupported, files = [], [], {}
    for mcu in pin_map["mcus"]:
        if refused[mcu["ref"]] is not None:
            unsupported.append({"ref": mcu["ref"], "value": mcu["value"],
                                "family": mcu["family"], **refused[mcu["ref"]]})
            continue
        table, why = _source_for(mcu, sch, pin_data, {}, None, None)
        if table is None and mcu["ref"] in pin_data:
            msg = f"{mcu['ref']}: {why}"
            raise PinMapError(msg)
        sk = zephyr_skeleton(
            mcu, pin_map, table=table, tree=tree, placeholders=placeholders,
            board=board_name(sch.stem, mcu["ref"] if several else None))
        if table is None:
            sk["pin_functions_missing"] = why
        files.update(sk["files"])
        skeletons.append(sk)
    if not skeletons:
        names = ", ".join(f"{u['ref']} ({u['value']}, family {u['family']})"
                          for u in unsupported)
        gaps = "".join(f" {u['ref']}: missing {'; '.join(u['missing'])}."
                       for u in unsupported if "missing" in u)
        msg = (f"no Zephyr skeleton for {names}: format='zephyr' covers "
               f"{COVERED} only.{gaps} format='json', "
               f"'c_header' and 'linux_dts' still tabulate the pins.")
        raise PinMapError(msg)
    return {**_warned(skeletons), "mcus": skeletons, "unsupported": unsupported,
            "zephyr_tree": tree.describe() if tree is not None else None}, files


def _text_formats(sch: Path, fmt: str, netlist: dict, pin_map: dict,
                  pin_data: dict, zephyr_base) -> tuple[dict, dict]:
    """#465: ``c_header`` / ``linux_dts`` — one grouping (:mod:`pin_groups`)
    feeds both, and the third-party check runs here (or says it did not)."""
    from silkrein.firmware.firmware.pin_groups import pin_groups
    groups = pin_groups(sch, pin_map, pin_data, zephyr_base)
    if fmt == "c_header":
        from silkrein.firmware.firmware.pin_map_c import c_header, compile_check
        name = f"{sch.stem}.pin_map.h"
        text, report = c_header(sch.stem, groups)
        return ({**_warned(groups), "mcus": report, "header": text, "file": name,
                 "compile_check": compile_check(text, name)}, {name: text})
    from silkrein.firmware.firmware.pin_map_dts import dtc_check, linux_dts
    mcus, files = [], {}
    refs = set(pin_map["mcu_refs"])
    for g in groups:
        name = (f"{sch.stem}.pin_map.dtso" if len(groups) == 1
                else f"{sch.stem}_{g['ref'].lower()}.pin_map.dtso")
        text, report = linux_dts(sch.stem, g, netlist, refs)
        mcus.append({**report, "file": name, "dts": text,
                     "dtc_check": dtc_check(text)})
        files[name] = text
    return {**_warned(groups), "mcus": mcus}, files


def export_pin_map(project_path: Path | str, format: str = "json",
                   ref: str | None = None,
                   out_dir: Path | str | None = None, cli=None,
                   pin_data: dict | None = None,
                   zephyr_base: Path | str | None = None,
                   placeholders: bool = False) -> dict:
    """See the ``export_pin_map`` MCP tool for the contract."""
    if format not in FORMATS:
        msg = f"format must be one of {list(FORMATS)}, got {format!r}"
        raise PinMapError(msg)
    sch = root_schematic(project_path)
    netlist = load_netlist(sch, cli=cli)
    pin_map = build_pin_map(netlist, ref=ref)
    out: dict = {"ok": True, "format": format, "source": str(sch),
                 "netlist": "kicad-cli sch export netlist --format kicadxml"}
    files: dict[str, str] = {}
    if format == "zephyr":
        result, files = _zephyr(sch, pin_map, dict(pin_data or {}), zephyr_base,
                                placeholders)
        out.update(result)
    elif format in ("c_header", "linux_dts"):
        result, files = _text_formats(sch, format, netlist, pin_map,
                                      dict(pin_data or {}), zephyr_base)
        out.update(result)
    else:
        out.update(mcus=pin_map["mcus"], parts=pin_map["parts"],
                   series=pin_map["series"])
        if format == "csv":
            out = {"ok": True, "format": format, "source": out["source"],
                   "netlist": out["netlist"], "columns": list(CSV_COLUMNS),
                   "rows": sum(len(m["pins"]) for m in pin_map["mcus"]),
                   "mcus": [{k: m[k] for k in ("ref", "value", "lib_id", "family",
                                               "recognised_by", "summary")}
                            for m in pin_map["mcus"]],
                   "csv": pin_map_csv(pin_map)}
            files[f"{sch.stem}.pin_map.csv"] = out["csv"]
        else:
            files[f"{sch.stem}.pin_map.json"] = json.dumps(
                {k: out[k] for k in ("source", "mcus", "parts", "series")},
                indent=2) + "\n"
    if out_dir is not None:
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        written = []
        for name, text in files.items():
            (d / name).parent.mkdir(parents=True, exist_ok=True)
            (d / name).write_text(text, encoding="utf-8")
            written.append(str(d / name))
        out["written"] = written
    return out
