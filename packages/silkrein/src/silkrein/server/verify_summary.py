"""The two summary blocks ``verify`` adds to ERC and DRC (#402).

``bring_up`` runs the fourteen board-start checks an agent otherwise has to know
by name (boot straps, boot sequence, power cycles, floating control pins,
voltage mismatches, BOOT / COMP / SS wiring, supply pins left open, USB-C CC
resistors, crystal load capacitors, I2C addresses, exchanged bus lines, LED and
diode wiring, op-amp inputs, a capacitor on each supply net) on ONE net graph.
``legibility`` counts what
``score_schematic(lens="eyeball")`` calls LETHAL or HARD, on every sheet of the
project. Both give counts, a few worst rows and the name of the tool that
returns everything; neither re-derives a verdict of its own.

Three rules:

* **Nothing recognised is not a pass.** The checks find pins and rails by NAME,
  so a board whose symbols name nothing yields zero findings from every one of
  them. Each check therefore has a ``status``: ``findings``, ``no_findings``,
  ``not_assessed`` (with the ``reason``) or ``failed`` (with the ``error``),
  and carries the count of things it looked at. A whole block with no finding
  but something it could not look at says ``partly_assessed``.
* **An exception stays in its block.** It never reaches ERC or DRC, which are
  already in the result.
* **No verdict of ERC or DRC changes.** The blocks are beside them.
"""
from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from silkrein.server import tool_profiles

#: rows listed per check / per legibility block, whatever ``max_rows`` is
WORST_ROWS = 3
#: names listed inside one row
_ROW_NAMES = 6

LENS = "eyeball"
#: No further sheet is scored once this many seconds are spent. 250 kB of sheet
#: takes about half a second, so it only stops a very large project.
LEGIBILITY_BUDGET_S = 10.0
#: A sheet bigger than this is not scored (one sheet cannot be interrupted).
LEGIBILITY_MAX_SHEET_BYTES = 4_000_000

FINDINGS, NO_FINDINGS, PARTLY, NOT_ASSESSED, FAILED = (
    "findings", "no_findings", "partly_assessed", "not_assessed", "failed")

_NO_SCHEMATIC = "no schematic found"
_LEGACY = ("KiCad 5 legacy schematic: kicad-cli links none of its symbols, so there is "
           "no netlist and no drawing to assess. Save it as .kicad_sch first")


def _tool(name: str) -> dict:
    """``{"tool": name}``; a tool this server's profile withholds is named as such."""
    allowed = tool_profiles.ACTIVE.allowed
    return {"tool" if allowed is None or name in allowed else "tool_not_served": name}


def _error(exc: Exception) -> str:
    from silkrein.server.mcp_app import _sanitize_message
    return _sanitize_message(f"{type(exc).__name__}: {exc}")[:300]


def _verdict(findings: int, rows: list[dict], **seen) -> dict:
    out = {"status": FINDINGS if findings else NO_FINDINGS, "findings": findings, **seen}
    if rows:
        out["worst"] = rows[:WORST_ROWS]
    return out


def _not_assessed(reason: str) -> dict:
    return {"status": NOT_ASSESSED, "reason": reason}


def _pick(row: dict, *keys: str) -> dict:
    return {k: row[k] for k in keys if row.get(k) not in (None, "")}


# --- what the bring-up checks find to look at ----------------------------------

def dependencies(causality) -> int:
    """How many parts make a rail or drive an enable / reset pin. With none, every part
    simply waits for its supply: nothing to order, and no path a cycle could take."""
    return sum(d.get("kind") in ("derive", "enable")
               for _u, _v, d in causality.graph.edges(data=True))


def control_pins(graph, enable_tree: dict) -> int:
    """How many enable / reset pins were recognised, by name or by what holds them."""
    from silkrein.analysis.analysis.held_pins import BUCKETS
    pins = {key for key, t in graph.pin_tags.items()
            if t.function in ("enable", "reset") and graph.net_of(*key) is not None}
    return len(pins | {(r["target"], r["target_pin"]) for k in BUCKETS for r in enable_tree[k]})


def supplied_parts(graph) -> dict[str, dict]:
    """The parts with a supply pin on a rail of known voltage, without the protection parts,
    which ``check_voltage_mismatch`` leaves out; comparing takes two."""
    from silkrein.analysis.analysis.checks import (
        _primary_power_rail_per_component,
        _protection_parts,
    )
    left_out = _protection_parts(graph)
    return {ref: rail for ref, rail in _primary_power_rail_per_component(graph).items()
            if ref not in left_out}


# --- bring-up ------------------------------------------------------------------

class _Board:
    """The annotated net graph, with the power and enable trees built once."""

    def __init__(self, described: dict, rail_voltages: dict | None = None,
                 sch: Path | None = None):
        from silkrein.analysis.analysis import (
            NetGraph,
            annotate,
            build_enable_tree,
            build_power_tree,
        )
        self.sch = sch
        self.graph = NetGraph.from_describe(described)
        self.rail_voltages = rail_voltages
        annotate(self.graph, rail_voltages)
        self.power = build_power_tree(self.graph)
        self.causality = self.power["causality"]
        self.enable = build_enable_tree(self.graph, causality=self.causality)

    def has_dependency(self) -> bool:
        return dependencies(self.causality) > 0


_NO_DEPENDENCY = "no regulator and no driven enable or reset pin recognised"


def _straps(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_strap_conflicts
    rep = check_strap_conflicts(b.graph)
    if not rep["straps"]:
        return _not_assessed("no strap pin recognised by name: check an MCU's straps in its "
                             "datasheet")
    rows = [_pick(v, "kind", "ref", "pinfunction", "net", "member")
            for v in sorted(rep["violations"], key=lambda v: v["severity"] != "error")]
    out = _verdict(rep["violation_count"], rows, strap_pins=len(rep["straps"]),
                   parts=sorted({s["ref"] for s in rep["straps"]})[:_ROW_NAMES])
    if unsure := [s for s in rep["straps"] if s["status"] == "undecided"]:
        out["undecided"] = len(unsure)
        out["undecided_pins"] = [f"{s['ref']}.{s['pin']} {s['pinfunction']}"
                                 for s in unsure][:_ROW_NAMES]
        out["reason"] = (f"{len(unsure)} boot strap(s) whose level or boot mode could not "
                         "be judged: check them against the datasheet")
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _with_open_pins(out: dict, rep: dict) -> dict:
    """``out``, no longer clean when ``rep`` lists control pins nobody could judge."""
    from silkrein.analysis.analysis.held_pins import open_question
    if said := open_question(rep["undecided"], rep["waits_for_driver"]):
        out["reason"] = said
        if rep["undecided"]:
            out["undecided"] = len(rep["undecided"])
            out["undecided_pins"] = [f"{r['ref']}.{r['pin']} {r['pin_name']}"
                                     for r in rep["undecided"]][:_ROW_NAMES]
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _boot_sequence(b: _Board) -> dict:
    from silkrein.analysis.analysis import derive_boot_sequence
    rep = derive_boot_sequence(b.graph, b.causality)
    if not b.has_dependency() and not rep["blocked_by"]:
        return _not_assessed(_NO_DEPENDENCY)
    rows = [_pick(p, "ref", "pin", "pin_name", "held_level", "held_by")
            for p in rep["blocked_by"]]
    rows += [{"members": c["members"][:_ROW_NAMES], "size": c["size"]}
             for c in sorted(rep["cycles"], key=lambda c: -c["size"])]
    return _with_open_pins(_verdict(len(rows), rows, derivable=bool(rep["ok"]),
                                    steps=len(rep["steps"])), rep)


def _power_cycles(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_power_cycles
    if not b.has_dependency():
        return _not_assessed(_NO_DEPENDENCY)
    rep = check_power_cycles(b.graph, b.causality)
    rows = [{"members": c["cycle"][:_ROW_NAMES], "size": c["size"], "reason": c["reason"]}
            for c in sorted(rep["critical"], key=lambda c: -c["size"])]
    out = _verdict(len(rep["critical"]), rows, regulators=len(b.power["regulators"]),
                   with_external_entry=len(rep["info"]))
    if unsure := [c["cycle"] for c in rep["info"] if not c["confirmed"]]:
        out["undecided"] = len(unsure)
        out["reason"] = ("whether these loops can start is not on the schematic: "
                         + "; ".join(", ".join(c[:_ROW_NAMES]) for c in unsure[:_ROW_NAMES]))
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _floating(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_floating_control_pins
    pins = control_pins(b.graph, b.enable)
    if not pins:
        return _not_assessed("no enable or reset pin recognised by pin name")
    rep = check_floating_control_pins(b.graph, enable_tree_result=b.enable)
    rows = [_pick(v, "severity", "kind", "ref", "pin", "function", "net", "held_by")
            for v in sorted(rep["violations"], key=lambda v: v["severity"] != "error")]
    return _with_open_pins(_verdict(rep["violation_count"], rows, control_pins=pins,
                                    suppressed=rep["suppressed_count"]), rep)


def _undecided_reason(unsure: list[dict]) -> str:
    pulled = sum("pull_up_rails" in u for u in unsure)
    supplies = len(unsure) - pulled
    parts = []
    if supplies:
        parts.append(f"{supplies} net(s) meet a part with several supplies, one of "
                     "which matches: check which supply drives that pin")
    if pulled:
        parts.append(f"{pulled} net(s) have a pull-up to a rail that does not match a "
                     "part's supply: check that pin's rating and input threshold")
    return "; ".join(parts)


def _voltage(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_voltage_mismatch
    from silkrein.analysis.analysis.uncompared_parts import reason as uncompared
    rails = supplied_parts(b.graph)
    rep = check_voltage_mismatch(b.graph)
    unknown = rep["not_assessed"]
    if len(rails) < 2:
        return _not_assessed(f"{len(rails)} part(s) with a supply pin on a rail of known "
                             "voltage; two are needed to compare"
                             + (f". {uncompared(unknown)}" if unknown else ""))
    unsure, real = rep["undecided"], rep["violations"]
    rows = [{**_pick(v, "net", "gap_v"),
             "domains": {f"{d['voltage_v']:g}V": sorted({e["ref"] for e in d["endpoints"]})
                         [:_ROW_NAMES] for d in v["voltage_domains"]}}
            for v in sorted(real, key=lambda v: -v["gap_v"])]
    out = _verdict(len(real), rows, warnings=rep["warning_count"],
                   parts_compared=len(rails),
                   voltages=sorted({r["voltage_v"] for r in rails.values()}))
    if unsure:
        out["undecided"] = len(unsure)
        out["reason"] = _undecided_reason(unsure)
    if unknown:
        out["not_compared_parts"] = [r["ref"] for r in unknown][:_ROW_NAMES]
        out["reason"] = "; ".join(filter(None, (out.get("reason"), uncompared(unknown))))
    if (unsure or unknown) and not real:
        out["status"] = PARTLY
    return out


def _support_pins(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_support_pins
    rep = check_support_pins(b.graph)
    if not rep["support_pins"]:
        return _not_assessed("no BOOT, COMP or SS pin recognised by name")
    rows = [_pick(v, "ref", "pin", "name", "kind", "reason") for v in rep["violations"]]
    return _verdict(rep["violation_count"], rows, pins=len(rep["support_pins"]),
                    suppressed=rep["suppressed_count"])


def _open_wiring(out: dict, rows: list[dict], what: str) -> dict:
    """``out`` with the ``rows`` a wiring check could not judge."""
    if rows:
        out["undecided"] = len(rows)
        first = rows[0]
        at = f"{first['ref']}.{first['pin']}" if "pin" in first else first["ref"]
        out["reason"] = f"{len(rows)} {what} not judged. {at}: {first['reason']}"
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _wiring_row(rep: dict, rows: str) -> dict:
    """The row of a ``check_rows`` report; ``rows`` is the name of its list."""
    unknown = rep["not_assessed"]
    if rep.get("none_found"):
        return _not_assessed(rep["reason"])
    if rep["status"] == NOT_ASSESSED:
        # The part is there and none of it could be judged: an open question, not "nothing
        # on this board to look at". ``partly_assessed`` is what the verdict reads as a gap.
        return {"status": PARTLY, "findings": 0, "looked_at": len(rep[rows]),
                "undecided": len(unknown),
                "reason": "; ".join(dict.fromkeys(u["reason"] for u in unknown[:WORST_ROWS]))}
    out = _verdict(len(rep["findings"]), [
        _pick(f, "ref", "refs", "pin", "net", "message") for f in rep["findings"]],
        looked_at=len(rep[rows]))
    if unknown:
        out["undecided"] = len(unknown)
        out["reason"] = "; ".join(dict.fromkeys(u["reason"] for u in unknown[:WORST_ROWS]))
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _open_supply_pins(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_open_supply_pins
    rep = check_open_supply_pins(b.graph)
    if not rep["supply_pins"] and not rep["undecided"]:
        return _not_assessed("no pin on this schematic is typed as a power input")
    rows = [_pick(v, "ref", "pin", "pin_name", "net", "reason") for v in rep["violations"]]
    out = _verdict(rep["violation_count"], rows, supply_pins=rep["supply_pins"])
    if unsure := rep["undecided"]:
        out["undecided"] = len(unsure)
        out["undecided_pins"] = [f"{u['ref']}.{u['pin']} {u['pin_name']}"
                                 for u in unsure][:_ROW_NAMES]
        out["reason"] = (f"{len(unsure)} open pin(s) that may need a supply or ground: check "
                         "them against the datasheet")
        if out["status"] == NO_FINDINGS:
            out["status"] = PARTLY
    return out


def _usb_c_cc(b: _Board) -> dict:
    from silkrein.analysis.analysis.usb_c_cc import check_usb_c_cc
    return _wiring_row(check_usb_c_cc(b.graph, rail_voltages=b.rail_voltages), "pins")


def _crystal_load(b: _Board) -> dict:
    from silkrein.analysis.analysis.crystal_load import check_crystal_load
    return _wiring_row(check_crystal_load(b.graph), "crystals")


def _i2c_addresses(b: _Board) -> dict:
    from silkrein.authoring.authoring.i2c_addresses import check_i2c_addresses
    return _wiring_row(check_i2c_addresses(b.graph), "pairs")


def _bus_lines(b: _Board) -> dict:
    from silkrein.analysis.analysis import check_bus_lines
    from silkrein.authoring.authoring.wiring_checks import schematic_pin_functions
    rep = check_bus_lines(b.graph, schematic_pin_functions(b.sch, b.graph))
    if not rep["bus_pins"]:
        return _not_assessed("no I2C, USB, CAN, RS-485 or UART pin recognised by name")
    if not (rep["compared"] or rep["not_assessed"]):
        return _not_assessed(f"none of {rep['bus_pins']} bus pins meets one that names its line")
    rows = [_pick(v, "kind", "refs", "nets", "reason") for v in rep["violations"]]
    return _open_wiring(_verdict(rep["violation_count"], rows, bus_pins=rep["bus_pins"],
                                 compared=rep["compared"]), rep["not_assessed"], "bus pin(s)")


def _part_wiring(b: _Board) -> dict:
    from silkrein.authoring.authoring.wiring_checks import part_wiring
    rep = part_wiring(b.graph)
    if not (rep["checked"] or rep["violations"]):
        return _not_assessed("no LED, and no diode across a coil or a rail, recognised")
    rows = [_pick(v, "kind", "ref", "nets", "reason") for v in rep["violations"]]
    return _open_wiring(_verdict(rep["violation_count"], rows, leds=rep["leds"],
                                 load_diodes=rep["load_diodes"]),
                        rep["not_assessed"], "part(s)")
def _opamp_inputs(b: _Board) -> dict:
    from silkrein.analysis.analysis.opamp_inputs import check_opamp_inputs
    return _wiring_row(check_opamp_inputs(b.graph), "amplifiers")


def _decoupling_presence(b: _Board) -> dict:
    from silkrein.analysis.analysis.decoupling_presence import check_decoupling_presence
    return _wiring_row(check_decoupling_presence(b.graph), "supplies")


#: check -> (the tool with the full result, the summary of it)
CHECKS: dict[str, tuple[str, Callable[[_Board], dict]]] = {
    "strap_conflicts": ("check_strap_conflicts_tool", _straps),
    "boot_sequence": ("derive_boot_sequence_tool", _boot_sequence),
    "power_cycles": ("check_power_cycles_tool", _power_cycles),
    "floating_control_pins": ("check_floating_pins", _floating),
    "voltage_mismatches": ("check_voltage_mismatch_tool", _voltage),
    "support_pins": ("enhanced_erc_report", _support_pins),
    "open_supply_pins": ("enhanced_erc_report", _open_supply_pins),
    "usb_c_cc": ("enhanced_erc_report", _usb_c_cc),
    "crystal_load": ("enhanced_erc_report", _crystal_load),
    "i2c_addresses": ("enhanced_erc_report", _i2c_addresses),
    "bus_lines": ("enhanced_erc_report", _bus_lines),
    "part_wiring": ("enhanced_erc_report", _part_wiring),
    "opamp_inputs": ("enhanced_erc_report", _opamp_inputs),
    "decoupling_presence": ("enhanced_erc_report", _decoupling_presence),
}


def bring_up(sch: Path | None, describe: Callable[[Path], dict], *,
             legacy: bool = False, rail_voltages: dict | None = None) -> dict:
    """The ``bring_up`` block of ``verify`` for root schematic ``sch``.

    ``describe`` is ``describe_project``; it is called once. ``rail_voltages`` is
    ``annotate``'s. ``assessed`` and
    ``not_assessed`` name the checks, ``with_findings`` the ones to look at."""
    if sch is None:
        return _not_assessed(_LEGACY if legacy else _NO_SCHEMATIC)
    try:
        described = describe(sch)
        if not described["components"]:
            return _not_assessed("the netlist of this schematic has no parts")
        board = _Board(described, rail_voltages, sch)
    except Exception as exc:  # the block reports it; ERC and DRC stand
        return {"status": FAILED, "error": _error(exc)}
    checks: dict[str, dict] = {}
    for name, (tool, run) in CHECKS.items():
        try:
            got = run(board)
        except Exception as exc:  # one check must not hide the others
            got = {"status": FAILED, "error": _error(exc)}
        checks[name] = {**got, **_tool(tool)}
    by_status = {s: [n for n, c in checks.items() if c["status"] == s]
                 for s in (FINDINGS, NO_FINDINGS, PARTLY, NOT_ASSESSED, FAILED)}
    assessed = [n for n, c in checks.items() if c["status"] not in (NOT_ASSESSED, FAILED)]
    if by_status[FINDINGS]:
        status = FINDINGS
    elif assessed:
        status = NO_FINDINGS if len(by_status[NO_FINDINGS]) == len(checks) else PARTLY
    else:
        status = FAILED if by_status[FAILED] else NOT_ASSESSED
    out = {
        "status": status,
        "with_findings": by_status[FINDINGS],
        "assessed": assessed,
        "not_assessed": by_status[NOT_ASSESSED],
    }
    if by_status[PARTLY]:
        out["partly_assessed"] = by_status[PARTLY]
    if by_status[FAILED]:
        out["failed"] = by_status[FAILED]
    return {**out, "checks": checks}


# --- legibility ------------------------------------------------------------------

def _sheets(sch: Path) -> tuple[list[str], dict[str, str]]:
    """``(files, unfollowed)``: each sheet FILE of the project once, root first (a
    reused sheet is one drawing), and the files whose sub-sheets cannot be found
    (KiCad 6 spells the property "Sheet file", which ``sheet_files`` skips)."""
    from silkrein.schematic.authoring.sch_to_spec import sheet_files
    files = list(dict.fromkeys(sheet_files(sch).values()))
    old = [f for f in files if (sch.parent / f).is_file()
           and '(property "Sheet file"' in (sch.parent / f).read_text(errors="replace")]
    return files, {f"sub-sheets of {f}": "KiCad 6 sheet properties are not followed; save "
                   "the project in KiCad 7 or later" for f in old}


def _score_row(sheet: str, tier: str, v: dict) -> dict:
    names = dict.fromkeys(i["name"] for i in v.get("items_named", ()) if i.get("name"))
    row = {"sheet": sheet, "tier": tier, "kind": v["kind"],
           "at_mm": [round(c, 2) for c in v["location"]]}
    if names:
        row["items"] = list(names)[:_ROW_NAMES]
    return row


def legibility(sch: Path | None, *, legacy: bool = False) -> dict:
    """The ``legibility`` block of ``verify``: LETHAL and HARD of every sheet, as
    ``score_schematic(sheet, lens="eyeball")`` reports them. A sheet that was not
    scored is in ``not_scored`` with the reason."""
    if sch is None:
        return _not_assessed(_LEGACY if legacy else _NO_SCHEMATIC)
    from silkrein.schematic.schematic_inspect import score_schematic_report
    try:
        sheets, skipped = _sheets(sch)
    except Exception as exc:  # the block reports it; ERC and DRC stand
        return {"status": FAILED, "error": _error(exc)}
    kinds: dict[str, Counter] = {"lethal": Counter(), "hard": Counter()}
    rows: list[dict] = []
    scored: dict[str, dict] = {}
    plain = 0
    start = time.monotonic()
    for sheet in sheets:
        path = sch.parent / sheet
        if scored and time.monotonic() - start > LEGIBILITY_BUDGET_S:
            skipped[sheet] = f"time budget of {LEGIBILITY_BUDGET_S:g} s spent"
            continue
        if path.is_file() and path.stat().st_size > LEGIBILITY_MAX_SHEET_BYTES:
            skipped[sheet] = f"larger than {LEGIBILITY_MAX_SHEET_BYTES / 1e6:g} MB"
            continue
        try:
            rep = score_schematic_report(str(path), lens=LENS, composition=False)
        except Exception as exc:  # one sheet must not hide the others
            rep = {"ok": False, "error": _error(exc)}
        if not rep.get("ok"):
            skipped[sheet] = str(rep.get("error", "not scored"))[:300]
            continue
        scored[sheet] = {t: rep["summary"][t] for t in kinds}
        plain += sum(v["kind"] == "inter_net_wire_crossing" for v in rep["violations"]["soft"])
        for tier, count in kinds.items():
            found = rep["violations"][tier]
            count.update(v["kind"] for v in found)
            rows += [_score_row(sheet, tier, v) for v in found]
    if not scored:
        return {**_not_assessed("no sheet could be scored"), "not_scored": skipped}
    totals = {t: sum(c.values()) for t, c in kinds.items()}
    status = FINDINGS if rows else PARTLY if skipped else NO_FINDINGS
    out = {"status": status, **totals,
           "kinds": {t: dict(c.most_common()) for t, c in kinds.items() if c},
           "lens": LENS, "sheets_scored": len(scored)}
    if plain:       # #966: on a sheet drawn by the drafting rules; no finding
        out["plain_crossings"] = plain
    if rows:
        out["worst"] = sorted(rows, key=lambda r: r["tier"] != "lethal")[:WORST_ROWS]
        if len(sheets) > 1:
            out["by_sheet"] = {s: n for s, n in scored.items() if any(n.values())}
    if skipped:
        out["not_scored"] = skipped
    return {**out, **_tool("score_schematic")}
