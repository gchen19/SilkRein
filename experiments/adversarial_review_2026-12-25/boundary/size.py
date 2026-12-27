"""What the tool list costs. usage: size.py REPO     (KICAD_MCP_TOOL_PROFILE=review ... for one profile)"""
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1]).resolve() / "kicad_mcp"))
import kicad_mcp  # noqa: E402,F401
from silkrein.server import server  # noqa: E402,F401
from silkrein.server.mcp_app import mcp  # noqa: E402

tools = mcp._tool_manager.list_tools()
size = {t.name: len(json.dumps({"name": t.name, "description": t.description, "input_schema": t.parameters})) for t in tools}
total = sum(size.values())
print(f"profile {os.environ.get('KICAD_MCP_TOOL_PROFILE', 'all')}: {len(tools)} tools, {total} bytes, about {total // 4} tokens")
print("largest:", sorted(((n, k) for k, n in size.items()), reverse=True)[:5])
print("descriptions over 2048 characters:", sum(len(t.description) > 2048 for t in tools))
paths = Counter(k for t in tools for k in t.parameters.get("properties", {})
                if k in {"pcb", "pcb_path", "project_path", "project", "sch_path", "routed_pcb", "pcb_in", "spec_or_project"})
print("names for the input file:", dict(paths.most_common()))
