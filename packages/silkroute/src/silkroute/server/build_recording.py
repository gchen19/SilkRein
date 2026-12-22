"""The ``build_project`` tool under a build-status record (#498).

:func:`recorded` opens ``silkroute.core.build_status.recording`` round the tool body and
turns what the body returned, or raised, into the record's final state. ``build_status``
(``tools.authoring``) is the tool that reads the records, ``stop_build``
(``tools.build_control``) the one that asks a recorded build to stop.
"""
from __future__ import annotations

import functools
import inspect

from silkroute.core import build_status, build_stop


def recorded(tool):
    """``tool(…, out_dir, project_name, …)`` with its build on record. The signature and
    the docstring are the tool's own."""
    signature = inspect.signature(tool)

    @functools.wraps(tool)
    def run(*args, **kwargs):
        try:
            bound = signature.bind(*args, **kwargs)
        except TypeError:                    # a bad call: let the tool say so itself
            return tool(*args, **kwargs)
        bound.apply_defaults()
        with build_status.recording(bound.arguments["out_dir"],
                                    bound.arguments["project_name"]) as rec, \
                build_stop.listening(rec):
            result = tool(*args, **kwargs)
            rec.change(**_verdict(result), **_stop_outcome(rec, result))
        return result
    return run


def _verdict(result) -> dict:
    """The record's ``state`` and ``reason`` for a returned result."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return {"state": "finished"}
    error = result.get("error")
    reason = error.get("message") if isinstance(error, dict) else error
    return {"state": "refused" if result.get("refused") else "finished",
            "reason": str(reason or "the result's ok is false; read the build's own result")}


def _stop_outcome(rec, result) -> dict:
    """What a request to stop did, for the record (nothing when none was made)."""
    did = result.get("stopped_on_request") if isinstance(result, dict) else None
    if not did or not rec.data["stop"]:
        return {}
    return {"stop": {**rec.data["stop"], "search_cut_short": did["search_cut_short"],
                     "stopped": did["stopped"]}}


def stop_report(out_dir: str, project_name: str) -> dict:
    """The ``stop_build`` tool's result."""
    got = build_stop.request(out_dir, project_name or None)
    if not got["ok"]:
        return {**got, "builds": build_status.status(out_dir, project_name or None)}
    note = ("The build ends its search at its next check, between candidate builds, then "
            "writes the sheet and runs its checks. Its own build_project call returns the "
            "result; build_status shows the state.")
    if any(row["process_alive"] is None for row in got["asked"]):
        note += (" The build runs on another machine or container: the request is on disk "
                 "beside its status file, and whether it still runs cannot be checked.")
    return {**got, "note": note}


def report(out_dir: str, project_name: str) -> dict:
    """The ``build_status`` tool's result."""
    builds = build_status.status(out_dir or None, project_name or None)
    out = {"ok": True, "running": sum(b["state"] == "running" for b in builds),
           "builds": builds}
    if not builds:
        where = f"under {out_dir}" if out_dir else "in this server process"
        out["note"] = (f"no build on record {where}: none was started, or its output "
                       "directory does not exist yet")
    return out
