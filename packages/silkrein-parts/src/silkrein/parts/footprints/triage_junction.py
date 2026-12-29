"""#594 — a part's junction temperature on the project's board, before there is a layout.

The loss (:mod:`.triage_loss`) heats the junction through the part's own θJC(bottom) and
the board model that is passed in (:class:`~.triage_board.BoardSolver`), and a hotter part
loses more. :func:`settle` repeats the two until the temperature stands still. Where it
keeps climbing the part has no temperature: that is thermal runaway, which fails the part.

**Three temperatures.** The board model is good to ±25 %, so each part is settled three
times. ``low`` takes the certain part of the loss and 75 % of the resistance, ``high`` the
upper end of the loss and 125 %. A limit is met when ``high`` keeps it, missed when even
``low`` does not, and otherwise ``marginal``. ``high`` is unknown wherever the loss has no
upper end, so an estimate never passes.

**What is unknown stays unknown.** Without an exposed pad of known size, or its θJC(bottom),
there is no ``nominal``. ``low`` is still computed, from the kindest path there can be: no
resistance inside the part, and its whole outline soldered to the copper (for a TO-252 or
TO-263 with any number of leads, that of its bare name, #725). A part too hot even then
fails. A datasheet's θJA is shown for reference with its warning and is never
used: it is that of a JEDEC board.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from silkrein.parts.footprints.triage_board import Board, BoardSolver, PartThermal
from silkrein.parts.footprints.triage_loss import Loss

#: A joint of the usual lead-free solder melts here: no part on the board works above it,
#: whatever its own limit.
SOLDER_MELTS_C = 217.0
#: A junction that climbs past this has no operating temperature.
RUNAWAY_C = 1000.0
_SETTLED_K = 1e-3
_MAX_ROUNDS = 1000
#: The board's resistance is solved at powers a factor of two apart, and read between them.
_LEAST_W = 2.0 ** -10


@dataclass
class Path:
    """How the heat of one part gets out: K/W from the junction to the air."""

    nominal: Callable[[float], float] | None        # of the power, None: not known
    floor: Callable[[float], float] | None          # at least this much, before the band
    band: float
    unknown: tuple[str, ...] = ()                   # why ``nominal`` is not known
    notes: tuple[str, ...] = ()


@dataclass
class Junction:
    """The three temperatures. ``None`` is unknown, unless ``runaway`` names it."""

    low: float | None = None
    nominal: float | None = None
    high: float | None = None
    runaway: bool = False
    why: list[str] = field(default_factory=list)    # what leaves an end unknown


class BoardModel:
    """The solver on one board at one ambient, with each answer kept."""

    def __init__(self, board: Board, solver: BoardSolver, ambient_c: float) -> None:
        self.board, self.solver, self.ambient_c = board, solver, ambient_c
        self._known: dict[tuple, float] = {}

    def _node(self, pad: tuple[float, float], k: int) -> float:
        key = (*pad, k)
        if key not in self._known:
            self._known[key] = self.solver.theta(self.board, pad, 2.0 ** k, self.ambient_c)
        return self._known[key]

    def theta(self, pad: tuple[float, float], power_w: float) -> float:
        """K/W from the pad to the air. It falls slowly with the power, as a warmer board
        sheds more, so that a line between two solved powers is close enough."""
        x = math.log2(max(power_w, _LEAST_W))
        k = math.floor(x)
        low = self._node(pad, k)
        return low if x == k else low + (self._node(pad, k + 1) - low) * (x - k)


def heat_path(model: BoardModel, chip: PartThermal, outline_mm2: float | None,
              package: str | None) -> Path:
    """The path of a part with what the caller says of it, on this board."""
    band = model.solver.band_pct / 100
    side = math.sqrt(outline_mm2) if outline_mm2 else None
    pad, unknown = chip.pad_mm, []
    if pad and outline_mm2 and pad[0] * pad[1] > outline_mm2 * 1.0001:
        unknown.append(f"the exposed pad stated ({pad[0]:g} x {pad[1]:g} mm) is larger than "
                       f"the {package} it is on")
        pad = None
    elif chip.no_pad:
        unknown.append("the part has no exposed pad: the board model does not hold for heat "
                       "that leaves through the leads")
    elif pad is None:
        unknown.append("the size of its exposed pad is not given")
    if chip.theta_jc is None and not chip.no_pad:
        unknown.append("its junction-to-case (bottom) resistance is not given")
    kindest = pad or ((side, side) if side else None)
    if kindest is None:
        return Path(None, None, band, (*unknown, "the size of its package is not known"),
                    chip.notes)
    try:
        model.theta(kindest, 1.0)
    except ValueError as e:
        return Path(None, None, band, (*unknown, f"the board model cannot solve it: {e}"),
                    chip.notes)
    inside = chip.theta_jc or 0.0
    return Path(None if unknown else lambda p: inside + model.theta(pad, p),
                lambda p: inside + model.theta(kindest, p), band, tuple(unknown), chip.notes)


def upright_path(package: str, chip: PartThermal, band_pct: float) -> Path:
    """The path of a part whose tab stands in the air (#755). What carries its heat away is a
    heat sink, of which nobody has said anything, so all that is certain is the ambient."""
    why = (f"a {package} stands on its leads: the heat leaves through its tab and not through "
           "the board, and nothing is said of a heat sink")
    return Path(None, lambda _p: 0.0, band_pct / 100, (why,), chip.notes)


def settle(watts: Callable[[float], float], theta: Callable[[float], float],
           ambient_c: float) -> float | None:
    """The junction temperature at which loss and cooling balance, coming up from the
    ambient, or ``None`` when it climbs without end or does not come to rest."""
    t = ambient_c
    for _ in range(_MAX_ROUNDS):
        p = watts(t)
        if math.isinf(p):
            return None
        after = ambient_c + theta(p) * p
        if after > RUNAWAY_C:
            return None
        if abs(after - t) < _SETTLED_K:
            return after
        t = after
    return None


def solve(loss: Loss, path: Path, ambient_c: float) -> Junction:
    """The part's three junction temperatures."""
    out = Junction(why=list(path.unknown))
    if path.floor is not None:
        out.low = settle(lambda t: loss.at(t)[0],
                         lambda p: (1 - path.band) * path.floor(p), ambient_c)
        out.runaway = out.low is None
    if path.nominal is None:
        return out
    if not loss.unknown:
        out.nominal = settle(lambda t: loss.at(t)[1], path.nominal, ambient_c)
        if out.nominal is None and loss.over_counts and not out.runaway:
            out.why.append("with the whole of the loss it does not settle, and a part of that "
                           "loss may not be this part's")
            return out
        out.runaway = out.runaway or out.nominal is None
    if out.runaway:
        out.nominal = None
        return out
    top = out.nominal if out.nominal is not None else ambient_c
    if loss.at(top)[2] is None:
        return out

    def upper(t: float) -> float:
        high = loss.at(t)[2]
        return math.inf if high is None else high

    def hot(p: float) -> float:
        return (1 + path.band) * path.nominal(p)

    out.high = settle(upper, hot, ambient_c)
    if out.high is None:
        out.why.append("at the upper end of the board model's band it does not settle, or "
                       "passes the temperature its loss is given for")
    return out


def highest_ambient(loss: Loss, path: Path, limit_c: float) -> dict[str, float | None]:
    """The highest ambient at which the junction stays at or below ``limit_c``: with the
    loss as read, and at the upper end of the loss and of the band (``worst``). The part
    must also settle there, so it is the highest over all junction temperatures up to the
    limit."""
    def best(end: int, scale: float) -> float | None:
        if path.nominal is None or (end == 1 and loss.unknown):
            return None
        found = []
        for i in range(61):
            t = limit_c - 3.0 * i
            p = loss.at(t)[end]
            if p is None:
                if i == 0:
                    return None
                continue
            found.append(t - scale * path.nominal(p) * p)
        return round(max(found), 1)

    return {"nominal": best(1, 1.0), "worst": best(2, 1 + path.band)}
