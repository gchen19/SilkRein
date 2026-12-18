"""The routing constraints a board declares in its own project files (#338).

``orchestrator.autoroute`` routes under three sets of rules that a spec
declares and the project persists in ``<stem>.kicad_dru`` / ``<stem>.kicad_pro``:

* ``si_impedance_widths`` — the SR-544 controlled-impedance track widths;
* ``board_keepouts`` — the SR-547 ``allow_nets`` keep-out corridors;
* ``isolation_rules`` — the SR-751 class-to-class isolation spacing.

Only the MCP tools used to read them, so every library caller of the router
(a backend's ``route_pcb``, the routability oracle, a script) routed without
them. :func:`fill_from_board` reads whichever set the caller left as ``None``,
and :func:`reads_board_constraints` does that for ``orchestrator.autoroute``.
"""
from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Iterable
from pathlib import Path


def read_board_constraints(pcb: Path | str) -> dict[str, list]:
    """All three sets, read off ``pcb``'s project. A board with none gets ``[]`` each.

    Raises :class:`silkroute.core.analysis.pdn_parse.NetsNotReadable` (SR-1931)
    when the board has ``allow_nets`` keep-outs and no pad names a net.
    """
    return fill_from_board(pcb, None, None, None)


def fill_from_board(
    pcb: Path | str,
    si_impedance_widths: Iterable | None,
    isolation_rules: Iterable | None,
    board_keepouts: Iterable | None,
) -> dict[str, list]:
    """The caller's sets, with each ``None`` read off ``pcb``'s project.

    An explicit value, ``[]`` included, is kept as given: ``[]`` means "route
    without this set". Raises ``NetsNotReadable`` as :func:`read_board_constraints`.
    """
    from silkroute.core.board_route_rules import (
        board_keepouts_from_project,
        impedance_rules_from_dru,
    )

    from .isolation_dsn import isolation_rules_from_project
    pcb = Path(pcb)
    return {
        "si_impedance_widths": list(si_impedance_widths) if si_impedance_widths is not None
        else impedance_rules_from_dru(pcb.with_suffix(".kicad_dru")),
        "isolation_rules": list(isolation_rules) if isolation_rules is not None
        else isolation_rules_from_project(pcb),
        "board_keepouts": list(board_keepouts) if board_keepouts is not None
        else board_keepouts_from_project(pcb),
    }


_SETS = ("si_impedance_widths", "isolation_rules", "board_keepouts")


def reads_board_constraints(route: Callable[..., dict]) -> Callable[..., dict]:
    """Make ``route(pcb, …)`` read each of :data:`_SETS` its caller left ``None``.

    The sets are read off ``pcb``'s project before ``route`` runs; an empty set
    reaches it as ``None``, so a board that declares nothing routes exactly as
    before. A board with ``allow_nets`` keep-outs whose pads name no net is
    refused, ``stage: "read_board_nets"``, without calling ``route`` (SR-1931).
    """
    from silkroute.core.analysis.pdn_parse import NetsNotReadable
    sig = inspect.signature(route)

    @functools.wraps(route)
    def wrapper(*args, **kwargs) -> dict:
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        pcb = bound.arguments["pcb"]
        try:
            got = fill_from_board(pcb, *(bound.arguments[k] for k in _SETS))
        except NetsNotReadable as exc:
            return {"ok": False, "stage": "read_board_nets", "pcb_in": str(pcb),
                    "error": "board_nets_not_readable", "reason": str(exc)}
        bound.arguments.update({k: got[k] or None for k in _SETS})
        return route(*bound.args, **bound.kwargs)
    return wrapper
