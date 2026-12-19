"""The schematic stage's refusals as :class:`SchematicBuildError` (#403).

Each builder here takes what a gate already measured and returns the error to
raise, with the message the gate always had. The gates stay where they are
(``emit_scans``, ``project_builder_options``); only the exception they raise
changed, and it is still a ``ValueError``.

:func:`refusal_result` is the MCP seam: the ``{"ok": False, "refused": True,
...}`` result ``build_project`` returns in place of a refusal, with the
structured form under ``error`` when the refusal is a ``SchematicBuildError``.
"""
from __future__ import annotations

from typing import Any

from silkroute.authoring.authoring.emit_scans import EmitBlockRefusal
from silkroute.core.sch_build_error import SchematicBuildError

__all__ = ["SchematicEmitRefusal", "SheetPlanRefusal", "declash_refusal",
           "geometric_merge_error", "net_merged_error", "net_split_error",
           "refusal_result"]

_OPEN_HINT = ("the open is the emitter's, not the spec's: change the authored poses "
              "(rotation_deg / at_mm) of the parts on the net, or pass "
              "strict_net_merge=False to ship the sheet with the open reported")
_SHORT_HINT = ("the short is the emitter's, not the spec's: change the authored poses "
               "(rotation_deg / at_mm) of the parts on the nets, or pass "
               "strict_net_merge=False to ship the sheet with the short reported")


class SheetPlanRefusal(SchematicBuildError, NotImplementedError):
    """A ``sheet_plan`` refusal that was a ``NotImplementedError`` before #403
    (the multi-unit-across-sheets gate, SR-2433); it stays one."""


class SchematicEmitRefusal(EmitBlockRefusal, SchematicBuildError):
    """An emit-block refusal (SR-2570) that wraps a :class:`SchematicBuildError`:
    the pin-tip declash ran out of re-runs and left the net merge it refuses.
    Both shapes read: ``gate`` / ``stage`` / ``items`` and ``code`` / ``nets``."""

    def __init__(self, message: str, *, cause: SchematicBuildError, gate: str,
                 stage: str, items: list) -> None:
        # Neither base's __init__ can run: each would call the other's with its
        # own signature through the MRO. Set both shapes' fields here.
        ValueError.__init__(self, message)
        self.gate, self.stage, self.items = gate, stage, list(items)
        self.files: dict = {}
        self.work_bound: dict | None = None
        self.code, self.sheet, self.hint = cause.code, cause.sheet, cause.hint
        self.parts, self.nets = cause.parts, cause.nets
        self.detail = {**cause.detail, stage: list(items)}


def declash_refusal(exc: ValueError, hits: list) -> EmitBlockRefusal:
    """SR-3114's refusal of a net merge the pin-tip declash left when it ran out of
    re-runs (``refusal_with_context``), message unchanged."""
    msg = (f"{exc} (schematic work bound: the pin-tip declash used all "
           f"{hits[0]['limit']} re-runs)")
    kw = {"gate": "strict_net_merge", "stage": "pin_tip_declash", "items": hits}
    if isinstance(exc, SchematicBuildError):
        return SchematicEmitRefusal(msg, cause=exc, **kw)
    return EmitBlockRefusal(msg, **kw)


def _refs(pins) -> list[str]:
    """The refs of ``"R1.2"``-style pin names, in first-seen order."""
    return list(dict.fromkeys(p.rsplit(".", 1)[0] for p in pins))


def _sheet_of(circuit, refs) -> str | None:
    """The one sheet every ref sits on, or ``None`` (flat, several, or unknown)."""
    sheet_of = {p.ref: p.sheet for p in getattr(circuit, "parts", None) or ()}
    sheets = {sheet_of.get(r) for r in refs}
    return next(iter(sheets)) if len(sheets) == 1 else None


def net_split_error(message: str, report: dict, circuit) -> SchematicBuildError:
    """``net_split`` for a checked partition ``report`` with ``split`` entries."""
    split = report["split"]
    refs = _refs(p for s in split for g in s["groups"] for p in g)
    return SchematicBuildError(
        "net_split", message, sheet=_sheet_of(circuit, refs), parts=refs,
        nets=[s["spec_net"] for s in split], detail={"split": split}, hint=_OPEN_HINT)


def net_merged_error(message: str, report: dict, circuit) -> SchematicBuildError:
    """``net_merged`` for a checked partition ``report`` with ``merged`` entries."""
    merged = report["merged"]
    refs = _refs(p for m in merged for pins in m["pins"].values() for p in pins)
    nets = list(dict.fromkeys(n for m in merged for n in m["spec_nets"]))
    return SchematicBuildError(
        "net_merged", message, sheet=_sheet_of(circuit, refs), parts=refs, nets=nets,
        detail={"merged": merged}, hint=_SHORT_HINT)


def geometric_merge_error(message: str, items: list) -> SchematicBuildError:
    """``net_merged`` for the SR-543 geometric NET-MERGE scan. Its items name the
    sheet FILE (as ``lethal_net_merge.items`` does) and no nets."""
    files = {it["sheet"] for it in items}
    return SchematicBuildError(
        "net_merged", message, sheet=next(iter(files)) if len(files) == 1 else None,
        detail={"items": items}, hint=_SHORT_HINT)


def refusal_result(exc: ValueError) -> dict[str, Any]:
    """The ``build_project`` tool's result for a refusal: SR-2570's
    :meth:`EmitBlockRefusal.as_result` shape, and for a :class:`SchematicBuildError`
    ``error`` is its :meth:`~SchematicBuildError.as_dict` (the prose is
    ``error["message"]``)."""
    if isinstance(exc, EmitBlockRefusal):
        out = exc.as_result()
    else:
        out = {"ok": False, "refused": True, "error": str(exc),
               "files": dict(getattr(exc, "files", None) or {})}
        if getattr(exc, "work_bound", None):
            out["work_bound"] = exc.work_bound
    if isinstance(exc, SchematicBuildError):
        out["error"] = exc.as_dict()
    return out
