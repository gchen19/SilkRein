"""Unit tests for the opt-in tool-call audit log (issue SR-527).

Two things are load-bearing and both are asserted here:

* **Off by default costs nothing.** With ``KICAD_MCP_CALL_LOG`` unset the tool
  wrapper must not read a clock, must not construct a record, and must not
  create a file. Asserted by spying on the module's own clock and on
  ``CallLog.record`` rather than by timing, which would be flaky.
* **The log can never break a tool call.** An unwritable path, a path that
  becomes unwritable mid-session, and an unserializable argument each have to
  degrade to "no record" while the tool's own return value is untouched.

The wrapper is exercised through ``server._install_structured_errors`` applied
to a stand-in registry, so the real MCP boundary code path is what runs — all
three of its branches (async tool, offloaded sync tool, inline sync tool).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "kicad_mcp"))

from kicad_mcp import call_log  # noqa: E402
from kicad_mcp import server  # noqa: E402


# --- harness -----------------------------------------------------------------
class FakeMCP:
    """Minimal stand-in for ``FastMCP`` — only ``.tool()`` is used by the
    wrapper installer, and only the registered callable matters here."""

    def __init__(self) -> None:
        self.registered: dict[str, object] = {}

    def tool(self, *_a, **_k):
        def register(fn):
            self.registered[fn.__name__] = fn
            return fn

        return register


def _registry(*, offload: bool = True, monkeypatch=None) -> FakeMCP:
    if monkeypatch is not None:
        monkeypatch.setattr("kicad_mcp.mcp_app._OFFLOAD_ENABLED", offload)
    fake = FakeMCP()
    server._install_structured_errors(fake)
    return fake


def _call(wrapped, /, **kwargs):
    """Invoke a registered wrapper regardless of whether it came out async."""
    out = wrapped(**kwargs)
    if asyncio.iscoroutine(out):
        return asyncio.run(out)
    return out


@pytest.fixture(autouse=True)
def _reset_log():
    """Every test starts and ends with logging OFF — ``ACTIVE`` is process
    global, and a leaked log would write into another test's tmp dir."""
    call_log.configure("")
    yield
    call_log.configure("")


def _records(path: Path) -> list[dict]:
    return call_log.read_log(path)


# --- disabled by default -----------------------------------------------------
def test_unset_env_leaves_logging_off(monkeypatch, tmp_path):
    monkeypatch.delenv(call_log.ENV_VAR, raising=False)
    assert call_log.configure() is None
    assert call_log.ACTIVE is None
    assert list(tmp_path.iterdir()) == []


def test_disabled_path_touches_neither_clock_nor_recorder(monkeypatch, tmp_path):
    """Zero overhead is asserted structurally, not by stopwatch: with the log
    off the wrapper must not consult ``call_log.now`` or build a record."""
    clock_calls: list[int] = []
    monkeypatch.setattr(call_log, "now", lambda: clock_calls.append(1) or 0.0)
    recorded: list[tuple] = []
    monkeypatch.setattr(call_log.CallLog, "record",
                        lambda self, *a, **k: recorded.append(a))

    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def add(a: int = 1, b: int = 2) -> dict:
        return {"ok": True, "sum": a + b}

    assert _call(fake.registered["add"], a=3, b=4) == {"ok": True, "sum": 7}
    assert clock_calls == []
    assert recorded == []
    assert list(tmp_path.iterdir()) == []


def test_disabled_run_writes_no_file(monkeypatch, tmp_path):
    monkeypatch.delenv(call_log.ENV_VAR, raising=False)
    log_path = tmp_path / "calls.jsonl"
    call_log.configure()
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def noop() -> dict:
        return {"ok": True}

    _call(fake.registered["noop"])
    assert not log_path.exists()


# --- enabled: one record per call --------------------------------------------
@pytest.mark.parametrize("offload", [True, False])
def test_one_record_per_call_with_name_shape_and_timing(monkeypatch, tmp_path,
                                                        offload):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(offload=offload, monkeypatch=monkeypatch)

    @fake.tool()
    def build_thing(project_name: str = "x", layers: int = 2) -> dict:
        return {"ok": True, "project": project_name}

    for i in range(3):
        _call(fake.registered["build_thing"], project_name=f"p{i}", layers=4)

    recs = _records(log_path)
    assert len(recs) == 3
    for rec in recs:
        assert rec["tool"] == "build_thing"
        assert rec["schema"] == call_log.SCHEMA
        assert rec["arg_types"] == {"layers": "int", "project_name": "str"}
        assert rec["ok"] is True
        assert rec["error"] is None
        assert rec["duration_ms"] >= 0.0
        assert len(rec["args_sha256"]) == 16
        assert rec["positional"] == 0
        assert rec["session"] and rec["pid"] > 0
    # Different argument values -> different correlation digests.
    assert len({r["args_sha256"] for r in recs}) == 3


def test_async_tool_branch_is_logged(monkeypatch, tmp_path):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    async def slow_tool(n: int = 1) -> dict:
        await asyncio.sleep(0)
        return {"ok": True, "n": n}

    assert _call(fake.registered["slow_tool"], n=5) == {"ok": True, "n": 5}
    recs = _records(log_path)
    assert [r["tool"] for r in recs] == ["slow_tool"]
    assert recs[0]["ok"] is True


def test_no_argument_values_are_ever_written(monkeypatch, tmp_path):
    """Arguments carry absolute host paths and vendor credentials. Names and
    types are recorded; values only ever reach the file as a digest."""
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def fetch(api_key: str = "", path: str = "") -> dict:
        return {"ok": True}

    secret = "sk-live-SUPERSECRET-0123456789"
    home_path = "/Users/somebody/private/design.kicad_pcb"
    _call(fake.registered["fetch"], api_key=secret, path=home_path)

    text = log_path.read_text()
    assert secret not in text
    assert home_path not in text
    assert "somebody" not in text
    # ...but the shape is there, which is what makes the log useful.
    assert "api_key" in text and "path" in text
    assert _records(log_path)[0]["arg_types"] == {"api_key": "str", "path": "str"}


def test_raised_exception_is_recorded_and_still_returns_structured_error(
        monkeypatch, tmp_path):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def boom(x: int = 0) -> dict:
        raise ValueError("bad x")

    result = _call(fake.registered["boom"], x=1)
    assert result["ok"] is False and result["error"] == "ValueError"

    rec = _records(log_path)[0]
    assert rec["ok"] is False
    assert rec["error"] == "ValueError"
    assert rec["error_kind"] == "raised"
    # The exception message may name host paths; only the class is kept.
    assert "bad x" not in log_path.read_text()


def test_structured_refusal_is_distinguished_from_a_crash(monkeypatch, tmp_path):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def refuses() -> dict:
        return {"ok": False, "error": "CassetteMiss", "reason": "no entry"}

    _call(fake.registered["refuses"])
    rec = _records(log_path)[0]
    assert rec["ok"] is False
    assert rec["error"] == "CassetteMiss"
    assert rec["error_kind"] == "structured"


def test_non_dict_result_is_ok(monkeypatch, tmp_path):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def version() -> str:
        return "KiCad 10.0"

    assert _call(fake.registered["version"]) == "KiCad 10.0"
    assert _records(log_path)[0]["ok"] is True


def test_unserializable_argument_does_not_break_the_call(monkeypatch, tmp_path):
    log_path = tmp_path / "calls.jsonl"
    call_log.configure(log_path)
    fake = _registry(monkeypatch=monkeypatch)

    class Opaque:
        def __repr__(self) -> str:
            return "<opaque>"

    @fake.tool()
    def takes_object(obj=None) -> dict:
        return {"ok": True}

    assert _call(fake.registered["takes_object"], obj=Opaque()) == {"ok": True}
    rec = _records(log_path)[0]
    assert rec["arg_types"] == {"obj": "Opaque"}
    assert len(rec["args_sha256"]) == 16


# --- failure policy ----------------------------------------------------------
def test_unwritable_path_disables_logging_without_raising(monkeypatch, tmp_path,
                                                          capsys):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("i am a file")
    assert call_log.configure(blocker / "sub" / "calls.jsonl") is None
    assert call_log.ACTIVE is None
    assert call_log.ENV_VAR in capsys.readouterr().err

    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def still_works() -> dict:
        return {"ok": True, "v": 1}

    assert _call(fake.registered["still_works"]) == {"ok": True, "v": 1}


def test_malformed_env_value_is_treated_as_off(monkeypatch):
    monkeypatch.setenv(call_log.ENV_VAR, "   ")
    assert call_log.configure() is None
    assert call_log.ACTIVE is None


def test_env_var_drives_configure(monkeypatch, tmp_path):
    log_path = tmp_path / "nested" / "deeper" / "calls.jsonl"
    monkeypatch.setenv(call_log.ENV_VAR, str(log_path))
    log = call_log.configure()
    assert log is not None and call_log.ACTIVE is log
    assert log_path.parent.is_dir()  # parents created at configure time


def test_write_failure_mid_session_never_breaks_a_tool_call(monkeypatch,
                                                            tmp_path, capsys):
    log_path = tmp_path / "calls.jsonl"
    log = call_log.configure(log_path)
    assert log is not None
    fake = _registry(monkeypatch=monkeypatch)

    @fake.tool()
    def work(n: int = 0) -> dict:
        return {"ok": True, "n": n}

    _call(fake.registered["work"], n=1)
    assert len(_records(log_path)) == 1

    # The path becomes a directory under the log's feet — appending now raises.
    log_path.unlink()
    log_path.mkdir()
    assert _call(fake.registered["work"], n=2) == {"ok": True, "n": 2}
    assert log.disabled_reason is not None
    assert log.dropped == 1
    assert call_log.ENV_VAR in capsys.readouterr().err

    # Subsequent calls stay unaffected and stay silent.
    assert _call(fake.registered["work"], n=3) == {"ok": True, "n": 3}
    assert log.dropped == 2


def test_record_survives_a_result_that_cannot_be_inspected(tmp_path):
    log = call_log.configure(tmp_path / "calls.jsonl")
    assert log is not None

    class Hostile(dict):
        def get(self, *_a, **_k):  # noqa: D102 - deliberately explodes
            raise RuntimeError("nope")

    log.record("tool", (), {"a": 1}, 1.0, Hostile(), None)
    assert log.written == 0 and log.dropped == 1
    # ...and a healthy record still lands afterwards.
    log.record("tool", (), {"a": 1}, 1.0, {"ok": True}, None)
    assert log.written == 1


# --- reader ------------------------------------------------------------------
def test_read_log_skips_garbage_and_truncated_lines(tmp_path):
    path = tmp_path / "calls.jsonl"
    path.write_text(
        json.dumps({"tool": "a", "ok": True}) + "\n"
        "not json at all\n"
        "\n"
        + json.dumps({"no_tool_key": 1}) + "\n"
        + json.dumps({"tool": "b", "ok": False})[:20]  # truncated, no newline
    )
    assert [r["tool"] for r in call_log.read_log(path)] == ["a"]


def test_read_log_on_missing_file_is_empty(tmp_path):
    assert call_log.read_log(tmp_path / "nope.jsonl") == []
