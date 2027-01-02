#!/usr/bin/env python3
"""Provision the IBIS golden parser ``ibischk`` on this box — SR-2636.

The IBIS reader's cross-check (``kicad_mcp/tests/test_ibischk_crosscheck_2636.py``)
runs only when ``IBISCHK_BIN`` names an ``ibischk`` executable. This script
fetches the pinned release from the IBIS Open Forum, verifies it, and prints
the ``IBISCHK_BIN=…`` line to export.

What it does:

1. If ``<dest>/ibischk8_64`` is already there with the published SHA-1, says
   so and exits 0. A different file there is refused (exit 2) unless
   ``--force``.
2. Otherwise downloads the pinned zip (Linux x86-64, Ubuntu build) to a temp
   file, checks its SHA-256 (recorded when it was first fetched, 2026-11-15),
   extracts the two members it names — the executable and the licence text,
   nothing else, no paths from the archive — checks the executable against
   the SHA-1 ibis.org publishes in ``ibischk800_sha1.txt``, and renames both
   into place.

**Licence.** "IBIS Binary Code License" (IBIS Open Forum, SAE ITC):
redistribution and use *in unmodified binary form only*, with the licence
text alongside; reverse engineering prohibited. Downloading it indicates
acceptance — run this only if that is acceptable to you. The binary is not
committed to the repository; the licence file is installed next to it.

**HTTP 406.** ibis.org answers the default ``Python-urllib`` User-Agent with
406, so the request sends an ordinary browser User-Agent string and nothing
else that identifies the box or its user.

Usage::

    kicad_mcp/.venv/bin/python .github/provision_ibischk.py          # install / confirm
    kicad_mcp/.venv/bin/python .github/provision_ibischk.py --check  # verify only

Exit codes: 0 = in place and verified; 1 = failed (unsupported platform,
an HTTP 4xx answer, digest mismatch, or ``--check`` found it missing /
wrong); 2 = refused to replace a different file at the destination;
3 = transient download failure — no connection, a timeout, a truncated
body or an HTTP 5xx — with nothing installed (SR-2695: the action
``provision-ibischk`` warns and skips the cross-check on 3, and fails on 1 or 2,
because a digest mismatch or a 4xx means the pinned download itself has changed
and someone has to look).
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import platform
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

VERSION = "8.0.0"
ZIP_URL = "https://ibis.org/ibischk8/ibischk800_linux_ubuntu_64.zip"
ZIP_SHA256 = "565842c6f1713fc7e2da83ca51a12f91672d75cb5ac47ec52d24d355662afa15"
EXE_MEMBER = "ibischk800_linux_ubuntu_64/ibischk8_64"
LICENSE_MEMBER = "ibischk800_linux_ubuntu_64/IBIS_Binary_Code_License.txt"
# Published by ibis.org in ibischk800_sha1.txt for linux_ubuntu_64/ibischk8_64.
EXE_SHA1 = "2d149a797346622a5a36b8f9beac8471f39b19be"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
DEFAULT_DEST = Path.home() / ".local" / "opt" / "ibischk" / VERSION
#: A download that may succeed on retry (SR-2695). Nothing is installed.
EXIT_TRANSIENT = 3


def _digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(dest_dir: Path) -> Path:
    req = urllib.request.Request(ZIP_URL, headers={"User-Agent": USER_AGENT})
    fd, tmp = tempfile.mkstemp(suffix=".zip", dir=dest_dir)
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(  # noqa: S310
                req, timeout=120) as resp:
            out.write(resp.read())
    except BaseException:
        # A failed fetch leaves no partial zip in the runner's cache dir.
        Path(tmp).unlink(missing_ok=True)
        raise
    return Path(tmp)


def _extract(zip_path: Path, dest: Path) -> None:
    with zipfile.ZipFile(zip_path) as zf:
        for member, name, mode in ((EXE_MEMBER, "ibischk8_64", 0o755),
                                   (LICENSE_MEMBER,
                                    "IBIS_Binary_Code_License.txt", 0o644)):
            data = zf.read(member)
            fd, tmp = tempfile.mkstemp(dir=dest)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            os.chmod(tmp, mode)
            os.replace(tmp, dest / name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    ap.add_argument("--check", action="store_true",
                    help="verify only; never download")
    ap.add_argument("--force", action="store_true",
                    help="replace a different file at the destination")
    args = ap.parse_args(argv)
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "AMD64"):
        print(f"ibischk {VERSION}: this script fetches the Linux x86-64 build "
              f"only (this is {sys.platform}/{platform.machine()})")
        return 1
    exe = args.dest / "ibischk8_64"
    if exe.exists():
        if _digest(exe, "sha1") == EXE_SHA1:
            print(f"ibischk {VERSION} in place and verified: {exe}")
            print(f"IBISCHK_BIN={exe}")
            return 0
        if not args.force:
            print(f"refusing: {exe} exists with a different SHA-1 "
                  "(--force replaces it)")
            return 2
    if args.check:
        print(f"ibischk {VERSION} not provisioned at {exe}")
        return 1
    args.dest.mkdir(parents=True, exist_ok=True)
    try:
        zip_path = _download(args.dest)
    except urllib.error.HTTPError as exc:
        # A 4xx is an answer, not an outage: the URL moved or the server now
        # refuses this client (the 406 above). Retrying will not fix it.
        transient = exc.code >= 500
        print(f"download failed: {ZIP_URL}: HTTP {exc.code} {exc.reason}"
              + (" (transient)" if transient else ""))
        return EXIT_TRANSIENT if transient else 1
    except (OSError, http.client.HTTPException) as exc:
        # URLError, timeouts, resets, and a body cut short (IncompleteRead is
        # an HTTPException, not an OSError).
        print(f"download failed (transient): {ZIP_URL}: {exc}")
        return EXIT_TRANSIENT
    try:
        got = _digest(zip_path, "sha256")
        if got != ZIP_SHA256:
            print(f"digest mismatch for {ZIP_URL}: got {got}, "
                  f"pinned {ZIP_SHA256}")
            return 1
        _extract(zip_path, args.dest)
    finally:
        zip_path.unlink(missing_ok=True)
    if _digest(exe, "sha1") != EXE_SHA1:
        print(f"{exe}: SHA-1 does not match the published {EXE_SHA1}")
        exe.unlink()
        return 1
    print(f"ibischk {VERSION} installed and verified: {exe}")
    print(f"IBISCHK_BIN={exe}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
