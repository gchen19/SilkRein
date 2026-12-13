"""Issue SR-240 — optional filesystem confinement via KICAD_MCP_WORKSPACE_ROOT.

Confinement is enforced centrally at the MCP boundary, so these drive the
tool manager (where args arrive as kwargs) rather than the module functions
directly.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from kicad_mcp import workspace
from kicad_mcp.workspace import confine, workspace_root
import kicad_mcp.server as server


# --- confine() unit behavior ----------------------------------------------

def test_confine_is_noop_when_unset(monkeypatch):
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    assert workspace_root() is None
    # passthrough: no resolution, exact Path of the input
    assert confine("/anywhere/at/all.kicad_pcb") == Path("/anywhere/at/all.kicad_pcb")


def test_confine_allows_inside_root(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    inside = tmp_path / "proj" / "board.kicad_pcb"
    assert confine(str(inside)) == inside.resolve()
    # a relative path resolves against the root, not cwd
    assert confine("proj/board.kicad_pcb") == (tmp_path / "proj/board.kicad_pcb").resolve()


def test_confine_rejects_absolute_escape(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    with pytest.raises(ValueError, match="escapes the configured workspace root"):
        confine("/etc/passwd")


def test_confine_rejects_traversal(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    with pytest.raises(ValueError, match="escapes"):
        confine("../../etc/passwd")


def test_confine_rejects_symlink_escape(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    outside = tmp_path.parent / "outside_target"
    outside.mkdir()
    link = tmp_path / "sneaky"
    link.symlink_to(outside)
    with pytest.raises(ValueError, match="escapes"):
        confine("sneaky/secret.kicad_pcb")


# --- enforcement at the MCP boundary --------------------------------------

def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def test_boundary_rejects_outside_path(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    res = _call("verify", {"project_path": "/etc/hosts"})
    assert res["ok"] is False
    assert res["error_type"] == "input"
    assert "escapes" in res["reason"]


def test_boundary_default_unset_is_unrestricted(monkeypatch, tmp_path):
    # With no root configured, an outside path is NOT a confinement error —
    # verify's own not-found handling (SR-237) applies instead. Proves the
    # guard is a pure no-op by default.
    monkeypatch.delenv(workspace.ENV_VAR, raising=False)
    res = _call("verify", {"project_path": "/nonexistent/foo.kicad_pro"})
    assert res["ok"] is False
    assert "does not exist" in res["reason"]
    assert "escapes" not in res["reason"]


def test_boundary_rejects_project_name_traversal(monkeypatch, tmp_path):
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path))
    res = _call("build_project", {
        "spec": {"parts": [], "nets": []},
        "out_dir": "proj",
        "project_name": "../escape",
    })
    assert res["ok"] is False
    assert res["error_type"] == "input"
    assert "project_name" in res["reason"]
