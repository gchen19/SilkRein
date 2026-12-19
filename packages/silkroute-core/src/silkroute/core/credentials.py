"""Supplier API keys: where they are read from, and a command to store them (#399).

A key is looked up by its environment-variable name, first hit wins:

1. ``NAME`` in the environment;
2. the file named by ``NAME_FILE`` (the Docker / systemd secrets convention);
3. ``<name in lower case>`` in :func:`credentials_dir`.

The value goes to the caller only. It is never copied into ``os.environ``, so
the processes the server starts do not inherit a key that came from a file,
and nothing here logs or prints one.

``ANTHROPIC_API_KEY`` is not a supplier key and is deliberately not handled:
it bills per call, so it is passed per process.

    python -m kicad_mcp.credentials set DIGIKEY_CLIENT_SECRET   # hidden prompt
    python -m kicad_mcp.credentials status                      # sources, no values
"""
from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
import tempfile
from pathlib import Path

__all__ = ["DIR_ENV", "SUPPLIER_KEYS", "credential", "credentials_dir", "missing_reason", "store"]

log = logging.getLogger(__name__)

#: Overrides the directory the per-key files live in.
DIR_ENV = "SILKROUTE_CREDENTIALS_DIR"
SUPPLIER_KEYS = ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY", "PCBWAY_API_KEY")


def credentials_dir() -> Path:
    """``$SILKROUTE_CREDENTIALS_DIR``, else ``silkroute/credentials`` under the
    user's config directory (``$XDG_CONFIG_HOME`` or ``~/.config``)."""
    explicit = os.environ.get(DIR_ENV)
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "silkroute" / "credentials"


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
            "`python -m kicad_mcp.credentials set <NAME>` (docs/supplier_keys.md)")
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
        prog="python -m kicad_mcp.credentials", description="Store supplier API keys.")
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
