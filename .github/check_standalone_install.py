#!/usr/bin/env python3
"""The packages run without ``kicad_mcp/`` (#638): build, install, start, count tools.

    python .github/check_standalone_install.py                      # wheels it builds
    python .github/check_standalone_install.py dist/*.whl           # these files
    python .github/check_standalone_install.py silkrein==0.0.2      # from PyPI

Builds a wheel of every ``packages/*`` distribution, installs them into an empty
venv, starts the ``silkrein`` command from a directory outside the checkout, and
asks it for its tools over stdio, as an MCP client does. It fails when:

* the install needs something no package declares (the server does not start);
* ``kicad_mcp`` is importable there, so the check would prove nothing;
* the tools differ from ``evals/tool_groups.json``, the map CI already holds the
  live tool surface to;
* a second start, with a tool profile, does not serve that profile's tools: the package
  has to bring the map itself (#950).

Every other lane installs ``kicad_mcp``, whose own dependency list hides a missing
declaration. Needs ``uv`` and the network (or uv's cache). About 15 s.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Runs inside the new venv, with the `mcp` client the bundle itself depends on.
CLIENT = """
import asyncio, importlib.util, json, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    async with stdio_client(StdioServerParameters(command=sys.argv[1])) as (r, w):
        async with ClientSession(r, w) as s:
            hello = await s.initialize()
            tools = await s.list_tools()
            info = await s.call_tool("server_info", {})
    part = StdioServerParameters(command=sys.argv[1], env={"KICAD_MCP_TOOL_PROFILE": "design"})
    async with stdio_client(part) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            design = await s.list_tools()
    print(json.dumps({
        "design": sorted(t.name for t in design.tools),
        "name": hello.serverInfo.name,
        "tools": sorted(t.name for t in tools.tools),
        "info_failed": bool(info.isError),
        "legacy": importlib.util.find_spec("kicad_mcp") is not None}))

asyncio.run(asyncio.wait_for(main(), 120))
"""


def run(*cmd: str | Path, cwd: Path, env: dict | None = None) -> str:
    proc = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, text=True,
                          capture_output=True, check=False, timeout=600)
    if proc.returncode:
        sys.stderr.write(proc.stdout + proc.stderr)
        raise SystemExit(f"failed ({proc.returncode}): {' '.join(map(str, cmd[:4]))}")
    return proc.stdout


def expected_tools() -> set[str]:
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    return {t for g in groups.values() for t in g["tools"]}


def design_tools() -> set[str]:
    data = json.loads((REPO / "evals" / "tool_groups.json").read_text())
    profile = data["profiles"]["design"]
    return {t for g in profile["groups"] for t in data["groups"][g]["tools"]} | set(profile["tools"])


def build_wheels(wheels: Path) -> list[Path]:
    packages = sorted(p.parent for p in REPO.glob("packages/*/pyproject.toml"))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda p: run("uv", "build", "-q", "--wheel", "--out-dir", wheels, p,
                                    cwd=REPO), packages))
    built = sorted(wheels.glob("*.whl"))
    if len(built) != len(packages):
        raise SystemExit(f"{len(packages)} packages, {len(built)} wheels")
    return built


def main(given: list[str]) -> int:
    # Resolved here, because the install runs in another directory.
    what = [Path(a).resolve() if a.endswith(".whl") else a for a in given]
    with tempfile.TemporaryDirectory(prefix="silkrein_standalone_") as td:
        tmp = Path(td)
        venv = tmp / "venv"
        what = what or build_wheels(tmp / "wheels")
        run("uv", "venv", "-q", "--python", sys.executable, venv, cwd=tmp)
        bindir = venv / ("Scripts" if os.name == "nt" else "bin")
        run("uv", "pip", "install", "-q", "--refresh", "--python", bindir / "python", *what,
            cwd=tmp)
        # Nothing of the caller's may help: not its path, not its tool profile.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PYTHON", "KICAD_MCP_", "SILKREIN_", "VIRTUAL_ENV"))}
        got = json.loads(run(bindir / "python", "-I", "-c", CLIENT, bindir / "silkrein",
                             cwd=tmp, env=env).splitlines()[-1])
    problems = []
    if got["legacy"]:
        problems.append("kicad_mcp is importable in the clean venv")
    if got["name"] != "silkrein":
        problems.append(f"the server calls itself {got['name']!r}")
    if got["info_failed"]:
        problems.append("server_info returned an error")
    want, have = expected_tools(), set(got["tools"])
    if want != have:
        problems.append(f"tools missing: {sorted(want - have)}; not in the map: "
                        f"{sorted(have - want)}")
    if set(got["design"]) != design_tools():
        problems.append(f"the profile 'design' serves {len(got['design'])} tools, "
                        f"not its {len(design_tools())}")
    for p in problems:
        print(f"check_standalone_install: {p}", file=sys.stderr)
    if not problems:
        print(f"OK: {len(what)} given or built, no kicad_mcp, {len(have)} tools served")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
