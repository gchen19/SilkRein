"""The tool description a client receives — one text on every Python (#500).

A tool's description is its docstring. Python 3.13 strips a docstring's common
indentation at compile time and 3.11 / 3.12 do not, and FastMCP sends the
docstring as it finds it. So the same tool used to go out four spaces per line
longer on 3.12 than on 3.13, and a length check run on one Python said nothing
about the other: tools the docstring ratchet passed at 2,000 characters reached a
3.12 client at 2,100 and were cut.

The server now sends ``as_sent(docstring)`` on every Python: ``dedent_registered``
rewrites each registered tool's description once registration is done. The
docstring ratchet, its ledger test and the per-tool length tests measure the
same function, so the number they check is the number on the wire.

``drop_schema_titles`` takes out the ``title`` pydantic puts on every argument, its name
in capitals (``pcb_path`` -> ``Pcb Path``): a twelfth of the tool list, and nothing in it
that the argument's own name does not say (#874).
"""
from __future__ import annotations

import inspect
from typing import Any


def as_sent(doc: str | None) -> str:
    """The description a client receives for a docstring ``doc``.

    ``inspect.cleandoc``: the first line's leading whitespace and the common
    indentation of the rest are removed, leading and trailing blank lines
    dropped. Relative indentation (a nested bullet, a code block) is kept, and
    counts: it is sent. The result is the same whether ``doc`` was compiled by
    Python 3.12 (indented) or 3.13 (already dedented), and ``as_sent`` of its
    own result changes nothing.
    """
    return inspect.cleandoc(doc or "")


def dedent_registered(mcp: Any) -> int:
    """Set every tool registered on ``mcp`` to its ``as_sent`` description.

    Run after the last registration. Returns how many descriptions changed
    (on Python 3.12 nearly all of them; on 3.13 the ones a trailing newline or
    an appended paragraph left uneven).
    """
    changed = 0
    for tool in mcp._tool_manager.list_tools():
        sent = as_sent(tool.description)
        if sent != tool.description:
            tool.description = sent
            changed += 1
    return changed


def _without_titles(schema: Any) -> Any:
    """``schema`` without its ``title`` keywords. An argument called ``title`` is a key
    of ``properties``, not a keyword, and stays; so does any default or enum value."""
    if isinstance(schema, list):
        return [_without_titles(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key == "title" and isinstance(value, str):
            continue
        if key in ("properties", "$defs"):
            out[key] = {name: _without_titles(sub) for name, sub in value.items()}
        elif key in ("default", "enum", "const", "examples", "required"):
            out[key] = value
        else:
            out[key] = _without_titles(value)
    return out


def drop_schema_titles(mcp: Any) -> int:
    """Take the generated ``title`` keywords out of every registered tool's input schema.

    Run after the last registration. A call is validated against the argument model, not
    against this schema, so what a tool accepts does not change. Returns how many
    schemas changed."""
    changed = 0
    for tool in mcp._tool_manager.list_tools():
        plain = _without_titles(tool.parameters)
        if plain != tool.parameters:
            tool.parameters = plain
            changed += 1
    return changed
