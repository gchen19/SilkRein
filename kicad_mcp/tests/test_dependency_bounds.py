"""Issue SR-650 — dependency bounds that the import graph actually relies on.

When `mcp` resolved to 2.0.0 on one CI runner, the only signal was eight
opaque collection errors in unrelated test files (everything that imports
`kicad_mcp.server`), on a runner-dependent basis — so the same commit was green
on one box and red on another, and the natural reading was "the PR broke it".

These tests name the constraint directly, so the next time a resolve drifts the
failure says which dependency and why instead of making someone bisect an
innocent branch.
"""
from __future__ import annotations

import importlib.metadata as md
from pathlib import Path

import pytest
import tomllib

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"


def _requirements() -> list[str]:
    with PYPROJECT.open("rb") as fh:
        return tomllib.load(fh)["project"]["dependencies"]


def test_mcp_is_capped_below_2():
    """mcp 2.x removed FastMCP, which `mcp_app.py` is built on.

    Lifting this cap is a port to `MCPServer`, not a version bump — so the cap
    must not be relaxed by an unpinned resolve."""
    reqs = [r for r in _requirements() if r.replace(" ", "").startswith("mcp")]
    assert reqs, "mcp missing from pyproject dependencies"
    assert any("<2" in r for r in reqs), (
        f"mcp must stay capped below 2.0 (found {reqs!r}) — 2.x removed "
        "mcp.server.fastmcp; see issue SR-650")


def test_installed_mcp_still_provides_fastmcp():
    """The import the whole server hangs off. A bare `import mcp` succeeds on
    2.x, so checking the submodule is what actually discriminates."""
    version = md.version("mcp")
    major = int(version.split(".")[0])
    assert major < 2, (
        f"installed mcp is {version}; this venv needs <2 because 2.x removed "
        "FastMCP. Fix with: pip install 'mcp>=1.0.0,<2'  (issue SR-650)")
    pytest.importorskip("mcp.server.fastmcp")
    from mcp.server.fastmcp import FastMCP  # noqa: F401


def test_server_module_imports():
    """The end-to-end symptom SR-650 produced: eight collection errors, all from
    modules that import `kicad_mcp.server`."""
    import kicad_mcp.server as server
    assert hasattr(server, "mcp")
