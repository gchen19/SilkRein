"""A result in types JSON has, before anything can write it as text (#846).

FastMCP and ``json.dumps(..., default=str)`` turn a type they do not know into ``str``. A
``numpy.bool`` then arrives as ``"False"``, which every client reads as true.
"""
from __future__ import annotations

from typing import Any


def _numpy(value: Any) -> bool:
    return type(value).__module__.partition(".")[0] == "numpy"


def _key(key: Any) -> Any:
    return key.item() if _numpy(key) and hasattr(key, "item") else key


def plain(value: Any) -> Any:
    """``value`` with each numpy scalar and array in it as Python's own type. What holds none
    comes back as the same object."""
    if isinstance(value, dict):
        out = {_key(k): plain(v) for k, v in value.items()}
        same = all(a is b for a, b in zip(out.values(), value.values(), strict=False)) and (
            not any(map(_numpy, value)))
        return value if same else out
    if type(value) in (list, tuple):
        items = [plain(v) for v in value]
        return value if all(a is b for a, b in zip(items, value, strict=True)) else items
    if _numpy(value) and hasattr(value, "tolist"):
        return value.tolist()           # a scalar gives the scalar, an array its lists
    return value


def fallback(value: Any) -> Any:
    """``json.dumps(default=...)``: a numpy value as JSON's type, anything else as text."""
    out = plain(value)
    return str(value) if out is value else out
