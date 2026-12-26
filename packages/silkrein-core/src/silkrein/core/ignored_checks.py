"""Which ERC and DRC checks a project switched off or turned down (#838, #900).

A project can keep a violation out of the error count in three ways. kicad-cli's own
report names only the first:

* ``project_ignored_checks``: a check whose severity is ``ignore`` does not run, so it
  reports nothing and a zero count says nothing about it. kicad-cli 10 lists every such
  check in its JSON report, as ``ignored_checks``: the severities it graded by, whichever
  file they came from;
* ``project_lowered_checks``: a check KiCad calls an ``error`` that the project's
  ``rule_severities`` call a ``warning``. It ran, and what it found is no error;
* ``project_weakening_rules``: a rule in the ``.kicad_dru`` with ``(severity ignore)``, or
  with ``(severity warning)`` on a constraint whose violation would be an error. It does
  that to whatever its condition matches. ``(severity exclusion)`` is not one: kicad-cli
  still reports such a violation as an ``error``.

The last two are read from the ``.kicad_pro`` and ``.kicad_dru`` beside the graded file,
which are the ones kicad-cli read. What is expected is not named:

* the severities :mod:`silkrein.core.authoring.project_writer` sets in every project it
  writes (its own two tables; there is no copy of them);
* KiCad's own defaults (:data:`KICAD_IGNORES`, :data:`KICAD_ERRORS`). KiCad writes them
  out in full when it saves a project, so their presence in the file is nobody's decision;
* the rules a build wrote (:func:`~silkrein.core.authoring.dru_build_rules.users_rules`).

What is left, somebody decided in this project. ``design_review``, ``verify`` and
the fab package's DRC record all ask :func:`ignored_fields`, and give its answer
under the same keys.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from silkrein.core.authoring.dru_build_rules import users_rules
from silkrein.core.authoring.project_writer import IGNORED_DRC_RULES, IGNORED_ERC_RULES

# Both tables are what KiCad 10.0.9 writes into an empty ``{}`` project: the DRC half from
# pcbnew's ``SaveProject``, the ERC half from eeschema's Save. A check in neither is a
# ``warning``. ``tests/datasets/kicad_default_severities.json`` holds the two blocks.
KICAD_IGNORES: dict[str, tuple[str, ...]] = {
    "drc": ("footprint_filters_mismatch", "footprint_type_mismatch", "missing_courtyard",
            "track_not_centered_on_via", "tuning_profile_track_geometries"),
    "erc": ("footprint_filter", "four_way_junction", "simulation_model_issue",
            "single_global_label"),
}
_DRC_ERRORS = """
    annular_width clearance copper_edge_clearance courtyards_overlap creepage
    diff_pair_gap_out_of_range diff_pair_uncoupled_length_too_long drill_out_of_range
    footprint hole_clearance invalid_outline item_on_disabled_layer items_not_allowed
    length_out_of_range malformed_courtyard microvia_drill_out_of_range
    npth_inside_courtyard pth_inside_courtyard shorting_items skew_out_of_range
    solder_mask_bridge starved_thermal text_on_edge_cuts through_hole_pad_without_hole
    too_many_vias track_angle track_on_post_machined_layer track_segment_length
    track_width tracks_crossing unconnected_items unresolved_variable zones_intersect
"""
#: ``pin_to_pin`` is not here: KiCad writes ``warning`` for it, and takes the severity of a
#: conflict from the ``pin_map`` matrix.
_ERC_ERRORS = """
    bus_definition_conflict bus_entry_needed bus_to_bus_conflict bus_to_net_conflict
    different_unit_footprint different_unit_net duplicate_reference duplicate_sheet_names
    extra_units hier_label_mismatch label_dangling missing_power_pin pin_not_connected
    pin_not_driven power_pin_not_driven unannotated undefined_netclass
    unit_value_mismatch unresolved_variable wire_dangling
"""
KICAD_ERRORS: dict[str, tuple[str, ...]] = {
    "drc": tuple(_DRC_ERRORS.split()), "erc": tuple(_ERC_ERRORS.split())}
#: What the project writer sets, per report kind.
_BUILD = {"drc": IGNORED_DRC_RULES, "erc": IGNORED_ERC_RULES}
#: The constraints whose violations KiCad calls a warning, with the checks that report
#: them. Any other constraint's violation is an error.
_WARNING_CONSTRAINTS = {
    "connection_width": ("connection_width",),
    "hole_to_hole": ("hole_to_hole",),
    "silk_clearance": ("silk_edge_clearance", "silk_over_copper", "silk_overlap"),
    "text_height": ("text_height",),
    "text_thickness": ("text_thickness",),
    "via_dangling": ("via_dangling",),
}
#: The keys every result gives the three lists under, and all a result may carry.
KEY = "project_ignored_checks"
LOWERED = "project_lowered_checks"
RULES = "project_weakening_rules"
WEAKENED = (KEY, LOWERED, RULES)
FIELDS = (*WEAKENED, "reason")
#: checks named in the one-line reason; the list itself is never cut
_NAMED = 3
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()"]+')
_COMMENT = re.compile(r"(?m)^[ \t]*#.*$")


def _kind(report: dict) -> str:
    return "erc" if "sheets" in report else "drc"


def project_ignored_checks(report: Any) -> list[str]:
    """The checks this project switched off, sorted; ``report`` is a parsed kicad-cli ERC
    or DRC report. Empty for anything that is not one, which was not graded at all."""
    if not isinstance(report, dict):
        return []
    kind = _kind(report)
    build = {k for k, severity in _BUILD[kind].items() if severity == "ignore"}
    rows = report.get("ignored_checks") or ()
    keys = {r.get("key") if isinstance(r, dict) else r for r in rows}
    return sorted(filter(None, keys - build - set(KICAD_IGNORES[kind])))


def _severities(design: Path, kind: str) -> dict:
    """The ``rule_severities`` of the project beside ``design``. A project that is not
    there or does not parse sets none: KiCad grades by its defaults then."""
    try:
        node = json.loads(design.with_suffix(".kicad_pro").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    path = ("erc",) if kind == "erc" else ("board", "design_settings")
    for key in (*path, "rule_severities"):
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else {}


def project_lowered_checks(design: Path | str, kind: str) -> list[str]:
    """The ``kind`` (``"erc"`` / ``"drc"``) checks that are an error in KiCad and a warning
    in the project of ``design``, sorted, but for those the project writer lowers."""
    given = _severities(Path(design), kind)
    return sorted(k for k in KICAD_ERRORS[kind]
                  if given.get(k) == "warning" and _BUILD[kind].get(k) != "warning")


def _nodes(text: str) -> list:
    """The top-level lists of an S-expression text, as nested lists of strings."""
    stack: list[list] = [[]]
    for token in _TOKEN.findall(_COMMENT.sub("", text)):
        if token == "(":
            stack.append([])
        elif token != ")":
            stack[-1].append(token.strip('"'))
        elif len(stack) > 1:
            done = stack.pop()
            stack[-1].append(done)
    return [n for n in stack[0] if isinstance(n, list)]


def _is_an_error(constraint: str, given: dict) -> bool:
    checks = _WARNING_CONSTRAINTS.get(constraint)
    return checks is None or any(given.get(c) == "error" for c in checks)


def project_weakening_rules(pcb: Path | str) -> dict[str, str]:
    """``{rule name: "ignore" | "warning"}`` of the rules in the ``.kicad_dru`` beside
    ``pcb`` that turn an error down, but for those a build wrote."""
    given, out = _severities(Path(pcb), "drc"), {}
    for node in _nodes(users_rules(pcb)):
        if node[:1] != ["rule"] or len(node) < 2:
            continue
        clauses = [n for n in node[2:] if isinstance(n, list) and len(n) > 1]
        severity = next((n[1] for n in reversed(clauses) if n[0] == "severity"), None)
        constraints = [n[1] for n in clauses if n[0] == "constraint"]
        if constraints and (severity == "ignore" or (
                severity == "warning" and any(_is_an_error(c, given) for c in constraints))):
            name = str(node[1])
            out[name] = "ignore" if "ignore" in (severity, out.get(name)) else severity
    return out


def _named(names: list[str]) -> str:
    more = f" and {len(names) - _NAMED} more" if len(names) > _NAMED else ""
    return ", ".join(n[:60] for n in names[:_NAMED]) + more


def ignored_reason(checks: list[str], lowered: list[str] | None = None,
                   rules: dict[str, str] | None = None) -> str:
    """Why a run with these switched off or turned down is no pass, in one line."""
    said = []
    if checks:
        said.append(f"{len(checks)} check(s) set to ignore in the project's severities did "
                    f"not run: {_named(checks)}")
    if lowered:
        said.append(f"{len(lowered)} check(s) lowered from error to warning in the project's "
                    f"severities: {_named(lowered)}")
    if rules:
        said.append(f"{len(rules)} custom rule(s) in the .kicad_dru hide errors: "
                    + _named([f"{name[:48]} ({severity})" for name, severity in rules.items()]))
    return "; ".join(said)


def ignored_fields(report: Any, design: Path | str | None = None) -> dict:
    """Those of the three lists that are not empty, and a ``reason``; ``{}`` when all are.
    ``design`` is the ``.kicad_sch`` or ``.kicad_pcb`` that was graded. Without it only
    the switched-off checks can be named: the report does not hold the rest."""
    lowered, rules = [], {}
    if design is not None and isinstance(report, dict):
        kind = _kind(report)
        lowered = project_lowered_checks(design, kind)
        rules = project_weakening_rules(design) if kind == "drc" else {}
    checks = project_ignored_checks(report)
    found = {k: v for k, v in ((KEY, checks), (LOWERED, lowered), (RULES, rules)) if v}
    return {**found, "reason": ignored_reason(checks, lowered, rules)} if found else {}


def unclean_fields(report: Any, design: Path | str | None = None) -> dict:
    """:func:`ignored_fields` with ``clean: False``, for a result whose own ``ok`` is only
    the exit code of the run: a reader of ``ok`` finds the sibling that refuses it."""
    fields = ignored_fields(report, design)
    return {**fields, "clean": False} if fields else {}
