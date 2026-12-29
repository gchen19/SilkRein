"""The parts of ``design_review`` that every row shares: what a review reads, how a
row is written, and the two things a caller may hand it beside the project — the
inputs of a row's own tool, and a waiver.

A **waiver** says that a named person accepts a row that was not checked, and why.
It is never assumed. It covers only what did not run (``not_assessed`` or
``partly_assessed``): a finding or a crash stays what it is. ERC and DRC take no waiver as
a row. They take one for each check the project weakened, by the check's name
(``core.check_waivers``), and read ``waived`` when every such check has one. A waived row
says ``waived``, never ``pass``, and keeps the status and the reason it had. A
review with such a row says ``pass_with_waivers`` at best, and so does one where a check
left out single items somebody accepted (``ITEMS``), although that check's own row says
``pass``.
"""
from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.check_waivers import WAIVED as WAIVED_CHECKS
from silkrein.core.check_waivers import said_by
from silkrein.core.ignored_checks import PASS_WITH_WAIVERS, WEAKENED, ignored_fields
from silkrein.server import verify_summary as vs

PASS, FINDINGS, NOT_ASSESSED, FAILED = "pass", "findings", "not_assessed", "failed"
PARTLY = vs.PARTLY
WAIVED = "waived"
#: verdicts of the whole table, beside ``pass`` and ``findings``
INCOMPLETE = "incomplete"          # and PASS_WITH_WAIVERS
#: the single things a check left out because somebody accepted them; a row carries them
#: to ``run``, which lists them beside the waived rows
ITEMS = "waived_items"
WORST_ROWS = vs.WORST_ROWS
_TEXT = 160
#: distinct reasons listed in one row, and names listed under one; the rest are a count
_REASONS = _NAMES = 6
#: names listed under one reason of a gap, as many as a row has ``worst`` rows
_OF = WORST_ROWS

#: No board goes out without these two, whoever says so. A waiver for either names a check.
NOT_WAIVABLE = frozenset({"erc", "drc"})

#: row -> (its tool, the arguments of that tool a caller may give). The files are the
#: project's, so no path to them is taken, and none that would write one.
ROW_INPUTS: dict[str, tuple[str, frozenset]] = {
    "length_match": ("analyze_length_match_tool",
                     frozenset({"groups", "tolerance_mm", "tolerance_ps"})),
    "derating": ("check_derating_tool", frozenset({"profile"})),
    "thermal": ("analyze_thermal_tool", frozenset({
        "dissipation", "max_junction_c", "ambient_c", "h_conv", "emissivity",
        "top_face_blocked_frac", "outer_cu_um", "inner_cu_um", "board_area_mm2",
        "vias_filled"})),
    "pdn_drop": ("analyze_all_power_rails_tool", frozenset({
        "currents", "discover", "rail_voltages", "max_drop_pct", "copper_thickness_m",
        "via_resistance_ohm", "include_zones", "zone_resolution_mm", "coupled",
        "check_convergence"})),
    "ampacity": ("check_ampacity_tool", frozenset({
        "allowed_temp_rise_c", "copper_thickness_m", "inner_copper_thickness_m",
        "via_plating_um"})),
    "spice": ("spice_simulate", frozenset({"benches"})),
    "pin_voltage": ("check_pin_voltage_tolerance_tool",
                    frozenset({"overrides", "pin_limits_dir"})),
    "connector_protection": ("check_connector_protection", frozenset({
        "external", "internal", "waivers", "max_series_hops"})),
}


@dataclass
class Review:
    """What the checks read: the resolved files and the caller's inputs."""

    sch: Path | None
    pcb: Path | None
    fab_profile: str | None = None
    fab_dir: Path | None = None
    spec: dict | None = None
    impedance_targets: dict | None = None
    cli: object = None
    describe: Callable[[Path], dict] | None = None
    inputs: dict = field(default_factory=dict)
    waivers: dict = field(default_factory=dict)
    #: ``{net: volts or [min, max]}``, a fact of the board: every row reads this one
    rail_voltages: dict = field(default_factory=dict)
    #: the solved supply rails, once a row has asked for them (``power_rails``)
    rails: dict | None = field(default=None, repr=False)
    _routed: bool | None = field(default=None, repr=False)
    _graph: object = field(default=None, repr=False)
    _circuit: object = field(default=None, repr=False)

    def routed(self) -> bool:
        if self._routed is None:
            text = self.pcb.read_text(errors="replace") if self.pcb else ""
            self._routed = "(segment" in text or "\n\t(arc" in text
        return self._routed

    def graph(self):
        """``(the annotated net graph, its power tree)`` of the schematic."""
        if self._graph is None:
            from silkrein.analysis.analysis import NetGraph, annotate, build_power_tree
            g = NetGraph.from_describe(self.describe(self.sch))
            annotate(g, self.rail_voltages)
            self._graph = g, build_power_tree(g)
        return self._graph

    def voltages_on(self, nets: Iterable[str], *, lowest: bool = False) -> dict[str, float]:
        """The caller's ``rail_voltages`` by the names in ``nets``. A ``[min, max]`` pair is
        its maximum, as ``annotate`` reads it, or with ``lowest`` its smaller magnitude."""
        from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
        given = self.rail_voltages
        if lowest:
            given = {n: min(map(abs, v)) if isinstance(v, (list, tuple)) else abs(v)
                     for n, v in given.items()}
        return match_rail_voltages(nets, given)[0]

    def board_nets(self) -> list[str]:
        from silkrein.core.analysis.pdn_parse import _parse_pcb
        return [n for n in _parse_pcb(self.pcb)["net_names"].values() if n] if self.pcb else []

    def voltage_report(self) -> dict:
        """``rail_voltages: {applied, unmatched}`` over the nets of the schematic and the
        board, or of the spec when there is neither; empty when none were given. A file that
        cannot be read has its own row."""
        from silkrein.analysis.analysis.rail_voltages import rail_voltage_report
        if not self.rail_voltages:
            return {}
        nets: dict[str, None] = {}
        for read in (lambda: self.graph()[0].nets if self.sch else (), self.board_nets):
            with contextlib.suppress(Exception):
                nets.update(dict.fromkeys(read()))
        if not (self.sch or self.pcb):
            nets = dict.fromkeys(n["name"] for n in (self.spec or {}).get("nets") or ())
        return rail_voltage_report(nets, self.rail_voltages)

    def circuit(self):
        """The parsed ``spec``."""
        if self._circuit is None:
            from silkrein.layout.authoring.pcb_writer import parse_spec
            self._circuit = parse_spec(self.spec, strict=False)
        return self._circuit

    def args(self, row: str) -> dict:
        """The caller's inputs for ``row``, their paths confined as its tool's are."""
        from silkrein.core.path_policy import guard_kwargs
        given = dict(self.inputs.get(row) or {})
        guard_kwargs(given, ROW_INPUTS[row][0])
        return given


# --- writing a row ---------------------------------------------------------------

def na(reason: str) -> dict:
    return {"status": NOT_ASSESSED, "reason": reason}


def crashed(error) -> dict:
    return {"status": FAILED, "error": short(error)}


def row(findings: int, worst: list[dict] | None = None, **extra) -> dict:
    out = {"status": FINDINGS if findings else PASS, "findings": findings, **extra}
    if findings and worst:
        out["worst"] = worst[:WORST_ROWS]
    return out


def short(text) -> str:
    return str(text or "")[:_TEXT]


def with_gaps(out: dict, gaps: Iterable[tuple[str, str]], *, done: int,
              noun: str = "checks", nothing: str = "nothing to judge was found") -> dict:
    """``out`` with ``gaps``: ``(what, why)`` of each thing that was not judged. A row
    that found nothing is then ``partly_assessed``, or ``not_assessed`` when nothing at all was
    judged (``done`` is 0); a row with findings keeps them and still counts the gaps. With
    no gap either, ``nothing`` is the reason: what this row looked for and did not find."""
    why: dict[str, list[str]] = {}
    for what, reason in gaps:
        why.setdefault(short(reason), []).append(what)
    if not why:
        if out["status"] == PASS and not done:
            out.update(na(nothing))
            out.pop("findings", None)       # no zero that could read as a pass
        return out
    n = sum(map(len, why.values()))
    top = sorted(why.items(), key=lambda kv: -len(kv[1]))[:_REASONS]
    out["unassessed"] = n
    out["unassessed_reasons"] = [
        {"reason": r, "count": len(names),
         **({"of": named} if (named := list(dict.fromkeys(filter(None, names)))[:_OF])
            else {})} for r, names in top]
    if len(why) > len(top):
        out["unassessed_reasons"].append(
            {"reason": f"{len(why) - len(top)} other reasons",
             "count": n - sum(len(names) for _r, names in top)})
    out["reason"] = f"{n} of {n + done} {noun} not assessed"
    if out["status"] != FINDINGS:       # the top of the table repeats it without the list
        out["reason"] += ": " + "; ".join(
            f"{len(names)} x {r}" for r, names in top[:2]) + ("; …" if len(why) > 2 else "")
    if out["status"] == PASS:
        out["status"] = PARTLY if done else NOT_ASSESSED
        if not done:
            out.pop("findings", None)       # no zero that could read as a pass
    return out


def with_ignored(out: dict, report: dict, design: Path,
                 given: list[dict] | None = None) -> dict:
    """The ERC or DRC row of ``design`` with the checks its project turned off or down. A
    row that found no error is then ``partly_assessed``. A severity is not a waiver: it has no
    name and no reason. The row says ``waived`` only when a named person accepted every one
    of them; ``given`` are the waivers of this review, beside those already on record."""
    ignored = ignored_fields(report, design, given)
    if not ignored:
        return out
    weakened = any(key in ignored for key in WEAKENED)
    if out["status"] != PASS:
        # the lists are in the row, and the top of the table repeats no reason of a finding
        why = {"reason": "the project turned checks off or down (project_*)"} if weakened else {}
        return {**out, **ignored, **why}
    if weakened:
        return {**out, **ignored, "status": PARTLY}
    return {**out, "status": WAIVED, "waived_status": PARTLY, "waiver": ignored[WAIVED_CHECKS]}


def check_waivers(waivers: dict | None, name: str) -> list[dict] | None:
    """The waivers given for single checks of row ``name``; None when none were given."""
    given = (waivers or {}).get(name) if name in NOT_WAIVABLE else None
    return [given] if isinstance(given, dict) else given


def not_checked(name: str, got: dict, given: list[dict] | None) -> str | None:
    """Why waivers for a check of row ``name`` are refused when that row did not run:
    nothing then shows that the project weakened what they name."""
    if not given or got["status"] not in (NOT_ASSESSED, FAILED):
        return None
    return (f"waivers[{name!r}]: {name} did not run, so nothing shows which checks the "
            f"project weakened: {got.get('reason') or got.get('error')}")


# --- what the caller hands in ------------------------------------------------------

_FORM = '{"by": "<name>", "reason": "<why>"}'
_CHECK_FORM = '{"check": "<name>", "by": "<name>", "reason": "<why>"}'


def _input_error(name: str, given) -> str | None:
    if name not in ROW_INPUTS:
        return (f"inputs: no row {name!r} takes inputs; rows that do: "
                + ", ".join(sorted(ROW_INPUTS)))
    tool, keys = ROW_INPUTS[name]
    if not isinstance(given, dict):
        return f"inputs[{name!r}] must be a dict of arguments of {tool}"
    if unknown := sorted(set(given) - keys):
        return (f"inputs[{name!r}]: unknown {', '.join(unknown)}; "
                f"accepted: {', '.join(sorted(keys))}"
                + ("; rail_voltages is an argument of the review itself, for every row"
                   if "rail_voltages" in unknown else ""))
    if name == "connector_protection":
        from silkrein.analysis.analysis.connector_protection import waiver_error
        if why := waiver_error(given.get("waivers")):
            return f"inputs[{name!r}]: {why}"
    return None


def _voltage_error(given) -> str | None:
    from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
    if not isinstance(given, dict):
        return "rail_voltages must be a dict: {net: volts or [min, max]}"
    try:
        match_rail_voltages((), given)
    except ValueError as exc:
        return str(exc)
    return None


def _waiver_error(name: str, waiver, rows: set[str]) -> str | None:
    if name not in rows:
        return f"waivers: no row {name!r}; rows: {', '.join(sorted(rows))}"
    if name in NOT_WAIVABLE:
        return _check_waiver_error(name, waiver)
    return None if said_by(waiver) else (
        f"waivers[{name!r}] must say who gives it and why: {_FORM}")


def _check_waiver_error(name: str, waiver) -> str | None:
    for one in waiver if isinstance(waiver, list) else [waiver]:
        check = one.get("check") if isinstance(one, dict) else None
        if not isinstance(check, str) or not check.strip():
            return (f"waivers: {name} cannot be waived; one check the project turned off or "
                    f"down can, by its name: {_CHECK_FORM}")
        if not said_by(one):
            return (f"waivers[{name!r}] for {check!r} must say who gives it and why: "
                    f"{_CHECK_FORM}")
    return None


def refusal(rows: Iterable[str], inputs: dict | None, waivers: dict | None,
            rail_voltages: dict | None = None) -> str | None:
    """Why ``inputs``, ``waivers`` or ``rail_voltages`` cannot be used. A misspelt row or key
    would otherwise be a check that silently kept its default."""
    known = set(rows)
    errors = [_input_error(name, given) for name, given in (inputs or {}).items()]
    errors += [_waiver_error(name, w, known) for name, w in (waivers or {}).items()]
    errors.append(_voltage_error(rail_voltages or {}))
    return next(filter(None, errors), None)


def items_by_reason(items: Iterable[tuple[str, str, str, str]]) -> list[dict]:
    """``(what, by, reason, source)`` of each accepted item, as one entry per reason. The list
    stays short, and ``count`` is always the full number."""
    groups: dict[tuple[str, str, str], list[str]] = {}
    for what, by, reason, source in items:
        groups.setdefault((short(by), short(reason), source), []).append(what)
    top = sorted(groups.items(), key=lambda kv: -len(kv[1]))
    out = [{"of": names[:_NAMES], "count": len(names), "by": by, "reason": reason,
            "source": source} for (by, reason, source), names in top[:_REASONS]]
    if rest := top[_REASONS:]:
        out.append({"count": sum(len(names) for _key, names in rest),
                    "reason": f"{len(rest)} other reasons"})
    return out


def overall(statuses: Iterable[str], *, items_waived: bool = False) -> str:
    """The verdict of a table whose rows have these ``statuses``. ``pass`` is what is left
    when every row is a ``pass`` and no single item was waived inside one; a status this
    does not know is ``incomplete``."""
    seen = set(statuses)
    if FINDINGS in seen:
        return FINDINGS
    if seen - {PASS, WAIVED}:
        return INCOMPLETE
    return PASS_WITH_WAIVERS if items_waived or WAIVED in seen else PASS


def waive(got: dict, waiver: dict | None) -> tuple[dict, str | None]:
    """``(the row, why the waiver was not used)``."""
    if waiver is None:
        return got, None
    if got["status"] not in (NOT_ASSESSED, PARTLY):
        return got, f"the row is {got['status']}: a waiver covers only what was not checked"
    return {**got, "status": WAIVED, "waived_status": got["status"],
            "waiver": {k: waiver[k].strip() for k in ("by", "reason")}}, None
