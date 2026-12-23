#!/usr/bin/env python3
"""Provision the PINNED Freerouting jar on this box — one command (SR-2117).

kicad_mcp routes with the release named by ``PINNED_FREEROUTING_VERSION`` in
``packages/silkrein-route/src/silkrein/route/autorouter/freerouting.py``. Its resolver prefers that
jar at ``$FREEROUTING_HOME`` (default ``~/.local/opt/freerouting``) over the
2.2.4 KiCad's PCM ships, so a box that has run this script — and the CI runner,
whose workflows run it — route with the same bytes.

What it does:

1. Reads the pin (version, SHA-256, URL) from ``freerouting.py`` by parsing it,
   so the pin has one home and this script needs no kicad_mcp import (it runs
   before or without the venv).
2. If ``freerouting-<version>.jar`` is already there with the pinned digest,
   says so and exits 0. A file there with a DIFFERENT digest is refused (exit 2)
   — it is not ours to overwrite; ``--force`` moves it aside first.
3. Otherwise downloads to a temp file in the same directory, checks the
   SHA-256, and renames it into place (atomic: a reader never sees half a jar).
   A connection that drops, times out or ends early is tried again a few times,
   with a wait between; a missing file or a wrong digest is not.

The digest is GitHub's asset digest for the jar (``gh api
repos/freerouting/freerouting/releases/tags/v<version>``); the release's
``freerouting-cli-<version>-checksums.txt`` lists only the CLI archives.

Freerouting 2.2+ is compiled for Java 25 (class-file major 69): set
``FREEROUTING_JAVA`` to a JDK 25 ``java`` — this script does not install one.

Usage::

    kicad_mcp/.venv/bin/python .github/provision_freerouting.py          # install / confirm
    kicad_mcp/.venv/bin/python .github/provision_freerouting.py --check  # verify only

Exit codes: 0 = the pinned jar is in place and verified; 1 = failed (download,
digest mismatch on the download, or ``--check`` found it missing / wrong);
2 = refused to replace a different file at the destination.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import http.client
import os
import socket
import ssl
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FREEROUTING_PY = REPO_ROOT / "packages/silkrein-route/src/silkrein/route/autorouter/freerouting.py"
PIN_NAMES = ("PINNED_FREEROUTING_VERSION", "PINNED_FREEROUTING_SHA256",
             "PINNED_FREEROUTING_URL")


class PinError(ValueError):
    """The pin constants in ``freerouting.py`` could not be read."""

    def __init__(self, source: Path, detail: str) -> None:
        super().__init__(f"{source}: {detail}")


def _log(msg: str) -> None:
    print(f"[provision_freerouting] {msg}", flush=True)


def read_pin(source: Path = FREEROUTING_PY) -> dict[str, str]:
    """``{version, sha256, url}`` from the module-level constants of ``source``.

    Evaluates only string constants, concatenations and f-strings over names
    already read — never imports the module."""
    tree = ast.parse(source.read_text())
    env: dict[str, str] = {}

    def ev(node: ast.AST) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(ev(v) for v in node.values)
        if isinstance(node, ast.FormattedValue):
            return ev(node.value)
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return ev(node.left) + ev(node.right)
        raise PinError(source, "unsupported expression in the pin: " + ast.dump(node)[:80])

    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in PIN_NAMES):
            env[node.targets[0].id] = ev(node.value)
    missing = [n for n in PIN_NAMES if n not in env]
    if missing:
        raise PinError(source, f"pin constants missing: {missing}")
    return {"version": env["PINNED_FREEROUTING_VERSION"],
            "sha256": env["PINNED_FREEROUTING_SHA256"].lower(),
            "url": env["PINNED_FREEROUTING_URL"]}


def jar_dir() -> Path:
    """Mirror of ``freerouting.provisioned_jar_dir``."""
    env = os.environ.get("FREEROUTING_HOME")
    return Path(env).expanduser() if env else Path.home() / ".local/opt/freerouting"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


#: Seconds to wait before each further attempt after a dropped connection.
RETRY_WAITS_S = (5.0, 15.0, 45.0)


def _worth_retrying(exc: Exception) -> bool:
    """Whether ``exc`` is the network's or the server's passing trouble."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code in (408, 429)
    if isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, Exception):
        exc = exc.reason
    # socket.gaierror and ssl.SSLError are OSErrors of their own; a certificate
    # that does not verify will not verify on the next attempt either.
    if isinstance(exc, ssl.SSLCertVerificationError):
        return False
    return isinstance(exc, (ConnectionError, TimeoutError, socket.gaierror, ssl.SSLError,
                            http.client.HTTPException))


def _fetch(url: str, dest: Path, timeout_s: float) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "silkrein-provision"})
    with urllib.request.urlopen(req, timeout=timeout_s) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
        size, want = f.tell(), r.headers.get("Content-Length")
    if want and size < int(want):       # read(n) ends early without an error
        raise ConnectionError(f"the transfer ended after {size} of {want} bytes")


def download(url: str, dest: Path, timeout_s: float = 120.0) -> None:
    """Fetch ``url`` into ``dest``, trying again when the connection fails."""
    for wait in (*RETRY_WAITS_S, None):
        try:
            return _fetch(url, dest, timeout_s)
        except (OSError, http.client.HTTPException) as exc:
            if wait is None or not _worth_retrying(exc):
                raise
            _log(f"{type(exc).__name__}: {exc} — trying again in {wait:g} s")
        time.sleep(wait)


def provision(pin: dict[str, str], directory: Path, *, check_only: bool = False,
              force: bool = False, url: str | None = None) -> int:
    dest = directory / f"freerouting-{pin['version']}.jar"
    if dest.is_file():
        got = sha256_of(dest)
        if got == pin["sha256"]:
            _log(f"OK: {dest} is Freerouting {pin['version']} (sha256 {got[:12]}…)")
            return 0
        if check_only:
            _log(f"FAIL: {dest} has sha256 {got}, pin is {pin['sha256']}")
            return 1
        if not force:
            _log(f"REFUSED: {dest} exists with sha256 {got}, not the pinned "
                 f"{pin['sha256']}. Not overwriting a file this script did not "
                 "write — re-run with --force to move it aside.")
            return 2
        aside = dest.with_name(f"{dest.name}.mismatch-{time.strftime('%Y%m%d%H%M%S')}")
        dest.rename(aside)
        _log(f"moved the mismatching file aside to {aside}")
    elif check_only:
        _log(f"FAIL: {dest} is not provisioned")
        return 1

    directory.mkdir(parents=True, exist_ok=True)
    src = url or pin["url"]
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".part", dir=directory)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        t0 = time.time()
        _log(f"downloading {src}")
        download(src, tmp)
        got = sha256_of(tmp)
        if got != pin["sha256"]:
            _log(f"FAIL: downloaded sha256 {got} != pinned {pin['sha256']} — not installed")
            return 1
        os.chmod(tmp, 0o644)
        os.replace(tmp, dest)
        _log(f"OK: installed {dest} ({dest.stat().st_size} bytes, sha256 verified, "
             f"{time.time() - t0:.1f} s)")
        return 0
    except (OSError, http.client.HTTPException) as exc:
        _log(f"FAIL: {type(exc).__name__}: {exc}")
        return 1
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true",
                    help="verify the pinned jar is in place; never download")
    ap.add_argument("--force", action="store_true",
                    help="move a mismatching file at the destination aside")
    ap.add_argument("--dir", type=Path, default=None,
                    help="install directory (default $FREEROUTING_HOME or "
                         "~/.local/opt/freerouting)")
    ap.add_argument("--url", default=None,
                    help="download from here instead of the pinned URL (a mirror); "
                         "the pinned SHA-256 still has to match")
    a = ap.parse_args(argv)
    pin = read_pin()
    return provision(pin, a.dir or jar_dir(), check_only=a.check, force=a.force,
                     url=a.url)


if __name__ == "__main__":
    sys.exit(main())
