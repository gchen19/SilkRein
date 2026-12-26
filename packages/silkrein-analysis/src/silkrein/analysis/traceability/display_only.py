"""A tool result with data that may be shown but not stored (Mouser's API terms, section 4).

The part-search tools mark such data with ``display_only: true``. A trace is a file, so a
check on such a result keeps no copy of it, and may read only a true/false out of it.
"""
from __future__ import annotations

from typing import Any


def _marked(node: Any) -> bool:
    return isinstance(node, dict) and bool(
        node.get("display_only") or node.get("mouser_pn")
        or str(node.get("source") or "").lower() == "mouser")


def holds(node: Any) -> bool:
    """Is any part of a result marked as not to be stored?"""
    if _marked(node):
        return True
    inner = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
    return any(map(holds, inner))


def refusal(result: dict, path: str, value: Any) -> str | None:
    """Why the ``value`` read at ``path`` may not go into a trace, or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    node: Any = result
    inside = _marked(node)
    for seg in path.split("."):
        if isinstance(node, dict):
            node = node.get(seg)
        elif isinstance(node, list) and seg.lstrip("-").isdigit():
            node = node[int(seg)]
        else:
            break
        inside = inside or _marked(node)
    if not (inside or (isinstance(node, (dict, list)) and holds(node))):
        return None
    return (f"{path!r} reads a value from data that may be shown but not stored (Mouser's API "
            f"terms, section 4). Name a true/false field, such as ok, or run the search "
            f"without Mouser")


__all__ = ["holds", "refusal"]
