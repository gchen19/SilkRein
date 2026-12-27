"""Record a live session against the kicad_mcp server over MCP stdio.

Each ``call()`` is a real ``tools/call`` on a freshly spawned
``python -m kicad_mcp.server``; the request, the full JSON result and the
wall time are appended to ``<out>/transcript.jsonl``, with the scratch, checkout
and home paths written as ``<work>`` / ``<repo>`` / ``<home>``. ``render_demo.py``
turns that transcript into the README GIF/MP4. ``files=`` names result keys that
hold the path of a JSON file the server wrote (an antenna gate's swept Z(f), say), a
nested one with a dot (``files.json``);
its content goes into the record verbatim under ``files``. Nothing in a transcript is edited
by hand.
"""
from __future__ import annotations

import json
import os
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import get_default_environment, stdio_client

if TYPE_CHECKING:
    from typing import Self


def _at(payload: dict, key: str) -> str | None:
    """The value at a dotted key: ``files.json`` is ``payload["files"]["json"]``."""
    value: object = payload
    for part in key.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value if isinstance(value, str) else None


class Recorder:
    def __init__(self, out_dir: Path, work_dir: Path, python: str = sys.executable) -> None:
        self.out = Path(out_dir)
        self.work = Path(work_dir)
        self.out.mkdir(parents=True, exist_ok=True)
        self.log = self.out / "transcript.jsonl"
        self.log.write_text("")
        self.python = python
        self.n = 0
        self._stack = AsyncExitStack()

    async def __aenter__(self) -> Self:
        # cwd: from the repo root the top-level kicad_mcp/ folder would shadow the package.
        # env: the client drops all but a few variables, so a FREEROUTING_JAR set here never
        # reached the server and another Freerouting routed the board. PYTHONPATH: in a
        # worktree the venv can point at another checkout, whose code was then recorded.
        # Supplier keys stored on this machine stay out too: a transcript is published, and
        # the suppliers' terms do not let their data go with it. The folder does not exist.
        router = {k: v for k, v in os.environ.items() if k.startswith("FREEROUTING_")}
        tree = {"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "kicad_mcp"),
                "SILKREIN_CREDENTIALS_DIR": str(self.work / "no_credentials")}
        params = StdioServerParameters(command=self.python, args=["-m", "kicad_mcp.server"],
                                       cwd=str(self.work), env=get_default_environment() | router | tree)
        r, w = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(r, w))
        await self.session.initialize()
        return self

    def scrub(self, text: str) -> str:
        """Replace this machine's absolute paths with stable placeholders."""
        repo = str(Path(__file__).resolve().parents[2])
        return text.replace(str(self.work), "<work>").replace(repo, "<repo>").replace(
            str(Path.home()), "<home>")

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    async def call(self, tool: str, args: dict, *, images: list[str] | None = None,
                   files: tuple[str, ...] = (), note: str = "") -> dict:
        self.n += 1
        t0 = time.monotonic()
        res = await self.session.call_tool(tool, args)
        dt = time.monotonic() - t0
        text = "".join(getattr(c, "text", "") for c in res.content)
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {"text": text}
        if res.structuredContent and not isinstance(payload, dict):
            payload = res.structuredContent
        if isinstance(payload, dict) and set(payload) == {"result"}:
            payload = payload["result"]
        rec = {"n": self.n, "tool": tool, "args": args, "is_error": bool(res.isError),
               "result": payload, "images": images or [], "elapsed_s": round(dt, 2),
               "note": note}
        if files:
            rec["files"] = {k: json.loads(Path(path).read_text())
                            for k in files if (path := _at(payload, k))}
        with self.log.open("a") as fh:
            fh.write(self.scrub(json.dumps(rec, default=str)) + "\n")
        flag = "ERR" if res.isError else "ok "
        print(f"[{self.n:02d}] {flag} {tool:<26} {dt:6.1f}s", flush=True)
        return payload
