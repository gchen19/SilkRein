"""#402 — the MCP ``instructions`` sent at ``initialize``: short, and never naming a
tool the active profile does not serve."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from itertools import combinations
from pathlib import Path

import pytest
from silkrein.server import instructions as ins

from kicad_mcp import tool_profiles as tp

PKG_ROOT = Path(__file__).resolve().parents[1]
MAP = tp.load_map()
PROFILES = list(MAP["profiles"])
ALL_TEXT = "\n".join(line for heading, lines in ins.SECTIONS for line in (heading, *lines))


def _registered() -> set[str]:
    from kicad_mcp.server import mcp
    return {t.name for t in asyncio.run(mcp.list_tools())}


def test_the_client_gets_them_and_every_named_tool_exists():
    from kicad_mcp.server import mcp
    sent = mcp._mcp_server.create_initialization_options().instructions
    names = _registered()
    assert sent == mcp.instructions == ins.render(names)
    # nothing was dropped under the default profile: a renamed tool shows up here
    assert ins.tools_named(ALL_TEXT) <= names
    assert ins.tools_named(sent) == ins.tools_named(ALL_TEXT)
    assert len(sent.split()) <= ins.MAX_WORDS


def test_they_say_the_loop_and_what_to_do_with_a_remaining_defect():
    sent = ins.render(_registered())
    order = [sent.index(f"`{t}`") for t in ("build_project", "verify", "render_schematic",
                                           "autoroute", "export_fab_package")]
    assert order == sorted(order)
    assert "look at it" in sent and "LETHAL or HARD" in sent and "say plainly" in sent
    assert "not a pass" in sent


def test_a_review_is_the_first_thing_they_say():
    """The review call leads, wherever it is served, before the order of work."""
    for profile in [None, *PROFILES]:
        served = _registered() if profile is None else tp.tools_of((profile,), MAP)[1]
        first = ins._TOOL.search(ins.render(served))
        if "design_review" in served:
            assert first.group(1) == "design_review", profile
        else:
            assert "To review" not in ins.render(served), profile


@pytest.mark.parametrize("profiles", [
    c for n in (1, 2) for c in combinations(PROFILES, n)], ids="+".join)
def test_a_profile_is_told_only_about_tools_it_serves(profiles):
    served = tp.tools_of(profiles, MAP)[1]
    sent = ins.render(served)
    assert ins.tools_named(sent) <= served
    assert "`server_info`" in sent
    assert all(not block.endswith(":") for block in sent.split("\n\n"))  # no bare heading
    if "verify" in served:
        assert "`verify` runs ERC and DRC" in sent and "say plainly" in sent


def test_a_server_started_with_a_profile_sends_that_profiles_text():
    probe = ("import json, sys; from kicad_mcp.server import mcp; "
             "json.dump([mcp.instructions, [t.name for t in mcp._tool_manager.list_tools()]],"
             " sys.stdout)")
    env = {**os.environ, "PYTHONPATH": str(PKG_ROOT), "KICAD_MCP_STALENESS": "0", tp.ENV: "fab"}
    done = subprocess.run([sys.executable, "-c", probe], env=env, cwd=PKG_ROOT,
                          capture_output=True, text=True, check=True)
    sent, names = json.loads(done.stdout)
    assert ins.tools_named(sent) <= set(names)
    assert "export_fab_package" in sent and "build_project" not in sent
