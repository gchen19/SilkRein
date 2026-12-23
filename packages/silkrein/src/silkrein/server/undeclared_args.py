"""Refuse a tool argument the tool does not declare (#656).

FastMCP builds each tool's argument model with pydantic's default, which drops
extra keys. ``autoroute(pcb_path=..., via_cost=120)`` ran, returned ``ok: true``
and never saw ``via_cost``; ``timeout_sec`` for ``timeout_s`` ran the default.
The agent had no way to tell that nothing changed.

:func:`refuse_undeclared` is called once per registered tool. It

* publishes ``additionalProperties: false`` in the tool's input schema, and
* answers a call that carries an undeclared argument with the structured refusal
  of :func:`refusal`, before the tool body, the path guard or a thread is
  reached.

What is declared is read from the published schema, so the two cannot disagree.
"""
from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp.utilities.func_metadata import FuncMetadata

ERROR = "undeclared_argument"


class UndeclaredArgumentError(ValueError):
    """A call named an argument the tool does not declare."""


def refusal(tool: str, unknown: list[str], declared: list[str]) -> dict:
    """The structured result: which arguments, and what the tool has instead.

    ``did_you_mean`` maps an argument to the closest declared names. When one
    has no close match, ``declared`` lists every argument the tool takes."""
    near = {u: difflib.get_close_matches(u, declared, n=3) for u in unknown}
    named = ", ".join(repr(u) for u in unknown)
    out: dict[str, Any] = {
        "ok": False,
        "error_type": "input",
        "error": ERROR,
        "undeclared": unknown,
        "reason": f"{tool} takes no argument named {named}. Nothing was run.",
    }
    hits = {u: names for u, names in near.items() if names}
    if hits:
        out["did_you_mean"] = hits
    if len(hits) < len(unknown):
        out["declared"] = declared
    return out


class _StrictMetadata(FuncMetadata):
    """The tool's argument metadata, with a look at the names first."""

    declared: list[str]
    refuse: Callable[[list[str], dict[str, Any]], Any]

    async def call_fn_with_arg_validation(self, fn, fn_is_async, arguments_to_validate,
                                          arguments_to_pass_directly):
        unknown = [k for k in arguments_to_validate if k not in self.declared]
        if unknown:
            return self.refuse(unknown, arguments_to_validate)
        return await super().call_fn_with_arg_validation(
            fn, fn_is_async, arguments_to_validate, arguments_to_pass_directly)


def refuse_undeclared(tool, answer: Callable[[dict, dict[str, Any]], Any]) -> None:
    """Make the registered ``tool`` refuse undeclared arguments.

    ``answer(refusal, arguments)`` is the server's last step for a result (audit
    log, provenance stamp, delivery); what it returns is what the client gets."""
    declared = list(tool.parameters.get("properties") or {})
    tool.parameters["additionalProperties"] = False

    def refuse(unknown: list[str], arguments: dict[str, Any]) -> Any:
        return answer(refusal(tool.name, unknown, declared), arguments)

    meta = tool.fn_metadata
    tool.fn_metadata = _StrictMetadata(
        **{name: getattr(meta, name) for name in FuncMetadata.model_fields},
        declared=declared, refuse=refuse)
