"""The BGA escape plan, as the router's fanout reads it (SR-3089, epic SR-3084).

Fanout (``autorouter.fanout_stage`` / ``fanout_caps``, package route, L1) stamps
escape copper by the plan layout's escape report makes (``authoring.pcb.
bga_escape``, package layout, L2). Route may not import layout, so it reads the
plan through this interface, and layout implements it:

* :class:`EscapePlanner` — the three reads fanout needs: the placed board, the
  escape report and the per-ball via-site check. ``authoring.pcb.bga_escape``
  defines ``LayoutEscapePlanner`` and :func:`register` s one when it is
  imported; a caller can also hand one to ``fanout_board(planner=...)``.
* :class:`BoardUnreadable` — what reading the board raises; layout's
  ``placement_board.BoardUnreadable`` is this class.
* :func:`in_cap_box` — the one box test shared by fanout's back-side cap step
  and the placer's model of it (SR-3005). It is geometry, so it lives here and
  ``bga_escape`` re-exports it.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Protocol

__all__ = ["CAP_BOX_TOL", "BoardUnreadable", "EscapePlanner", "NoEscapePlanner",
           "in_cap_box", "planner", "register"]


class BoardUnreadable(ValueError):
    """The board gave the placement tools nothing to check."""


class EscapePlanner(Protocol):
    """What fanout reads of the escape plan. Layout implements it."""

    def read_placed_board(self, pcb: Path) -> Any:
        """The placed board at ``pcb``; raises :class:`BoardUnreadable`."""

    def report_bga_escape(self, pcb: Path, *, fab_profile: str | None,
                          board: Any) -> dict:
        """``report_bga_escape``'s report on ``board`` (the board read from ``pcb``)."""

    def via_site_checker(self, pcb: Path, *, board: Any,
                         ) -> tuple[Callable[..., Any], dict]:
        """``(check, arrays)``: the per-ball site check and the board's area arrays."""


class NoEscapePlanner(RuntimeError):
    """Fanout asked for the escape plan and no planner is registered."""

    def __init__(self) -> None:
        super().__init__(
            "no BGA escape planner is registered: import "
            "kicad_mcp.authoring.pcb.bga_escape before fanning out, or pass "
            "fanout_board(planner=bga_escape.LayoutEscapePlanner())")


# The one registered planner, in a box so ``register`` needs no ``global``.
_registered: list[EscapePlanner] = []


def register(impl: EscapePlanner) -> None:
    """Make ``impl`` the planner :func:`planner` returns (the last one wins)."""
    _registered[:] = [impl]


def planner() -> EscapePlanner:
    """The registered planner. Raises :class:`NoEscapePlanner` when none is:
    nothing has imported ``kicad_mcp.authoring.pcb.bga_escape`` (layout) yet."""
    if not _registered:
        raise NoEscapePlanner
    return _registered[0]


# SR-3005: how far past the edge of the fanout's cap box a pad centre may sit
# and still be in it. Grown by a pitch, the box edge lands on a lattice point a
# cap pad often takes, where float rounding decides; the placer and the fanout
# share this test so they never disagree on such a cap (b's C31 did).
CAP_BOX_TOL = 1e-6


def in_cap_box(box: tuple[float, float, float, float], grow: float,
               points: Iterable[tuple[float, float]]) -> bool:
    """SR-3005: every ``(x, y)`` of ``points`` (footprint frame) lies inside
    ``box`` = ``(x0, y0, x1, y1)`` grown by ``grow`` on every side, within
    :data:`CAP_BOX_TOL` — the one box test of the back-side cap step
    (``fanout_caps.backside_caps``) and of the placer's model of it
    (``decap_underside_assign._Ctx.fanout_sees``)."""
    x0, y0, x1, y1 = box
    lo_x, lo_y = x0 - grow - CAP_BOX_TOL, y0 - grow - CAP_BOX_TOL
    hi_x, hi_y = x1 + grow + CAP_BOX_TOL, y1 + grow + CAP_BOX_TOL
    return all(lo_x <= x <= hi_x and lo_y <= y <= hi_y for x, y in points)
