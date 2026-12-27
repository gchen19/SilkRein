#!/usr/bin/env python3
"""Build the desktop extension and the MCP Registry entry of a release (#950).

    python .github/build_mcpb.py --out extension             # silkrein-X.Y.Z.mcpb, server.json
    python .github/build_mcpb.py --out extension --validate  # and ask the official validator

The bundle is ``mcpb/`` and nothing else: it pins the PyPI release, so it can be installed
once that release is there. The same files give the same bytes on every machine. The
``server.json`` written beside it is the one at the repo root plus the bundle's address
and checksum, which a client compares before it installs.

Fails when the version in ``mcpb/manifest.json``, ``mcpb/pyproject.toml``, its pin or
``server.json`` is not the release version, or the package's README lacks the line by
which the registry knows whose package it is. ``--validate`` needs Node.js (``npx``).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FILES = ("manifest.json", "pyproject.toml", "icon.png", "src/server.py")
DOWNLOAD = "https://github.com/gchen19/SilkRein/releases/download"
VALIDATOR = "@anthropic-ai/mcpb@2.1.2"


def release_version(repo: Path = REPO) -> str:
    text = (repo / "packages/silkrein/pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]["version"]


def problems(repo: Path = REPO) -> list[str]:
    """What would make the bundle or the registry entry name another release."""
    version = release_version(repo)
    manifest = json.loads((repo / "mcpb/manifest.json").read_text(encoding="utf-8"))
    project = tomllib.loads((repo / "mcpb/pyproject.toml").read_text(encoding="utf-8"))["project"]
    server = json.loads((repo / "server.json").read_text(encoding="utf-8"))
    pins = [d.partition("==")[2] for d in project["dependencies"] if d.startswith("silkrein")]
    found = {"mcpb/manifest.json": [manifest["version"]],
             "mcpb/pyproject.toml, version": [project["version"]],
             "mcpb/pyproject.toml, the silkrein pin": pins,
             "server.json": [server["version"]],
             "server.json, packages": [p["version"] for p in server["packages"]]}
    out = [f"{where} says {got}, the release is {version}"
           for where, got in found.items() if got != [version]]
    readme = (repo / "packages/silkrein/README.md").read_text(encoding="utf-8")
    line = f"<!-- mcp-name: {server['name']} -->"
    if line not in readme:
        out.append(f"packages/silkrein/README.md lacks {line}")
    return out


def pack(out: Path, repo: Path = REPO) -> Path:
    """Write the bundle: a zip with fixed times and modes."""
    target = out / f"silkrein-{release_version(repo)}.mcpb"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o644 << 16
            z.writestr(info, (repo / "mcpb" / name).read_bytes())
    return target


def registry_entry(bundle: Path, repo: Path = REPO) -> dict:
    """``server.json`` with the bundle as a second way to install."""
    entry = json.loads((repo / "server.json").read_text(encoding="utf-8"))
    entry["packages"].append({
        "registryType": "mcpb",
        "identifier": f"{DOWNLOAD}/v{entry['version']}/{bundle.name}",
        "fileSha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "transport": {"type": "stdio"},
    })
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--validate", action="store_true")
    a = ap.parse_args(argv)
    wrong = problems()
    for p in wrong:
        print(f"build_mcpb: {p}", file=sys.stderr)
    if wrong:
        return 1
    if a.validate:
        subprocess.run(["npx", "--yes", VALIDATOR, "validate", str(REPO / "mcpb/manifest.json")],
                       check=True, timeout=300)
    a.out.mkdir(parents=True, exist_ok=True)
    bundle = pack(a.out)
    entry = registry_entry(bundle)
    (a.out / "server.json").write_text(json.dumps(entry, indent=2, ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    print(f"build_mcpb: {bundle} ({bundle.stat().st_size} bytes), "
          f"sha256 {entry['packages'][-1]['fileSha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
