"""When a tool's result may not be read as a pass (#589).

Many tools answer ``ok: true`` for "I ran". A triage in which every candidate
fails is ``ok: true``, and so is a routed board with DRC errors. Recorded as a
verdict that would verify a requirement nothing showed to be met, so:

* a pass read off the bare ``ok`` of a tool in :data:`RAN_ONLY_OK` is refused
  when it is recorded, and judged ``inconclusive`` by the report when an older
  trace already holds one;
* a pass read off an ``ok`` that stands beside a verdict which is not true
  (``ok: true, within_target: false``) is refused, whatever the tool;
* a pass read off a result that carries an ``error`` is refused: the tool
  stopped, and whatever the result still holds is not its answer.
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
    "route_through_waypoints": "drc_clean",
    **dict.fromkeys(("find_parts", "find_parts_all", "find_parts_mouser",
                     "lookup_parts_mouser", "find_wireless_module", "find_antennas"),
                    "count with pass_when"),
}


#: Fields that carry a tool's verdict. One that is false beside a true ``ok``
#: shows that the ``ok`` means only "it ran".
VERDICT_FIELDS = (
    "selection_ok", "within_target", "within_budget", "within_tolerance", "passed", "pass",
    "meets_spec", "meets_bar", "drc_clean", "clean", "fits", "feasible", "converged",
)
#: Of those, the ones whose null means "could not be judged".
_NULL_IS_NO_ANSWER = ("selection_ok", "within_target")

#: Keys a caller or client puts round a tool's own result.
_WRAPPER = re.compile(r"(?:(?:result|structuredContent|structured_content|data|response|output"
                      r"|\d+)\.)*")


def _bare(tool: str) -> str:
    """The tool's own name: no client prefix (``mcp__kicad__triage_parts``,
    ``kicad_mcp-triage_parts``) and no ``_tool`` suffix."""
    name = re.split(r"__|[./:\s-]", tool.strip().removesuffix("()"))[-1]
    return name.lower().removesuffix("_tool")


def read_instead(tool: str, verdict_field: str) -> str | None:
    """The field to read in place of ``verdict_field``, when that is the
    ``ok`` of a tool whose ``ok`` is no verdict."""
    field = verdict_field.strip()
    wrapper = _WRAPPER.match(field).group()
    instead = RAN_ONLY_OK.get(_bare(tool)) if field == f"{wrapper}ok" else None
    return wrapper + instead if instead else None


def _holder(result: Any, verdict_field: str) -> tuple[str, Any]:
    """``(path prefix, the dict the field is read from)``. The field has been
    read already, so the path exists."""
    path = verdict_field.split(".")[:-1]
    for seg in path:
        result = result[int(seg)] if isinstance(result, list) else result[seg]
    return "".join(f"{seg}." for seg in path), result


def _stopped(result: Any) -> str | None:
    if isinstance(result, dict) and result.get("ok") is False and result.get("error"):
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
    if verdict_field.split(".")[-1].strip() != "ok" or not isinstance(holder, dict):
        return None
    for name in VERDICT_FIELDS:
        value = holder.get(name, True)
        if value is False or (value is None and name in _NULL_IS_NO_ANSWER):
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
