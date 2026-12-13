"""Issue SR-2185 — the agent-facing antenna workflow doc exists and does not
rot: every MCP tool it names is a registered tool, and the skill points at
it."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DOC = REPO / "kicad_mcp" / "docs" / "antenna_workflow.md"
SKILL = REPO / ".claude" / "skills" / "antenna-design" / "SKILL.md"

#: (every name the doc backticks with these prefixes must be a live tool)


def _live_tool_names() -> set[str]:
    from kicad_mcp.server import mcp
    return {t.name for t in asyncio.run(mcp.list_tools())}


def test_every_tool_the_doc_names_is_registered():
    text = DOC.read_text()
    prefixes = r"(?:openems_|find_|generate_|export_fab|render_pcb|suggest_)"
    named = set(re.findall(r"`(" + prefixes + r"[a-z0-9_]+)", text))
    assert {"openems_synthesize_ifa", "openems_antenna_gate", "openems_status",
            "openems_antenna_setup_check", "find_antennas",
            "generate_antenna_keepout", "export_fab_package",
            "openems_chip_antenna_check"} <= named
    live = _live_tool_names()
    missing = sorted(n for n in named if n not in live)
    assert not missing, f"the doc names tools that are not registered: {missing}"


def test_the_doc_covers_the_five_sections_the_issue_asked_for():
    text = DOC.read_text()
    for heading in ("Decide the structure", "The loop", "Reading the result",
                    "Sharp edges", "Box etiquette"):
        assert heading in text, heading
    # the two facts the eval had to discover by trial
    assert "off by default" in text and "tune_tap=True" in text
    assert "/tmp/silkroute-openems.lock" in text and "13:00Z" in text


def test_the_skill_points_at_the_doc():
    text = SKILL.read_text()
    assert text.startswith("---\nname: antenna-design\n")
    assert "kicad_mcp/docs/antenna_workflow.md" in text
