"""Which coding agent launched the MCP server, and its selected model."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkrein.core.agent_env import (
    CLAUDE_CODE,
    OPENCODE,
    PI,
    agent_info,
    from_client,
    from_environ,
    selected_model,
)

_MARKERS = ("AI_AGENT", "OPENCODE", "OPENCODE_SESSION_ID", "PI_CODING_AGENT",
            "PI_SESSION_ID", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID",
            "PI_MODEL", "PI_PROVIDER", "SILKREIN_AGENT_MODEL",
            "SILKREIN_AGENT_PROVIDER")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _MARKERS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(("env", "name", "source"), [
    ({"AI_AGENT": "opencode"}, OPENCODE, "env:AI_AGENT"),
    ({"AI_AGENT": "pi"}, PI, "env:AI_AGENT"),
    ({"AI_AGENT": "claude"}, CLAUDE_CODE, "env:AI_AGENT"),
    ({"AI_AGENT": "claude-code_2-1-358_agent"}, CLAUDE_CODE, "env:AI_AGENT"),
    ({"AI_AGENT": "claude-code_2-1-358_agent", "OPENCODE": "1",
      "CLAUDECODE": "1"}, CLAUDE_CODE, "env:AI_AGENT"),
    ({"AI_AGENT": "claude-code_2-1-358_agent",
      "PI_CODING_AGENT": "true"}, CLAUDE_CODE, "env:AI_AGENT"),
    ({"AI_AGENT": "unknown_2-1-358_agent", "OPENCODE": "1"},
     OPENCODE, "env:OPENCODE"),
    ({"OPENCODE": "1"}, OPENCODE, "env:OPENCODE"),
    ({"OPENCODE_SESSION_ID": "ses_x"}, OPENCODE, "env:OPENCODE_SESSION_ID"),
    ({"PI_CODING_AGENT": "true"}, PI, "env:PI_CODING_AGENT"),
    ({"PI_SESSION_ID": "abc"}, PI, "env:PI_SESSION_ID"),
    ({"CLAUDECODE": "1"}, CLAUDE_CODE, "env:CLAUDECODE"),
    ({"CLAUDE_CODE_SESSION_ID": "1111"}, CLAUDE_CODE,
     "env:CLAUDE_CODE_SESSION_ID"),
    ({"OPENCODE": "0"}, None, None),
    ({}, None, None),
])
def test_from_environ(env, name, source):
    assert from_environ(env) == {"name": name, "source": source}


def test_ai_agent_marker_wins_over_the_others():
    got = from_environ({"AI_AGENT": "pi", "OPENCODE": "1", "CLAUDECODE": "1"})
    assert got == {"name": PI, "source": "env:AI_AGENT"}


@pytest.mark.parametrize(("client", "name"), [
    ({"name": "opencode", "version": "1.0"}, OPENCODE),
    ({"name": "pi", "version": "1.11.0"}, PI),
    ({"name": "claude-code", "version": "2"}, CLAUDE_CODE),
    ({"name": "codex"}, None),
    (None, None),
])
def test_from_client(client, name):
    got = from_client(client)
    assert got["name"] == name
    assert got["source"] == (f"clientInfo:{client['name']}" if name else None)


def test_agent_info_client_info_wins_and_opencode_model_is_null():
    got = agent_info({"name": "opencode", "version": "1.2"},
                     {"AI_AGENT": "claude"})
    assert got == {
        "name": OPENCODE,
        "source": "clientInfo:opencode",
        "model": None,
        "provider": None,
        "model_source": None,
        "client": {"name": "opencode", "version": "1.2"},
    }


def test_agent_info_pi_model_from_environ():
    got = agent_info(None, {"PI_CODING_AGENT": "true",
                            "PI_MODEL": "claude-opus-4-5",
                            "PI_PROVIDER": "anthropic"})
    assert got["name"] == PI
    assert got["model"] == "claude-opus-4-5"
    assert got["provider"] == "anthropic"
    assert got["model_source"] == "env:PI_MODEL"


def test_explicit_agent_model_wins():
    got = agent_info({"name": "opencode"},
                     {"SILKREIN_AGENT_MODEL": "my-model",
                      "SILKREIN_AGENT_PROVIDER": "local"})
    assert got["model"] == "my-model"
    assert got["provider"] == "local"
    assert got["model_source"] == "env:SILKREIN_AGENT_MODEL"


def test_pi_model_is_not_taken_for_another_agent():
    assert selected_model(OPENCODE, {"PI_MODEL": "claude-opus-4-5"})["model"] is None


def test_agent_info_without_markers_is_null():
    got = agent_info(None, {})
    assert got["name"] is None and got["model"] is None
    assert got["client"] is None


def test_server_info_carries_the_agent(monkeypatch):
    from silkrein.server.tools import core

    monkeypatch.setenv("AI_AGENT", "pi")
    monkeypatch.setenv("PI_MODEL", "claude-opus-4-5")
    monkeypatch.setenv("PI_PROVIDER", "anthropic")
    info = core.server_info()
    assert info["agent"]["name"] == PI
    assert info["agent"]["model"] == "claude-opus-4-5"
    assert info["agent"]["provider"] == "anthropic"


def test_client_info_comes_from_the_initialize_handshake():
    from mcp.server.lowlevel.server import request_ctx
    from silkrein.server import agent_provenance

    assert agent_provenance.client_info() is None
    params = SimpleNamespace(
        clientInfo=SimpleNamespace(name="opencode", version="1.2"))
    token = request_ctx.set(
        SimpleNamespace(session=SimpleNamespace(client_params=params)))
    try:
        assert agent_provenance.client_info() == {"name": "opencode",
                                                  "version": "1.2"}
        got = agent_provenance.info()
        assert got["name"] == OPENCODE
        assert got["source"] == "clientInfo:opencode"
    finally:
        request_ctx.reset(token)
