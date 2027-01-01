"""#366 — a read-only check of a circuit spec before the schematic is generated.

``check_spec(spec)`` reads a spec as a design and says what the build will make of it,
in seconds, with no KiCad process and no file written: the structure of the netlist, the
sheets the planner will draw, how each net will be drawn (power symbol, global label,
hierarchical port or sheet-local), the poses, the keys nothing reads, the LEDs and
pinouts that look wrong as wired, the symbols that do not express their part, and which
Layer-2 motifs would anchor. Every fact about the drawing is computed by the function the
build uses to decide it — ``_plan_sheets`` for the sheets, ``_cross_sheet_nets`` /
``sheet_port_shape`` /
``sheet_local_nets_to_promote`` / ``power_symbol_for`` for the net plan, the
recognizers' own ``detect`` for the motifs — so the check and the build cannot disagree
about a decision either of them makes. The net plan and the motifs are those of the search
engine; ``sheet_layout`` says whether the rule layout draws the sheet, which names nets its own way.

Each finding is ``{rule, severity, refs, nets, sheet, message}``; ``severity`` is
``error`` (the build refuses the spec, or the drawing will be wrong), ``warning``
(the build goes through and the result is probably not what the author meant) or
``info``. Every message says what to change in the spec.
A finding that forecasts a refusal of the build also has the ``code`` of the
``SchematicBuildError`` the build would raise (#403); a ``schematic.*`` one has its
``detail`` and ``hint`` too.

    python kicad_mcp/scripts/check_spec.py spec.json [more.json ...]

(or ``python -m silkrein.authoring.authoring.spec_check`` where the packages are
installed) prints the result as JSON, a list when given several files, and exits 1
when any spec has an error.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import time
import warnings
from collections import Counter

from silkrein.authoring.authoring.sheet_layout import spec_reason
from silkrein.authoring.authoring.spec_check_buildable import buildable_rows
from silkrein.authoring.authoring.spec_check_motifs import forecast_motifs
from silkrein.authoring.authoring.spec_check_pinout import pinout_mismatches
from silkrein.authoring.authoring.spec_check_refusals import refusal_row, refusal_rows
from silkrein.authoring.authoring.spec_check_supply import SymbolPins, supply_rows
from silkrein.authoring.authoring.spec_check_values import polarity_suspects
from silkrein.authoring.authoring.spec_check_waivers import (
    in_no_net,
    unwired_rows,
    verdict_of,
    waivers_of,
)
from silkrein.authoring.authoring.wiring_checks import WIRING_RULES, spec_wiring
from silkrein.core.authoring.spec_keys import SpecKeyError, spec_key_findings
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.schematic.authoring.part_identity import RULES as SYMBOL_RULES
from silkrein.schematic.authoring.part_identity import identify_parts

ROOT = "<root>"

#: Every rule this checker reports, with its severity.
RULES: dict[str, str] = {
    "structure.parse_error": "error",
    "structure.misspelled_key": "error",
    "structure.unknown_key": "warning",
    "structure.pad_on_two_nets": "error",
    "structure.no_connect_pin": "error",
    "structure.multi_unit_sheet_conflict": "error",
    "structure.multi_unit_decouples_no_pin": "error",
    "structure.empty_net": "error",
    "structure.single_node_net": "warning",
    "structure.part_in_no_net": "warning",
    "structure.unwired_part_in_net": "error",
    "structure.node_without_pad": "error",
    "structure.supply_pin_unwired": "error",
    "structure.supply_pin_doubtful": "warning",
    "structure.pin_not_in_spec": "warning",
    "structure.part_shorted": "warning",
    "sheets.mixed_sheet_assignment": "warning",
    "sheets.tiny_sheet": "warning",
    "sheets.over_capacity": "warning",
    "sheets.subsystem_split": "warning",
    "sheets.partitioned": "info",
    "sheets.auto_split": "info",
    "netplan.direction_unknown_sheet": "error",
    "netplan.local_spans_sheets": "error",
    "netplan.direction_conflicts_driver": "warning",
    "netplan.hier_no_direction": "warning",
    "netplan.power_name_no_symbol": "warning",
    "netplan.rail_without_source": "error",
    "netplan.rail_source_unknown": "warning",
    "netplan.rail_spelled_twice": "warning",
    "parts.power_role_ignored": "warning",
    "netplan.names_differ_by_case": "warning",
    "parts.footprint_kicad_5": "error",
    "parts.symbol_not_found": "error",
    "parts.value_unreadable": "warning",
    "parts.value_wrong_unit": "warning",
    "parts.polarity_suspect": "warning",
    "parts.pinout_mismatch": "warning",
    **WIRING_RULES,
    **SYMBOL_RULES,
    "poses.stacked": "warning",
    "poses.body_overlap": "warning",
    "poses.rotation_not_board": "warning",
    "poses.no_at_mm": "info",
    "poses.symbol_unresolved": "info",
    "schematic.pose_invalid": "error",
    "schematic.pose_conflict": "error",
    "schematic.pose_off_sheet": "error",
    "schematic.pose_doubtful": "warning",
    "schematic.motif_not_applicable": "error",
    "motif.not_forecast": "info",
    "motif.unclaimed": "info",
}

#: The ``SchematicBuildError`` code of the older rules whose defect the build refuses (#403).
BUILD_CODES = {"structure.no_connect_pin": "no_connect_pin",
               "structure.node_without_pad": "node_without_pad",
               "structure.supply_pin_unwired": "supply_pin_unwired",
               "structure.multi_unit_sheet_conflict": "sheet_plan"}

#: The rules about the drawing alone, which say nothing of a build that draws no sheet.
SHEET_ONLY_RULES = frozenset(
    {r for r in RULES if r.startswith(("sheets.", "netplan.", "motif.", "schematic."))}
    - {"netplan.rail_without_source", "netplan.rail_source_unknown",      # #854: the circuit's
       "netplan.rail_spelled_twice", "netplan.names_differ_by_case"}
    | {"parts.symbol_not_found", "structure.multi_unit_sheet_conflict",
       "structure.multi_unit_decouples_no_pin", "poses.body_overlap",
       "poses.symbol_unresolved", *SYMBOL_RULES})


def _finding(rule: str, message: str, *, refs=(), nets=(), sheet=None, **refusal) -> dict:
    """One finding. ``refusal``: the ``code`` / ``detail`` / ``hint`` of a forecast refusal."""
    if rule in BUILD_CODES:
        refusal = {"code": BUILD_CODES[rule], **refusal}
    return {"rule": rule, "severity": RULES[rule], "refs": sorted(set(refs)),
            "nets": sorted(set(nets)), "sheet": sheet, "message": message, **refusal}


def _sheet_key(sheet) -> str:
    return ROOT if sheet is None else str(sheet)


# --- structure ---------------------------------------------------------------

def _key_findings(spec) -> list[dict]:
    """#684: what ``parse_spec`` refuses or ignores by key, one finding per key."""
    out = []
    for f in spec_key_findings(spec):
        rule = ("structure.empty_net" if f["empty_net"] else
                "structure.misspelled_key" if f["refused"] else "structure.unknown_key")
        out.append(_finding(rule, f["message"], refs=f["refs"], nets=f["nets"]))
    return out


def _is_interface(part) -> bool:
    """A connector / test point: a one-node net on it is an external interface."""
    ref = str(part.ref)
    role = (part.role or "").lower()
    return (role in ("connector", "test_point", "testpoint")
            or (ref.startswith(("J", "P", "TP", "CN", "X")) and not ref.startswith("PS")))


def _structure(circuit) -> list[dict]:
    out: list[dict] = []
    parts = {p.ref: p for p in circuit.parts}
    pad_nets: dict[tuple[str, str], list[str]] = {}
    for net in circuit.nets:
        for ref, pad in dict.fromkeys(net.nodes):
            pad_nets.setdefault((ref, pad), []).append(net.name)
    out.extend(
        _finding("structure.pad_on_two_nets",
                 f"pad {ref}.{pad} is a node of {len(names)} nets ({', '.join(names)}); one pad "
                 "carries one net — remove it from all but one, or merge the nets.",
                 refs=[ref], nets=names)
        for (ref, pad), names in sorted(pad_nets.items()) if len(names) > 1)
    for net in circuit.nets:
        nodes = list(dict.fromkeys(net.nodes))
        if len(nodes) == 1 and not net.pwr_flag:
            ref, pad = nodes[0]
            part = parts.get(ref)
            if part is not None and not _is_interface(part):
                out.append(_finding(
                    "structure.single_node_net",
                    f"net {net.name!r} has one node ({ref}.{pad}) on a part that is not a "
                    "connector; add the pin it should reach, or mark it external with "
                    "\"driven_external\": true.",
                    refs=[ref], nets=[net.name]))
    return out + [_finding(**row) for row in (*in_no_net(circuit), *unwired_rows(circuit))]


def _no_connect_pins(circuit, lib_symbols: dict) -> list[dict]:
    from silkrein.authoring.authoring.no_connect_gate import (
        HINT,
        describe_row,
        no_connect_pin_rows,
    )
    return [_finding("structure.no_connect_pin", f"{describe_row(row)} To fix it, {HINT}.",
                     refs=[row["ref"]], nets=[row["net"]])
            for row in no_connect_pin_rows(circuit, lib_symbols)]


def _multi_unit_conflicts(circuit, lib_symbols: dict) -> list[dict]:
    from silkrein.authoring.authoring.multi_unit_gate import bare_target_refusals
    from silkrein.schematic.authoring.sch.multi_unit_sheets import multi_unit_sheet_conflicts
    return [_finding("structure.multi_unit_sheet_conflict",
                     f"multi-unit part {ref} has units on sheets {sheets}; every unit of one "
                     "part must sit on one sheet — give them all the same \"sheet\".",
                     refs=[ref])
            for ref, sheets in sorted(multi_unit_sheet_conflicts(circuit.parts).items())] + [
        _finding("structure.multi_unit_decouples_no_pin",       # #1176
                 f"{ref}: {why}. The build refuses this.", refs=[ref])
        for ref, why in bare_target_refusals(circuit, lib_symbols)]


# --- sheets ------------------------------------------------------------------

def _plan(circuit):
    """``(planned circuit, hierarchical, auto_split_info, error)`` from the build's own
    sheet planner, with its stderr telemetry kept off the caller's terminal."""
    from silkrein.authoring.authoring.project_builder_options import _BuildOptions
    from silkrein.authoring.authoring.project_builder_stages import _plan_sheets

    try:
        with warnings.catch_warnings(), contextlib.redirect_stderr(io.StringIO()):
            warnings.simplefilter("ignore")
            planned, hierarchical, info = _plan_sheets(_BuildOptions(), circuit, circuit.board)
    except (NotImplementedError, ValueError) as exc:
        return circuit, False, {}, str(exc)
    return planned, hierarchical, info, None


def _refs_by_sheet(parts) -> dict:
    by: dict = {}
    for p in parts:
        by.setdefault(p.sheet, set()).add(p.ref)
    return by


def _sheet_findings(circuit, planned, hierarchical: bool, info: dict) -> list[dict]:
    from silkrein.schematic.authoring.sch.partition import MAX_PARTS_PER_SHARED_SHEET

    out: list[dict] = []
    authored = _refs_by_sheet(circuit.parts)
    if None in authored and len(authored) > 1:
        rootless = sorted(authored[None])
        out.append(_finding(
            "sheets.mixed_sheet_assignment",
            f"{len(rootless)} part(s) have no \"sheet\" while others do, so the whole design is "
            f"drawn FLAT on one sheet: {', '.join(rootless)}. Give every part a sheet, or "
            "remove \"sheet\" from all of them.", refs=rootless))
    if set(authored) == {None} and len({p.subsystem for p in circuit.parts} - {None}) >= 2 \
            and hierarchical:
        out.append(_finding(
            "sheets.partitioned",
            "no part names a sheet, so the partitioner puts each subsystem on a sheet "
            f"({len(_refs_by_sheet(planned.parts))} sheets); set \"sheet\" to choose them."))
    for sheet, refs in sorted(authored.items(), key=lambda kv: _sheet_key(kv[0])):
        if len(refs) > MAX_PARTS_PER_SHARED_SHEET:
            out.append(_finding(
                "sheets.over_capacity",
                f"sheet {_sheet_key(sheet)!r} holds {len(refs)} parts, over the partitioner's "
                f"{MAX_PARTS_PER_SHARED_SHEET}-part page; split it by \"sheet\" (or "
                "\"subsystem\") so each page stays legible.",
                refs=sorted(refs), sheet=_sheet_key(sheet)))
    if hierarchical:
        for sheet, refs in sorted(_refs_by_sheet(planned.parts).items(),
                                  key=lambda kv: _sheet_key(kv[0])):
            if len(refs) <= 2:
                out.append(_finding(
                    "sheets.tiny_sheet",
                    f"sheet {_sheet_key(sheet)!r} holds only {len(refs)} part(s); move "
                    "them onto the sheet they connect to most.",
                    refs=sorted(refs), sheet=_sheet_key(sheet)))
    out.extend(_split_groups(circuit))
    out.extend(
        _finding("sheets.auto_split",
                 f"the sheet planner draws {page['part_count']} part(s) of sheet "
                 f"{page['from']!r} as page {page['sheet']!r} (applied: "
                 f"{info.get('applied')}); assign \"sheet\" yourself to choose the cut.",
                 refs=page.get("refs", ()), sheet=str(page["from"]))
        for page in info.get("pages", ()) if page.get("sheet") != page.get("from"))
    return out


def _split_groups(circuit) -> list[dict]:
    """A ``subsystem`` or ``layout_group`` whose parts sit on more than one sheet."""
    out: list[dict] = []
    if len({p.sheet for p in circuit.parts}) < 2:
        return out
    for field in ("subsystem", "layout_group"):
        groups: dict = {}
        for p in circuit.parts:
            name = getattr(p, field, None)
            if name:
                groups.setdefault(name, {}).setdefault(_sheet_key(p.sheet), set()).add(p.ref)
        for name, by_sheet in sorted(groups.items()):
            if len(by_sheet) > 1:
                where = "; ".join(f"{s}: {', '.join(sorted(r))}"
                                  for s, r in sorted(by_sheet.items()))
                out.append(_finding(
                    "sheets.subsystem_split",
                    f"{field} {name!r} is cut across {len(by_sheet)} sheets ({where}); put "
                    "its parts on one sheet, or split it into two groups.",
                    refs=[r for rs in by_sheet.values() for r in rs]))
    return out


def _sheet_summary(planned, net_plan: dict) -> dict:
    out: dict = {}
    for sheet, refs in sorted(_refs_by_sheet(planned.parts).items(),
                              key=lambda kv: _sheet_key(kv[0])):
        key = _sheet_key(sheet)
        nets_here = [n for n, row in net_plan.items() if key in row["sheets"]]
        cross = sorted(n for n in nets_here if len(net_plan[n]["sheets"]) > 1
                       and net_plan[n]["kind"] != "power")
        out[key] = {
            "part_count": len(refs), "refs": sorted(refs),
            "net_count": len(nets_here), "cross_sheet_nets": cross,
            "cross_sheet_net_count": len(cross),
            "subsystems": sorted({p.subsystem for p in planned.parts
                                  if p.sheet == sheet and p.subsystem}),
        }
    return out


# --- net plan ----------------------------------------------------------------

def _net_plan(planned, hierarchical: bool, lib_symbols: dict) -> tuple[dict, list[dict]]:
    """``({net: plan row}, findings)`` — how the build draws each net."""
    from silkrein.schematic.authoring.sch.hierarchy import (
        _cross_sheet_nets,
        sheet_local_nets_to_promote,
    )
    from silkrein.schematic.authoring.sch.port_direction import pin_type_lookup
    from silkrein.schematic.authoring.sch.power_symbols import power_symbol_for

    part_sheet = {p.ref: p.sheet for p in planned.parts} if hierarchical else {}
    cross = _cross_sheet_nets(planned, part_sheet) if hierarchical else {}
    # build_multi_sheet_project's R0/R9 rule: an explicit style is kept, auto / None
    # is ``global``.
    styled = {n.name: (n.net_style if n.net_style in ("global", "hierarchical", "local")
                       else "global")
              for n in planned.nets if n.name in cross}
    promoted = set(sheet_local_nets_to_promote(
        planned, use_trace_solver=False, already_styled=set(styled), cross_nets=cross))
    pin_type_of = pin_type_lookup(planned, lib_symbols) if styled else None
    plan: dict = {}
    findings: list[dict] = []
    for net in planned.nets:
        sheets = sorted({_sheet_key(part_sheet.get(r)) for r, _p in net.nodes}) or [ROOT]
        symbol = power_symbol_for(net.name)
        row: dict = {"kind": "local", "sheets": sheets, "nodes": len(net.nodes), "direction": {}}
        if symbol:
            row.update(kind="power", power_symbol=symbol)
        elif net.name in cross:
            row["kind"] = styled[net.name]
            findings.extend(_directions(net, row, part_sheet, pin_type_of))
            if row["kind"] == "local":
                findings.append(_finding(
                    "netplan.local_spans_sheets",
                    f"net {net.name!r} has net_style \"local\" but reaches sheets {sheets}; a "
                    "local label does not leave its sheet, so the net is drawn OPEN. Drop "
                    "net_style or set it to \"global\" / \"hierarchical\".", nets=[net.name]))
        else:
            row["label"] = "one_global_label" if net.name in promoted else "plain"
        plan[net.name] = row
    findings.extend(_power_names(planned, plan))
    findings.extend(_direction_sheet_names(planned, part_sheet))
    return plan, findings


def _directions(net, row: dict, part_sheet: dict, pin_type_of) -> list[dict]:
    """Fill ``row["direction"]`` per sheet with the port shape the build draws, and say
    when that shape is a fallback or fights the net's ``driver``."""
    from silkrein.schematic.authoring.sch.port_direction import sheet_port_shape

    out: list[dict] = []
    sources: dict = {}
    for sheet in row["sheets"]:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            shape, source = sheet_port_shape(net, sheet, part_sheet, style=row["kind"],
                                             pin_type_of=pin_type_of)
        row["direction"][sheet] = shape
        sources[sheet] = source
        out.extend(_finding("netplan.direction_conflicts_driver",
                            f"{w.message} Remove \"direction\", or make it agree with \"driver\".",
                            nets=[net.name], sheet=sheet) for w in caught)
    row["direction_source"] = sources
    if row["kind"] == "hierarchical" and any(s == "default" for s in sources.values()):
        out.append(_finding(
            "netplan.hier_no_direction",
            f"hierarchical net {net.name!r} has no \"direction\" or \"driver\" and its pin "
            "types do not say which sheet drives it, so its ports are drawn bidirectional on "
            f"{sorted(s for s, v in sources.items() if v == 'default')}; set \"driver\": "
            "\"REF/PAD\" or a per-sheet \"direction\".", nets=[net.name]))
    driver = getattr(net, "driver", None)
    by_sheet = getattr(net, "direction_by_sheet", None) or {}
    if driver and by_sheet:
        drv_sheet = part_sheet.get(driver.split("/", 1)[0])
        bad = sorted(s for s, d in by_sheet.items()
                     if (s == drv_sheet and d == "in") or (s != drv_sheet and d == "out"))
        if bad:
            out.append(_finding(
                "netplan.direction_conflicts_driver",
                f"net {net.name!r}: driver {driver} sits on sheet {drv_sheet!r}, but "
                f"\"direction\" says otherwise on {bad} (the per-sheet direction wins); fix "
                "the direction or the driver.", nets=[net.name]))
    return out


def _direction_sheet_names(planned, part_sheet: dict) -> list[dict]:
    """The build's own refusal (``check_sheet_names``), one finding per net."""
    from silkrein.core.authoring.pcb.spec_model import CircuitSpec
    from silkrein.schematic.authoring.sch.port_direction import check_sheet_names

    out: list[dict] = []
    if not part_sheet:
        out.extend(_finding(
            "netplan.direction_unknown_sheet",
            f"net {net.name!r} gives a per-sheet \"direction\" ({sorted(net.direction_by_sheet)}) "
            "on a design drawn on one sheet; give the parts sheets or use a single direction.",
            nets=[net.name]) for net in planned.nets if net.direction_by_sheet)
        return out
    for net in planned.nets:
        if not net.direction_by_sheet:
            continue
        try:
            check_sheet_names(CircuitSpec(parts=[], nets=[net]), part_sheet)
        except ValueError as exc:
            out.append(_finding("netplan.direction_unknown_sheet",
                                f"{exc}; the build refuses this — fix the sheet name.",
                                nets=[net.name]))
    return out


def _power_names(planned, plan: dict) -> list[dict]:
    from silkrein.schematic.authoring.trace_solver.mst_pair_solver import _is_power_net
    names = sorted(n.name for n in planned.nets
                   if _is_power_net(n.name) and plan[n.name]["kind"] != "power")
    return [_finding(
        "netplan.power_name_no_symbol",
        f"net {name!r} is named like a power rail but has no power symbol, so it is drawn "
        "as a label; rename it to a rail the symbol table knows (e.g. +3V3, +5V, GND) if "
        "it is one.", nets=[name]) for name in names]


# --- poses -------------------------------------------------------------------

def _explicit(raw_parts: list, key: str) -> set[tuple[str, int]]:
    return {(str(p.get("ref")), int(p.get("unit") or 1)) for p in raw_parts
            if isinstance(p, dict) and p.get(key) is not None}


def _poses(spec: dict, circuit, lib_symbols: dict) -> list[dict]:
    raw = [p for p in spec.get("parts", []) if isinstance(p, dict)]
    posed, pinned = _explicit(raw, "at_mm"), _explicit(raw, "sch_at_mm")
    out: list[dict] = []
    unposed = sorted({p.ref for p in circuit.parts
                      if (p.ref, int(p.unit)) not in posed | pinned})
    if unposed:
        out.append(_finding(
            "poses.no_at_mm",
            f"{len(unposed)} of {len({p.ref for p in circuit.parts})} part(s) have no at_mm "
            "and start at (100, 50); the schematic placer positions them. Give at_mm to the "
            "parts whose sheet position matters.", refs=unposed))
    parts = [p for p in circuit.parts if (p.ref, int(p.unit)) in posed]
    stacks: dict = {}
    for p in parts:
        stacks.setdefault((p.sheet, round(p.at_mm[0], 3), round(p.at_mm[1], 3)), []).append(p.ref)
    for (sheet, x, y), refs in sorted(stacks.items(),
                                      key=lambda kv: (_sheet_key(kv[0][0]), kv[0][1:])):
        if len(refs) > 1:
            out.append(_finding(
                "poses.stacked",
                f"{len(refs)} parts share at_mm ({x}, {y}): {', '.join(sorted(refs))}; give each "
                "its own position.", refs=refs, sheet=_sheet_key(sheet)))
    # A symbol with ``sch_at_mm`` is not drawn at ``at_mm``; ``schematic.*`` checks it there.
    out.extend(_overlaps([p for p in parts if (p.ref, int(p.unit)) not in pinned],
                         circuit, lib_symbols))
    out.extend(_board_rotation(raw, circuit))
    return out


def _overlaps(parts: list, circuit, lib_symbols: dict) -> list[dict]:
    from silkrein.schematic.authoring.sch.geometry import body_world_bbox
    from silkrein.schematic.authoring.sch_gd._util import _catalog_for, _lib_id

    out: list[dict] = []
    try:
        catalog = _catalog_for(circuit, lib_symbols)
    except Exception as exc:
        return [_finding("poses.symbol_unresolved",
                         f"the symbol catalog could not be built ({exc}); body overlap "
                         "not checked.")]
    def bbox(p):
        try:
            return body_world_bbox(p, _lib_id(p), catalog)
        except Exception:
            return None

    measured = [(p, bbox(p)) for p in parts]
    boxes = [(p, b) for p, b in measured if b is not None]
    unresolved = [p.ref for p, b in measured if b is None]
    if unresolved:
        out.append(_finding(
            "poses.symbol_unresolved",
            f"{len(unresolved)} posed part(s) have a symbol the catalog cannot resolve, so "
            f"their body overlap is not checked: {', '.join(sorted(set(unresolved)))}.",
            refs=unresolved))
    tol = 0.05
    for i, (a, ba) in enumerate(boxes):
        for b, bb in boxes[i + 1:]:
            if a.sheet != b.sheet or a.ref == b.ref or tuple(a.at_mm) == tuple(b.at_mm):
                continue
            dx = min(ba[2], bb[2]) - max(ba[0], bb[0])
            dy = min(ba[3], bb[3]) - max(ba[1], bb[1])
            if dx > tol and dy > tol:
                out.append(_finding(
                    "poses.body_overlap",
                    f"the bodies of {a.ref} at {tuple(a.at_mm)} and {b.ref} at {tuple(b.at_mm)} "
                    f"overlap by {dx:.2f} x {dy:.2f} mm; move one of them.",
                    refs=[a.ref, b.ref], sheet=_sheet_key(a.sheet)))
    return out


def _board_rotation(raw: list, circuit) -> list[dict]:
    """SR-3276: ``rotation_deg`` turns the SYMBOL; the board takes it only where no
    ``pcb_rotation_deg`` is given. On a spec that places footprints with ``pcb_at_mm``
    that is usually a board rotation written in the schematic's field."""
    if not _explicit(raw, "pcb_at_mm"):
        return []
    has_pcb_rot = _explicit(raw, "pcb_rotation_deg")
    refs = sorted({str(p.get("ref")) for p in raw
                   if p.get("rotation_deg") not in (None, 0, 0.0)
                   and (str(p.get("ref")), int(p.get("unit") or 1)) not in has_pcb_rot})
    if not refs:
        return []
    return [_finding(
        "poses.rotation_not_board",
        f"{len(refs)} part(s) set rotation_deg but no pcb_rotation_deg on a spec that places "
        f"footprints with pcb_at_mm: {', '.join(refs)}. rotation_deg turns the schematic "
        "symbol; to turn the footprint set pcb_rotation_deg.", refs=refs)]


# --- motifs ------------------------------------------------------------------

def _motif_findings(forecast: dict) -> list[dict]:
    out: list[dict] = []
    for sheet, row in sorted(forecast.items()):
        if row["not_forecast"]:
            names = [r["template"] for r in row["not_forecast"]]
            out.append(_finding(
                "motif.not_forecast",
                f"{len(names)} recognizer(s) could not be forecast from the netlist: "
                f"{', '.join(names)} (see motif_forecast.not_forecast for why).", sheet=sheet))
        if row["unclaimed_refs"]:
            out.append(_finding(
                "motif.unclaimed",
                f"{len(row['unclaimed_refs'])} part(s) no forecast motif takes; the generic "
                "placer and router draw them. Set role / purpose, or a draw pose, where a "
                "motif was expected.", refs=row["unclaimed_refs"], sheet=sheet))
    return out


# --- entry point --------------------------------------------------------------

def check_spec(spec: dict, *, extra_lib_symbols: dict | None = None,
               forecast: bool = True, schematic: bool = True) -> dict:
    """Check ``spec`` without building it. Read-only: no KiCad process, no file written.

    Returns ``{ok, verdict, waivers, counts, findings, sheets, hierarchical, auto_split,
    sheet_layout, net_plan, motif_forecast, wiring, pins_not_in_spec, seconds}``. ``ok`` is
    ``False`` when any finding is an ``error``. ``verdict`` is ``fail`` then, else ``pass``, or
    ``pass_with_waivers`` where the spec leaves parts or pins open on purpose: ``waivers``
    (:mod:`.spec_check_waivers`).
    ``forecast=False`` skips the motif forecast (the slowest part on a large spec).
    ``pins_not_in_spec`` is ``{ref: [pin]}``: what the sheet marks no-connect unasked.
    ``schematic=False`` is for a board-only build: no :data:`SHEET_ONLY_RULES` finding.
    """
    t0 = time.perf_counter()
    findings = _key_findings(spec)
    try:
        circuit, spec, lib_symbols = _parse(spec, extra_lib_symbols)
    except SpecKeyError:                     # every problem in it is a finding already
        return _result(findings, t0)
    except SchematicBuildError as exc:       # a sch_* key with an unusable value
        findings.append(_finding(**refusal_row(exc)))
        return _result(findings, t0)
    except (ValueError, TypeError, KeyError) as exc:
        findings.append(_finding("structure.parse_error",
                                 f"parse_spec refuses the spec: {exc}"))
        return _result(findings, t0)
    findings += (_structure(circuit) + _no_connect_pins(circuit, lib_symbols)
                 + _multi_unit_conflicts(circuit, lib_symbols))
    symbols = SymbolPins(circuit, lib_symbols)
    supply, left_out = supply_rows(circuit, symbols)
    findings += [_finding(**row) for row in (*supply, *buildable_rows(circuit, symbols))]
    planned, hierarchical, info, plan_error = _plan(circuit)
    findings += _sheet_findings(circuit, planned, hierarchical, info)
    net_plan, net_findings = _net_plan(planned, hierarchical, lib_symbols)
    findings += net_findings + _poses(spec, circuit, lib_symbols)
    findings += [_finding(**row) for row in (*polarity_suspects(circuit, lib_symbols),
                                             *_symbol_rows(circuit, spec))]
    wiring_rows, wiring = spec_wiring(circuit, lib_symbols)
    findings += [_finding(**row) for row in wiring_rows]
    part_sheet = {p.ref: p.sheet for p in planned.parts} if hierarchical else None
    if schematic and plan_error is None:      # no planned sheet: no sheet to judge pins on
        findings += [_finding(**row) for row in refusal_rows(spec, part_sheet)]
    motifs = None
    if forecast:
        motifs = forecast_motifs(spec, part_sheet)
        findings += _motif_findings(motifs)
    if not schematic:
        findings = [f for f in findings if f["rule"] not in SHEET_ONLY_RULES]
    return _result(findings, t0, waivers_of(circuit), extra={
        "hierarchical": hierarchical,
        "sheet_plan_error": plan_error,
        "auto_split": {k: info.get(k) for k in ("applied", "skipped_reason", "pages")},
        "sheets": _sheet_summary(planned, net_plan),
        "sheet_layout": _drawn_by(spec, hierarchical),
        "net_plan": net_plan,
        "motif_forecast": motifs,
        "wiring": wiring,
        "parts": len({p.ref for p in circuit.parts}),
        "nets": len(circuit.nets),
        "pins_not_in_spec": left_out,
    })


def _drawn_by(spec: dict, hierarchical: bool) -> dict:
    """The engine that a build with default options takes, as :mod:`.sheet_layout` decides it. A
    drawing by rule that fails a check still goes to the search engine."""
    why = "the design has several sheets" if hierarchical else spec_reason(spec)
    return {"drawn_by": "search" if why else "rule", "why": why}


def _symbol_rows(circuit, spec: dict) -> list[dict]:
    """The parts whose pads or symbol are wrong for what they are, one row per part: a strip
    whose pads disagree with the stock pinout is not also told that it is a strip."""
    crossed = pinout_mismatches(circuit)
    told = {ref for row in crossed for ref in row["refs"]}
    return crossed + [v.row() for v in identify_parts(spec).violations
                      if told.isdisjoint(v.refs)]


def _parse(spec: dict, extra_lib_symbols: dict | None):
    from silkrein.authoring.authoring.multi_unit_gate import expand_single_entry_multi_unit
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    if not isinstance(spec, dict):
        msg = f"a spec is a dict, got {type(spec).__name__}"
        raise TypeError(msg)
    spec, _warnings = expand_single_entry_multi_unit(spec, extra_lib_symbols)
    if extra_lib_symbols:
        spec = {**spec, "_lib_symbols": {**(spec.get("_lib_symbols") or {}), **extra_lib_symbols}}
    circuit = parse_spec(spec, strict=False, allow_pad_conflicts=True)
    return circuit, spec, dict(spec.get("_lib_symbols") or {})


def _result(findings: list[dict], t0: float, waivers: list[dict] | None = None,
            extra: dict | None = None) -> dict:
    by_sev = Counter(f["severity"] for f in findings)
    ok, waivers = not by_sev.get("error"), waivers or []
    return {
        "ok": ok, "verdict": verdict_of(ok, waivers), "waivers": waivers,
        "counts": {"findings": len(findings),
                   "by_severity": {s: by_sev.get(s, 0) for s in ("error", "warning", "info")},
                   "by_rule": dict(sorted(Counter(f["rule"] for f in findings).items()))},
        "findings": findings,
        **(extra or {}),
        "seconds": round(time.perf_counter() - t0, 3),
    }


def main(argv: list[str] | None = None) -> int:
    """CLI: check each spec file named; print JSON; exit 1 when any has an error."""
    paths = list(sys.argv[1:] if argv is None else argv)
    if not paths:
        print("usage: python -m silkrein.authoring.authoring.spec_check SPEC.json [...]",
              file=sys.stderr)
        return 2
    results = []
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            results.append({"path": path, **check_spec(json.load(fh))})
    json.dump(results[0] if len(results) == 1 else results, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
