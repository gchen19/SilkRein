"""Structured errors for "this schematic cannot be built" (#403).

The schematic stage used to refuse with a bare ``ValueError`` whose net, pins
and sheet lived only in the sentence, and it overrode an authored input
without a word. Two shapes fix that:

* :class:`SchematicBuildError` — the build stops. It is a ``ValueError``, so
  every ``except ValueError`` written before it still catches it, and
  ``str(exc)`` is still the prose message.
* :func:`override_row` — the build goes on, but an authored input was not
  honoured. Rows are collected in the result's ``schematic_overrides``.

``code`` is the stable part: callers branch on it, never on the message.
This module lives in ``core`` so the schematic engine, the authoring layer
and the server can all raise and read it.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = ["CODES", "SchematicBuildError", "override_row"]

#: code -> one-line meaning. Add a code here before raising it.
CODES: dict[str, str] = {
    "net_split": "the emitted schematic opens a spec net",
    "no_connect_pin": "a spec net is on a pin its symbol types no_connect, "
                      "which KiCad never joins to a net",
    "node_without_pad": "a spec net is on a pin the part's footprint has no "
                        "pad for",
    "supply_pin_unwired": "a supply or ground pin of a part is in no net and is "
                          "not declared open",
    "net_merged": "the emitted schematic shorts two spec nets",
    "pose_invalid": "an authored schematic pose is not a usable value",
    "pose_conflict": "two pinned symbols overlap",
    "pose_off_sheet": "a pinned symbol does not fit on its sheet",
    "pose_unroutable": "the pinned poses leave a net that cannot be wired "
                       "or labelled without an open or a short",
    "sheet_over_capacity": "a sheet holds more than it can draw and may "
                           "not be split",
    "sheet_plan": "the sheets cannot be planned as the spec asks",
    "motif_not_applicable": "a declared motif cannot be formed by its "
                            "cluster's parts",
    "stopped_on_request": "the build was asked to stop before its search had "
                          "a schematic to write",
}


class SchematicBuildError(ValueError):
    """The schematic stage cannot build what the spec asks for.

    ``code`` is a key of :data:`CODES`; ``sheet`` the sheet it happened on
    (``None`` for a flat spec or a whole-design error); ``parts`` / ``nets``
    the refs and net names involved; ``detail`` anything code-specific
    (JSON-serialisable); ``hint`` what to change in the spec.
    """

    def __init__(self, code: str, message: str, *, sheet: str | None = None,
                 parts: Iterable[str] = (), nets: Iterable[str] = (),
                 detail: Mapping[str, Any] | None = None,
                 hint: str | None = None) -> None:
        if code not in CODES:
            raise KeyError(code)
        super().__init__(message)
        self.code = code
        self.sheet = sheet
        self.parts = tuple(parts)
        self.nets = tuple(nets)
        self.detail = dict(detail or {})
        self.hint = hint

    def as_dict(self) -> dict[str, Any]:
        """The JSON form a tool result carries under ``error``."""
        return {"code": self.code, "meaning": CODES[self.code],
                "message": str(self), "sheet": self.sheet,
                "parts": list(self.parts), "nets": list(self.nets),
                "detail": self.detail, "hint": self.hint}


def override_row(part: str, key: str, asked: Any, got: Any,
                 reason: str, *, sheet: str | None = None) -> dict[str, Any]:
    """One ``schematic_overrides`` row: the engine did not honour ``key`` on
    ``part`` (it asked for ``asked`` and got ``got``), and why."""
    return {"part": part, "key": key, "asked": asked, "got": got,
            "reason": reason, "sheet": sheet}
