"""Call SilkRein's MCP tools directly on one board, with no model (stage 0, #643).

    python harness/call_tools.py <board dir> <calls.json> <out.json>

``calls.json`` is ``[{"tool": name, "args": {...}}, ...]``; paths in it are
relative to the board directory. The pinned server runs in the reviewers'
sandbox under the eval's tool profile. Every reply is kept whole.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sandbox import bwrap

CLIENT = r'''
import asyncio, json, time
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import os

async def main():
    calls = json.load(open("/home/user/calls.json"))
    env = {"KICAD_MCP_TOOL_PROFILE": "analysis,rf", **os.environ}
    p = StdioServerParameters(command="/opt/silkrein/venv/bin/python", args=["-m", "kicad_mcp.server"], env=env)
    out = []
    async with stdio_client(p) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            for c in calls:
                t0 = time.time()
                if c["tool"] not in names:
                    out.append({**c, "missing": True}); continue
                try:
                    res = await asyncio.wait_for(s.call_tool(c["tool"], c["args"]), c.get("timeout", 900))
                    text = "\n".join(getattr(b, "text", "<%s>" % b.type) for b in res.content)
                    out.append({**c, "is_error": bool(res.isError), "seconds": round(time.time() - t0, 1), "reply": text})
                except Exception as e:
                    out.append({**c, "is_error": True, "reply": f"{type(e).__name__}: {e}"})
                json.dump({"tools": sorted(names), "calls": out}, open("/home/user/out.json", "w"), indent=1)
    json.dump({"tools": sorted(names), "calls": out}, open("/home/user/out.json", "w"), indent=1)
asyncio.run(main())
'''


def call(board: Path, calls: list[dict], timeout: float = 3600, extra_ro: dict | None = None,
         env: dict | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="tools_") as tmp:
        home = Path(tmp)
        shutil.copytree(board, home / "board")
        (home / "calls.json").write_text(json.dumps(calls))
        (home / "client.py").write_text(CLIENT)
        r = subprocess.run([*bwrap(home, "silkrein", extra_ro=extra_ro, env=env), "/opt/silkrein/venv/bin/python",
                            "/home/user/client.py"], capture_output=True, text=True,
                           timeout=timeout, check=False)
        f = home / "out.json"
        if not f.is_file():
            raise SystemExit(f"infra: no reply file\n{r.stderr[-3000:]}")
        return json.loads(f.read_text())


if __name__ == "__main__":
    board, calls_file, out_file = map(Path, sys.argv[1:4])
    out_file.write_text(json.dumps(call(board, json.loads(calls_file.read_text())), indent=1))
