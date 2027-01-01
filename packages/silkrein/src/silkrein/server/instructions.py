"""The MCP ``instructions`` this server sends at ``initialize`` (#402).

A client that meets ~220 tools needs the order of work and which tool answers
which question; the tool list alone gives neither. The text is sent once per
session and paid for by every agent, so it stays short (``MAX_WORDS``).

A sentence that names a tool is sent only when every tool it names is registered, so
a narrower tool profile (SR-2584) never points at a tool its client cannot call.
``render`` reads the names from the backquotes in the line itself: there is no
second list to keep in step, so do not backquote anything that is not a tool.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

MAX_WORDS = 302

_TOOL = re.compile(r"`([a-z0-9_]+)`")

#: (heading, lines). A heading with no line left is dropped.
SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("SilkRein reviews, designs and manufactures KiCad boards.", ()),
    ("To review a board, before any script of your own:", (
        """Call `design_review` with the project folder: every check the files allow, with \
findings to confirm. A check it could not run has an unlock: the call and the figure it \
waits for: take that from the notes or datasheets, then call.""",
    )),
    ("Order of work. After any change, repeat from the check:", (
        """Build: `build_project` writes schematic and board from a JSON spec, often for \
minutes: `build_status` shows progress, `stop_build` keeps the best.""",
        "Over 25 parts: `check_sheets`, `compose_sheets`.",
        """Check: `verify` runs ERC and DRC and summarises start-up checks and schematic \
legibility. "not_assessed" is not a pass. A check's "assessment" says its verdict and how \
much it judged; "ok" may only mean it ran.""",
        """Look: `render_schematic`, open the image and look at it. ERC does not \
judge legibility. `render_pcb` for the board.""",
        "Route: `autoroute`, then `verify`.",
        "Release: `export_fab_package`.",
        """Firmware: `check_pinmux`, then `export_pin_map` with out_dir. After a pin change, \
export again.""",
        """Sign off: `design_review` (name each waiver), then `check_design_records`: rerun \
what is stale, and say why a record changed with `record_design_change`.""",
        """Finish: fix every error, start-up finding and LETHAL or HARD legibility defect \
`verify` reports, or say plainly which remain.""",
    )),
    ("Which tool answers what:", (
        """Where a legibility defect is: `score_schematic` with lens "eyeball"; repair it \
with `refine_region` or `move_symbol`.""",
        """What is in the schematic: `describe_schematic`. On the board: \
`board_summary`, `describe_net` (pcb_path).""",
        """Is the placement sound: `check_placement`. Why a route failed: `explain_route`; \
retry: `patch_route`.""",
        "Impedance: `analyze_impedance_tool`. Supply drop: `analyze_all_power_rails_tool`.",
        """Which part to use: `find_parts_all`, then `triage_parts` at your operating point, \
`compare_solutions`, `compare_parts`. A person decides; then \
`record_part_selection`.""",
        "Can the fab make it: `validate_against_fab`.",
        "A tool is missing: `server_info` names the active tool profile.",
    )),
)


def tools_named(text: str) -> set[str]:
    """Every tool ``text`` names (a backquoted name)."""
    return set(_TOOL.findall(text))


def _served(line: str, registered: frozenset[str]) -> str:
    """The sentences of ``line`` whose tools are all registered, or ``""`` when none
    of those names a tool."""
    kept = [s for s in re.split(r"(?<=\.) (?=[A-Z`])", line) if tools_named(s) <= registered]
    if not any(map(tools_named, kept)):
        return ""
    return " ".join(kept)


def render(registered: Iterable[str]) -> str:
    """The instructions for a server that registered these tools."""
    names = frozenset(registered)
    out = []
    for heading, lines in SECTIONS:
        kept = [got for got in (_served(line, names) for line in lines) if got]
        if lines and not kept:
            continue
        out.append("\n".join([heading, *(f"- {k}" for k in kept)]))
    return "\n\n".join(out)


def install(mcp_obj) -> str:
    """Set the instructions of ``mcp_obj`` from the tools it holds now. Call it after
    the last registration; FastMCP has no setter, so this writes the low-level
    server's attribute, which ``initialize`` reads when a client connects."""
    text = render(t.name for t in mcp_obj._tool_manager.list_tools())
    mcp_obj._mcp_server.instructions = text
    return text
