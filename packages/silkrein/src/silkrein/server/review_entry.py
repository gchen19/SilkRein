"""What makes ``design_review`` the one call to start a review with (#715).

Eight agent sessions with this server mounted reviewed a board and called none of
its tools. One reason: no text said which call to make first, and the call that
runs the checks said what each skipped one "needs" but not which call supplies it.
``design_review.run`` stays the only orchestrator. This module adds, around it:

* **rows** (:data:`ROWS`) for checks that need nothing but the project's files and
  were not in the table: ``placement``, ``decoupling`` and ``pinmux``. Importing
  this module registers them in ``design_review.CHECKS``; a row that table already
  has under the same name is left alone;
* **``unlock``** on every row that did not run in full: the call, its arguments with
  this board's own net and part names filled in, and where the missing figure comes
  from. A ``<...>`` is what the reader has to supply. The project or board path every
  such tool also takes is left out: repeating it cost 1 kB per review;
* **``other_checks``**: checks with no row, because they always need a stated figure,
  in the same form;
* **``reviewed``**: the schematic and the board this table is about, by file name and hash,
  and **``other_boards``**, the boards beside it that were not reviewed (#847);
* a project **folder** as the path, and the fab profile and fab package this
  server's own records name, so that a caller who gives neither still gets those rows.

Nothing here changes a row's verdict.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from silkrein.core import ignored_checks
from silkrein.core.check_waivers import RULE
from silkrein.core.kicad_files import (
    project_error,
    project_file,  # noqa: F401 - design_review takes it from here
)
from silkrein.server import design_review as dr
from silkrein.server import tool_profiles
from silkrein.server import verify_summary as vs

#: hex digits of a file's SHA-256 in ``reviewed``
_HASH = 12
#: pairs named in one ``unlock``
_NAMES = 4
#: rails, and parts, written out in one ``unlock``; the ``source`` names the others
_RAILS, _PARTS = 2, 3


def _also(more: list[str]) -> str:
    """The names a list in an ``unlock`` was cut by, for the end of its ``source``."""
    return f"; also: {', '.join(more)}" if more else ""


# --- the project ------------------------------------------------------------------

def recorded_inputs(path: str) -> dict[str, str]:
    """``fab_profile`` and ``fab_dir`` as this project's design records name them. Only
    what is still there: a profile the catalog has, a package whose manifest exists."""
    from silkrein.analysis import design_records as records
    project = records.project_of(path)
    index, _problems = records.read_index(project)
    out = {}
    profile = index.get("fab_profile", {}).get("value")
    if profile and records.current_sha256(project, "fab_profile", index["fab_profile"]):
        out["fab_profile"] = profile
    manifest = index.get("fab_package", {}).get("path")
    if manifest and project.resolve(manifest).is_file():
        out["fab_dir"] = str(project.resolve(manifest).parent)
    return out


# --- rows that need only the files ---------------------------------------------------

def _placement(r: dr.Review) -> dict:
    from silkrein.layout.authoring.pcb.placement_check import check_placement
    if r.pcb is None:
        return dr._na("no PCB found")
    got = check_placement(str(r.pcb), run_drc=False)      # the drc row has KiCad's own
    if not got.get("ok"):
        return {"status": dr.FAILED, "error": dr._short(got.get("reason"))}
    errors = {k: got[k] for k in ("courtyard_overlaps", "pad_conflicts", "pth_in_courtyard",
                                  "footprints_in_keepout")}
    errors["outside_outline"] = [e for e in got["outside_outline"]
                                 if e["finding"] != "courtyard_over_edge"]    # a warning
    worst = [{"type": k, "example": dr._short(rows[0])} for k, rows in errors.items() if rows]
    out = dr._row(got["errors"], worst, warnings=got["warnings"])
    skipped = [u for u in got["unchecked"] if not u.startswith("drc:")]
    if skipped and not got["errors"]:
        out.update(status=dr.PARTLY, reason=dr._short("; ".join(skipped)))
    return out


def _decoupling(r: dr.Review) -> dict:
    from silkrein.analysis.analysis.layout_rules_switcher import _SWITCH_NODE_PIN_NAMES
    from silkrein.layout.authoring.pcb.board_craft import report_board_craft
    if r.pcb is None:
        return dr._na("no PCB found")
    got = report_board_craft(str(r.pcb), sections=["decoupling"])
    if not got.get("ok"):
        return {"status": dr.FAILED, "error": dr._short(got.get("reason"))}
    pins = got["decoupling"]["rows"]
    if not pins:
        return dr._na("no IC power pin recognised")
    # KiCad types a regulator's SW pin as a power output; a switch node wants no capacitor
    switched = {p["net"] for p in pins
                if str(p.get("pin_name")).upper() in _SWITCH_NODE_PIN_NAMES}
    supply = [p for p in pins if p["net"] not in switched]
    if not supply:
        return dr._na("no IC supply pin recognised")
    bare = [p for p in supply if p.get("finding")]
    return dr._row(len(bare), [{k: p.get(k) for k in ("ref", "pad", "pin_name", "net", "finding")}
                               for p in bare], power_pins=len(supply))


def _pinmux(r: dr.Review) -> dict:
    from silkrein.firmware.firmware.pin_map import PinMapError
    from silkrein.firmware.firmware.pinmux import check_pinmux
    if r.sch is None:
        return dr._na("no schematic found")
    try:
        # never the paid datasheet pass
        got = check_pinmux(str(r.sch), allow_datasheet_extraction=False)
    except PinMapError as exc:
        return dr._na(dr._short(exc))
    count = got["summary"]
    if not count["mcus_checked"]:
        return dr._na("no pin-function data for "
                      + ", ".join(str(m.get("ref")) for m in got["unchecked"]))
    if got["verdict"] == "not_assessed":
        return dr._na(got["reason"])
    out = dr._row(len(got["violations"]),
                  [{k: v.get(k) for k in ("ref", "pin", "net", "kind")}
                   for v in got["violations"]], mcus=count["mcus_checked"],
                  pins_checked=count["pins_checked"], not_named=count["not_named"])
    if got["verdict"] == "incomplete":
        left = ((count["undetermined"], "pin(s) undetermined"),
                (count["mcus_unchecked"], "MCU(s) without pin-function data"))
        out.update(status=dr.PARTLY,
                   reason=" and ".join(f"{n} {what}" for n, what in left if n))
    return out


#: row -> (the tool with the full result, the check), as ``design_review.CHECKS`` has them
ROWS: dict[str, tuple[str, Callable[[dr.Review], dict]]] = {
    "placement": ("check_placement", _placement),
    "decoupling": ("report_board_craft", _decoupling),
    "pinmux": ("check_pinmux", _pinmux),
}
for _name, _check in ROWS.items():
    dr.CHECKS.setdefault(_name, _check)


# --- what would unlock the rest -------------------------------------------------------

class _Facts:
    """The board's own names, for the arguments of an ``unlock``. Each is read once,
    and one that cannot be read is a placeholder: an ``unlock`` never fails a review."""

    def __init__(self, r: dr.Review):
        self.review = r

    @cached_property
    def _nets(self) -> list[str]:
        from silkrein.core.analysis.pdn_parse import _parse_pcb
        try:
            return sorted(n for n in _parse_pcb(self.review.pcb)["net_names"].values() if n)
        except Exception:
            return []

    @cached_property
    def _supplies(self) -> list[str]:
        """Supply nets, those named by a voltage first."""
        from silkrein.analysis.analysis.annotate import classify_net, infer_rail_voltage
        found = [n for n in self._nets if classify_net(n) == "power"]
        return sorted(found, key=lambda n: infer_rail_voltage(n) is None)

    @property
    def rails(self) -> list[str]:
        return self._supplies[:_RAILS] or ["<supply net>"]

    @property
    def rails_left_out(self) -> str:
        return _also(self._supplies[_RAILS:])

    @cached_property
    def pairs(self) -> list[tuple[str, str]]:
        from silkrein.core.diff_pair_names import find_diff_pairs
        return find_diff_pairs(self._nets)[:_NAMES] or [("<net>", "<net>")]

    @cached_property
    def regulators(self) -> list[str]:
        from silkrein.analysis.analysis import NetGraph, annotate, build_power_tree
        try:
            graph = NetGraph.from_describe(self.review.describe(self.review.sch))
            annotate(graph)
            found = [r["ref"] for r in build_power_tree(graph)["regulators"]]
        except Exception:
            found = []
        return found or ["<part>"]

    @cached_property
    def fab_profiles(self) -> str:
        """The profiles that make this layer count, as one placeholder."""
        from silkrein.core.authoring.board_spec import list_fab_profiles
        from silkrein.core.authoring.fab_profile_name import board_copper_layers
        try:
            layers = board_copper_layers(self.review.pcb)
        except Exception:
            layers = None
        return "<" + " | ".join(p["key"] for p in list_fab_profiles(stackup_rows=False)
                                if layers is None or layers in p["supported_layers"]) + ">"


def _call(tool: str, args: dict, source: str) -> dict:
    """One ``unlock``. A tool this server's profile withholds is named as such."""
    allowed = tool_profiles.ACTIVE.allowed
    served = allowed is None or tool in allowed
    return {"call" if served else "call_not_served": tool, "args": args, "source": source}


def _again(source: str, **args) -> dict:
    return _call("design_review", args, source)


def _drc(f: _Facts) -> dict:
    pcb = f.review.pcb                       # #1046; None when the review has no board
    if pcb is not None and (why := project_error(pcb.with_suffix(".kicad_pro"))):
        return {"file": f"{why.path.name}, whole: {why}"}
    return _call("ensure_project_file", {"fab_profile": f.fab_profiles},
                 "the fab you will order from; or rules_from, the project the board came from")


def _length_match(f: _Facts) -> dict:
    return _again("the interface's specification", inputs={"length_match": {
        "groups": {f"pair{i}": list(p) for i, p in enumerate(f.pairs, 1)},
        "tolerance_ps": "<skew budget, ps>"}})


def _impedance(f: _Facts) -> dict:
    from silkrein.core.analysis.board_stackup import safe_resolve_board_stackup
    targets = dict.fromkeys(f.pairs[0], "<ohm>")
    source = "the interface's specification or the radio's datasheet"
    if safe_resolve_board_stackup(f.review.pcb).assumed:
        return _call("analyze_impedance_tool", {
            "targets": targets, "dielectric_height_mm": "<mm>",
            "dielectric_eps_r": "<number>"}, source + "; the fab's stackup for the dielectric")
    return _again(source, impedance_targets=targets)


def _derating(_f: _Facts) -> dict:
    return _again("schematic_to_spec writes the spec; add ratings from datasheets, "
                  "e.g. voltage_v 6.3, dielectric X5R",
                  spec="<spec with part ratings>")


def _rail_currents(f: _Facts) -> dict:
    return _again(
        "design notes, or the sum of the loads' datasheet currents" + f.rails_left_out,
        inputs={"pdn_drop": {"discover": {"rails": [
            {"net_pattern": n, "total_current_a": "<A>"} for n in f.rails]}}})


def _ampacity(f: _Facts) -> dict:
    """The currents of the drop row; with those given, what is left is a look."""
    if f.review.inputs.get("pdn_drop"):
        return {"input": "a current for each rail without one (inputs.pdn_drop); for a rail in "
                         "a pour, a look at its narrowest places (check_ampacity_tool with "
                         "loads names one as pour.nets[].worst_neck), then a waiver"}
    # one set of currents unlocks both rows; spelled out once, the table is kept small
    return _again("as the pdn_drop row", inputs={"pdn_drop": "<same>"})


#: row -> the call that would unlock it
UNLOCK: dict[str, Callable[[_Facts], dict]] = {
    "drc": _drc,
    "bring_up": lambda _f: _call("verify", {},
                                "bring_up.checks gives each sub-check's reason"),
    "fab_profile": lambda f: _again("the fab you will order from; list_fab_profiles has them all",
                                    fab_profile=f.fab_profiles),
    "orientation_marks": lambda _f: _call("audit_assembly_marks", {
        "spec": "<circuit spec>"}, "schematic_to_spec writes the spec"),
    "reference_plane_crossings": lambda _f: _call("analyze_reference_plane_crossings_tool", {
        "signal_nets": ["<fast net>"], "reference_nets": ["<plane net>"]},
        "the schematic"),
    "length_match": _length_match,
    "impedance": _impedance,
    "derating": _derating,
    "thermal": lambda f: _again(
        "power from load current and efficiency; theta_jc_k_w from the datasheet"
        + _also(f.regulators[_PARTS:]),
        inputs={"thermal": {"ambient_c": "<highest ambient, C>", "max_junction_c": "<C>",
                            "dissipation": {ref: {"power_w": "<W>", "theta_jc_k_w": "<K/W>"}
                                            for ref in f.regulators[:_PARTS]}}}),
    "pdn_drop": _rail_currents,
    "ampacity": _ampacity,
    "spice": lambda _f: _again(
        "values from the schematic, limits from the design notes",
        inputs={"spice": {"benches": [{
            "source": "<a .cir of one circuit>", "analysis": {"kind": "<op | ac | tran>"},
            "limits": [{"probe": "<net>", "figure": "last", "at_most": "<V>"}]}]}}),
    "pin_voltage": lambda _f: _again("the parts' datasheets", inputs={"pin_voltage": {
        "overrides": {"<ref>,<pin>": {"v_max": "<V>", "kind": "<io | power_in>"}}}}),
    "connector_protection": lambda _f: _again(
        "which connectors leave the enclosure",
        inputs={"connector_protection": {"external": ["<ref>"], "internal": ["<ref>"]}}),
    "isolation_topology": lambda _f: _again(
        "the safety concept", spec="<spec with isolation domains on its nets>"),
    "netlist_partition": lambda _f: _again(
        "the spec this project was built from", spec="<circuit spec>"),
    "fab_package": lambda _f: _again(
        "export_fab_package writes one; any gerber and drill folder works",
        fab_dir="<folder>"),
    "decoupling": lambda _f: _call("report_board_craft", {
        "sections": ["decoupling"], "ic_min_pads": "<pads>"},
        "the smallest IC that needs a capacitor"),
    "pinmux": lambda _f: _call("check_pinmux", {
        "pin_data": {"<MCU ref>": "<pin-function file>"}},
        "the vendor's pin data; the tool's rows name a pin left undetermined"),
}

_FROM_SCHEMATIC = frozenset({"erc", "bring_up", "legibility", "pinmux", "pin_voltage",
                             "connector_protection", "netlist_partition"})
_FROM_BOARD = frozenset({"drc", "fab_profile", "test_access", "orientation_marks", "impedance",
                         "reference_plane_crossings", "length_match", "thermal", "pdn_drop",
                         "ampacity", "fab_package", "placement", "decoupling", "isolation_spacing"})
_ROUTED = frozenset({"reference_plane_crossings", "length_match", "impedance", "pdn_drop",
                     "ampacity"})


def _missing_file(name: str, r: dr.Review) -> str | None:
    if name in _FROM_SCHEMATIC:
        return "the project's .kicad_sch" if r.sch is None else None
    if name in _FROM_BOARD and r.pcb is None:
        return "the project's .kicad_pcb"
    return "a routed board" if name in _ROUTED and not r.routed() else None


_SETUP = "KiCad (Schematic or Board Setup > Violation Severity)"
#: What undoes each list of ``core.ignored_checks``.
_RESTORE = {
    ignored_checks.KEY: f"set each of {ignored_checks.KEY} back to error or warning in {_SETUP}",
    ignored_checks.LOWERED: f"set each of {ignored_checks.LOWERED} back to error in {_SETUP}",
    ignored_checks.RULES: f"take the (severity ...) clause off each of {ignored_checks.RULES} "
                          "in the .kicad_dru",
}


def _unlock(name: str, row: dict, facts: _Facts) -> dict:
    """What row ``name`` waits for: a file, else a call, else its own reason."""
    if missing := _missing_file(name, facts.review):
        return {"file": missing}
    # DRC ran, but with no schematic to compare the board with (#847)
    not_compared = name == "drc" and row["status"] == dr.PARTLY and row.get("parity") is None
    no_sheet = ({"file": "the project's .kicad_sch"}
                if not_compared and facts.review.sch is None else {})
    if weakened := [k for k in _RESTORE if k in row]:
        first = row[weakened[0]]
        check = f"{RULE}{next(iter(first))}" if isinstance(first, dict) else first[0]
        return {"input": "; ".join(_RESTORE[k] for k in weakened) + "; then review again",
                "or_accept_each": {"waivers": {name: [
                    {"check": check, "by": "<name>", "reason": "<why>"}]}},
                **no_sheet}
    if no_sheet:
        return no_sheet
    if name in UNLOCK and not not_compared:
        try:
            return UNLOCK[name](facts)
        except Exception as exc:      # a hint must not cost the caller the table
            return {"input": row.get("reason"), "error": vs._error(exc)}
    return {"input": row.get("reason")}


def reviewed_files(r: dr.Review) -> dict:
    """``reviewed``: the graded files and the start of their SHA-256, by which a later step sees
    that one has changed since. ``other_boards``: every other board in the folder, by name; left
    out when there is none."""
    def row(path: Path | None) -> dict | None:
        return path and {"file": path.name,
                         "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:_HASH]}
    out: dict = {"reviewed": {"sch": row(r.sch), "pcb": row(r.pcb)}}
    beside = r.pcb or r.sch
    others = sorted(p.name for p in beside.parent.glob("*.kicad_pcb")
                    if p.name != (r.pcb.name if r.pcb else None)
                    and not p.name.startswith("_autosave-")) if beside else []
    return {**out, "other_boards": others} if others else out


def _other_checks(f: _Facts) -> dict[str, dict]:
    """Checks with no row: each needs a figure no KiCad file holds."""
    if f.review.pcb is None or not f.review.routed():
        return {}
    figures = "design notes, datasheets"
    return {
        "ac_pdn": _call("analyze_ac_pdn_tool", {
            "rail": f.rails[0], "v_ripple_v": "<V>", "i_transient_a": "<A>"}, figures),
        "return_path": _call("analyze_reference_plane_continuity_tool", {
            "signal_nets": ["<fast net>"]}, "the schematic"),
        "rf_layout": _call("check_rf_structure_layout_tool", {
            "f_max_hz": "<Hz>", "nets": ["<RF net>"]}, figures),
    }


def with_unlocks(table: dict, review: dr.Review,
                 from_records: dict[str, str] | None = None) -> dict:
    """``design_review.run``'s ``table`` with an ``unlock`` on every row that did not run
    in full, and the checks that have no row. No status or verdict changes."""
    if "checks" not in table:           # refused before any check ran
        return table
    checks = table.pop("checks")         # the names go before the rows
    table.update(reviewed_files(review), checks=checks)
    facts = _Facts(review)
    for name, row in table["checks"].items():
        if row["status"] in (dr.NOT_ASSESSED, dr.PARTLY):
            row["unlock"] = _unlock(name, row, facts)
    if from_records:
        table["from_records"] = from_records
    if other := _other_checks(facts):
        table["other_checks"] = other
    return table
