"""Run the IBIS Open Forum's golden parser ``ibischk`` on a file — SR-2636.

``ibischk`` is not shipped with this package. Its licence (the "IBIS Binary
Code License", IBIS Open Forum / SAE ITC) permits redistribution of the
*unmodified binary* with the licence text and forbids reverse engineering;
the executables are free downloads from https://ibis.org/ibischk8/.
``.github/provision_ibischk.py`` fetches and verifies one into a per-user
cache. Point ``IBISCHK_BIN`` at the executable to enable the cross-check
(``tests/test_ibischk_crosscheck_2636.py``).

Only the documented command line is used (``-numbered <file>``); the output
is the documented one: one message per ``E####`` / ``W####`` / ``N####`` /
``C####`` code, some wrapped over several lines, then ``Errors :`` /
``Warnings:`` counts and ``File Passed`` / ``File Failed``.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

ENV_VAR = "IBISCHK_BIN"

_MSG_RE = re.compile(r"^([EWNC])(\d{4})(?:\s+\(line\s+(\d+)\))?\s*-?\s?(.*)$")
_COUNT_RE = re.compile(r"^(Errors|Warnings)\s*:\s*(\d+)")
_VERSION_RE = re.compile(r"^IBISCHK\d*\s+V(\S+)")


def find_ibischk() -> str | None:
    """``$IBISCHK_BIN`` when it names an executable file, else ``None``."""
    path = os.environ.get(ENV_VAR)
    if path and Path(path).is_file() and os.access(path, os.X_OK):
        return path
    return None


def parse_ibischk_output(text: str) -> dict:
    """``{version, verdict, errors, warnings, messages}`` from the text
    ``ibischk -numbered`` prints. ``messages`` are ``{code, line, text}``
    with wrapped continuation lines joined by single spaces; ``verdict`` is
    ``"passed"`` / ``"failed"`` / ``None`` (no verdict line: it stopped)."""
    out: dict = {"version": None, "verdict": None, "errors": None,
                 "warnings": None, "messages": []}
    cur: dict | None = None
    for raw in text.splitlines():
        line = raw.strip()
        m = _VERSION_RE.match(line)
        if m and out["version"] is None:
            out["version"] = m.group(1)
            continue
        m = _MSG_RE.match(line)
        if m:
            cur = {"code": m.group(1) + m.group(2),
                   "line": int(m.group(3)) if m.group(3) else None,
                   "text": m.group(4).strip()}
            out["messages"].append(cur)
            continue
        m = _COUNT_RE.match(line)
        if m:
            out[m.group(1).lower()] = int(m.group(2))
            cur = None
            continue
        if line in ("File Passed", "File Failed"):
            out["verdict"] = line.split()[1].lower()
            cur = None
            continue
        if not line or line.startswith(("Checking ", "...")):
            cur = None
            continue
        if cur is not None:
            cur["text"] = f"{cur['text']} {line}".strip()
    for msg in out["messages"]:
        msg["text"] = " ".join(msg["text"].split())
    return out


def run_ibischk(path: str | Path, *, binary: str | None = None,
                timeout_s: float = 120.0) -> dict:
    """Run ``ibischk -numbered`` on one ``.ibs`` file.

    Returns :func:`parse_ibischk_output`'s dict plus ``ok``, ``returncode``
    and ``raw``; ``{ok: False, error}`` when there is no binary or it could
    not run. The process runs in a fresh temporary directory, never the
    file's own, with stdin closed.
    """
    exe = binary or find_ibischk()
    if not exe:
        return {"ok": False, "error": f"no ibischk: set {ENV_VAR}"}
    target = str(Path(path).resolve())
    with tempfile.TemporaryDirectory(prefix="ibischk-") as cwd:
        try:
            proc = subprocess.run(
                [exe, "-numbered", target], cwd=cwd, capture_output=True,
                text=True, errors="replace", stdin=subprocess.DEVNULL,
                timeout=timeout_s, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"ok": False, "error": f"ibischk did not run: {exc}"}
    raw = proc.stdout + proc.stderr
    return {"ok": True, "returncode": proc.returncode, "raw": raw,
            **parse_ibischk_output(raw)}
