"""The router brief: what an agent needs to know of a placed board to write a router for it.

Each **information set** answers one design question, can be asked for alone, and is computed
from the board and its rules, never from tracks. :func:`router_brief` returns the sets for the
agent to read; :func:`~.problem.problem` is the geometry for the program it writes. What each
set is worth was tested on human-routed boards: ``experiments/router_brief_1054`` (#1054).
"""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path

from silkrein.core.escape_plan import BoardUnreadable

from .access import escape_set
from .cuts import congestion_set
from .problem import features, problem
from .sets import grid_set, nets_set, order_set, planes_set, rules_set
from .view import View, read_view

__all__ = ["SETS", "export_router_brief", "read_view", "router_brief"]

NO_RULES = ("The sizes and clearances of the nets and the board's minima are not the designer's "
            "(ensure_project_file adds a .kicad_pro with rules). They are ")

#: name -> (the router decision it is there for, how it is computed)
SETS: dict[str, tuple[str, Callable[[View], dict]]] = {
    "features": ("what the program has to support, or refuse", features),
    "rules": ("obstacle sizes: one blocking map per track and via kind", rules_set),
    "planes": ("layers signals may use, and nets that end at a pour", planes_set),
    "nets": ("size of the job, and nets that need more than a connection", nets_set),
    "escape": ("vias in pads, neck-down, and whether an escape stage is needed", escape_set),
    "grid": ("grid step and offset, or a gridless search", grid_set),
    "congestion": ("whether room or order is the problem, and where", congestion_set),
    "order": ("price of a via, rip-up, and layer changes to expect", order_set),
}


def _wanted(sets: str | Iterable[str]) -> list[str]:
    names = sets.replace(",", " ").split() if isinstance(sets, str) else list(sets)
    names = list(SETS) if not names or "all" in names else names
    if unknown := sorted(set(names) - set(SETS)):
        said = f"unknown set(s) {', '.join(unknown)}: choose from {', '.join(SETS)}, or all"
        raise ValueError(said)
    return [n for n in SETS if n in names]


def router_brief(pcb_path: Path | str, sets: str | Iterable[str] = "all",
                 *, view: View | None = None) -> dict:
    """``{"ok", "pcb", "sets": {name: {"decides", ...figures}}}`` for the ``sets`` asked for."""
    names = _wanted(sets)
    v = view or read_view(pcb_path)
    return {"ok": True, "pcb": str(pcb_path),
            **({} if v.rules_from == "project" else {"warnings": [NO_RULES + v.rules_from]}),
            "sets": {n: {"decides": SETS[n][0], **SETS[n][1](v)} for n in names}}


def export_router_brief(pcb_path: Path | str, sets: str | Iterable[str] = "all",
                        out_dir: Path | str | None = None) -> dict:
    """:func:`router_brief`, and with ``out_dir`` also ``<board>.router_brief.json`` and
    ``<board>.router_problem.json`` there."""
    try:
        view = read_view(pcb_path)
        out = router_brief(pcb_path, sets, view=view)
    except (BoardUnreadable, ValueError) as exc:
        return {"ok": False, "pcb": str(pcb_path), "reason": str(exc)}
    if out_dir:
        folder, stem = Path(out_dir), Path(pcb_path).stem
        folder.mkdir(parents=True, exist_ok=True)
        files = {"brief": folder / f"{stem}.router_brief.json",
                 "problem": folder / f"{stem}.router_problem.json"}
        files["brief"].write_text(json.dumps(out, indent=1) + "\n")
        files["problem"].write_text(json.dumps(problem(view)) + "\n")
        out["files"] = {k: str(p) for k, p in files.items()}
    return out
