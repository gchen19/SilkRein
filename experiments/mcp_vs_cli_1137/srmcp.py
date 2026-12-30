"""Call one tool of the SilkRein MCP server built from this checkout, over real MCP stdio.
usage: srmcp.py list [WORD] | srmcp.py describe TOOL | srmcp.py call TOOL ARGS.json|- [OUT.json]"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BIN = Path(sys.executable).with_name("silkrein")

async def main(a):
    p = StdioServerParameters(command=str(BIN), args=["serve"], env={**os.environ, "KICAD_MCP_STALENESS": "0"})
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        if a[0] == "instructions":
            print(init.instructions); return 0
        if a[0] in ("list", "describe"):
            tools = (await s.list_tools()).tools
            for t in tools:
                if a[0] == "list" and (len(a) < 2 or a[1].lower() in (t.name + (t.description or "")).lower()):
                    print(t.name, "-", (t.description or "").split("\n")[0][:140])
                if a[0] == "describe" and t.name == a[1]:
                    print(t.description, "\n", json.dumps(t.inputSchema))
            return 0
        args = json.loads(sys.stdin.read() if a[2] == "-" else Path(a[2]).read_text())
        res = await s.call_tool(a[1], args)
        txt = "\n".join(getattr(c, "text", "") for c in res.content)
        if len(a) > 3:
            Path(a[3]).write_text(txt); print("written", a[3], len(txt), "chars; isError", res.isError)
        else:
            print(txt)
        return 1 if res.isError else 0

sys.exit(asyncio.run(main(sys.argv[1:])))
