"""Ways a footprint can be wrong, done to KiCad's own footprints (#575).

Every mutation takes the parsed S-expression of a ``.kicad_mod``, changes a copy and
returns it, or None when the footprint has nothing of the kind to change.
"""
from __future__ import annotations

import copy
import functools
import math
from collections.abc import Callable
from pathlib import Path

import sexpdata
from silkroute.core import sexpr
from silkroute.parts.footprints.diff import exposed_lands
from silkroute.parts.footprints.parse import parse_kicad_mod

Mutation = Callable[[list], "list | None"]


def _pads(root: list) -> list[list]:
    """Numbered copper pads."""
    return [c for c in root[1:] if isinstance(c, list) and sexpr.tag_of(c) == "pad"
            and str(c[1]) and any(str(x).endswith(".Cu") for x in sexpr.first(c, "layers")[1:])]


def _all_pads(root: list) -> list[list]:
    return [c for c in root[1:] if isinstance(c, list) and sexpr.tag_of(c) == "pad"]


def _area(node: list) -> float:
    size = sexpr.first(node, "size")
    return float(size[1]) * float(size[2])


def numbers(root: list) -> list[str]:
    return list(dict.fromkeys(str(p[1]) for p in _pads(root)))


def _exposed(root: list) -> set[str]:
    return exposed_lands(parse_kicad_mod(Path("x"), text=sexpdata.dumps(root)))


def _middle(root: list) -> tuple[float, float]:
    ats = [sexpr.first(p, "at") for p in _pads(root)]
    xs, ys = [float(a[1]) for a in ats], [float(a[2]) for a in ats]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


def _move(root: list, to: Callable[[float, float], tuple[float, float]],
          turn: float = 0) -> list:
    """Every pad's centre through ``to``, about the middle of the leads."""
    out = copy.deepcopy(root)
    cx, cy = _middle(root)
    for p in _all_pads(out):
        at = sexpr.first(p, "at")
        x, y = to(float(at[1]) - cx, float(at[2]) - cy)
        at[1:] = [x + cx, y + cy, ((float(at[3]) if len(at) > 3 else 0.0) + turn) % 360]
    return out


def _mirror(root: list, to: Callable[[float, float], tuple[float, float]]) -> list | None:
    """None with a custom pad, whose outline would have to be mirrored too, and with
    leads in one row, which a mirror along the row leaves where they are."""
    out = _move(root, to)
    same = all(math.dist(sexpr.first(a, "at")[1:3], sexpr.first(b, "at")[1:3]) < 0.01
               for a, b in zip(_pads(root), _pads(out), strict=True))
    return None if same or any(str(p[3]) == "custom" for p in _pads(root)) else out


def _renumber(root: list, names: dict[str, str]) -> list:
    out = copy.deepcopy(root)
    for p in _pads(out):
        p[1] = names.get(str(p[1]), str(p[1]))
    return out


def swap(i: int, j: int, root: list) -> list | None:
    names = numbers(root)
    if max(i, j) >= len(names):
        return None
    return _renumber(root, {names[i]: names[j], names[j]: names[i]})


def count_from(k: int, root: list) -> list | None:
    """The leads counted from another one."""
    names = [n for n in numbers(root) if n not in _exposed(root)]
    k = k or len(names) // 4                    # 0: from the next side of a square
    if len(names) < 4 or not k:
        return None
    return _renumber(root, dict(zip(names, names[k:] + names[:k], strict=True)))


def _tab(root: list) -> list | None:
    """The largest pad of a tab family: its own number or a lead's."""
    big = max(_pads(root), key=_area)
    return big if str(big[1]) in _exposed(root) else None


def tab_on(i: int, root: list) -> list | None:
    """The exposed pad or tab, but not its lead, on another lead's number."""
    out = copy.deepcopy(root)
    tab, names = _tab(out), numbers(out)
    if tab is None or i >= len(names) or str(tab[1]) == names[i]:
        return None
    tab[1] = names[i]
    return out


def without_exposed_pad(root: list) -> list | None:
    out = copy.deepcopy(root)
    tab = _tab(out)
    if tab is None:
        return None
    out.remove(tab)
    return out


def without_lead(i: int, root: list) -> list | None:
    out = copy.deepcopy(root)
    leads = [p for p in _pads(out) if str(p[1]) not in _exposed(root)]
    if i >= len(leads):
        return None
    out.remove(leads[i])
    return out


def shifted(degrees: int, root: list) -> list:
    """All pads 1.2 mm beside the body, turned against it or not."""
    turned = turned_pads(degrees, root) if degrees else root
    return _move(turned, lambda x, y: (x + 1.0, y + 0.7))


def turned_pads(degrees: int, root: list) -> list:
    """The pads turned, the drawing with its marks left as it is."""
    turns = {90: lambda x, y: (y, -x), 180: lambda x, y: (-x, -y), 270: lambda x, y: (-y, x)}
    return _move(root, turns[degrees], degrees)


def rows_apart(by: float, root: list) -> list:
    return _move(root, lambda x, y: (x + (by if x > 0.01 else -by if x < -0.01 else 0.0), y))


MUTATIONS: dict[str, Mutation] = {
    "pins 1 and 2 swapped": functools.partial(swap, 0, 1),
    "pins 1 and 3 swapped": functools.partial(swap, 0, 2),
    "pins 2 and 3 swapped": functools.partial(swap, 1, 2),
    "pins 3 and 4 swapped": functools.partial(swap, 2, 3),
    "mirrored left to right": lambda r: _mirror(r, lambda x, y: (-x, y)),
    "mirrored top to bottom": lambda r: _mirror(r, lambda x, y: (x, -y)),
    "counted from pin 2": functools.partial(count_from, 1),
    "counted from the next side": functools.partial(count_from, 0),
    "beside the body": functools.partial(shifted, 0),
    "beside the body, turned 90": functools.partial(shifted, 90),
    "beside the body, turned 180": functools.partial(shifted, 180),
    "marks at the wrong end": functools.partial(turned_pads, 180),
    "marks at the wrong side": functools.partial(turned_pads, 90),
    "rows too far apart": functools.partial(rows_apart, 1.0),
    "rows too close": functools.partial(rows_apart, -0.7),
    "tab on the first pin": functools.partial(tab_on, 0),
    "tab on the second pin": functools.partial(tab_on, 1),
    "tab on the third pin": functools.partial(tab_on, 2),
    "no exposed pad": without_exposed_pad,
    "first lead lost": functools.partial(without_lead, 0),
    "third lead lost": functools.partial(without_lead, 2),
}

__all__ = ["MUTATIONS", "Mutation", "numbers"]
