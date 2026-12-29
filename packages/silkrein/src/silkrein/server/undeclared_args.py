"""Refuse a tool argument the tool does not declare (#656), or cannot take (#871).

FastMCP builds each tool's argument model with pydantic's default, which drops
extra keys. ``autoroute(pcb_path=..., via_cost=120)`` ran, returned ``ok: true``
and never saw ``via_cost``; ``timeout_sec`` for ``timeout_s`` ran the default.
The agent had no way to tell that nothing changed.

:func:`refuse_undeclared` is called once per registered tool. It

* publishes ``additionalProperties: false`` in the tool's input schema, and
* answers a call that carries an undeclared argument with the structured refusal
  of :func:`refusal`, before the tool body, the path guard or a thread is
  reached.

A missing argument or one of the wrong type gets the refusal of :func:`invalid`, in the
same shape, in place of pydantic's own text.

What is declared is read from the published schema, so the two cannot disagree.
"""
from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp.utilities.func_metadata import FuncMetadata
from pydantic import ValidationError

ERROR = "undeclared_argument"
INVALID = "invalid_argument"


class UndeclaredArgumentError(ValueError):
    """A call named an argument the tool does not declare."""


class InvalidArgumentError(ValueError):
    """A call left out an argument, or gave one a value of the wrong type."""


def refusal(tool: str, passed: list[str], declared: list[str]) -> dict:
    """The structured result for a call that ``passed`` these argument names:
    which are not the tool's, and what it has instead.

    ``did_you_mean`` maps an argument to the closest declared names the call does
    not already use. ``declared`` always lists them all: the closest name can be the
    wrong one (``pcb`` is nearer to ``out_pcb`` than to ``pcb_path``)."""
    unknown = [p for p in passed if p not in declared]
    free = [d for d in declared if d not in passed]
    near = {u: difflib.get_close_matches(u, free, n=3) for u in unknown}
    named = ", ".join(repr(u) for u in unknown)
    hits = {u: names for u, names in near.items() if names}
    out: dict[str, Any] = {
        "ok": False,
        "error_type": "input",
        "error": ERROR,
        "undeclared": unknown,
        "reason": f"{tool} has no argument {named}{_did_you_mean(unknown, hits)} "
                  "Nothing was run.",
    }
    if hits:
        out["did_you_mean"] = hits
    out["declared"] = declared
    return out


def _did_you_mean(unknown: list[str], hits: dict[str, list[str]]) -> str:
    """The end of the sentence that names the ``unknown`` arguments."""
    if not hits:
        return "."
    said = [" or ".join(map(repr, names)) + (f" for {u!r}" if len(unknown) > 1 else "")
            for u, names in hits.items()]
    return f"; did you mean {', '.join(said)}?"


def _problem(error: dict) -> str:
    """One pydantic complaint without its type tags: ``item 2: Input should be ...``."""
    at = [str(step) for step in error["loc"][1:] if isinstance(step, int)]
    what = f"{error['loc'][-1]!r} is missing" if error["type"] == "missing" else error["msg"]
    return (f"item {'.'.join(at)}: " if at else "") + what


def invalid(tool: str, exc: ValidationError, declared: list[str]) -> dict:
    """The structured result for a call whose arguments do not fit the tool's schema.
    The values are not repeated: they can be long, or a secret."""
    missing, wrong = [], {}
    for error in exc.errors(include_url=False, include_input=False, include_context=False):
        name = str(error["loc"][0]) if error["loc"] else "arguments"
        if error["type"] == "missing" and len(error["loc"]) == 1:
            missing.append(name)
        else:
            wrong.setdefault(name, []).append(_problem(error))
    # a value that fits none of a type's alternatives is one complaint for each
    problems = {name: "; or ".join(dict.fromkeys(said)) for name, said in wrong.items()}
    said = [f"{tool} needs {', '.join(map(repr, missing))}"] if missing else []
    said += [f"{tool} cannot take this value for {name!r}: {why}" for name, why in problems.items()]
    out: dict[str, Any] = {"ok": False, "error_type": "input", "error": INVALID,
                           "reason": f"{'. '.join(said)}. Nothing was run."}
    if missing:
        out["missing"] = missing
    if problems:
        out["invalid"] = problems
    out["declared"] = declared
    return out


class _StrictMetadata(FuncMetadata):
    """The tool's argument metadata, with a look at the names first."""

    declared: list[str]
    refuse: Callable[[dict[str, Any], ValidationError | None], Any]

    async def call_fn_with_arg_validation(self, fn, fn_is_async, arguments_to_validate,
                                          arguments_to_pass_directly):
        if any(k not in self.declared for k in arguments_to_validate):
            return self.refuse(arguments_to_validate, None)
        try:
            return await super().call_fn_with_arg_validation(
                fn, fn_is_async, arguments_to_validate, arguments_to_pass_directly)
        except ValidationError as exc:
            # Only the arguments': one raised by a tool's body is already its result.
            return self.refuse(arguments_to_validate, exc)


def refuse_undeclared(tool, answer: Callable[[dict, dict[str, Any]], Any]) -> None:
    """Make the registered ``tool`` refuse undeclared, missing and mistyped arguments.

    ``answer(refusal, arguments)`` is the server's last step for a result (audit
    log, provenance stamp, delivery); what it returns is what the client gets."""
    declared = list(tool.parameters.get("properties") or {})
    tool.parameters["additionalProperties"] = False

    def refuse(arguments: dict[str, Any], exc: ValidationError | None) -> Any:
        said = (refusal(tool.name, list(arguments), declared) if exc is None
                else invalid(tool.name, exc, declared))
        return answer(said, arguments)

    meta = tool.fn_metadata
    tool.fn_metadata = _StrictMetadata(
        **{name: getattr(meta, name) for name in FuncMetadata.model_fields},
        declared=declared, refuse=refuse)
