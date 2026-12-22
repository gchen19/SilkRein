"""The ``build_project`` tool under a build-status record (#498).

:func:`recorded` opens ``silkroute.core.build_status.recording`` round the tool body and
turns what the body returned, or raised, into the record's final state. ``build_status``
(``tools.authoring``) is the tool that reads the records.
"""
from __future__ import annotations

import functools
import inspect

from silkroute.core import build_status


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
                                    bound.arguments["project_name"]) as rec:
            result = tool(*args, **kwargs)
            rec.change(**_verdict(result))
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
