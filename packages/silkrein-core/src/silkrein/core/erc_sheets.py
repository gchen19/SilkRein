"""File each ERC finding under the sheet its items are drawn on (#547).

``kicad-cli sch erc`` groups its JSON findings by sheet, but not every check says which
sheet it was looking at: on KiCad 10.0.9 ``wire_dangling`` and
``unconnected_wire_endpoint`` come out under the root sheet ``/`` wherever the wire is.
The position and the item's UUID are right, so the sheet can be read back from the
files: a finding under ``/`` whose items are all drawn on one other sheet is moved
there, with ``reported_sheet`` holding KiCad's path.

A finding stays where KiCad put it when that is not certain — an item on the root, on
no sheet, on two sheets (a file drawn twice in the hierarchy, or UUIDs repeated between
files), or items on different sheets. The report file on disk is KiCad's own and is not
rewritten.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import sexpr

__all__ = ["file_findings_by_sheet"]

_UUID_NODE = re.compile(r'\(uuid\s+"?([0-9a-fA-F-]{36})"?\)')


def _children(tree: list) -> list[tuple[str, str]]:
    """``(uuid, Sheetfile)`` of every sheet symbol on a sheet."""
    out = []
    for node in sexpr.find_all(tree, "sheet"):
        name = next((str(p[2]) for p in sexpr.find_all(node, "property")
                     if len(p) > 2 and str(p[1]) == "Sheetfile"), "")
        uid = str(sexpr.value_of(node, "uuid", ""))
        if uid and name:
            out.append((uid, name))
    return out


def _uuids_by_sheet(root: Path) -> dict[str, set[str]]:
    """``{uuid path: item UUIDs}`` for every sheet instance under ``root``. The paths
    are the report's ``uuid_path`` without the root file's own UUID in front."""
    texts: dict[Path, tuple[set[str], list[tuple[str, str]]]] = {}
    out: dict[str, set[str]] = {}
    stack: list[tuple[Path, str, tuple[Path, ...]]] = [(root, "", ())]
    while stack:
        path, at, above = stack.pop()
        if path in above:                      # a file that contains itself
            continue
        if path not in texts:
            text = path.read_text(encoding="utf-8")
            texts[path] = (set(_UUID_NODE.findall(text)), _children(sexpr.loads(text)))
        uuids, children = texts[path]
        out[at] = uuids
        stack.extend((path.parent / name, f"{at}/{uid}", (*above, path))
                     for uid, name in children)
    return out


def _sheet_of(violation: dict, drawn: dict[str, set[str]]) -> str | None:
    """The one sheet every item of ``violation`` is on, or ``None``."""
    found: set[str] = set()
    for item in violation.get("items") or ():
        on = [at for at, uuids in drawn.items() if item.get("uuid") in uuids]
        if len(on) != 1:
            return None
        found.add(on[0])
    return found.pop() if len(found) == 1 else None


def file_findings_by_sheet(report: dict, sch_path: Path | str) -> dict:
    """``report`` (parsed, changed in place) with the findings KiCad left on the root
    filed under the sheet they are on. Unreadable files leave it as it was."""
    sheets = report.get("sheets") or []
    root = next((s for s in sheets if s.get("path") == "/"), None)
    if root is None or len(sheets) < 2 or not root.get("violations"):
        return report
    try:
        drawn = _uuids_by_sheet(Path(sch_path))
    except (OSError, ValueError):
        return report
    prefix = str(root.get("uuid_path", ""))
    by_path = {str(s.get("uuid_path", "")).removeprefix(prefix): s for s in sheets}
    stay = []
    for violation in root["violations"]:
        target = by_path.get(_sheet_of(violation, drawn) or "", root)
        if target is root:
            stay.append(violation)
        else:
            target.setdefault("violations", []).append({**violation, "reported_sheet": "/"})
    root["violations"] = stay
    return report
