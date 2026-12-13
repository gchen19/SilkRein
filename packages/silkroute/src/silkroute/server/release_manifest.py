"""The release manifest ``server_info`` reports (SR-3086, epic SR-3084).

SilkRoute ships as one bundle (the ``silkroute`` distribution, whose version is
the one number an MCP client pins) over ``silkroute-*`` packages that each carry
their own version. ``packages/VERSIONING.md`` has the rule that ties them.

``manifest()`` answers "which versions is this server running?":

  * From a checkout (the deployment ``kicad_mcp/docs/mcp_deployment.md``
    recommends): the versions in ``<repo>/packages/*/pyproject.toml`` and
    ``<repo>/kicad_mcp/pyproject.toml``, which is the code that was loaded,
    whatever happens to be installed in the venv.
  * Otherwise (a wheel with no checkout beside it): ``importlib.metadata``.
    A package that is not installed reads ``None``.

Nothing here imports the packages, so it is safe at server start.
"""
from __future__ import annotations

import importlib.metadata
import re
from pathlib import Path

# <repo>/packages/silkroute/src/silkroute/server/release_manifest.py -> <repo>
REPO = Path(__file__).resolve().parents[5]
BUNDLE = "silkroute"
LEGACY = "kicad-mcp"

_PROJECT_TABLE = re.compile(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", re.MULTILINE | re.DOTALL)
_KEY = r'^{key}\s*=\s*"([^"]+)"'


def read_project(pyproject: Path) -> tuple[str, str] | None:
    """``(name, version)`` from a pyproject's ``[project]`` table, or None."""
    try:
        text = pyproject.read_text(encoding="utf-8")
    except OSError:
        return None
    table = _PROJECT_TABLE.search(text)
    if not table:
        return None
    body = table.group(1)
    name = re.search(_KEY.format(key="name"), body, re.MULTILINE)
    version = re.search(_KEY.format(key="version"), body, re.MULTILINE)
    if not (name and version):
        return None
    return name.group(1), version.group(1)


def _from_checkout(repo: Path) -> dict[str, str] | None:
    pkgs = repo / "packages"
    if not pkgs.is_dir():
        return None
    found = {}
    for pp in sorted(pkgs.glob("*/pyproject.toml")):
        nv = read_project(pp)
        if nv:
            found[nv[0]] = nv[1]
    legacy = read_project(repo / "kicad_mcp" / "pyproject.toml")
    if legacy:
        found[legacy[0]] = legacy[1]
    return found if BUNDLE in found else None


def _installed(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _from_installed() -> dict[str, str | None]:
    names = {BUNDLE, LEGACY}
    try:
        reqs = importlib.metadata.requires(BUNDLE) or []
    except importlib.metadata.PackageNotFoundError:
        reqs = []
    for r in reqs:
        m = re.match(r"\s*(silkroute-[A-Za-z0-9_.-]+)", r)
        if m:
            names.add(m.group(1))
    return {n: _installed(n) for n in sorted(names)}


def manifest(repo: Path | None = None) -> dict:
    """``{release, packages, legacy, source}`` for the running server."""
    versions = _from_checkout(REPO if repo is None else repo)
    source = "checkout"
    if versions is None:
        versions, source = _from_installed(), "installed"
    return {
        "release": versions.get(BUNDLE),
        "packages": {n: v for n, v in sorted(versions.items())
                     if n.startswith("silkroute-")},
        "legacy": {LEGACY: versions.get(LEGACY)},
        "source": source,
    }
