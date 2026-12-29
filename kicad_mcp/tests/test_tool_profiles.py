"""Tool-surface profiles (SR-2584): ``KICAD_MCP_TOOL_PROFILE`` at server start.

Four things are pinned here:

* **the default is today's surface** — with the variable unset, every
  registration in the source reaches the server, the filter is not installed,
  and the map is never read (a missing map cannot change the default);
* **every tool belongs to a profile** — derived from ``evals/tool_groups.json``,
  so a new tool passes once it has a group entry, and a new GROUP fails until a
  profile takes it;
* **a profile serves exactly its groups** — asked of a real server, one fresh
  interpreter per profile, through ``mcp.list_tools()``;
* **a profile that cannot be served stops the server** rather than serving
  everything or nothing.

A profile is fixed at import, so the per-profile tests run a subprocess each
(~2 s); ``scripts/tool_profile_sizes.py`` owns that probe and the size table.
"""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
from functools import cache
from pathlib import Path

import pytest

from kicad_mcp import tool_profiles as tp
from tests.util.product_tree import product_files

PKG_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PKG_ROOT.parent
MAP_FILE = REPO_ROOT / "evals" / "tool_groups.json"
MAP = json.loads(MAP_FILE.read_text())
PROFILES = list(MAP["profiles"])

_spec = importlib.util.spec_from_file_location(
    "tool_profile_sizes", PKG_ROOT / "scripts" / "tool_profile_sizes.py")
sizes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sizes)


@cache
def _served(profile, map_path=None):
    """Tool surface of a fresh server started with ``profile`` (None = unset)."""
    return sizes.surface(profile, {tp.MAP_ENV: map_path} if map_path else None)


def _live() -> list[str]:
    from kicad_mcp.server import mcp
    return [t.name for t in asyncio.run(mcp.list_tools())]


def _live_schemas() -> dict[str, dict]:
    """The in-process surface, keyed by name, in the probe's serialisation."""
    from kicad_mcp.server import mcp
    tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True)
             for t in asyncio.run(mcp.list_tools())]
    assert len({t["name"] for t in tools}) == len(tools)
    return {t["name"]: t for t in tools}


def _source_registrations() -> set[str]:
    """Every tool the source registers, read WITHOUT the server: each
    ``@mcp.tool(...)``-decorated function under ``tools/`` plus the openEMS
    ``_TOOLS`` tuple. This is "what registering flat means", independent of
    the profile code, so it can serve as the default's control."""
    names: set[str] = set()
    for path in product_files("tools", recursive=False).values():   # moved code too (SR-3087)
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                call = dec.func if isinstance(dec, ast.Call) else dec
                if (isinstance(call, ast.Attribute) and call.attr == "tool"
                        and isinstance(call.value, ast.Name) and call.value.id == "mcp"):
                    names.add(node.name)
    from kicad_mcp.openems import server as oe
    names |= {fn.__name__ for fn in oe._TOOLS}
    from silkrein.server.tools import antenna
    names |= {fn.__name__ for fn in antenna._TOOLS}
    return names


# --- the default is unchanged ------------------------------------------------
def test_default_registers_every_tool_in_the_source():
    """No env → no filter: the live surface IS the source's registrations."""
    assert tp.ACTIVE.allowed is None and tp.ACTIVE.name == "all"
    assert tp.ACTIVE.withheld == []
    live = _live()
    assert len(live) == len(set(live))
    source = _source_registrations()
    assert len(source) > 150, "the AST scan stopped finding registrations"
    assert set(live) == source, (sorted(source - set(live)), sorted(set(live) - source))


def test_unset_empty_and_all_serve_the_same_surface():
    """A fresh server with the variable unset, empty, or ``all`` serves the
    in-process surface — names AND schemas.

    Against THIS process the surface is compared keyed by name, not as a list
    (SR-2647): FastMCP lists tools in registration order, and in a test process
    that order is whichever tool module some earlier-collected test file
    imported first — ``tests/test_1794_stacked_default.py`` imports
    ``kicad_mcp.tools.authoring`` before anything imports ``kicad_mcp.server``,
    so under a whole-suite collection the list starts at ``build_pcb`` rather
    than ``analyze_power_tree``. The order a CLIENT sees is a fresh server's,
    and that is pinned between fresh servers (below, and in
    ``test_a_fresh_servers_tool_order_is_the_same_on_every_launch``).
    """
    unset = _served(None)
    live = _live_schemas()
    fresh = {t["name"]: t for t in unset["tools"]}
    assert len(fresh) == len(unset["tools"]), "a fresh server lists a tool twice"
    assert set(fresh) == set(live), (
        sorted(set(live) - set(fresh)), sorted(set(fresh) - set(live)))
    assert fresh == live, sorted(n for n in fresh if fresh[n] != live[n])
    assert unset["tool_profile"]["name"] == "all"
    assert unset["tool_profile"]["tool_count"] == len(live)
    assert unset["tool_profile"]["withheld"] == 0
    for spelling in ("", "all", " all , fab "):
        # ordered: same tools, same schemas, same ORDER as the unset server
        assert _served(spelling)["tools"] == unset["tools"], spelling


def test_a_fresh_servers_tool_order_is_the_same_on_every_launch():
    """The order half of "the default tool list is identical to today's".

    Two separate launches of the unset server (``_served`` is cached, so the
    second goes to the probe directly) list the same tools in the same order,
    and that order is ``server.py``'s import order — not this process's.
    """
    first = _served(None)
    second = sizes.surface(None)
    assert second["names"] == first["names"]
    assert second["tools"] == first["tools"]
    assert len(first["names"]) == len(set(first["names"])) > 150


def test_default_never_reads_the_map():
    """`all` with the map pointed at nothing still serves every tool: a broken
    map cannot take the deployed default down."""
    got = _served(None, "/nonexistent/tool_groups.json")
    assert got["names"] == _served(None)["names"]
    assert got["tool_profile"]["available"] == ["all"]


# --- every tool belongs to a profile -----------------------------------------
def test_every_registered_tool_belongs_to_a_profile():
    """A tool no profile serves is reachable only under ``all``.

    Derived from the group map: a tool is in a profile when its group is in
    that profile's ``groups``. So a new tool passes as soon as it is added to
    a group that a profile already takes.
    """
    group_of = {t: g for g, body in MAP["groups"].items() for t in body["tools"]}
    in_profile = {g for p in MAP["profiles"].values() for g in p["groups"]}
    live = _live()
    ungrouped = sorted(t for t in live if t not in group_of)
    orphan_groups = sorted({group_of[t] for t in live if t in group_of} - in_profile)
    assert not ungrouped and not orphan_groups, (
        "\n" + (f"{len(ungrouped)} tool(s) are in no group, so in no profile — add "
                f"each to the group that describes it in evals/tool_groups.json:\n"
                + "".join(f'        "{t}",\n' for t in ungrouped) if ungrouped else "")
        + (f"group(s) {orphan_groups} are in no profile — add each to the "
           f'"groups" list of a profile under "profiles" in evals/tool_groups.json '
           f"(or add a new profile)." if orphan_groups else ""))


def test_profiles_are_unions_of_known_groups_and_can_report_themselves():
    assert PROFILES and "all" not in MAP["profiles"], "`all` is built in"
    for name, body in MAP["profiles"].items():
        assert body["label"] and body["groups"], name
        assert len(body["groups"]) == len(set(body["groups"])), name
        assert set(body["groups"]) <= set(MAP["groups"]), name
        _, tools = tp.tools_of((name,), MAP)
        assert "server_info" in tools, f"{name}: a profile must be able to say what it is"
    assert tp.profile_names(MAP) == ["all", *PROFILES]


# --- a profile serves exactly its groups (real server) ------------------------
@pytest.mark.parametrize("profile", PROFILES)
def test_profile_serves_exactly_its_groups(profile):
    named = MAP["profiles"][profile].get("tools", [])
    want = {t for g in MAP["profiles"][profile]["groups"]
            for t in MAP["groups"][g]["tools"]} | set(named)
    full = _served(None)
    got = _served(profile)
    assert set(got["names"]) == want & set(full["names"])
    assert 0 < len(got["names"]) < len(full["names"])
    # what IS served is served unchanged: same schema as under `all`
    by_name = {t["name"]: t for t in full["tools"]}
    assert all(t == by_name[t["name"]] for t in got["tools"])
    info = got["tool_profile"]
    assert info["name"] == profile
    assert info["tool_count"] == len(got["names"])
    assert info["withheld"] == len(full["names"]) - len(got["names"])
    assert info["groups"] == MAP["profiles"][profile]["groups"]
    assert info["available"] == ["all", *PROFILES]
    assert info.get("extra_tools", []) == named
    assert set(named) <= set(full["names"])
    assert got["bytes"] < full["bytes"]


def test_comma_separated_profiles_take_the_union():
    a, b = PROFILES[0], PROFILES[-1]
    got = _served(f"{a}, {b}")
    assert set(got["names"]) == set(_served(a)["names"]) | set(_served(b)["names"])
    assert got["tool_profile"]["name"] == f"{a},{b}"


# --- a profile that cannot be served stops the server -------------------------
def test_unknown_profile_refuses_to_start_and_names_the_choices():
    with pytest.raises(RuntimeError) as exc:
        sizes.surface("no_such_profile")
    msg = str(exc.value)
    assert "ToolProfileError" in msg and "no_such_profile" in msg
    assert all(p in msg for p in PROFILES)


def test_named_profile_without_a_map_refuses_to_start():
    with pytest.raises(RuntimeError) as exc:
        sizes.surface(PROFILES[0], {tp.MAP_ENV: "/nonexistent/tool_groups.json"})
    assert "cannot read tool group map" in str(exc.value)


def test_profile_naming_a_missing_group_is_refused():
    data = {"groups": {"a": {"tools": ["t"]}},
            "profiles": {"p": {"label": "p", "groups": ["a", "gone"]}}}
    with pytest.raises(tp.ToolProfileError, match="gone"):
        tp.tools_of(("p",), data)


def test_profile_naming_a_tool_no_group_has_is_refused():
    data = {"groups": {"a": {"tools": ["t", "u"]}},
            "profiles": {"p": {"label": "p", "groups": [], "tools": ["t", "gone"]},
                         "q": {"label": "q", "groups": [], "tools": ["u"]}}}
    assert tp.tools_of(("q",), data) == ((), frozenset({"u"}))
    with pytest.raises(tp.ToolProfileError, match="gone"):
        tp.tools_of(("p",), data)


def test_no_checkout_and_no_env_says_how_to_fix_it(monkeypatch):
    monkeypatch.setattr(tp, "CHECKOUT_MAP", Path("/nonexistent/evals/tool_groups.json"))
    monkeypatch.setattr(tp, "PACKAGED_MAP", Path("/nonexistent/tool_groups.json"))
    assert tp.find_map({}) is None
    assert tp.resolve({}).allowed is None            # `all` is unaffected
    with pytest.raises(tp.ToolProfileError, match=tp.MAP_ENV):
        tp.resolve({tp.ENV: "fab"})


# --- the pieces ---------------------------------------------------------------
@pytest.mark.parametrize("raw,want", [
    (None, ("all",)), ("", ("all",)), ("  ", ("all",)), ("all", ("all",)),
    ("fab", ("fab",)), (" fab ,rf,fab", ("fab", "rf")), ("fab,all", ("all",)),
])
def test_parse_request(raw, want):
    assert tp.parse_request(raw) == want


def test_the_map_the_server_reads_is_the_one_evals_reads():
    """One file: the server's lookup and ``evals/report.py`` resolve the same path."""
    assert tp.CHECKOUT_MAP == MAP_FILE
    assert tp.find_map({}) == MAP_FILE
    assert tp.find_map({tp.MAP_ENV: "/x/y.json"}) == Path("/x/y.json")


def test_install_filters_at_registration_and_still_returns_the_function():
    from mcp.server.fastmcp import FastMCP
    m = FastMCP("probe")
    sel = tp.Selection(profiles=("p",), groups=("g",), allowed=frozenset({"keep", "renamed"}))
    tp.install(m, sel)

    @m.tool()
    def keep() -> int:
        return 1

    @m.tool()
    def drop() -> int:
        return 2

    @m.tool(name="renamed")
    def original_name() -> int:
        return 3

    assert sorted(t.name for t in asyncio.run(m.list_tools())) == ["keep", "renamed"]
    assert sel.withheld == ["drop"]
    assert (keep(), drop(), original_name()) == (1, 2, 3)   # callables untouched
    rep = tp.report(m, sel)
    assert (rep["name"], rep["tool_count"], rep["withheld"]) == ("p", 2, 1)


def test_install_is_a_no_op_for_all():
    from mcp.server.fastmcp import FastMCP
    m = FastMCP("probe")
    before = m.tool
    tp.install(m, tp.Selection())
    assert m.tool == before


def test_server_info_reports_the_profile_through_the_mcp_seam():
    from kicad_mcp.server import mcp
    res = asyncio.run(mcp.call_tool("server_info", {}))
    blocks = res[0] if isinstance(res, tuple) else res
    info = json.loads(blocks[0].text)["tool_profile"]
    assert info == {"name": "all", "tool_count": len(_live()), "withheld": 0,
                    "groups": None, "available": ["all", *PROFILES],
                    "env": "KICAD_MCP_TOOL_PROFILE"}
