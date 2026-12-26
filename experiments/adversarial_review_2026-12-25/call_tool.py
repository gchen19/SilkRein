"""Call SilkRein tools through the MCP boundary (validation, refusals, stamping) and print JSON.

usage:  call_tool.py TOOL key=value ...      one call; a value is JSON, else a string
        call_tool.py TOOL '{"key": ...}'     the same, arguments as one object
        call_tool.py -s TOOL                 description and schema
        call_tool.py -b calls.jsonl          one {"id", "tool", "args"} per line, in one process

Run it with the checkout's own Python: kicad_mcp/.venv/bin/python
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kicad_mcp"))
import kicad_mcp  # noqa: E402,F401
from silkrein.server import server  # noqa: E402,F401
from silkrein.server.mcp_app import mcp  # noqa: E402


def value(raw):
    try:
        return json.loads(raw)
    except ValueError:
        return raw


async def call(name, args):
    try:
        r = await mcp.call_tool(name, args)
    except Exception as e:  # noqa: BLE001 - a refusal is a result here
        return {"_TOOL_ERROR": type(e).__name__, "text": str(e)[:3000]}
    text = "".join(getattr(x, "text", "") for x in (r[0] if isinstance(r, tuple) else r))
    try:
        return json.loads(text)
    except ValueError:
        return text


def main(a):
    if a[0] == "-s":
        t = mcp._tool_manager.get_tool(a[1])
        print(t.description, json.dumps(t.parameters, indent=1), sep="\n")
    elif a[0] == "-b":
        for line in filter(str.strip, Path(a[1]).read_text().splitlines()):
            j = json.loads(line)
            t0 = time.time()
            out = asyncio.run(call(j["tool"], j.get("args", {})))
            print(json.dumps({"id": j.get("id"), "tool": j["tool"], "s": round(time.time() - t0, 2), "result": out},
                             default=str), flush=True)
    else:
        args = json.loads(a[1]) if a[1:] and a[1].lstrip().startswith("{") else {
            k: value(v) for k, v in (x.split("=", 1) for x in a[1:])}
        print(json.dumps(asyncio.run(call(a[0], args)), indent=1, default=str))


main(sys.argv[1:])
