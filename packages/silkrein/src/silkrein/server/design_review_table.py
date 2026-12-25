"""The parts of ``design_review`` that every row shares: what a review reads, how a
row is written, and the two things a caller may hand it beside the project — the
inputs of a row's own tool, and a waiver.

A **waiver** says that a named person accepts a row that was not checked, and why.
It is never assumed. It covers only what did not run (``not_assessed`` or
``partly_assessed``): a finding or a crash stays what it is, and ERC and DRC take
none. A waived row says ``waived``, never ``pass``, and keeps the status and the
reason it had.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.server import verify_summary as vs

PASS, FINDINGS, NOT_ASSESSED, FAILED = "pass", "findings", "not_assessed", "failed"
PARTLY = vs.PARTLY
WAIVED = "waived"
WORST_ROWS = vs.WORST_ROWS
_TEXT = 160
#: distinct reasons listed in one row, and names listed under one; the rest are a count
_REASONS = _NAMES = 6

#: No board goes out without these two, whoever says so.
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
            annotate(g)
            self._graph = g, build_power_tree(g)
        return self._graph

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
              noun: str = "checks") -> dict:
    """``out`` with ``gaps``: ``(what, why)`` of each thing that was not judged. A row
    that found nothing is then ``partly_assessed``, or ``not_assessed`` when nothing at all was
    judged (``done`` is 0); a row with findings keeps them and still counts the gaps."""
    why: dict[str, list[str]] = {}
    for what, reason in gaps:
        why.setdefault(short(reason), []).append(what)
    if not why:
        return out
    n = sum(map(len, why.values()))
    top = sorted(why.items(), key=lambda kv: -len(kv[1]))[:_REASONS]
    out["unassessed"] = n
    out["unassessed_reasons"] = [
        {"reason": r, "count": len(names),
         **({"of": named} if (named := list(dict.fromkeys(filter(None, names)))[:_NAMES])
            else {})} for r, names in top]
    if len(why) > len(top):
        out["unassessed_reasons"].append(
            {"reason": f"{len(why) - len(top)} other reasons",
             "count": n - sum(len(names) for _r, names in top)})
    out["reason"] = f"{n} of {n + done} {noun} not assessed: " + "; ".join(
        f"{len(names)} x {r}" for r, names in top[:2]) + ("; …" if len(why) > 2 else "")
    if out["status"] == PASS:
        out["status"] = PARTLY if done else NOT_ASSESSED
        if not done:
            out.pop("findings", None)       # no zero that could read as a pass
    return out


# --- what the caller hands in ------------------------------------------------------

def _input_error(name: str, given) -> str | None:
    if name not in ROW_INPUTS:
        return (f"inputs: no row {name!r} takes inputs; rows that do: "
                + ", ".join(sorted(ROW_INPUTS)))
    tool, keys = ROW_INPUTS[name]
    if not isinstance(given, dict):
        return f"inputs[{name!r}] must be a dict of arguments of {tool}"
    if unknown := sorted(set(given) - keys):
        return (f"inputs[{name!r}]: unknown {', '.join(unknown)}; "
                f"accepted: {', '.join(sorted(keys))}")
    return None


def _waiver_error(name: str, waiver, rows: set[str]) -> str | None:
    if name not in rows:
        return f"waivers: no row {name!r}; rows: {', '.join(sorted(rows))}"
    if name in NOT_WAIVABLE:
        return f"waivers: {name} cannot be waived"
    if not isinstance(waiver, dict) or not all(
            isinstance(waiver.get(k), str) and waiver[k].strip() for k in ("by", "reason")):
        return (f"waivers[{name!r}] must say who gives it and why: "
                '{"by": "<name>", "reason": "<why>"}')
    return None


def refusal(rows: Iterable[str], inputs: dict | None, waivers: dict | None) -> str | None:
    """Why ``inputs`` or ``waivers`` cannot be used as they are. A misspelt row or key
    would otherwise be a check that silently kept its default."""
    known = set(rows)
    errors = [_input_error(name, given) for name, given in (inputs or {}).items()]
    errors += [_waiver_error(name, w, known) for name, w in (waivers or {}).items()]
    return next(filter(None, errors), None)


def waive(got: dict, waiver: dict | None) -> tuple[dict, str | None]:
    """``(the row, why the waiver was not used)``."""
    if waiver is None:
        return got, None
    if got["status"] not in (NOT_ASSESSED, PARTLY):
        return got, f"the row is {got['status']}: a waiver covers only what was not checked"
    return {**got, "status": WAIVED, "waived_status": got["status"],
            "waiver": {k: waiver[k].strip() for k in ("by", "reason")}}, None
