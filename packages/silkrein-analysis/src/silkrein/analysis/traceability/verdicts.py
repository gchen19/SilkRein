"""When a tool's result may not be read as a pass (#589).

Many tools answer ``ok: true`` for "I ran". A triage in which every candidate
fails is ``ok: true``, and so is a routed board with DRC errors. Recorded as a
verdict that would verify a requirement nothing showed to be met, so:

* a pass read off the bare ``ok`` of a tool in :data:`RAN_ONLY_OK` is refused
  when it is recorded, and judged ``inconclusive`` by the report when an older
  trace already holds one;
* a pass read off an ``ok`` that stands beside one of :data:`VERDICT_FIELDS`
  that is false or null (``ok: true, within_target: false``) is refused;
* a pass read off a result that carries an ``error``, and does not say
  ``ok: true`` all the same, is refused: the tool stopped, and whatever the
  result still holds is not its answer.
"""
from __future__ import annotations

import re
from typing import Any

#: Tools whose ``ok`` says only that they ran -> what to read instead.
RAN_ONLY_OK: dict[str, str] = {
    "triage_parts": "selection_ok",
    "find_alternates": "counts.drop_in with pass_when",
    "resolve_supply": "offers.len() with pass_when",
    "autoroute": "drc_clean",
    "cooperative_route": "drc_clean",
    "route_with_intent": "drc_clean",
    "explain_route": "clean",
    "patch_route": "clean",
    "route_through_waypoints": "drc_clean",
    # eq "pass" fails a review that relied on waivers: accepting one is said out loud
    "design_review": ('verdict with pass_when ("pass"; a review that relied on waivers '
                      'reads "pass_with_waivers")'),
    "check_pinmux": "verdict with pass_when",
    "check_antenna_proximity": "verdict with pass_when",
    "antenna_cross_check": "cross_check.agree",
    "openems_frame_antenna": "all_bands_covered",   # ok of a preview: nothing solved
    "frame_antenna_states": "all_bands_covered",
    "synthesize_dual_band_antenna": "met",      # a quick solve on both bands
    # likewise, an antenna of the caller's drawing; "met" may count parts it has no place for
    "construct_antenna": "met_by_shape",
    "plan_antenna": 'bands.0.shape_alone with pass_when ("fits"), for each band',
    "compare_ceramic_antennas": "ranked.len() with pass_when",
    "synthesize_design": "mask_check.ok",       # ok without a build: nothing simulated
    **dict.fromkeys(("find_parts", "find_parts_all", "find_parts_mouser",
                     "lookup_parts_mouser", "find_wireless_module", "find_antennas"),
                    "count with pass_when"),
}


#: Fields that carry a tool's verdict. One that is false, or null because it
#: could not be judged, shows that a true ``ok`` beside it means only "it ran".
VERDICT_FIELDS = (
    "selection_ok", "within_target", "within_budget", "all_within_budget",
    "within_tolerance", "all_within_tolerance", "all_matched", "all_continuous",
    "no_crossings", "all_bands_covered", "eye_open",
    "legal", "passed", "pass", "meets_spec", "meets_bar", "drc_clean", "clean", "fits",
    "feasible", "converged",
)

#: Keys a caller or client puts round a tool's own result.
_WRAPPER = re.compile(r"(?:(?:result|structuredContent|structured_content|data|response|output"
                      r"|\d+)\.)*")


def read_instead(tool: str, verdict_field: str) -> str | None:
    """The field to read in place of ``verdict_field``, when that is the
    ``ok`` of a tool whose ``ok`` is no verdict. ``tool`` may carry an MCP
    client's prefix (``mcp__kicad__triage_parts``)."""
    wrapper = _WRAPPER.match(verdict_field).group()
    instead = RAN_ONLY_OK.get(tool.rsplit("__", 1)[-1])
    return wrapper + instead if instead and verdict_field == f"{wrapper}ok" else None


def _holder(result: Any, verdict_field: str) -> tuple[str, Any]:
    """``(path prefix, the dict the field is read from)``. The field has been
    read already, so the path exists."""
    path = verdict_field.split(".")[:-1]
    for seg in path:
        result = result[int(seg)] if isinstance(result, list) else result[seg]
    return "".join(f"{seg}." for seg in path), result


def _stopped(result: Any) -> str | None:
    """The error, unless the result says it is ok all the same."""
    if isinstance(result, dict) and result.get("error") and result.get("ok") is not True:
        return str(result["error"])[:200]
    return None


def pass_refusal(tool: str, result: dict, verdict_field: str) -> str | None:
    """Why this result may not be recorded as a pass, or ``None``."""
    if verdict_field.endswith("len()"):
        prefix, holder = "", result
    else:
        prefix, holder = _holder(result, verdict_field)
    error = _stopped(result) or _stopped(holder)
    if error:
        return (f"{tool} stopped with an error ({error}); a result "
                "without an answer cannot be recorded as a pass")
    instead = read_instead(tool, verdict_field)
    if instead:
        return (f"'ok' says only that {tool} ran, not what it found; "
                f"use verdict_field {instead}")
    if verdict_field.split(".")[-1] != "ok" or not isinstance(holder, dict):
        return None
    for name in VERDICT_FIELDS:
        value = holder.get(name, True)
        if value is False or value is None:
            found = "null" if value is None else "false"
            return (f"{prefix}ok is true but {prefix}{name} is {found}: "
                    f"'ok' says only that {tool} ran; use verdict_field {prefix}{name}")
    return None


def judged_outcome(check: dict) -> str:
    """The recorded outcome, except a pass that :func:`read_instead` would
    refuse today: that decides nothing."""
    verdict = check["evidence"]["verdict"]
    if verdict["outcome"] == "pass" and read_instead(check["tool"], verdict["field"]):
        return "inconclusive"
    return verdict["outcome"]
