"""Supplier keys come from the environment, ``NAME_FILE`` or the key directory (#399)."""
from __future__ import annotations

import io
import logging
import os
import shlex
import stat
import subprocess
import sys

import pytest

from kicad_mcp import credentials as C
from kicad_mcp.footprints.digikey import DigiKeyBackend
from kicad_mcp.footprints.mouser import MouserBackend
from kicad_mcp.quoting.pcbway import PcbwayQuoteBackend

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")


@pytest.fixture
def keys(tmp_path, monkeypatch):
    directory = tmp_path / "keys"
    monkeypatch.setenv(C.DIR_ENV, str(directory))
    for name in C.SUPPLIER_KEYS:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
        monkeypatch.delenv(f"{name}_COMMAND", raising=False)
    monkeypatch.setattr(C, "_command_results", {})
    return directory


def test_order_env_then_named_file_then_directory(keys, tmp_path, monkeypatch):
    assert C.credential("MOUSER_API_KEY") is None
    C.store("MOUSER_API_KEY", "from-dir")
    assert C.credential("MOUSER_API_KEY") == "from-dir"
    named = tmp_path / "named"
    named.write_text("from-file\r\n")
    monkeypatch.setenv("MOUSER_API_KEY_FILE", str(named))
    assert C.credential("MOUSER_API_KEY") == "from-file"
    monkeypatch.setenv("MOUSER_API_KEY", "from-env")
    assert C.credential("MOUSER_API_KEY") == "from-env"
    monkeypatch.setenv("MOUSER_API_KEY", "")       # an unexpanded client setting
    assert C.credential("MOUSER_API_KEY") == "from-file"


def test_default_directory_is_in_the_user_config(monkeypatch, tmp_path):
    monkeypatch.delenv(C.DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert C.credentials_dir() == tmp_path / "silkroute" / "credentials"


def test_key_files_alone_turn_every_backend_on(keys):
    for backend in (DigiKeyBackend, MouserBackend, PcbwayQuoteBackend):
        assert backend().available()[0] is False
    for name in C.SUPPLIER_KEYS:
        C.store(name, "k-" + name.lower())
    for backend in (DigiKeyBackend, MouserBackend, PcbwayQuoteBackend):
        assert backend().available()[0] is True
    assert not set(C.SUPPLIER_KEYS) & set(os.environ)   # children inherit nothing


def test_a_named_file_that_fails_is_reported_not_skipped(keys, tmp_path, monkeypatch):
    C.store("MOUSER_API_KEY", "from-dir")
    monkeypatch.setenv("MOUSER_API_KEY_FILE", str(tmp_path / "absent"))
    ok, reason = MouserBackend().available()
    assert not ok
    assert "MOUSER_API_KEY_FILE" in reason
    assert "FileNotFoundError" in reason


def _command(code):
    argv = [sys.executable, "-c", code]
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def test_command_supplies_a_key_once_per_process(keys, tmp_path, monkeypatch):
    C.store("MOUSER_API_KEY", "from-dir")
    ran = tmp_path / "ran"
    monkeypatch.setenv("MOUSER_API_KEY_COMMAND", _command(
        f"open({str(ran)!r}, 'a').write('x'); print('from-command')"))
    assert C.credential("MOUSER_API_KEY") == "from-command"
    assert MouserBackend().available()[0] is True
    assert ran.read_text() == "x"
    monkeypatch.setenv("MOUSER_API_KEY", "from-env")
    assert C.credential("MOUSER_API_KEY") == "from-env"


def test_failed_command_is_reported_without_its_text_and_retried_later(keys, tmp_path, monkeypatch):
    ran = tmp_path / "ran"
    monkeypatch.setenv("MOUSER_API_KEY_COMMAND", _command(
        f"open({str(ran)!r}, 'a').write('x'); print('s3cret-value'); raise SystemExit(3)"))
    ok, reason = MouserBackend().available()
    assert not ok
    assert "MOUSER_API_KEY_COMMAND: exit code 3" in reason
    assert "s3cret-value" not in reason
    assert ran.read_text() == "x"                  # one prompt, not one per lookup
    monkeypatch.setattr(C, "COMMAND_RETRY_S", 0.0)
    C.credential("MOUSER_API_KEY")
    assert ran.read_text() == "xx"


@pytest.mark.parametrize(("command", "problem"), [
    ("silkroute-no-such-program", "could not run"),
    (_command("pass"), "printed nothing"),
])
def test_command_that_gives_no_key(keys, monkeypatch, command, problem):
    monkeypatch.setenv("MOUSER_API_KEY_COMMAND", command)
    assert problem in MouserBackend().available()[1]


def test_command_timeout_and_stdin(keys, monkeypatch):
    # stdin must be empty, or the command would eat the MCP protocol stream.
    monkeypatch.setenv("MOUSER_API_KEY_COMMAND", _command(
        "import sys; print('eof' if not sys.stdin.read() else 'shared')"))
    assert C.credential("MOUSER_API_KEY") == "eof"
    monkeypatch.setattr(C, "COMMAND_TIMEOUT_S", 0.5)
    monkeypatch.setenv("MOUSER_API_KEY_COMMAND", _command("import time; time.sleep(30)"))
    assert C.credential("MOUSER_API_KEY") is None
    assert "no answer in 0.5 s" in C.missing_reason("MOUSER_API_KEY")


def test_reason_names_only_what_is_missing(keys):
    C.store("DIGIKEY_CLIENT_ID", "id-value")
    reason = DigiKeyBackend().available()[1]
    assert "DIGIKEY_CLIENT_SECRET" in reason
    assert "DIGIKEY_CLIENT_ID" not in reason
    assert "id-value" not in reason


@posix_only
def test_modes_and_the_warning_for_a_readable_file(keys, caplog):
    path = C.store("MOUSER_API_KEY", "s3cret-value")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(keys.stat().st_mode) == 0o700
    with caplog.at_level(logging.WARNING):
        C.credential("MOUSER_API_KEY")
        assert not caplog.records
        path.chmod(0o644)
        C.credential("MOUSER_API_KEY")
    assert "chmod 600" in caplog.text
    assert "s3cret-value" not in caplog.text


def test_command_stores_and_reports_without_printing_the_key(keys, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("s3cret-value\n"))
    assert C.main(["set", "MOUSER_API_KEY"]) == 0
    assert C.credential("MOUSER_API_KEY") == "s3cret-value"
    assert C.main(["status"]) == 0
    out = "".join(capsys.readouterr())
    assert "MOUSER_API_KEY: set, from" in out
    assert "PCBWAY_API_KEY: not set" in out
    assert "s3cret-value" not in out


def test_command_refuses_an_empty_key(keys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    assert C.main(["set", "MOUSER_API_KEY"]) == 1
    assert not keys.exists()
