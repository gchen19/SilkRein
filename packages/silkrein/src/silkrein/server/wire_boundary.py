"""What a client gets on the wire: refusals as errors, near names, hints, our version (#871).

:func:`install` runs once, after the last registration. It replaces the one handler every
``tools/call`` passes through, so no tool has a part in it:

* a refusal goes out with ``isError: true`` and the same JSON body as before
  (:func:`is_refusal` says what counts). A finding is an answer, never an error;
* an error raised by a tool that declares a list or a text as its result is the bare JSON
  refusal, without FastMCP's ``Error executing tool`` in front;
* a tool name that is not served is refused with the closest names that are;
* a JSON result goes out without indentation (#874): the same value in about 40 % fewer
  bytes, which an agent pays for;
* every tool carries the hints of :mod:`.tool_effects` and a title of :mod:`.tool_titles`;
* ``serverInfo.version`` is SilkRein's release, not the MCP SDK's.

In this process ``mcp.call_tool`` and ``tool.run`` answer as they did: the flag exists only
on the wire. Wrong and missing arguments are refused one step earlier, in
:mod:`.undeclared_args`, so the command line gets the same words.
"""
from __future__ import annotations

import difflib
import functools
import json
import re
from collections.abc import Iterable
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from silkrein.server import release_manifest, tool_effects, tool_profiles, tool_titles
from silkrein.server.command import verdict


def _carries_work(value: Any) -> bool:
    """A block or a list of rows: something the call worked out."""
    return bool(value) and (isinstance(value, dict) or (
        isinstance(value, list | tuple) and any(isinstance(v, dict | list | tuple) for v in value)))


def is_refusal(tool: str, result: Any) -> bool:
    """Whether ``result`` says that the call did not do its work.

    ``ok: false`` with an ``error_type`` is the boundary's own refusal. A tool's own
    ``ok: false`` can also be its verdict on the design, so it counts only when the command
    line reads it as "did not run" (exit code 2) *and* it brings no block or rows: a client
    may drop the body of an error, and a half-done route or a table must not be lost."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return False
    if result.get("error_type"):
        return True
    return (not any(map(_carries_work, result.values()))
            and verdict.judge(tool, result)[2] == verdict.REFUSED)


def unknown_tool(name: str, served: Iterable[str], withheld: Iterable[str] = ()) -> dict:
    """The refusal for a tool this server does not serve."""
    out: dict[str, Any] = {"ok": False, "error_type": "input", "error": "unknown_tool"}
    if name in withheld:
        out["reason"] = (f"{name} is not in this server's tool profile "
                         f"({tool_profiles.ACTIVE.name}); {tool_profiles.ENV} selects it. "
                         f"Nothing was run.")
        return out
    near = difflib.get_close_matches(name, sorted(served), n=3)
    hint = f"; did you mean {' or '.join(map(repr, near))}?" if near else "."
    out["reason"] = f"There is no tool {name!r}{hint} Nothing was run."
    if near:
        out["did_you_mean"] = {name: near}
    return out


def _items(result: Any) -> Iterable[Any]:
    """The results FastMCP writes one text block for each, in its order."""
    if isinstance(result, list | tuple):
        for item in result:
            yield from _items(item)
    elif result is not None:
        yield result


#: A JSON string, kept; or the whitespace between two tokens, dropped.
_JSON_SPACE = re.compile(r'("(?:[^"\\]|\\.)*")|\s+')


def _compact(blocks: Iterable[Any], result: Any) -> list[Any]:
    """FastMCP's content ``blocks`` for ``result``, each JSON text without its whitespace.
    A result that is a text of its own is sent as it is."""
    blocks, items = list(blocks), list(_items(result))
    if len(blocks) != len(items):
        return blocks
    return [TextContent(type="text", text=_JSON_SPACE.sub(r"\1", block.text))
            if isinstance(block, TextContent) and not isinstance(item, str | TextContent) else block
            for block, item in zip(blocks, items, strict=True)]


def _error(result: dict) -> CallToolResult:
    text = json.dumps(result, separators=(",", ":"), default=str, ensure_ascii=False)
    return CallToolResult(content=[TextContent(type="text", text=text)], isError=True)


async def _call(mcp_obj: FastMCP, name: str, arguments: dict[str, Any]) -> Any:
    manager = mcp_obj._tool_manager
    tool = manager.get_tool(name)
    if tool is None:
        return _error(unknown_tool(name, (t.name for t in manager.list_tools()),
                                   tool_profiles.ACTIVE.withheld))
    try:
        result = await tool.run(arguments, context=mcp_obj.get_context())
    except ToolError as exc:
        refusal = getattr(exc.__cause__, "result", None)     # a StructuredToolError
        if isinstance(refusal, dict):
            return _error(refusal)
        raise
    sent = tool.fn_metadata.convert_result(result)
    blocks = _compact(sent[0] if isinstance(sent, tuple) else sent, result)
    if is_refusal(name, result):
        return CallToolResult(content=blocks, isError=True)
    return (blocks, *sent[1:]) if isinstance(sent, tuple) else blocks


def install(mcp_obj: FastMCP) -> None:
    """Put the boundary around every tool ``mcp_obj`` holds now."""
    low = mcp_obj._mcp_server
    low.version = release_manifest.manifest()["release"] or "unknown"
    for tool in mcp_obj._tool_manager.list_tools():
        tool.title = tool.title or tool_titles.title(tool.name)
        hints = tool.annotations or tool_effects.annotations(tool.name) or ToolAnnotations()
        # Clients read the title from either place.
        tool.annotations = hints.model_copy(update={"title": hints.title or tool.title})
    # FastMCP converts the arguments itself, so the SDK's own check stays off, as it was.
    low.call_tool(validate_input=False)(functools.partial(_call, mcp_obj))
