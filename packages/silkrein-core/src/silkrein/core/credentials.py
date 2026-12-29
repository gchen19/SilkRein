"""Supplier API keys: where they are read from, and a command to store them (#399).

A key is looked up by its environment-variable name, first hit wins:

1. ``NAME`` in the environment;
2. the file named by ``NAME_FILE`` (the Docker / systemd secrets convention);
3. the output of the command in ``NAME_COMMAND`` (a password manager or OS
   keyring); run without a shell, and once per process;
4. ``<name in lower case>`` in :func:`credentials_dir`.

The value goes to the caller only. It is never copied into ``os.environ``, so
the processes the server starts do not inherit a key that came from a file or command,
and nothing here logs or prints one.

``ANTHROPIC_API_KEY`` is not a supplier key and is deliberately not handled:
it bills per call, so it is passed per process.

    python -m silkrein.core.credentials set DIGIKEY_CLIENT_SECRET   # hidden prompt
    python -m silkrein.core.credentials status                      # sources, no values
"""
from __future__ import annotations

import argparse
import getpass
import logging
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from silkrein.core.module_command import python_m

__all__ = ["DIR_ENV", "SUPPLIER_KEYS", "credential", "credentials_dir", "missing_reason", "store"]

log = logging.getLogger(__name__)

#: Overrides the directory the per-key files live in.
DIR_ENV = "SILKREIN_CREDENTIALS_DIR"
SUPPLIER_KEYS = ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY", "PCBWAY_API_KEY")

#: Long enough to approve a password manager's prompt.
COMMAND_TIMEOUT_S = 60.0
#: How long a failed command is remembered, so one tool call prompts once.
COMMAND_RETRY_S = 60.0
_command_lock = threading.Lock()
#: command -> (monotonic time, value, problem). Backends are rebuilt on every
#: tool call; without this each call would prompt again.
_command_results: dict[str, tuple[float, str | None, str | None]] = {}


def credentials_dir() -> Path:
    """``$SILKREIN_CREDENTIALS_DIR``, else ``silkrein/credentials`` under the
    user's config directory (``$XDG_CONFIG_HOME`` or ``~/.config``).

    A directory from before the rename to SilkRein stays in use, for reading and
    for storing, until the new one exists: its keys are still found, and a rule
    that hides it from an agent still covers every key."""
    explicit = os.environ.get(DIR_ENV)
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    new, old = base / "silkrein" / "credentials", base / "silkroute" / "credentials"  # legacy-name
    return old if old.is_dir() and not new.is_dir() else new


def _read(path: Path) -> tuple[str | None, str | None]:
    """``(value, problem)`` of one key file; exactly one is set."""
    try:
        value = path.read_text(encoding="utf-8").strip()
        mode = path.stat().st_mode
    except (OSError, UnicodeDecodeError) as exc:
        # The type only: a decode error's text quotes the file's bytes.
        return None, f"cannot read {path} ({type(exc).__name__})"
    if not value:
        return None, f"{path} is empty"
    if os.name == "posix" and mode & 0o004:
        log.warning("%s is readable by every user on this machine; run: chmod 600 %s", path, path)
    return value, None


def _run(command: str) -> tuple[str | None, str | None]:
    """``(value, problem)`` of one key command. The problem never quotes the
    command or what it printed: either can hold a secret."""
    try:
        # Windows parses the string itself; shlex would eat its backslashes.
        argv = command if os.name == "nt" else shlex.split(command)
        # stdin is the MCP protocol stream in a stdio server: never share it.
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=COMMAND_TIMEOUT_S, check=False)
        value = done.stdout.decode("utf-8").strip()
    except subprocess.TimeoutExpired:
        return None, f"no answer in {COMMAND_TIMEOUT_S:g} s"
    except (OSError, ValueError) as exc:
        return None, f"could not run ({type(exc).__name__})"
    if done.returncode:
        return None, f"exit code {done.returncode}"
    return (value, None) if value else (None, "printed nothing")


def _from_command(command: str) -> tuple[str | None, str | None]:
    with _command_lock:
        known = _command_results.get(command)
        if known and (known[1] or time.monotonic() - known[0] < COMMAND_RETRY_S):
            return known[1], known[2]
        value, problem = _run(command)
        _command_results[command] = (time.monotonic(), value, problem)
        return value, problem


def _lookup(name: str) -> tuple[str | None, str]:
    """``(value, source)``; with no value, ``source`` says why, or is empty."""
    value = os.environ.get(name, "").strip()
    if value:
        return value, "environment"
    named = os.environ.get(f"{name}_FILE", "").strip()
    if named:
        # An explicit file that fails is reported, not papered over by another source.
        value, problem = _read(Path(named).expanduser())
        return value, f"{name}_FILE: {problem}" if problem else f"{name}_FILE ({named})"
    command = os.environ.get(f"{name}_COMMAND", "").strip()
    if command:
        value, problem = _from_command(command)
        return value, f"{name}_COMMAND: {problem}" if problem else f"{name}_COMMAND"
    path = credentials_dir() / name.lower()
    if not path.exists():
        return None, ""
    value, problem = _read(path)
    return value, problem or str(path)


def credential(name: str) -> str | None:
    """The key called ``name``, or ``None`` when no source has it."""
    return _lookup(name)[0]


def missing_reason(*names: str) -> str:
    """What to do about the ``names`` that have no value. Never holds a value."""
    missing = {n: why for n in names for value, why in [_lookup(n)] if not value}
    text = (f"set {' + '.join(missing or names)} env vars, or store each key with "
            f"`{python_m('silkrein.core.credentials')} set <NAME>` (docs/supplier_keys.md)")
    problems = [why for why in missing.values() if why]
    return f"{text}; {'; '.join(problems)}" if problems else text


def store(name: str, value: str) -> Path:
    """Write ``value`` to this user's key file (mode 600, directory 700)."""
    directory = credentials_dir()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / name.lower()
    # mkstemp creates the file 0600, so the key is never readable by others.
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".new-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(value + "\n")
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.core.credentials"), description="Store supplier API keys.")
    sub = parser.add_subparsers(dest="command", required=True)
    setter = sub.add_parser("set", help="store one key; prompts without echo, or reads a pipe")
    setter.add_argument("name", choices=SUPPLIER_KEYS)
    sub.add_parser("status", help="show where each key comes from, never its value")
    args = parser.parse_args(argv)
    if args.command == "status":
        for name in SUPPLIER_KEYS:
            value, source = _lookup(name)
            print(f"{name}: {'set, from ' + source if value else source or 'not set'}")
        return 0
    prompt = f"{args.name} (input hidden): "
    value = (getpass.getpass(prompt) if sys.stdin.isatty() else sys.stdin.read()).strip()
    if not value:
        print("nothing entered; no key stored", file=sys.stderr)
        return 1
    print(f"stored in {store(args.name, value)}; restart the MCP server to use it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
