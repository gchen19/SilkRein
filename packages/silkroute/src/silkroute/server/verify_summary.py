"""The two summary blocks ``verify`` adds to ERC and DRC (#402).

``bring_up`` runs the five board-start checks an agent otherwise has to know
by name (boot straps, boot sequence, power cycles, floating control pins,
voltage mismatches) on ONE net graph. ``legibility`` counts what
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

from silkroute.server import tool_profiles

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
    from silkroute.server.mcp_app import _sanitize_message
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


# --- bring-up ------------------------------------------------------------------

class _Board:
    """The annotated net graph, with the power and enable trees built once."""

    def __init__(self, described: dict):
        from silkroute.analysis.analysis import (
            NetGraph,
            annotate,
            build_enable_tree,
            build_power_tree,
        )
        self.graph = NetGraph.from_describe(described)
        annotate(self.graph)
        self.power = build_power_tree(self.graph)
        self.causality = self.power["causality"]
        self.enable = build_enable_tree(self.graph, causality=self.causality)

    def has_dependency(self) -> bool:
        """True when some part makes a rail or drives an enable / reset pin. With
        neither, every part simply waits for its supply: nothing to order, and no
        path a cycle could take."""
        return any(d.get("kind") in ("derive", "enable")
                   for _u, _v, d in self.causality.graph.edges(data=True))


_NO_DEPENDENCY = "no regulator and no driven enable or reset pin recognised"


def _straps(b: _Board) -> dict:
    from silkroute.analysis.analysis import check_strap_conflicts
    rep = check_strap_conflicts(b.graph)
    if not rep["straps"]:
        return _not_assessed("no boot-strap pin recognised by name; if there is an MCU, "
                             "check its straps against the datasheet")
    rows = [_pick(v, "kind", "ref", "pinfunction", "net", "member")
            for v in rep["violations"]]
    return _verdict(rep["violation_count"], rows, strap_pins=len(rep["straps"]),
                    parts=sorted({s["ref"] for s in rep["straps"]})[:_ROW_NAMES])


def _boot_sequence(b: _Board) -> dict:
    from silkroute.analysis.analysis import derive_boot_sequence
    if not b.has_dependency():
        return _not_assessed(_NO_DEPENDENCY)
    rep = derive_boot_sequence(b.graph, b.causality)
    rows = [{"members": c["members"][:_ROW_NAMES], "size": c["size"]}
            for c in sorted(rep["cycles"], key=lambda c: -c["size"])]
    return _verdict(len(rep["cycles"]), rows, derivable=bool(rep["ok"]),
                    steps=len(rep["steps"]))


def _power_cycles(b: _Board) -> dict:
    from silkroute.analysis.analysis import check_power_cycles
    if not b.has_dependency():
        return _not_assessed(_NO_DEPENDENCY)
    rep = check_power_cycles(b.graph, b.causality)
    rows = [{"members": c["cycle"][:_ROW_NAMES], "size": c["size"]}
            for c in sorted(rep["critical"], key=lambda c: -c["size"])]
    return _verdict(len(rep["critical"]), rows, regulators=len(b.power["regulators"]),
                    with_external_entry=len(rep["info"]))


def _floating(b: _Board) -> dict:
    from silkroute.analysis.analysis import check_floating_control_pins
    pins = sum(t.function in ("enable", "reset") and b.graph.net_of(*key) is not None
               for key, t in b.graph.pin_tags.items())
    if not pins:
        return _not_assessed("no enable or reset pin recognised by pin name")
    rep = check_floating_control_pins(b.graph, enable_tree_result=b.enable)
    rows = [_pick(v, "severity", "ref", "pin", "function", "net")
            for v in sorted(rep["violations"], key=lambda v: v["severity"] != "error")]
    return _verdict(rep["violation_count"], rows, control_pins=pins,
                    suppressed=rep["suppressed_count"])


def _supplies(b: _Board) -> dict[str, set[float]]:
    """Every known supply voltage of each part. The check itself reads one per part."""
    out: dict[str, set[float]] = {}
    for key, tags in b.graph.pin_tags.items():
        if tags.function == "power_in":
            net = b.graph.net_tags.get(b.graph.net_of(*key) or "")
            if net is not None and net.voltage_nominal_v is not None:
                out.setdefault(key[0], set()).add(net.voltage_nominal_v)
    return out


def _explained_by_another_supply(v: dict, supplies: dict[str, set[float]]) -> bool:
    """True when the parts on a flagged net do share a voltage (within the 1 V the
    check itself allows) once ALL of their supplies count: an MCU with a 1.1 V core
    and 3.3 V I/O beside a 3.3 V flash is compared by its core rail."""
    refs = {e["ref"] for d in v["voltage_domains"] for e in d["endpoints"]}
    have = [supplies.get(r, set()) for r in refs]
    return any(all(any(abs(x - volts) <= 1.0 for x in s) for s in have)
               for volts in set().union(*have))


def _voltage(b: _Board) -> dict:
    from silkroute.analysis.analysis import check_voltage_mismatch
    from silkroute.analysis.analysis.checks import _primary_power_rail_per_component
    rails = _primary_power_rail_per_component(b.graph)
    if len(rails) < 2:
        return _not_assessed(f"{len(rails)} part(s) with a supply pin on a rail of known "
                             "voltage; two are needed to compare")
    rep = check_voltage_mismatch(b.graph)
    supplies = _supplies(b)
    unsure = [v for v in rep["violations"] if _explained_by_another_supply(v, supplies)]
    real = [v for v in rep["violations"] if v not in unsure]
    rows = [{**_pick(v, "net", "gap_v"),
             "domains": {f"{d['voltage_v']:g}V": sorted({e["ref"] for e in d["endpoints"]})
                         [:_ROW_NAMES] for d in v["voltage_domains"]}}
            for v in sorted(real, key=lambda v: -v["gap_v"])]
    out = _verdict(len(real), rows, warnings=rep["warning_count"],
                   parts_compared=len(rails),
                   voltages=sorted({r["voltage_v"] for r in rails.values()}))
    if unsure:
        out["undecided"] = len(unsure)
        out["reason"] = (f"{len(unsure)} flagged net(s) meet a part with several supplies, "
                         "one of which matches: check which supply drives that pin")
        if not real:
            out["status"] = PARTLY
    return out


#: check -> (the tool with the full result, the summary of it)
CHECKS: dict[str, tuple[str, Callable[[_Board], dict]]] = {
    "strap_conflicts": ("check_strap_conflicts_tool", _straps),
    "boot_sequence": ("derive_boot_sequence_tool", _boot_sequence),
    "power_cycles": ("check_power_cycles_tool", _power_cycles),
    "floating_control_pins": ("check_floating_pins", _floating),
    "voltage_mismatches": ("check_voltage_mismatch_tool", _voltage),
}


def bring_up(sch: Path | None, describe: Callable[[Path], dict], *,
             legacy: bool = False) -> dict:
    """The ``bring_up`` block of ``verify`` for root schematic ``sch``.

    ``describe`` is ``describe_project``; it is called once. ``assessed`` and
    ``not_assessed`` name the checks, ``with_findings`` the ones to look at."""
    if sch is None:
        return _not_assessed(_LEGACY if legacy else _NO_SCHEMATIC)
    try:
        described = describe(sch)
        if not described["components"]:
            return _not_assessed("the netlist of this schematic has no parts")
        board = _Board(described)
    except Exception as exc:  # the block reports it; ERC and DRC stand
        return {"status": FAILED, "error": _error(exc)}
    checks: dict[str, dict] = {}
    for name, (tool, run) in CHECKS.items():
        try:
            got = run(board)
        except Exception as exc:  # one check must not hide the other four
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
    if by_status[FAILED]:
        out["failed"] = by_status[FAILED]
    return {**out, "checks": checks}


# --- legibility ------------------------------------------------------------------

def _sheets(sch: Path) -> tuple[list[str], dict[str, str]]:
    """``(files, unfollowed)``: each sheet FILE of the project once, root first (a
    reused sheet is one drawing), and the files whose sub-sheets cannot be found
    (KiCad 6 spells the property "Sheet file", which ``sheet_files`` skips)."""
    from silkroute.schematic.authoring.sch_to_spec import sheet_files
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
    from silkroute.schematic.schematic_inspect import score_schematic_report
    try:
        sheets, skipped = _sheets(sch)
    except Exception as exc:  # the block reports it; ERC and DRC stand
        return {"status": FAILED, "error": _error(exc)}
    kinds: dict[str, Counter] = {"lethal": Counter(), "hard": Counter()}
    rows: list[dict] = []
    scored: dict[str, dict] = {}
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
    if rows:
        out["worst"] = sorted(rows, key=lambda r: r["tier"] != "lethal")[:WORST_ROWS]
        if len(sheets) > 1:
            out["by_sheet"] = {s: n for s, n in scored.items() if any(n.values())}
    if skipped:
        out["not_scored"] = skipped
    return {**out, **_tool("score_schematic")}
