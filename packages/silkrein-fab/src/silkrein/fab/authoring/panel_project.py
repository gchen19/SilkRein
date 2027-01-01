"""The panel's ``.kicad_pro`` — the source board's rules, re-keyed per copy (SR-2712).

:func:`.panelize.panelize` gives every board copy its own nets, named
``<net>_<k>`` (see :func:`copy_net_name`), so the ratsnest never joins ``VIN`` on
board 1 to ``VIN`` on board 4. KiCad resolves a net's class from the project's
``netclass_patterns`` and ``netclass_assignments`` by NAME, so the source's entries
(``VIN``, ``Z50_RF_FEED``) match nothing on the panel and every copy's net is graded
as Default: a class narrower than Default picks up clearance violations the board
does not have alone, and a wider class's clearance is silently dropped.

The panel project therefore carries each source pattern once per copy with the
copy's suffix appended (``VIN`` -> ``VIN_1``, ``VIN_2``; ``PWR_*`` -> ``PWR_*_1``…)
and each explicit assignment re-keyed the same way. Appending the literal suffix is
exact for KiCad's wildcard patterns: ``p`` matches ``n`` iff ``p_k`` matches ``n_k``,
and ``p_k`` cannot match another copy's ``n_j``. Measured on kicad-cli 10.0.0: a
6 mm-clearance ``Power`` class on ``VIN`` gives the 2-copy panel twice the single
board's clearance violations under per-copy patterns, ``VIN_?``, ``VIN_*``, a
``VIN_[0-9]+`` regex and per-copy ``netclass_assignments`` alike, and NONE under the
source's own ``VIN`` pattern. (A regex pattern with a top-level ``|`` or a ``$``
anchor does not survive a literal suffix; such a pattern is carried but may not
match.)
"""
from __future__ import annotations

import copy as _copy
import json
from pathlib import Path
from typing import Any

from silkrein.core.authoring.dru_build_rules import carry_build_rules
from silkrein.core.kicad_files import read_project


def copy_net_name(name: str, k: int) -> str:
    """Copy ``k``'s (1-based) name for the source net ``name``."""
    return f"{name}_{k}" if name else ""


def _per_copy_patterns(patterns: Any, count: int) -> list:
    rows = [r for r in patterns or [] if isinstance(r, dict) and isinstance(r.get("pattern"), str)]
    return [{**row, "pattern": copy_net_name(row["pattern"], k)}
            for k in range(1, count + 1) for row in rows]


def _per_copy_assignments(assigned: Any, count: int) -> dict | None:
    if not isinstance(assigned, dict) or not assigned:
        return None
    return {copy_net_name(net, k): _copy.deepcopy(cls)
            for k in range(1, count + 1) for net, cls in assigned.items() if net}


def board_copy_classes(source_ns: dict, count: int) -> tuple[list, dict | None]:
    """``(netclass_patterns, netclass_assignments)`` for ``count`` board copies."""
    return (_per_copy_patterns(source_ns.get("netclass_patterns"), count),
            _per_copy_assignments(source_ns.get("netclass_assignments"), count))


def _read_net_settings(source_pcb: Path) -> dict:
    try:
        doc = read_project(source_pcb.with_suffix(".kicad_pro"))
    except (OSError, ValueError):
        return {}
    ns = doc.get("net_settings") if isinstance(doc, dict) else None
    return ns if isinstance(ns, dict) else {}


def carry_board_classes(project: dict, source_pcb: Path, count: int) -> dict:
    """Put the board copies' classes into ``project`` (a panel ``.kicad_pro`` doc
    built from the source's), ahead of whatever patterns it already holds."""
    source_ns = _read_net_settings(source_pcb)
    patterns, assigned = board_copy_classes(source_ns, count)
    ns = project.setdefault("net_settings", {})
    # The source's own rows name source nets, which the panel no longer has; keep
    # only rows the caller added (the coupon lanes' classes).
    stale = source_ns.get("netclass_patterns") or []
    ns["netclass_patterns"] = patterns + [
        p for p in ns.get("netclass_patterns") or []
        if isinstance(p, dict) and p not in stale]
    ns["netclass_assignments"] = assigned
    return project


def write_panel_project(source_pcb: Path | str, panel_pcb: Path | str,
                        count: int) -> Path | None:
    """Write ``panel_pcb``'s ``.kicad_pro`` (and copy the source's ``.kicad_dru``).

    ``None`` — and nothing written — when the source has no readable project:
    the panel is then graded the way the source is, under KiCad's built-ins.
    """
    source_pcb, panel_pcb = Path(source_pcb), Path(panel_pcb)
    try:
        doc = read_project(source_pcb.with_suffix(".kicad_pro"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    doc.setdefault("meta", {"version": 3})["filename"] = f"{panel_pcb.stem}.kicad_pro"
    doc.pop("sheets", None)
    carry_board_classes(doc, source_pcb, count)
    pro = panel_pcb.with_suffix(".kicad_pro")
    pro.write_text(json.dumps(doc, indent=2) + "\n")
    copy_rules_file(source_pcb, panel_pcb)
    return pro


def copy_rules_file(source_pcb: Path, panel_pcb: Path) -> None:
    dru = source_pcb.with_suffix(".kicad_dru")
    if dru.is_file():
        panel_pcb.with_suffix(".kicad_dru").write_text(dru.read_text())
        carry_build_rules(source_pcb, panel_pcb)      # which of them a build wrote


__all__ = ["board_copy_classes", "carry_board_classes", "copy_net_name",
           "copy_rules_file", "write_panel_project"]
