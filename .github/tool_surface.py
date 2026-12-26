#!/usr/bin/env python3
"""Tool surface: what an MCP client may send must not change unnoticed (#903).

``tool_surface.json`` holds every registered tool with its arguments, their types and
their defaults. This script compares it with the live server, so any change to that
surface is a line in the pull request's diff. Three rules:

  * the file matches the live server (``--update`` rewrites it);
  * against the merge base (``--vs-base``), a **breaking** change or a **changed
    default** has a reason in the file's ``reasons``. Breaking: a tool or an argument
    gone, an argument that became required, a new required argument, a type that no
    longer takes what it took. A renamed argument is one gone and one added; the
    server refuses the old name (#656);
  * against the last release tag (``v*``), once the release version has moved, it moved
    by at least what the changes need (``packages/VERSIONING.md``, rule 2).

Results are not in the schemas; ``kicad_mcp/tests/test_tool_replay_903.py`` holds them.

    python .github/tool_surface.py                                  # matches the server?
    python .github/tool_surface.py --vs-base origin/main            # what CI runs
    python .github/tool_surface.py --update [--reason "why"]        # rewrite the file
    python .github/tool_surface.py --diff v0.0.2                    # changes since a ref

Run it with the project venv's python, from any checkout; it measures that checkout.
Exit status: 0 clean, 1 a rule broken, 2 the base could not be read.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import version_ratchet as versions

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ".github/tool_surface.json"
NOTE = ("Every MCP tool with its arguments, types and defaults. Written by "
        ".github/tool_surface.py --update; do not edit by hand.")
UPDATE = "kicad_mcp/.venv/bin/python .github/tool_surface.py --update"

BREAKING, DEFAULT, ADDITION = "breaking", "default", "addition"
_NEEDS = {BREAKING: versions.BREAKING, DEFAULT: versions.ADDITION, ADDITION: versions.ADDITION}

Surface = dict[str, dict[str, dict]]


class Change(NamedTuple):
    kind: str
    text: str


# --- reading a surface ----------------------------------------------------------

def _plain(schema, defs: dict):
    """A JSON schema without its prose, and with its ``$ref`` written out."""
    if isinstance(schema, list):
        return [_plain(s, defs) for s in schema]
    if not isinstance(schema, dict):
        return schema
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        # A type that contains itself keeps its name at the second level.
        inner = {k: v for k, v in defs.items() if k != name}
        beside = {k: v for k, v in schema.items() if k != "$ref"}     # a default, say
        return ((_plain(defs[name], inner) if name in defs else {"ref": name})
                | _plain(beside, defs))
    out = {}
    for key, value in schema.items():
        if key == "properties":
            out[key] = {n: _plain(v, defs) for n, v in value.items()}
        elif key in ("default", "enum", "const", "required"):
            out[key] = value
        elif key not in ("title", "description", "$defs"):
            out[key] = _plain(value, defs)
    return out


def surface(schemas: dict[str, dict]) -> Surface:
    """``{tool: {argument: schema}}`` from ``{tool: inputSchema}``."""
    out: Surface = {}
    for tool, schema in sorted(schemas.items()):
        required = set(schema.get("required", ()))
        out[tool] = {}
        for arg, s in sorted(schema.get("properties", {}).items()):
            plain = _plain(s, schema.get("$defs", {}))
            # An object's own list of required fields; ``required`` is the argument's flag.
            if "required" in plain:
                plain["required_fields"] = plain.pop("required")
            out[tool][arg] = plain | ({"required": True} if arg in required else {})
    return out


def live() -> Surface:
    """The surface of this checkout's server, with no tool profile."""
    os.environ.pop("KICAD_MCP_TOOL_PROFILE", None)
    sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))
    from kicad_mcp import server  # after the path insert

    return surface({t.name: t.inputSchema for t in asyncio.run(server.mcp.list_tools())})


def dumps(tools: Surface, reasons: dict[str, str]) -> str:
    """One line per argument, so that a diff reads as a list of changes."""
    def block(items: list[str], pad: str) -> str:
        return "{\n" + ",\n".join(items) + f"\n{pad}}}" if items else "{}"

    def line(obj) -> str:
        return json.dumps(obj, sort_keys=True, ensure_ascii=False)

    rows = [f"  {line(tool)}: "
            + block([f"   {line(a)}: {line(s)}" for a, s in sorted(args.items())], "  ")
            for tool, args in sorted(tools.items())]
    why = [f"  {line(k)}: {line(v)}" for k, v in sorted(reasons.items())]
    return (f'{{\n "note": {line(NOTE)},\n "reasons": {block(why, " ")},\n'
            f' "tools": {block(rows, " ")}\n}}\n')


# --- comparing two --------------------------------------------------------------

def _alternatives(schema: dict) -> list[dict]:
    bare = {k: v for k, v in schema.items() if k not in ("default", "required")}
    return bare.pop("anyOf") if set(bare) == {"anyOf"} else [bare]


def _accepts(new: dict, old: dict) -> bool:
    """Whether one alternative ``new`` takes every value ``old`` took."""
    if new in (old, {}):
        return True
    if old.get("type") == "integer" and new == {**old, "type": "number"}:
        return True
    if "enum" in old:
        rest_old = {k: v for k, v in old.items() if k != "enum"}
        rest_new = {k: v for k, v in new.items() if k != "enum"}
        return rest_old == rest_new and set(old["enum"]) <= set(new.get("enum", old["enum"]))
    return False


def _argument_changes(name: str, old: dict, new: dict) -> list[Change]:
    out = []
    was, now = _alternatives(old), _alternatives(new)
    if was != now:
        wider = all(any(_accepts(n, o) for n in now) for o in was)
        out.append(Change(ADDITION if wider else BREAKING,
                          f"{name}: type {json.dumps(was)} -> {json.dumps(now)}"))
    if new.get("required") and not old.get("required"):
        out.append(Change(BREAKING, f"{name}: argument is now required"))
    elif old.get("required") and not new.get("required"):
        out.append(Change(ADDITION, f"{name}: argument is now optional"))
    elif old.get("default") != new.get("default"):
        out.append(Change(DEFAULT, f"{name}: default {json.dumps(old.get('default'))} -> "
                                   f"{json.dumps(new.get('default'))}"))
    return out


def compare(old: Surface, new: Surface) -> list[Change]:
    """Every change from ``old`` to ``new``, the breaking ones first."""
    out = [Change(BREAKING, f"{t}: tool removed") for t in old.keys() - new.keys()]
    out += [Change(ADDITION, f"{t}: tool added") for t in new.keys() - old.keys()]
    for tool in old.keys() & new.keys():
        a, b = old[tool], new[tool]
        out += [Change(BREAKING, f"{tool}.{x}: argument removed") for x in a.keys() - b.keys()]
        out += [Change(BREAKING, f"{tool}.{x}: required argument added") if b[x].get("required")
                else Change(ADDITION, f"{tool}.{x}: optional argument added")
                for x in b.keys() - a.keys()]
        for x in a.keys() & b.keys():
            out += _argument_changes(f"{tool}.{x}", a[x], b[x])
    order = (BREAKING, DEFAULT, ADDITION)
    return sorted(out, key=lambda c: (order.index(c.kind), c.text))


def unexplained(changes: list[Change], reasons: dict[str, str]) -> list[Change]:
    return [c for c in changes if c.kind != ADDITION and not reasons.get(c.text, "").strip()]


def bump_problem(changes: list[Change], released: str, version: str) -> str | None:
    """Why ``version`` is too small a step from ``released`` for ``changes``."""
    need = max((_NEEDS[c.kind] for c in changes), default=0)
    got = versions.significance(released, version)
    if got >= need or version == released:      # not bumped yet: a release PR does it
        return None
    names = {versions.FIX: "fix", versions.ADDITION: "addition", versions.BREAKING: "breaking"}
    return (f"the release goes {released} -> {version}, but the tool changes since "
            f"v{released} need at least a {names[need]} bump:\n"
            + "\n".join(f"    {c.text}" for c in changes if _NEEDS[c.kind] == need))


# --- git ------------------------------------------------------------------------

def _git(*args: str) -> str | None:
    proc = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True,
                          check=False)
    return proc.stdout.strip() if proc.returncode == 0 else None


def snapshot_at(ref: str) -> Surface | None:
    text = _git("show", f"{ref}:{SNAPSHOT}")
    return json.loads(text)["tools"] if text else None


def release_problem(tools: Surface) -> str | None:
    tag = _git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*")
    then = snapshot_at(tag) if tag else None
    if not then:
        print("tool_surface: no release tag with a snapshot yet, so no bump to check")
        return None
    projects, _ = versions.load_tree(versions.WorktreeReader(REPO_ROOT))
    return bump_problem(compare(then, tools), tag.removeprefix("v"),
                        projects[versions.BUNDLE].version)


# --- command --------------------------------------------------------------------

def _update(path: Path, tools: Surface, reasons: dict[str, str], base: str, reason: str) -> int:
    fork = _git("merge-base", "HEAD", base)
    before = snapshot_at(fork) if fork else None
    changes = compare(before, tools) if before else []
    if reason:
        reasons = reasons | {c.text: reason for c in unexplained(changes, reasons)}
    path.write_text(dumps(tools, reasons), encoding="utf-8")
    for c in changes:
        print(f"  {c.kind:9} {c.text}")
    left = unexplained(changes, reasons)
    print(f"wrote {SNAPSHOT}: {len(tools)} tools, {len(changes)} change(s) from {base}")
    if left:
        print(f"{len(left)} of them can break or mislead a caller. Undo them, or run again "
              "with --reason \"why\"; the reason goes into the release notes.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vs-base", metavar="REF", help="also check the changes from this ref")
    ap.add_argument("--update", action="store_true", help="rewrite the snapshot")
    ap.add_argument("--reason", default="", help="with --update: why the breaking changes are made")
    ap.add_argument("--diff", metavar="REF", help="print the changes since this ref and stop")
    args = ap.parse_args(argv)

    path = REPO_ROOT / SNAPSHOT
    stored = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    tools, reasons = live(), stored.get("reasons", {})
    if args.update:
        return _update(path, tools, reasons, args.vs_base or "origin/main", args.reason)
    if args.diff:
        then = snapshot_at(args.diff)
        if then is None:
            print(f"tool_surface: no {SNAPSHOT} at {args.diff}", file=sys.stderr)
            return 2
        for c in compare(then, tools):
            print(f"{c.kind:9} {c.text}" + (f"  ({reasons[c.text]})" if c.text in reasons else ""))
        return 0

    problems = [f"not in {SNAPSHOT}: {c.text}" for c in compare(stored.get("tools", {}), tools)]
    if problems:
        problems.append(f"if these are meant, run: {UPDATE}")
    if args.vs_base:
        fork = _git("merge-base", "HEAD", args.vs_base)
        if not fork:
            print(f"tool_surface: no merge base with {args.vs_base}", file=sys.stderr)
            return 2
        before = snapshot_at(fork)
        if before is None:
            print(f"tool_surface: {args.vs_base} has no snapshot yet, so nothing to compare")
        else:
            problems += [f"{c.kind} change with no reason: {c.text}"
                         for c in unexplained(compare(before, tools), reasons)]
        bump = release_problem(tools)
        problems += [bump] if bump else []
    if problems:
        print("tool_surface: the MCP tools changed:", file=sys.stderr)
        print("\n".join(f"  {p}" for p in problems), file=sys.stderr)
        return 1
    print(f"tool_surface: ok, {len(tools)} tools match {SNAPSHOT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
