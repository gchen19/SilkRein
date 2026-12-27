"""Which nodes a deck has, and what to say about a probe that is none of them (#845).

An operating point printed every node and never missed the one asked for; ``ac``, ``tran``
and ``dc`` came back with no data and a message that named neither the probe nor the nodes.
ngspice writes every name in lower case, so names are compared without case, and without
the ``/`` KiCad puts before a net of the root sheet.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from silkrein.core.inputs import nearest

#: How many nodes a device line has after its reference; two for every other letter.
_NODES = {"q": 3, "j": 3, "z": 3, "m": 4, "e": 4, "g": 4, "s": 4, "t": 4, "o": 4}
_GROUND = frozenset({"0", "gnd"})
_LISTED = 20


def fold(name: Any) -> str:
    return str(name).lower().lstrip("/")


def find(mapping: Mapping, name: str) -> Any:
    """``mapping``'s value for ``name`` in any case, or ``None``."""
    if name in mapping:
        return mapping[name]
    return next((v for k, v in mapping.items() if fold(k) == fold(name)), None)


def deck_nodes(deck: str) -> dict[str, str]:
    """``{folded name: name as written}`` of the nodes of the top-level device lines."""
    out: dict[str, str] = {}
    depth = 0
    for line in re.sub(r"\n[ \t]*\+", " ", deck).splitlines():
        words = line.split(";", 1)[0].replace("(", " ").replace(")", " ").split()
        if not words:
            continue
        head = words[0].lower()
        depth += (head == ".subckt") - (head == ".ends")
        if depth or not head[0].isalpha():
            continue
        if head[0] == "x":
            plain = [w for w in words[1:] if "=" not in w and w.lower() != "params:"]
            nodes = plain[:-1]
        else:
            nodes = words[1:1 + _NODES.get(head[0], 2)]
        for n in nodes:
            out.setdefault(fold(n), n)
    return out


def _listed(nodes: Mapping[str, str]) -> str:
    names = sorted((n for f, n in nodes.items() if f not in _GROUND), key=str.lower)
    more = f" and {len(names) - _LISTED} more" if len(names) > _LISTED else ""
    return ", ".join(names[:_LISTED]) + more


def faults(probes: Iterable[str], deck: str, data: Mapping | None = None) -> list[str]:
    """One sentence for each probe that is no node of the deck. ``data`` is what the run
    did return: a branch current or a node inside a subcircuit is in there."""
    nodes = deck_nodes(deck)
    have = {fold(k) for k in data or ()} | set(nodes) | _GROUND
    out = []
    for probe in probes:
        # ``v1#branch``, ``x1.out``: not on a device line; only the run can tell
        if fold(probe) in have or (data is None and re.search(r"[#.]", str(probe))):
            continue
        near = nearest(fold(probe), nodes)
        hint = f"did you mean {nodes[near]!r}? " if near else ""
        out.append(f"probe {probe!r} is not a node of the deck; {hint}nodes: {_listed(nodes)}")
    return out


def op_result(probes: Iterable[str], deck: str, data: Mapping) -> dict:
    """``ok`` and ``data`` of an operating point, with ``errors`` for a probe it lacks."""
    lost = faults(probes, deck, data)
    return {"ok": not lost, "data": data, **({"errors": lost} if lost else {})}


def no_data(probes: list[str], deck: str, log: str) -> list[str]:
    """Why a sweep wrote nothing: a probe that is no node, ground, a node with no AC level,
    or no probe at all."""
    if not probes:
        nodes = _listed(deck_nodes(deck))
        return [f"no probes requested: name the nets to record in probes; nodes: {nodes}"]
    if lost := faults(probes, deck):
        return lost
    if ground := [p for p in probes if fold(p) in _GROUND]:
        return [f"probe {p!r} is the reference node: it is 0 V and has no curve"
                for p in ground]
    said = [ln.strip() for ln in log.splitlines() if ln.strip().startswith("Error")]
    if any("out of range for db" in ln for ln in said):
        said.append("a probe has no AC level: is there a source with ac_mag_v?")
    return [f"no data was written for the probes {', '.join(map(str, probes))}", *said]
