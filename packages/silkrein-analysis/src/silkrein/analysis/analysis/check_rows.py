"""What the wiring checks of single parts give back: rows, findings and what was not judged.

A row that could not be judged always says why and which figure would settle it, and
an empty check is ``not_assessed`` with a reason: neither reads as a pass.
"""
from __future__ import annotations

import re

from silkrein.analysis.analysis.checks import _strip_pad_suffix
from silkrein.analysis.analysis.graph import NetGraph

FINDINGS, NO_FINDINGS, PARTLY, NOT_ASSESSED = (
    "findings", "no_findings", "partly_assessed", "not_assessed")

_GROUND_PIN = re.compile(r"[ADPE]?GND\w*|VSS\w*")


def bare_pin_name(node: dict) -> str:
    """The name of a net's node, upper case, without the pad number kicad-cli appends and
    without KiCad's markup: ``CC_{1}`` and ``~{CS}`` read ``CC1`` and ``CS``."""
    name = _strip_pad_suffix(node.get("pinfunction") or "", str(node["pin"]))
    return re.sub(r"[_^]\{|[{}~#]", "", name).upper()


def net_role(graph: NetGraph, net: str) -> str | None:
    """``ground``, ``power`` or what ``net_kind`` says. A net on the ground (or supply) pins
    of two parts is one whatever it is called, also with a ``bidirectional`` strap pin tied
    to it, which ``net_kinds`` takes for a driver and then leaves the name to decide."""
    kind = graph.net_kind(net)
    if kind in ("ground", "power"):
        return kind
    parts: dict[bool, set[str]] = {True: set(), False: set()}
    for node in graph.nodes_on(net):
        if (node.get("pintype") or "").split("+")[0] == "power_in":
            parts[bool(_GROUND_PIN.fullmatch(bare_pin_name(node)))].add(node["ref"])
    if all(parts.values()):
        return kind
    return "ground" if len(parts[True]) > 1 else "power" if len(parts[False]) > 1 else kind


def finding(message: str, *, severity: str = "error", **more) -> dict:
    return {"status": FINDINGS, "severity": severity, "message": message, **more}


def unknown(reason: str, *needs: str, **more) -> dict:
    return {"status": NOT_ASSESSED, "reason": reason, "needs": list(needs), **more}


def fine(**more) -> dict:
    return {"status": NO_FINDINGS, **more}


def report(name: str, rows: list[dict], empty: str) -> dict:
    """``{status, <name>, findings, not_assessed}`` of ``rows``; ``empty`` is the reason
    given when there was nothing to look at, and ``none_found`` is then true: not a pass,
    and no open question about a part that is there either."""
    keys = ("ref", "refs", "pin", "net")

    def picked(status: str, *more: str) -> list[dict]:
        return [{k: r[k] for k in (*keys, *more) if k in r} for r in rows
                if r["status"] == status]

    wrong = picked(FINDINGS, "severity", "message")
    open_ = picked(NOT_ASSESSED, "reason", "needs")
    good = len(rows) - len(wrong) - len(open_)
    status = (FINDINGS if wrong else NO_FINDINGS if rows and not open_
              else PARTLY if good else NOT_ASSESSED)
    out = {"status": status, name: rows, "findings": wrong, "not_assessed": open_}
    return out if rows else {**out, "reason": empty, "none_found": True}


__all__ = [
    "FINDINGS",
    "NOT_ASSESSED",
    "NO_FINDINGS",
    "PARTLY",
    "bare_pin_name",
    "finding",
    "fine",
    "net_role",
    "report",
    "unknown",
]
