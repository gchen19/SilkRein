#!/usr/bin/env python3
"""Start a built desktop extension the way Claude Desktop does, and use it (#950).

    python .github/check_mcpb.py extension/silkrein-X.Y.Z.mcpb                    # from PyPI
    python .github/check_mcpb.py extension/silkrein-X.Y.Z.mcpb --find-links dist  # before that

Unpacks the bundle into an empty folder, fills in the manifest's command as the host does,
and starts it in ``/`` with a desktop app's short ``PATH``. Two starts: with the dialog
untouched, and with every tool set off but one, by a host that leaves empty settings as
``${user_config.x}``. Each must serve exactly the tools of its sets, work outside the
extension's own folder and answer ``server_info``. ``--kicad`` also has it draw a schematic, where KiCad is installed.

``--find-links`` takes the release's packages from a folder, for a check before they are
on PyPI. Needs ``uv`` and the network. About 30 s with a warm cache.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCHEMATIC = REPO / "kicad_mcp/examples/phase_4b_2/rc_filter.kicad_sch"

# Runs in the bundle's own environment, which has the `mcp` client.
CLIENT = """
import asyncio, json, re, sys, tempfile
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
job = json.loads(sys.argv[1])

async def main():
    server = StdioServerParameters(command=job["command"], args=job["args"], env=job["env"],
                                   cwd=job["cwd"])
    said = tempfile.TemporaryFile("w+")
    async with stdio_client(server, errlog=said) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = [t.name for t in (await s.list_tools()).tools]
        info = await s.call_tool("server_info", {})
        out = {"tools": tools, "info_failed": bool(info.isError),
               "info": json.loads(info.content[0].text)}
        if job["render"]:
            got = await s.call_tool("render_schematic", job["render"])
            out["render"] = json.loads(got.content[0].text)
    said.seek(0)
    folder = re.search("working folder (.*)", said.read())
    out["folder"] = folder and folder[1]
    print(json.dumps(out))

asyncio.run(asyncio.wait_for(main(), 170))
"""


def host_command(manifest: dict, folder: Path, chosen: dict, *, fill_empty: bool) -> dict:
    """The manifest's command with its placeholders replaced, as the host does it."""
    values = {f"user_config.{k}": v.get("default") for k, v in manifest["user_config"].items()}
    values |= {f"user_config.{k}": v for k, v in chosen.items()}
    values["__dirname"] = str(folder)

    def put(match: re.Match) -> str:
        value = values.get(match[1])
        if isinstance(value, bool):
            return str(value).lower()
        return match[0] if value is None or (value == "" and not fill_empty) else str(value)

    config = manifest["server"]["mcp_config"]
    return {"command": config["command"],
            "args": [re.sub(r"\$\{([^}]+)\}", put, a) for a in config["args"]],
            "env": {k: re.sub(r"\$\{([^}]+)\}", put, v) for k, v in config["env"].items()}}


def tools_of(profiles: list[str]) -> set[str]:
    data = json.loads((REPO / "evals/tool_groups.json").read_text(encoding="utf-8"))
    names: set[str] = set()
    for p in profiles:
        body = data["profiles"][p]
        names |= set(body.get("tools", ()))
        names |= {t for g in body["groups"] for t in data["groups"][g]["tools"]}
    return names


def start(folder: Path, manifest: dict, chosen: dict, *, fill_empty: bool, base: dict,
          render: dict | None = None) -> dict:
    job = host_command(manifest, folder, chosen, fill_empty=fill_empty)
    job["command"] = shutil.which("uv") or "uv"
    job["env"] = base | job["env"]
    job["cwd"], job["render"] = str(Path(folder.anchor)), render
    proc = subprocess.run(
        [job["command"], "run", "-q", "--directory", str(folder), "python", "-I", "-c", CLIENT,
         json.dumps(job)], env=base, capture_output=True, text=True, check=False, timeout=400)
    if proc.returncode:
        raise SystemExit(f"check_mcpb: the extension did not start\n{proc.stderr[-4000:]}")
    return json.loads(proc.stdout.splitlines()[-1])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--find-links", type=Path)
    ap.add_argument("--kicad", action="store_true")
    a = ap.parse_args(argv)
    wrong = []
    with tempfile.TemporaryDirectory(prefix="silkrein_mcpb_") as td:
        folder = Path(td).resolve() / "extension"
        with zipfile.ZipFile(a.bundle) as z:
            z.extractall(folder)
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        # Only what a desktop app hands on. SYSTEMROOT and the like: Windows needs them.
        keep = ("HOME", "USERPROFILE", "SYSTEMROOT", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA",
                "UV_CACHE_DIR", "PROGRAMFILES")
        base = {k: os.environ[k] for k in keep if k in os.environ}
        base["PATH"] = os.environ["PATH"] if os.name == "nt" else "/usr/bin:/bin:/usr/sbin:/sbin"
        if a.find_links:
            # The index may not have this version yet, or may have been asked before.
            base["UV_FIND_LINKS"] = str(a.find_links.resolve())
        subprocess.run([shutil.which("uv") or "uv", "sync", "-q", "--refresh", "--directory",
                        str(folder)], env=base, check=True, timeout=600)

        switches = [k for k in manifest["user_config"] if k.startswith("tools_")]
        on = [k.removeprefix("tools_") for k in switches if manifest["user_config"][k]["default"]]
        render = {"sch_path": str(SCHEMATIC), "out_png": str(folder / "sheet.png")}
        runs = {"untouched dialog": (on, {}, True, render if a.kicad else None),
                "one set": (["fab"], {k: k == "tools_fab" for k in switches}, False, None)}
        for name, (sets, chosen, fill, picture) in runs.items():
            got = start(folder, manifest, chosen, fill_empty=fill, base=base, render=picture)
            want, have = tools_of(sets), set(got["tools"])
            if want != have:
                wrong.append(f"{name}: tools missing {sorted(want - have)}, "
                             f"unexpected {sorted(have - want)}")
            if not got["folder"] or Path(got["folder"]).resolve().is_relative_to(folder):
                wrong.append(f"{name}: relative paths would land in {got['folder']}")
            if got["info_failed"]:
                wrong.append(f"{name}: server_info failed")
            release = got["info"].get("release", {}).get("release")
            if release != manifest["version"]:
                wrong.append(f"{name}: the server is {release}, the bundle {manifest['version']}")
            if picture and not got["render"].get("ok"):
                wrong.append(f"{name}: no picture of a schematic: {got['render']}")
            print(f"check_mcpb: {name}: {'+'.join(sets)}, {len(have)} tools, silkrein {release}, "
                  f"KiCad {got['info'].get('kicad_cli')}"
                  + (f", picture {got['render'].get('width_px')} px wide" if picture else ""))
    for w in wrong:
        print(f"check_mcpb: {w}", file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
