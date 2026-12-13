"""SR-1892 acceptance run — the three placement tools, as an agent in the `tools` arm calls them.

usage: placement_tools.py context  <spec.json>
       placement_tools.py check    <board.kicad_pcb> <spec.json>
       placement_tools.py channels <board.kicad_pcb>

Thin command-line front for the library functions behind the MCP tools
``describe_placement_context``, ``check_placement`` and
``report_placement_channels``; prints their result as JSON, unedited.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from kicad_mcp.authoring.pcb.placement_channels import report_placement_channels
from kicad_mcp.authoring.pcb.placement_check import check_placement
from kicad_mcp.authoring.pcb.placement_context import describe_placement_context

cmd, args = sys.argv[1], sys.argv[2:]
if cmd == "context":
    out = describe_placement_context(json.loads(Path(args[0]).read_text()))
elif cmd == "check":
    out = check_placement(args[0], spec=json.loads(Path(args[1]).read_text()))
elif cmd == "channels":
    out = report_placement_channels(args[0])
else:
    sys.exit(__doc__)
print(json.dumps(out, indent=1))
