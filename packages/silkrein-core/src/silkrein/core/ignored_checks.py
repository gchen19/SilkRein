"""Which ERC and DRC checks a project switched off, read from kicad-cli's report (#838).

A check whose severity is ``ignore`` does not run, so it reports nothing and a zero
count says nothing about it. kicad-cli 10 lists every such check in its JSON report, as
``ignored_checks``: the severities it graded by, whichever file they came from. Two
groups in that list are expected and are not named here:

* the ones :mod:`silkrein.core.authoring.project_writer` sets in every project it writes
  (its own two tables; there is no copy of them);
* the ones KiCad itself leaves off in a project that sets nothing
  (:data:`KICAD_IGNORES`). KiCad writes them out in full when it saves a project, so
  their presence in the file is nobody's decision.

What is left, somebody switched off in this project. ``design_review``, ``verify`` and
the fab package's DRC record all ask :func:`project_ignored_checks`, and give its answer
under the same key, ``project_ignored_checks``.
"""
from __future__ import annotations

from typing import Any

from silkrein.core.authoring.project_writer import IGNORED_DRC_RULES, IGNORED_ERC_RULES

#: What KiCad 10.0.9 ignores in an empty ``{}`` project.
KICAD_IGNORES: dict[str, tuple[str, ...]] = {
    "drc": ("footprint_filters_mismatch", "footprint_type_mismatch", "missing_courtyard",
            "track_not_centered_on_via", "tuning_profile_track_geometries"),
    "erc": ("footprint_filter", "four_way_junction", "simulation_model_issue",
            "single_global_label"),
}
_EXPECTED = {"drc": frozenset(KICAD_IGNORES["drc"]) | frozenset(IGNORED_DRC_RULES),
             "erc": frozenset(KICAD_IGNORES["erc"]) | frozenset(IGNORED_ERC_RULES)}
#: The key every result gives the list under.
KEY = "project_ignored_checks"
#: checks named in the one-line reason; the list itself is never cut
_NAMED = 3


def project_ignored_checks(report: Any) -> list[str]:
    """The checks this project switched off, sorted; ``report`` is a parsed kicad-cli ERC
    or DRC report. Empty for anything that is not one, which was not graded at all."""
    if not isinstance(report, dict):
        return []
    rows = report.get("ignored_checks") or ()
    keys = {r.get("key") if isinstance(r, dict) else r for r in rows}
    return sorted(filter(None, keys - _EXPECTED["erc" if "sheets" in report else "drc"]))


def ignored_reason(checks: list[str]) -> str:
    """Why a run with ``checks`` switched off is no pass, in one line."""
    more = f" and {len(checks) - _NAMED} more" if len(checks) > _NAMED else ""
    return (f"{len(checks)} check(s) set to ignore in the project's severities did not run: "
            + ", ".join(checks[:_NAMED]) + more)


def ignored_fields(report: Any) -> dict:
    """``{project_ignored_checks, reason}`` for a result, or ``{}`` when none is off."""
    checks = project_ignored_checks(report)
    return {KEY: checks, "reason": ignored_reason(checks)} if checks else {}


def unclean_fields(report: Any) -> dict:
    """:func:`ignored_fields` with ``clean: False``, for a result whose own ``ok`` is only
    the exit code of the run: a reader of ``ok`` finds the sibling that refuses it."""
    fields = ignored_fields(report)
    return {**fields, "clean": False} if fields else {}
