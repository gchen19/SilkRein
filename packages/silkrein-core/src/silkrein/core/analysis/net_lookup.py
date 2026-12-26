"""Net-name lookup and the three-valued roll-up for checks asked by net (#636).

A check asked about a net that is not on the board has checked nothing, so its
roll-up must not read ``True``. The checks that take net names share one rule
for which spelling finds a net, and one for what the roll-up says when part of
the request was not checked.
"""
from __future__ import annotations

import difflib
from collections.abc import Collection, Iterable

_MAX_SUGGESTIONS = 3


def resolve_net(name: str, board_nets: Collection[str]) -> str | None:
    """The board's own spelling of ``name``: exact, then with or without a
    leading ``/`` (KiCad prefixes a hierarchical net with one). ``None`` when
    neither is on the board. Another letter case is never matched: ``vout`` and
    ``VOUT`` are two nets to KiCad."""
    for cand in (name, f"/{name}", name.lstrip("/")):
        if cand.strip("/") and cand in board_nets:
            return cand
    return None


def suggest_nets(name: str, board_nets: Collection[str]) -> list[str]:
    """Up to three board nets ``name`` may have meant: the same name in another
    case, else a net whose last path part is the same, else a close match."""
    want = name.strip("/").casefold()
    if not want:
        return []
    nets = sorted(n for n in board_nets if n)
    leaf = want.rsplit("/", 1)[-1]
    same = ([n for n in nets if n.strip("/").casefold() == want]
            or [n for n in nets if n.rsplit("/", 1)[-1].casefold() == leaf])
    if same:
        return same[:_MAX_SUGGESTIONS]
    by_fold = {n.casefold(): n for n in nets}
    close = difflib.get_close_matches(want, by_fold, n=_MAX_SUGGESTIONS, cutoff=0.7)
    return [by_fold[c] for c in close]


def net_not_found(name: str, board_nets: Collection[str], what: str = "net") -> str:
    """The sentence for a name :func:`resolve_net` did not find."""
    near = suggest_nets(name, board_nets)
    hint = f" (did you mean {' or '.join(map(repr, near))}?)" if near else ""
    return f"{what} {name!r} not found in pcb{hint}"


def by_board_net(what: str, values: dict[str, float] | None,
                 board_nets: Collection[str]) -> tuple[dict[str, float], list[dict]]:
    """``(values keyed by the board's own net names, not_checked rows)`` of the
    per-net argument ``what``. A key that finds no net is a row, and so is a
    second spelling of one net that gives it another value: the first is used."""
    keyed: dict[str, float] = {}
    not_checked: list[dict] = []
    for key, value in (values or {}).items():
        net = resolve_net(key, board_nets)
        if net is None:
            why = net_not_found(key, board_nets)
        elif keyed.setdefault(net, value) != value:
            why = (f"{key!r} is net {net!r}, already given as {keyed[net]}; "
                   f"{value} was not used")
        else:
            continue
        not_checked.append({"net": key, "why": f"{what}: {why}"})
    return keyed, not_checked


def roll_up(verdicts: Iterable[bool | None], *, complete: bool = True) -> bool | None:
    """``False`` if anything checked failed; else ``None`` if anything was not
    checked (a ``None`` verdict, ``complete=False``, or no verdict at all);
    else ``True``."""
    got = list(verdicts)
    if any(v is not None and not v for v in got):
        return False
    if not got or not complete or None in got:
        return None
    return True
