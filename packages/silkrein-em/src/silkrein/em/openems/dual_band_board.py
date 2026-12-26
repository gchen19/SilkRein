"""A dual-band inverted-F as numbers, and as the board file that is solved (#924).

:class:`Shape` holds eight lengths, five of which the tuner turns. :func:`layout_of` draws
them with the inverted-F's own layout plus :mod:`.ifa_side_arm`, on the product's board, and
:func:`write_board` is :func:`~.ifa_geometry.emit_ifa_board` on it: one file for the quick
solver, the gate and the fab.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from .ifa_geometry import IFA_EDGE_CLEARANCE_MM, _feed_width_mm, _ifa_layout, emit_ifa_board
from .ifa_side_arm import MIN_COPPER_GAP_MM, side_arm_rects

__all__ = ["FEED_LINE_MM", "Board", "Shape", "feed_width_mm", "layout_of", "write_board"]

#: The feed line from the port to the ground's edge, at most. Its loss is read as the
#: antenna's match (0.7 dB there and back at 5.5 GHz on FR4), so it does not grow with the
#: board.
FEED_LINE_MM = 21.0


@dataclass(frozen=True)
class Board:
    """The product's side: ``width_mm`` along the antenna, ``ground_mm`` of ground behind
    it, ``depth_mm`` of strip without copper for it, and the laminate."""

    width_mm: float
    ground_mm: float
    depth_mm: float
    h_mm: float
    eps_r: float
    loss_tangent: float
    solder_mask: Any = None
    edge_mm: float = IFA_EDGE_CLEARANCE_MM


@dataclass(frozen=True)
class Shape:
    """Millimetres. ``arm`` and ``tap`` are from the short's centre, ``height`` and
    ``side_height`` from the ground edge to a strip's centre, ``side_gap`` from the tap's
    edge to the side-arm's foot, ``side_length`` from that foot's centre to its end."""

    arm: float
    height: float
    tap: float
    width: float
    side_length: float
    side_height: float
    side_gap: float
    side_width: float

    def moved(self, **by: float) -> Shape:
        return replace(self, **{k: round(getattr(self, k) + v, 4) for k, v in by.items()})

    def as_dict(self) -> dict[str, float]:
        return {f"{k}_mm": v for k, v in asdict(self).items()}


def feed_width_mm(board: Board) -> float:
    """The 50 ohm feed line's width on ``board``."""
    coat = board.solder_mask
    return _line_width_mm(board.h_mm, board.eps_r,
                          tuple(sorted(coat.items())) if isinstance(coat, dict) else coat)


@lru_cache(maxsize=32)
def _line_width_mm(h_mm: float, eps_r: float, coat: Any) -> float:
    from silkrein.core.analysis.mask_declared import mask_of
    return _feed_width_mm(50.0, h_mm, eps_r,
                          mask=mask_of(dict(coat) if isinstance(coat, tuple) else coat))


def layout_of(shape: Shape, board: Board, f0_hz: float) -> dict:
    """What :func:`emit_ifa_board` takes, for ``shape`` on ``board``. ``ValueError`` where
    it does not fit."""
    dims = {"arm_mm": shape.arm, "height_mm": shape.height, "trace_width_mm": shape.width,
            "feed_offset_mm": shape.tap}
    lay = _ifa_layout(
        dims, gnd_len_mm=board.ground_mm, gnd_width_mm=board.width_mm,
        feed_width_mm=feed_width_mm(board),
        edge_gap_mm=board.edge_mm, antenna_depth_max_mm=board.depth_mm,
        edge_clearance_mm=board.edge_mm)
    ms, landing = lay["feed_ms"], lay["short_via"]
    if (near := ms[0] - landing[2]) < MIN_COPPER_GAP_MM - 1e-9:
        msg = (f"the {ms[2] - ms[0]:.2f} mm feed line is {near:.2f} mm from the short's ground "
               f"pad (need {MIN_COPPER_GAP_MM:g}): raise tap to "
               f"{shape.tap + MIN_COPPER_GAP_MM - near:.2f} mm")
        raise ValueError(msg)
    y_port = round(max(ms[1], board.ground_mm - FEED_LINE_MM), 6)
    lay["feed_ms"], lay["port_at"] = (ms[0], y_port, *ms[2:]), (lay["port_at"][0], y_port)
    # the strip is the product's: a lower arm leaves room over it, not a shorter board
    lay["board_w_mm"] = round(board.ground_mm + board.depth_mm, 6)
    lay["side_arm"] = side_arm_rects(lay, {
        "gap_mm": shape.side_gap, "width_mm": shape.side_width,
        "height_mm": shape.side_height, "length_mm": shape.side_length})
    return {"layout": lay, "dims": dims, "loss_model": {"loss_tangent": board.loss_tangent},
            "setup": {"f0_hz": f0_hz, "h_mm": board.h_mm, "eps_r": board.eps_r,
                      "solder_mask": board.solder_mask}}


def write_board(shape: Shape, board: Board, f0_hz: float, path: Path | str,
                *, material: str | None = None, tuned: bool = False) -> dict:
    """``shape`` as a ``.kicad_pcb``, which says whether it was ``tuned``."""
    source = ("kicad_mcp synthesize_dual_band_antenna: " +
              ("tuned on this stackup, which is therefore its reference substrate" if tuned else
               "a shape drawn for this stackup, not tuned"))
    return emit_ifa_board({**layout_of(shape, board, f0_hz), "source": source}, path,
                          material=material)
