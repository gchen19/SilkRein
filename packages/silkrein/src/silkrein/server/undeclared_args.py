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

An argument renamed by :mod:`.path_names` is taken under both names here (#874): the schema
and every hint show the published one, and a call that gives both with two values is
refused.
"""
from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp.utilities.func_metadata import FuncMetadata
from pydantic import ValidationError
from silkrein.server import path_names

ERROR = "undeclared_argument"
TWICE = "argument_given_twice"
INVALID = "invalid_argument"


class UndeclaredArgumentError(ValueError):
    """A call named an argument the tool does not declare."""


class InvalidArgumentError(ValueError):
    """A call left out an argument, or gave one a value of the wrong type."""


def refusal(tool: str, passed: list[str], declared: list[str],
            names: dict[str, str] | None = None) -> dict:
    """The structured result for a call that ``passed`` these argument names:
    which are not the tool's, and what it has instead.

    ``did_you_mean`` maps an argument to the closest declared names the call does
    not already use. ``declared`` always lists them all: the closest name can be the
    wrong one (``pcb`` is nearer to ``out_pcb`` than to ``pcb_path``). ``names`` are the
    older names the tool also takes: near one of them, the published name is offered."""
    names = names or {}
    unknown = [p for p in passed if p not in declared and p not in names]
    used = {names.get(p, p) for p in passed}
    free = [d for d in declared if d not in used]
    free += [old for old, new in names.items() if new not in used]
    near = {u: list(dict.fromkeys(names.get(n, n) for n in difflib.get_close_matches(u, free, n=3)))
            for u in unknown}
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


def twice(tool: str, pairs: dict[str, str], declared: list[str]) -> dict:
    """The structured result for a call that gives one argument under both its names, with
    two values: which of them was meant cannot be told."""
    said = ", ".join(f"{new!r} and {old!r}" for old, new in pairs.items())
    return {"ok": False, "error_type": "input", "error": TWICE, "given_twice": pairs,
            "reason": f"{tool} got two values for one argument: {said} are the same. Pass "
                      f"{' and '.join(map(repr, pairs.values()))} only. Nothing was run.",
            "declared": declared}


def _problem(error: dict) -> str:
    """One pydantic complaint without its type tags: ``item 2: Input should be ...``."""
    at = [str(step) for step in error["loc"][1:] if isinstance(step, int)]
    what = f"{error['loc'][-1]!r} is missing" if error["type"] == "missing" else error["msg"]
    return (f"item {'.'.join(at)}: " if at else "") + what


def invalid(tool: str, exc: ValidationError, declared: list[str],
            called: dict[str, str] | None = None) -> dict:
    """The structured result for a call whose arguments do not fit the tool's schema.
    The values are not repeated: they can be long, or a secret. ``called``:
    :func:`.path_names.as_called`."""
    missing, wrong = [], {}
    for error in exc.errors(include_url=False, include_input=False, include_context=False):
        name = str(error["loc"][0]) if error["loc"] else "arguments"
        name = (called or {}).get(name, name)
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


def _said_as_called(result: Any, called: dict[str, str]) -> Any:
    """A refusal that names a parameter by its older name says the name the call used."""
    if not called or not isinstance(result, dict) or result.get("error_type") != "input":
        return result
    out = dict(result)
    if out.get("argument") in called:
        out["argument"] = called[out["argument"]]
    first, space, rest = str(out.get("reason", "")).partition(" ")
    if first in called:
        out["reason"] = called[first] + space + rest
    return out


class _StrictMetadata(FuncMetadata):
    """The tool's argument metadata, with a look at the names first."""

    declared: list[str]
    names: dict[str, str]
    refuse: Callable[[dict[str, Any], ValidationError | None], Any]

    async def call_fn_with_arg_validation(self, fn, fn_is_async, arguments_to_validate,
                                          arguments_to_pass_directly):
        passed, names = arguments_to_validate, self.names
        if (any(k not in self.declared and k not in names for k in passed)
                or path_names.said_twice(passed, names)):
            return self.refuse(passed, None)
        try:
            result = await super().call_fn_with_arg_validation(
                fn, fn_is_async, path_names.to_parameters(passed, names),
                arguments_to_pass_directly)
        except ValidationError as exc:
            # Only the arguments': one raised by a tool's body is already its result.
            return self.refuse(passed, exc)
        return _said_as_called(result, path_names.as_called(passed, names))


def refuse_undeclared(tool, answer: Callable[[dict, dict[str, Any]], Any]) -> None:
    """Make the registered ``tool`` refuse undeclared, missing and mistyped arguments, and
    publish its path arguments under the names of :mod:`.path_names`.

    ``answer(refusal, arguments)`` is the server's last step for a result (audit
    log, provenance stamp, delivery); what it returns is what the client gets."""
    names = path_names.of(tool.name)
    path_names.publish(tool.parameters, names)
    declared = list(tool.parameters.get("properties") or {})
    tool.parameters["additionalProperties"] = False

    def refuse(arguments: dict[str, Any], exc: ValidationError | None) -> Any:
        if exc is not None:
            said = invalid(tool.name, exc, declared, path_names.as_called(arguments, names))
        elif any(k not in declared and k not in names for k in arguments):
            said = refusal(tool.name, list(arguments), declared, names)
        else:
            said = twice(tool.name, path_names.said_twice(arguments, names), declared)
        return answer(said, arguments)

    meta = tool.fn_metadata
    tool.fn_metadata = _StrictMetadata(
        **{name: getattr(meta, name) for name in FuncMetadata.model_fields},
        declared=declared, names=names, refuse=refuse)
