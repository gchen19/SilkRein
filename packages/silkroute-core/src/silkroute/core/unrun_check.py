"""SR-3328 — a check that could not run is not the same as a check that is broken.

Many verification steps are best-effort: a missing kicad-cli, a board with no
project beside it or an unreadable file must not sink the tool that asked, so
they catch broadly and return a ``{"checked": False, "reason": …}`` record.
The same ``except Exception`` also caught every *defect in the check itself* —
a ``TypeError``, a moved import, a third-party ``ZeroDivisionError`` (SR-3307) —
and reported it in exactly the same words, so a check that had stopped working
read "not checked" forever.

:func:`unrun` builds that record and tells the two apart. Each site names the
failure classes it expects (``expected=``); anything else also gets

    "check_error": {"type": "TypeError", "message": "…",
                    "raised_at": "func, file.py:123"}

and one ``logging`` warning with the traceback. Nothing is raised and the
record's existing keys are unchanged, so a caller that only reads ``checked`` /
``reason`` sees what it saw before. :func:`check_error_warning` is the sentence
a caller with a ``warnings`` list appends.

A site whose un-run report has its own shape — an ``error`` field, a warning
string, a ``pkg.errors`` entry (SR-3354) — keeps that shape and calls :func:`mark`
beside it, which adds the same ``check_error`` and returns the same sentence.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: The key that marks a record whose check failed for an UNEXPECTED reason.
CHECK_ERROR_KEY = "check_error"

#: What an external tool or a file legitimately does: kicad-cli is missing
#: (``KiCadCliNotFoundError`` is a ``FileNotFoundError``), a path does not exist
#: or cannot be read, the tool timed out or could not be started.
TOOL_FAILURES: tuple[type[BaseException], ...] = (OSError, subprocess.SubprocessError)


def raised_at(exc: BaseException) -> str:
    """``"func, file.py:line"`` of the innermost frame, or ``""`` with no traceback."""
    tb = exc.__traceback__
    if tb is None:
        return ""
    while tb.tb_next is not None:
        tb = tb.tb_next
    code = tb.tb_frame.f_code
    return f"{code.co_name}, {Path(code.co_filename).name}:{tb.tb_lineno}"


def unrun(exc: BaseException, *,
          expected: tuple[type[BaseException], ...] = (),
          what: str = "check", key: str = "checked", reason: str | None = None,
          limit: int | None = 300, **fields: Any) -> dict[str, Any]:
    """The record of a check that raised ``exc`` instead of running.

    ``{**fields, key: False, "reason": …}``; ``reason`` defaults to
    ``"ExcType: message"`` and is cut to ``limit`` characters. When ``exc`` is
    not one of ``expected`` the record also carries ``check_error`` and the
    traceback is logged under ``what``."""
    text = f"{type(exc).__name__}: {exc}" if reason is None else reason
    rec: dict[str, Any] = {**fields, key: False,
                           "reason": text if limit is None else text[:limit]}
    mark(rec, exc, expected=expected, what=what)
    return rec


def mark(rec: dict[str, Any], exc: BaseException, *,
         expected: tuple[type[BaseException], ...] = (),
         what: str = "check") -> list[str]:
    """Mark ``rec`` — a report the site shapes itself — when ``exc`` is a defect.

    When ``exc`` is not one of ``expected``: ``rec`` gains ``check_error`` (in
    place), the traceback is logged under ``what``, and the warning sentence
    comes back as a one-item list for the caller's ``warnings`` / ``errors``.
    An expected failure changes nothing and returns ``[]``. Pass ``{}`` where
    the report is only a string."""
    if isinstance(exc, expected):
        return []
    rec[CHECK_ERROR_KEY] = {"type": type(exc).__name__,
                            "message": str(exc)[:300],
                            "raised_at": raised_at(exc)}
    logger.warning("%s raised an unexpected %s — a defect in the check, not "
                   "a verdict", what, type(exc).__name__, exc_info=exc)
    return check_error_warnings(rec, what)


def check_error(rec: object) -> dict | None:
    """``rec``'s ``check_error`` entry, or ``None`` (also for a non-dict)."""
    err = rec.get(CHECK_ERROR_KEY) if isinstance(rec, dict) else None
    return err if isinstance(err, dict) else None


def check_error_warning(rec: object, what: str) -> str | None:
    """The warning for a record whose check failed unexpectedly, else ``None``."""
    err = check_error(rec)
    if err is None:
        return None
    where = f", raised in {err['raised_at']}" if err.get("raised_at") else ""
    return (f"{what}: the check itself FAILED with an unexpected {err['type']} "
            f"({err['message']}{where}) — this is a defect in the check, not a "
            "finding about the design; nothing was checked")


def check_error_warnings(rec: object, what: str) -> list[str]:
    """:func:`check_error_warning` as a list (empty when there is nothing to say)."""
    msg = check_error_warning(rec, what)
    return [msg] if msg else []


__all__ = ["CHECK_ERROR_KEY", "TOOL_FAILURES", "check_error", "check_error_warning",
           "check_error_warnings", "mark", "raised_at", "unrun"]
