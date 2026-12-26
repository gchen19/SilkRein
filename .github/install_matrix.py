#!/usr/bin/env python3
"""Install matrix: the built packages on every Python and dependency set we claim (#903).

Builds the ``packages/*`` wheels once. For each row it installs them into an empty venv,
checks the dependency set, starts the ``silkrein`` command from outside the checkout and
compares the tools it serves with ``tool_surface.json``. The rows:

  * every supported Python, with the newest dependencies: what ``pip install`` gives;
  * the oldest Python with the oldest versions the packages declare. A minimum that is
    too low shows here and nowhere else (``mcp>=1.0.0`` did not start);
  * the optional extras together, but for ``solids`` (a large download).

    python .github/install_matrix.py                 # every row, side by side
    python .github/install_matrix.py --only lowest   # the rows whose name has this in it

``check_standalone_install.py`` is the one-row check of every pull request. Needs ``uv``
and the network; uv fetches a Python that is missing.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tool_surface

REPO = Path(__file__).resolve().parents[1]
EXTRAS = "ipc,extract,gerber,lcsc,plot"


class Row(NamedTuple):
    name: str
    python: str
    resolution: str = "highest"
    extras: str = ""


ROWS = (Row("3.11 newest", "3.11"), Row("3.12 newest", "3.12"), Row("3.13 newest", "3.13"),
        Row("3.14 newest", "3.14"), Row("3.11 lowest", "3.11", "lowest"),
        Row("3.12 extras", "3.12", extras=EXTRAS))

# Runs inside the new venv, with the `mcp` client the bundle itself depends on.
CLIENT = """
import asyncio, importlib.metadata as md, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    async with stdio_client(StdioServerParameters(command=sys.argv[1])) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            info = await s.call_tool("server_info", {})
    print(json.dumps({"schemas": {t.name: t.inputSchema for t in tools},
                      "info_failed": bool(info.isError),
                      "versions": {n: md.version(n) for n in ("mcp", "pydantic", "numpy")}}))

asyncio.run(asyncio.wait_for(main(), 180))
"""


def run(*cmd: str | Path, cwd: Path, env: dict | None = None) -> str:
    proc = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, text=True,
                          capture_output=True, check=False, timeout=900)
    if proc.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd[:3]))} failed:\n"
                           + (proc.stderr or proc.stdout).strip()[-1500:])
    return proc.stdout


def build(out: Path) -> list[Path]:
    packages = sorted(p.parent for p in REPO.glob("packages/*/pyproject.toml"))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda p: run("uv", "build", "-q", "--wheel", "--out-dir", out, p, cwd=REPO),
                      packages))
    wheels = sorted(out.glob("*.whl"))
    if len(wheels) != len(packages):
        raise SystemExit(f"{len(packages)} packages, {len(wheels)} wheels")
    return wheels


def check(row: Row, wheels: list[Path], tmp: Path, want: tool_surface.Surface) -> list[str]:
    """What is wrong with this row; empty when it installs, starts and serves ``want``."""
    venv = tmp / row.name.replace(" ", "_")
    bindir = venv / ("Scripts" if os.name == "nt" else "bin")
    what: list[str | Path] = list(wheels)
    if row.extras:
        bundle = next(w for w in wheels if w.name.startswith("silkrein-"))
        what = [w for w in wheels if w != bundle] + [f"silkrein[{row.extras}] @ {bundle.as_uri()}"]
    try:
        run("uv", "venv", "-q", "--python", row.python, venv, cwd=tmp)
        # Wheels only: the oldest numpy must not be compiled here.
        run("uv", "pip", "install", "-q", "--only-binary", ":all:", "--resolution",
            row.resolution, "--python", bindir / "python", *what, cwd=tmp)
        run("uv", "pip", "check", "-q", "--python", bindir / "python", cwd=tmp)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PYTHON", "KICAD_MCP_", "SILKREIN_", "VIRTUAL_ENV"))}
        # First, because a client waits for a server that died, and does not say why it did.
        run(bindir / "python", "-I", "-c", "import silkrein.server.server", cwd=tmp, env=env)
        got = json.loads(run(bindir / "python", "-I", "-c", CLIENT, bindir / "silkrein",
                             cwd=tmp, env=env).splitlines()[-1])
    except (RuntimeError, subprocess.TimeoutExpired, StopIteration) as exc:
        return [str(exc)]
    print(f"  {row.name}: " + ", ".join(f"{k} {v}" for k, v in got["versions"].items()))
    problems = [c.text for c in tool_surface.compare(want, tool_surface.surface(got["schemas"]))]
    return problems + (["server_info returned an error"] if got["info_failed"] else [])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default="", help="run the rows whose name contains this")
    rows = [r for r in ROWS if ap.parse_args(argv).only in r.name]
    if not rows:
        ap.error("no such row; there are: " + ", ".join(r.name for r in ROWS))
    want = json.loads((REPO / tool_surface.SNAPSHOT).read_text(encoding="utf-8"))["tools"]
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="silkrein_matrix_") as td:
        tmp = Path(td)
        wheels = build(tmp / "wheels")
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda r: check(r, wheels, tmp, want), rows))
    for row, problems in zip(rows, results, strict=True):
        print(f"{'FAIL' if problems else 'ok  '} {row.name}")
        for p in problems[:20]:
            print("      " + p.replace("\n", "\n      "))
    failed = sum(map(bool, results))
    print(f"install_matrix: {len(rows) - failed} of {len(rows)} rows pass "
          f"({time.monotonic() - t0:.0f} s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
