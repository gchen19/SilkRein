"""Named tool-surface profiles, selected when the server starts (SR-2584).

The server registers 265 tools flat (release 0.0.3). A client that loads every schema pays
for all of them on every turn, and picks the wrong tool more often as the
count grows. A profile is a named union of the capability groups in
``evals/tool_groups.json``; starting the server with one registers only the
tools of those groups. A profile may also name single tools (``"tools"``) where
whole groups would be too much: ``review`` does (#715).

    KICAD_MCP_TOOL_PROFILE=authoring            # one profile
    KICAD_MCP_TOOL_PROFILE=authoring,fab        # the union of two
    (unset, empty or "all")                     # every tool — the default

**One source of truth.** The groups and the profiles both live in
``evals/tool_groups.json`` — the map ``evals/report.py`` already partitions
the live surface with — so the eval coverage denominator and the server
cannot disagree. A checkout reads that file. An installed package reads the copy the
build put beside this module: ``tool_groups.json`` here is a link to it, so there is no
second text to drift (#950). ``KICAD_MCP_TOOL_GROUPS=<path>`` names another map.

**``all`` never reads the map.** With no profile selected nothing here touches
the registration path, so the default surface cannot be changed by a missing,
stale or malformed map.

**A named profile fails loudly.** An unknown profile, a map that cannot be
found, or a profile naming a group the map lacks stops the server at import
with the reason — silently serving every tool (or none) under a profile the
operator asked for is the failure this module exists to prevent.

Filtering happens AT registration: ``install`` wraps ``mcp.tool`` so a tool
outside the selection never reaches FastMCP's tool manager. Nothing is removed
after the fact. The decorator still returns the original function either way,
so ``from kicad_mcp.server import build_project`` works under any profile.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

ENV = "KICAD_MCP_TOOL_PROFILE"
MAP_ENV = "KICAD_MCP_TOOL_GROUPS"
ALL = "all"

# <repo>/packages/silkrein/src/silkrein/server/tool_profiles.py
#   -> <repo>/evals/tool_groups.json
CHECKOUT_MAP = Path(__file__).resolve().parents[5] / "evals" / "tool_groups.json"
# A checkout without symbolic links (Windows) has a one-line text here, hence the order.
PACKAGED_MAP = Path(__file__).resolve().with_name("tool_groups.json")


class ToolProfileError(RuntimeError):
    """The requested tool profile cannot be served. Raised at server import."""


@dataclass
class Selection:
    """What the server was asked to serve.

    ``allowed is None`` means "everything" (the ``all`` default): no filter is
    installed and no map was read.
    """
    profiles: tuple[str, ...] = (ALL,)
    groups: tuple[str, ...] = ()
    #: tools a profile names one by one, beside its groups
    extra: tuple[str, ...] = ()
    allowed: frozenset | None = None
    map_path: str | None = None
    available: tuple[str, ...] = ()
    withheld: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return ",".join(self.profiles)


def find_map(env: Mapping[str, str] | None = None) -> Path | None:
    """The group map this server would read, or ``None`` when there is none."""
    env = os.environ if env is None else env
    explicit = (env.get(MAP_ENV) or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return next((p for p in (CHECKOUT_MAP, PACKAGED_MAP) if p.is_file()), None)


def load_map(path: Path | None = None) -> dict:
    path = find_map() if path is None else path
    if path is None:
        msg = (f"no tool group map: neither {CHECKOUT_MAP} nor {PACKAGED_MAP} exists. "
               f"Set {MAP_ENV} to a copy of evals/tool_groups.json, or unset {ENV} to "
               f"serve every tool.")
        raise ToolProfileError(msg)
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        msg = f"cannot read tool group map {path}: {exc}"
        raise ToolProfileError(msg) from exc


def profile_names(data: dict) -> list[str]:
    """Every selectable profile: ``all`` first, then the map's, in map order."""
    return [ALL, *data.get("profiles", {})]


def parse_request(raw: str | None) -> tuple[str, ...]:
    """``"authoring, fab"`` -> ``("authoring", "fab")``; nothing or ``all`` -> ``("all",)``."""
    names = tuple(dict.fromkeys(p.strip() for p in (raw or "").split(",") if p.strip()))
    return (ALL,) if not names or ALL in names else names


def tools_of(profiles: tuple[str, ...], data: dict) -> tuple[tuple[str, ...], frozenset]:
    """``(groups, tool names)`` of a union of named profiles, per ``data``."""
    known = data.get("profiles", {})
    unknown = [p for p in profiles if p not in known]
    if unknown:
        msg = (f"unknown tool profile {', '.join(map(repr, unknown))} in {ENV}; "
               f"choose from: {', '.join(profile_names(data))} "
               f"(comma-separate to take a union)")
        raise ToolProfileError(msg)
    groups: dict[str, None] = {}
    for p in profiles:
        for g in known[p]["groups"]:
            groups[g] = None
    missing = [g for g in groups if g not in data["groups"]]
    if missing:
        msg = (f"tool profile(s) {', '.join(profiles)} name group(s) "
               f"{', '.join(missing)} that the group map does not define")
        raise ToolProfileError(msg)
    tools = frozenset(t for g in groups for t in data["groups"][g]["tools"])
    return tuple(groups), tools | frozenset(extra_tools(profiles, data))


def extra_tools(profiles: tuple[str, ...], data: dict) -> tuple[str, ...]:
    """The tools ``profiles`` name one by one (``"tools"``), each of which must be in
    some group: that map is also the list of what exists."""
    named = dict.fromkeys(t for p in profiles for t in data["profiles"][p].get("tools", ()))
    grouped = {t for g in data["groups"].values() for t in g["tools"]}
    missing = [t for t in named if t not in grouped]
    if missing:
        msg = (f"tool profile(s) {', '.join(profiles)} name tool(s) "
               f"{', '.join(missing)} that no group of the map has")
        raise ToolProfileError(msg)
    return tuple(named)


def resolve(env: Mapping[str, str] | None = None) -> Selection:
    """Read the environment into a :class:`Selection`. ``all`` reads no map."""
    env = os.environ if env is None else env
    profiles = parse_request(env.get(ENV))
    if profiles == (ALL,):
        return Selection()
    path = find_map(env)
    data = load_map(path)
    groups, tools = tools_of(profiles, data)
    return Selection(profiles=profiles, groups=groups, allowed=tools,
                     extra=extra_tools(profiles, data),
                     map_path=str(path), available=tuple(profile_names(data)))


def install(mcp_obj, selection: Selection) -> None:
    """Make ``mcp_obj.tool`` skip every tool outside ``selection``.

    A no-op for ``all``. Call it AFTER any other ``mcp.tool`` wrapper is
    installed, so a withheld tool costs nothing: no wrapper is built for it and
    FastMCP never sees it. The decorator returns the original function in both
    cases, exactly as the unfiltered one does.
    """
    if selection.allowed is None:
        return
    inner = mcp_obj.tool
    allowed = selection.allowed

    def tool(*d_args, **d_kwargs):
        def decorator(fn):
            name = d_kwargs.get("name") or (d_args[0] if d_args else None) \
                or getattr(fn, "__name__", "?")
            if name not in allowed:
                selection.withheld.append(name)
                return fn
            return inner(*d_args, **d_kwargs)(fn)

        return decorator

    mcp_obj.tool = tool


# Resolved once, at import — the profile is a property of the server process.
ACTIVE: Selection = resolve()


def report(mcp_obj, selection: Selection | None = None) -> dict:
    """The ``server_info["tool_profile"]`` block: what is being served, and how
    to ask for something else."""
    sel = ACTIVE if selection is None else selection
    available = list(sel.available)
    if not available:  # `all`: the map was never read; look now, but never fail
        try:
            available = profile_names(load_map())
        except ToolProfileError:
            available = [ALL]
    return {
        "name": sel.name,
        "tool_count": len(mcp_obj._tool_manager.list_tools()),
        "withheld": len(sel.withheld),
        "groups": list(sel.groups) or None,
        "available": available,
        "env": ENV,
        **({"extra_tools": list(sel.extra)} if sel.extra else {}),
    }
