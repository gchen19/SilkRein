#!/usr/bin/env python3
"""Measure the tool-schema size of every tool profile (SR-2584).

Each profile is measured on a REAL server: a fresh interpreter imports
``kicad_mcp.server`` with ``KICAD_MCP_TOOL_PROFILE`` set and serialises
``mcp.list_tools()`` — the ``tools/list`` payload a client receives. A profile
is fixed at import, so one process per profile is the only honest way.

``bytes`` is the compact-JSON size of that payload (name + description +
inputSchema, plus outputSchema where the SDK emits one). ``~tokens`` is
``bytes / 4`` — a rule of thumb for English + JSON, not a tokenizer count.

Description length depends on the installed ``mcp`` version (some dedent
docstrings, some do not), so the version is printed with the table: numbers
from two different versions are not comparable.

    .venv/bin/python scripts/tool_profile_sizes.py             # markdown table
    .venv/bin/python scripts/tool_profile_sizes.py --json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parents[1]          # <repo>/kicad_mcp
ENV = "KICAD_MCP_TOOL_PROFILE"

_PROBE = r"""
import asyncio, json, sys
from importlib.metadata import version
import kicad_mcp
from kicad_mcp.server import mcp
from kicad_mcp.tools.core import server_info
tools = [t.model_dump(mode="json", by_alias=True, exclude_none=True)
         for t in asyncio.run(mcp.list_tools())]
json.dump({"package": kicad_mcp.__path__[0], "mcp_version": version("mcp"),
           "tools": tools, "tool_profile": server_info()["tool_profile"]},
          sys.stdout)
"""


def surface(profile: str | None, extra_env: dict | None = None) -> dict:
    """The tool surface a server started with ``profile`` registers.

    ``profile=None`` leaves the variable unset (the deployed default). Returns
    ``{package, mcp_version, tools, tool_profile, names, bytes}``; raises
    ``RuntimeError`` carrying stderr when the server refuses to start.
    """
    env = {k: v for k, v in os.environ.items() if k != ENV}
    env["PYTHONPATH"] = str(PKG_ROOT)       # beat any editable install (worktrees)
    env["KICAD_MCP_STALENESS"] = "0"
    if profile is not None:
        env[ENV] = profile
    env.update(extra_env or {})
    proc = subprocess.run([sys.executable, "-c", _PROBE], env=env, cwd=PKG_ROOT,
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    out = json.loads(proc.stdout)
    assert out["package"].startswith(str(PKG_ROOT)), out["package"]
    out["names"] = [t["name"] for t in out["tools"]]
    out["bytes"] = len(json.dumps(out["tools"], separators=(",", ":"),
                                  ensure_ascii=False).encode())
    return out


def measure(profiles: list[str] | None = None) -> list[dict]:
    if profiles is None:
        sys.path.insert(0, str(PKG_ROOT))
        from kicad_mcp import tool_profiles
        profiles = tool_profiles.profile_names(tool_profiles.load_map())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(surface, profiles))
    total = next((r["bytes"] for p, r in zip(profiles, results) if p == "all"), None)
    return [{"profile": p, "tools": len(r["names"]), "bytes": r["bytes"],
             "approx_tokens": round(r["bytes"] / 4),
             "share_of_all": round(r["bytes"] / total, 3) if total else None,
             "groups": r["tool_profile"]["groups"],
             "named_tools": len(r["tool_profile"].get("extra_tools", ())), "mcp_version": r["mcp_version"]}
            for p, r in zip(profiles, results)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("profiles", nargs="*", help="default: all + every profile in the map")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    rows = measure(a.profiles or None)
    if a.json:
        print(json.dumps(rows, indent=2))
        return 0
    print(f"mcp {rows[0]['mcp_version']}; bytes = compact JSON of tools/list; "
          f"~tokens = bytes/4\n")
    print("| profile | tools | schema bytes | ~tokens | of `all` | groups |")
    print("|---|---:|---:|---:|---:|---|")
    for r in rows:
        share = f"{r['share_of_all']:.0%}" if r["share_of_all"] is not None else "-"
        named = f" + {r['named_tools']} named tools" if r["named_tools"] else ""
        print(f"| `{r['profile']}` | {r['tools']} | {r['bytes']:,} | "
              f"{r['approx_tokens']:,} | {share} | "
              f"{', '.join(r['groups'] or ['(every group)'])}{named} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
