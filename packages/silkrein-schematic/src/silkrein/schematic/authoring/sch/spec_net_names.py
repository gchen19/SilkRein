"""The spec's name of a net that its sheet draws as a bare wire (#366).

A rule-drawn sheet puts no label on a net that stays on it, so KiCad, and a reader of the sheet,
know it by one of its pins: ``Net-(U1-BOOT0)``. ``build_project`` keeps the pairs in
``<name>.kicad_mcp.board.json``, and :func:`restore` gives such a net its own name back.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from silkrein.core import sexpr


def _recorded(sch_path: Path) -> dict[str, str]:
    """``{KiCad's name: the spec's}`` of the build record beside the sheet."""
    try:
        record = json.loads(sch_path.with_name(f"{sch_path.stem}.kicad_mcp.board.json").read_text())
        return {str(kicad): str(spec) for spec, kicad in record["net_names"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _pin_names(tree: list, parts: list[dict]) -> dict[tuple[str, str], str]:
    """``{(ref, pad): the name of the pin}``."""
    named: dict[str, dict[str, str]] = {}
    for top in sexpr.find_all(sexpr.first(tree, "lib_symbols") or [], "symbol"):
        named[str(top[1])] = {
            str(sexpr.value_of(pin, "number")): str(sexpr.value_of(pin, "name", ""))
            for unit in sexpr.find_all(top, "symbol") for pin in sexpr.find_all(unit, "pin")}
    return {(p["ref"], pad): name for p in parts
            for pad, name in named.get(p["lib_id"], {}).items()}


def restore(nets: list[dict], sch_path: Path, tree: list, parts: list[dict]) -> None:
    """Rename, in place, each net without a label that the build record knows by one of its
    pins. A name another net of the sheet has is left alone."""
    known = {k: v for k, v in _recorded(sch_path).items() if k.startswith("Net-(")}
    if not known:
        return
    names, used = _pin_names(tree, parts), {n["name"] for n in nets}
    for net in nets:
        if not net["name"].startswith("Net-("):
            continue
        said = {known[k] for ref, pad in net["nodes"]
                for k in _spellings(ref, pad, names) if k in known}
        if len(said) == 1 and not said & used:
            net["name"] = said.pop()
            used.add(net["name"])


def _spellings(ref: str, pad: str, names: Mapping[tuple[str, str], str]) -> tuple[str, ...]:
    """What KiCad may call a net after this pin."""
    name = names.get((ref, pad), "")
    return f"Net-({ref}-Pad{pad})", f"Net-({ref}-{name})", f"Net-({ref}-{name}-Pad{pad})"
