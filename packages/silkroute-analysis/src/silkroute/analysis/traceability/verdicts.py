"""When a tool's result may not be read as a pass (#589).

Many tools answer ``ok: true`` for "I ran". A triage in which every candidate
fails is ``ok: true``, and so is a routed board with DRC errors. Recorded as a
verdict that would verify a requirement nothing showed to be met, so:

* a pass read off the bare ``ok`` of a tool in :data:`RAN_ONLY_OK` is refused
  when it is recorded, and judged ``inconclusive`` by the report when an older
  trace already holds one;
* a pass read off a result that carries an ``error`` is refused: the tool
  stopped, and whatever the result still holds is not its answer.
"""
from __future__ import annotations

import re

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


def read_instead(tool: str, verdict_field: str) -> str | None:
    """The field to read in place of ``verdict_field``, when that is the bare
    ``ok`` of a tool whose ``ok`` is no verdict. A client's prefix on the
    name (``mcp__kicad__triage_parts``) is ignored."""
    if verdict_field.strip() != "ok":
        return None
    return RAN_ONLY_OK.get(re.split(r"__|[./:]", tool.strip())[-1])


def pass_refusal(tool: str, result: dict, verdict_field: str) -> str | None:
    """Why this result may not be recorded as a pass, or ``None``."""
    if result.get("ok") is False and result.get("error"):
        return (f"{tool} stopped with an error ({str(result['error'])[:200]}); a result "
                "without an answer cannot be recorded as a pass")
    instead = read_instead(tool, verdict_field)
    if instead:
        return (f"'ok' says only that {tool} ran, not what it found; "
                f"use verdict_field {instead}")
    return None


def judged_outcome(check: dict) -> str:
    """The recorded outcome, except a pass that :func:`read_instead` would
    refuse today: that decides nothing."""
    verdict = check["evidence"]["verdict"]
    if verdict["outcome"] == "pass" and read_instead(check["tool"], verdict["field"]):
        return "inconclusive"
    return verdict["outcome"]
