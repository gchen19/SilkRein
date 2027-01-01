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
under the same keys. A check a named person accepted (:mod:`silkrein.core.check_waivers`)
moves from those three lists to ``waived_checks``, with who and why. A run with nothing else
against it then reads ``pass_with_waivers``, never ``pass`` or ``clean``.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from silkrein.core.authoring.dru_build_rules import users_rules
from silkrein.core.authoring.project_writer import IGNORED_DRC_RULES, IGNORED_ERC_RULES
from silkrein.core.check_waivers import RULE, WAIVED, accepted, rule_hash

from .kicad_files import read_project

if TYPE_CHECKING:
    from silkrein.core.parity_grade import Parity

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
#: What a run reads whose only gaps are checks a named person accepted.
PASS_WITH_WAIVERS = "pass_with_waivers"
#: The keys every result gives the three lists under, and all a result may carry.
KEY = "project_ignored_checks"
LOWERED = "project_lowered_checks"
RULES = "project_weakening_rules"
WEAKENED = (KEY, LOWERED, RULES)
FIELDS = (*WEAKENED, "reason", WAIVED, "verdict")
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
        node = read_project(design.with_suffix(".kicad_pro"))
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
    return {name: severity for name, (severity, _hash) in _weakening(pcb).items()}


def _weakening(pcb: Path | str) -> dict[str, tuple[str, str]]:
    """``{rule name: (severity, hash of every rule of that name)}``."""
    given, out, texts = _severities(Path(pcb), "drc"), {}, {}
    for node in _nodes(users_rules(pcb)):
        if node[:1] != ["rule"] or len(node) < 2:
            continue
        texts.setdefault(str(node[1]), []).append(node)
        clauses = [n for n in node[2:] if isinstance(n, list) and len(n) > 1]
        severity = next((n[1] for n in reversed(clauses) if n[0] == "severity"), None)
        constraints = [n[1] for n in clauses if n[0] == "constraint"]
        if constraints and (severity == "ignore" or (
                severity == "warning" and any(_is_an_error(c, given) for c in constraints))):
            name = str(node[1])
            out[name] = "ignore" if "ignore" in (severity, out.get(name)) else severity
    return {name: (severity, rule_hash(texts[name])) for name, severity in out.items()}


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


def ignored_fields(report: Any, design: Path | str | None = None,
                   given: list[dict] | None = None) -> dict:
    """Those of the three lists that are not empty, with a ``reason``, and ``waived_checks``:
    the weakened checks a named person accepted, which are in none of the three. ``{}`` when
    the project weakens nothing. ``design`` is the ``.kicad_sch`` or ``.kicad_pcb`` that was
    graded. Without it only the switched-off checks can be named, and none is waived: the
    report does not hold the rest. ``given``: waivers handed to this run
    (:func:`silkrein.core.check_waivers.accepted`)."""
    lowered, rules, kind = [], {}, "drc"
    if design is not None and isinstance(report, dict):
        kind = _kind(report)
        lowered = project_lowered_checks(design, kind)
        rules = _weakening(design) if kind == "drc" else {}
    checks = project_ignored_checks(report)
    waived = accepted({
        **{c: {"severity": "warning"} for c in lowered},
        **{c: {"severity": "ignore"} for c in checks},
        **{f"{RULE}{name}": {"severity": severity, "rule_hash": text}
           for name, (severity, text) in rules.items()}}, design, kind, given)
    names = {w["check"] for w in waived}
    checks, lowered = ([c for c in found if c not in names] for found in (checks, lowered))
    left = {name: severity for name, (severity, _hash) in rules.items()
            if f"{RULE}{name}" not in names}
    out: dict = {k: v for k, v in ((KEY, checks), (LOWERED, lowered), (RULES, left)) if v}
    if out:
        out["reason"] = ignored_reason(checks, lowered, left)
    return {**out, WAIVED: waived} if waived else out


def graded(fields: dict, *, failed: bool) -> str:
    """The verdict of a run that found something (``failed``) or not, whose project weakened
    the checks ``fields`` (:func:`ignored_fields`) names."""
    if failed:
        return "fail"
    if any(key in fields for key in WEAKENED):
        return "incomplete"
    return PASS_WITH_WAIVERS if WAIVED in fields else "pass"


def drc_failed(report: dict, parity: Parity | None = None) -> bool:
    """Whether a DRC report holds an error, an open net or a difference from the schematic
    that is a finding. ``parity`` is :func:`~silkrein.core.parity_grade.grade` of the report;
    without it (a run that was asked for no comparison) only KiCad's severities count."""
    rows = [*(report.get("violations") or ()), *(report.get("schematic_parity") or ())]
    return bool(report.get("unconnected_items") or (parity and parity.findings)
                or any(v.get("severity") == "error" for v in rows))


def with_verdict(fields: dict, *, failed: bool) -> dict:
    """``fields``, with ``verdict: "pass_with_waivers"`` when that is what the run reads:
    ``clean`` beside it is false, and no other key says that somebody accepted the gap."""
    word = graded(fields, failed=failed)
    return {**fields, "verdict": word} if word == PASS_WITH_WAIVERS else fields


def unclean_fields(report: Any, design: Path | str | None = None,
                   given: list[dict] | None = None, parity: Parity | None = None) -> dict:
    """:func:`ignored_fields` of a DRC run with ``clean: False``, for a result whose own
    ``ok`` is only the exit code of the run: a reader of ``ok`` finds the sibling that refuses
    it. When every weakened check was accepted and nothing was found, :func:`with_verdict`.
    Nobody can accept that the board was not compared with its schematic (``parity``)."""
    fields = ignored_fields(report, design, given)
    if not fields:
        return {}
    failed = drc_failed(report, parity) or bool(parity and parity.open)
    return {**with_verdict(fields, failed=failed), "clean": False}
