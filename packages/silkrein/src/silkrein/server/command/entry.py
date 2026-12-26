"""``silkrein ...``: read the words, run one tool, print the verdict (#875)."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import tempfile
import traceback
from importlib import import_module
from typing import Any

from silkrein.server.command import arguments, catalogue
from silkrein.server.command import verdict as verdicts

USAGE = """\
silkrein                           start the MCP server on stdio (also: silkrein serve)
silkrein tools [WORD ...]          find a tool: the groups, or the tools that fit the words
silkrein help TOOL                 what a tool does, and its flags
silkrein TOOL VALUE [--flag VALUE] run one tool

A VALUE without a flag fills the tool's required arguments in order. JSON for a
structured argument, or @file.json; a,b,c for a list.

First line of the output: the verdict. Then a short result, then the path of a file with
the full one. --json prints the full result and nothing else. --get a.b prints one part.
"""

SHOWN = 12
MANY_FLAGS = 20


class _Refusal(Exception):
    """Ends the command with exit code 2 and this message."""


def _dumps(value: Any, **kw: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, **kw)


def _version() -> str:
    from importlib.metadata import distributions
    found = {d.name: d.version for d in distributions()}
    return f"silkrein {found.get('silkrein') or found.get('kicad-mcp') or '(not installed)'}"


def _overview() -> str:
    from silkrein.server.instructions import render
    codes = "\n".join(f"  {code}  {text}" for code, text in verdicts.EXIT_CODES.items())
    return f"{USAGE}\nExit code:\n{codes}\n\n{render(catalogue.load())}"


def _tools(words: list[str]) -> str:
    entries = catalogue.load()
    if not words:
        groups: dict[str, list[str]] = {}
        for e in entries.values():
            groups.setdefault(e.group, []).append(e.name)
        lines = [f"{g}: {', '.join(sorted(n))}" for g, n in sorted(groups.items())]
        return "\n".join([*lines, "", "silkrein tools WORD: what the tools that fit a word do"])
    found = catalogue.search(words, entries)
    if not found:
        msg = f"no tool fits {' '.join(words)!r}. `silkrein tools` lists all {len(entries)}."
        raise _Refusal(msg)
    lines = [f"{e.name}: {e.summary[:150]}" for e in found[:SHOWN]]
    if len(found) > SHOWN:
        more = ", ".join(e.name for e in found[SHOWN:SHOWN + 20])
        lines.append(f"... {len(found) - SHOWN} more: {more}")
    return "\n".join(lines)


def _registered(name: str):
    """The registered tool, with only its own module loaded."""
    module = catalogue.module_of(name)
    if module is None:
        near = catalogue.near(name)
        msg = f"no tool or command {name!r}." + (f" Closest: {', '.join(near)}." if near else "")
        msg += " Find one: silkrein tools WORD"
        raise _Refusal(msg)
    if name in catalogue.SESSION_ONLY:
        msg = f"{name} works through the MCP server only: {catalogue.SESSION_ONLY[name]}."
        raise _Refusal(msg)
    # The body runs on this thread: one call, no event loop to keep free, and Ctrl-C reaches it.
    before = os.environ.get("KICAD_MCP_OFFLOAD")
    os.environ["KICAD_MCP_OFFLOAD"] = "0"
    try:
        from silkrein.server.mcp_app import mcp
    finally:
        if before is None:
            del os.environ["KICAD_MCP_OFFLOAD"]
        else:
            os.environ["KICAD_MCP_OFFLOAD"] = before
    if module == catalogue.OPENEMS:
        from silkrein.server.design_record_writers import keeps_openems_records
        import_module(module).register(mcp, wrap=keeps_openems_records)
    else:
        import_module(module)
    tool = mcp._tool_manager.get_tool(name)
    if tool is None:
        profile = os.environ.get("KICAD_MCP_TOOL_PROFILE")
        msg = f"{name} is not in the active tool profile ({profile})."
        raise _Refusal(msg)
    return tool


def _flags(schema: dict) -> str:
    props, need = schema.get("properties", {}), schema.get("required", [])
    lines = [f"  --{k} {arguments.label(props[k])}  (required)" for k in need]
    lines += [f"  --{k} {arguments.label(p)}  [{_dumps(p.get('default'))}]"
              for k, p in props.items() if k not in need]
    return "\n".join(lines)


def _help(name: str) -> str:
    tool = _registered(name)
    words = " ".join(k.upper() for k in tool.parameters.get("required", []))
    from silkrein.server.tool_descriptions import as_sent
    return (f"silkrein {name} {words} [--flag VALUE ...]\n\n{as_sent(tool.description)}\n\n"
            f"Flags [default]:\n{_flags(tool.parameters)}")


def _invalid(exc: Exception) -> dict | None:
    """pydantic's complaint about an argument, in the command's own words."""
    if not hasattr(exc, "errors"):
        return None
    said = [f"--{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
    return {"ok": False, "error_type": "input", "error": "invalid_argument",
            "reason": "; ".join(dict.fromkeys(said)) + ". Nothing was run."}


def _call(tool, args: dict) -> Any:
    try:
        return asyncio.run(tool.run(args))
    except Exception as exc:  # the server's last resort; here it is the result
        cause = exc.__cause__ or exc
        return getattr(cause, "result", None) or _invalid(cause) or {
            "ok": False, "error_type": "internal", "error": type(cause).__name__,
            "reason": str(cause)}


def _has(value: Any) -> str:
    if isinstance(value, dict):
        return f"there is {', '.join(map(str, value))}"
    return f"it is a {type(value).__name__}" + (
        f" of {len(value)}" if isinstance(value, list) else "")


def _part(result: Any, path: str) -> Any:
    for step in filter(None, path.split(".")):
        if isinstance(result, dict) and step in result:
            result = result[step]
        elif isinstance(result, list) and step.isdigit() and int(step) < len(result):
            result = result[int(step)]
        else:
            msg = f"--get {path}: no {step!r}; {_has(result)}"
            raise _Refusal(msg)
    return result


def _own_flags(words: list[str]) -> tuple[list[str], bool, str | None]:
    """Take ``--json`` and ``--get PATH`` out of the words; no tool has a parameter of
    either name (a test holds that)."""
    rest, whole, part = [], False, None
    todo = list(words)
    while todo:
        word = todo.pop(0)
        if word == "--json":
            whole = True
        elif word == "--get" or word.startswith("--get="):
            part = word[6:] if "=" in word else (todo.pop(0) if todo else "")
        else:
            rest.append(word)
    return rest, whole, part


def _full_file(name: str, result: Any) -> str:
    handle, path = tempfile.mkstemp(prefix=f"silkrein-{name}-", suffix=".json")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(_dumps(result, indent=1))
    return path


def _run(name: str, words: list[str], out: Any) -> int:
    words, whole, part = _own_flags(words)
    tool = _registered(name)
    try:
        args = arguments.parse(words, tool.parameters)
    except arguments.UsageError as exc:
        many = len(tool.parameters.get("properties", {})) > MANY_FLAGS
        msg = f"{name}: {exc}\n" + (f"All its flags: silkrein help {name}" if many else
                                   f"Flags of {name}:\n{_flags(tool.parameters)}")
        raise _Refusal(msg) from exc
    result = _call(tool, args)
    word, why, code = verdicts.judge(name, result)
    if part is not None and code != verdicts.REFUSED:
        print(_dumps(_part(result, part)), file=out)
        return code
    if whole:
        print(_dumps(result), file=out)
        return code
    print(f"{word}: {why}" if why else word, file=out)
    short = verdicts.short(name, result, lambda v: len(_dumps(v)))
    if code == verdicts.REFUSED and isinstance(short, dict):
        said = ("ok", "error_type", "reason", "did_you_mean")
        short = {k: v for k, v in short.items() if k not in said}
    if isinstance(result, str):
        print(result, file=out)
    elif short:
        print(_dumps(short, separators=(",", ":")), file=out)
        if short != result and code != verdicts.REFUSED:
            print(f"full result: {_full_file(name, result)}", file=out)
    return code


def _dispatch(words: list[str], out: Any) -> int:
    first = words[0]
    if first in ("-h", "--help") or words == ["help"]:
        print(_overview(), file=out)
    elif first == "--version":
        print(_version(), file=out)
    elif first == "tools":
        print(_tools(words[1:]), file=out)
    elif first == "help":
        print(_help(words[1]), file=out)
    elif words[1:] in (["-h"], ["--help"]):
        print(_help(first), file=out)
    elif first.startswith("-"):
        msg = f"no option {first}. See silkrein --help"
        raise _Refusal(msg)
    else:
        return _run(first, words[1:], out)
    return verdicts.CLEAN


def run(words: list[str]) -> int:
    """One command; its exit code. Whatever a tool or an engine writes to stdout goes to
    stderr, so stdout holds the answer only."""
    sys.stdout.flush()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8")
    kept = os.dup(1)
    os.dup2(2, 1)
    try:
        with answer, contextlib.redirect_stdout(sys.stderr):
            return _dispatch(words, answer)
    except _Refusal as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return verdicts.REFUSED
    except BrokenPipeError:
        return verdicts.REFUSED
    except Exception as exc:  # Python's own exit code for it is 1, which means "found something"
        traceback.print_exc()
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return verdicts.REFUSED
    finally:
        sys.stdout.flush()
        os.dup2(kept, 1)
        os.close(kept)


def main() -> None:
    """The console script. No argument, or ``serve``: the MCP server."""
    words = sys.argv[1:]
    if words in ([], ["serve"]):
        if sys.stdin is not None and sys.stdin.isatty():
            print("silkrein: this is the MCP server, waiting for a client on stdin. "
                  "For a command line, see silkrein --help", file=sys.stderr)
        from silkrein.server.server import main as serve
        serve()
        return
    try:
        code = run(words)
    except KeyboardInterrupt:
        code = 130
    sys.exit(code)
