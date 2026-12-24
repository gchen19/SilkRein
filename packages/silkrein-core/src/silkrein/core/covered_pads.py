"""Pads whose middle lies under copper their own footprint draws to another net's pad (#143).

A footprint that joins two pads of different nets with drawn copper is a net tie. KiCad allows
the joint only when the footprint says so (``net_tie_pad_groups``). Without that the drawing is
copper of no net, and a track that ends at the middle of the pad, where routers aim, meets it.
On two bench boards Trouting, KRT and Freerouting reached none of the 10 pads found here
without an error, and each of the 8 drawn-on pads with a clear middle was reached by two of them.
It is not proof that no track fits: ``free_mm`` says how far the pad stands out.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from . import sexpr
from .drc_graphic_shorts import _Board, contact, core_distance, has_copper_graphics

#: Spacing of the points a pad's outline is tested by (mm).
STEP_MM = 0.02


def _outline(core: np.ndarray) -> np.ndarray:
    """The outline of a pad's core, as points no further than :data:`STEP_MM` apart."""
    return np.concatenate([
        a + (b - a) * np.linspace(0.0, 1.0, int(np.hypot(*(b - a)) / STEP_MM) + 2)[:, None]
        for a, b in zip(core, np.roll(core, -1, axis=0), strict=True)])


def _gap(p: np.ndarray, drawn: list) -> float:
    return min(core_distance(p[None, :], core)[0] - r for core, r in drawn)


def covered_pads(pcb: Path | str, clearance_mm: float) -> dict[str, dict[str, Any]]:
    """``{"Pad 2 [N] of NT1": {"net", "joined_to", "layer", "free_mm"}}``: every pad on one
    copper layer whose middle is less than ``clearance_mm`` from copper of no net that its
    footprint draws from it to a pad of another net, without a net tie between the two."""
    text = Path(pcb).read_text(errors="replace")
    if not has_copper_graphics(text):
        return {}
    board, out = _Board(sexpr.loads(text)), {}
    by_owner: dict[tuple[str, str], list] = {}
    for g in board.graphics:
        if g.owner and not g.net:
            for layer, drawn in g.parts.items():
                by_owner.setdefault((g.owner, layer), []).append(drawn)
    for (owner, layer), drawings in by_owner.items():
        pads = [i for i in board.others if i.kind == "pad" and i.net
                and i.desc.endswith(f" of {owner}") and layer in i.parts]
        # a drawing may be several lines that meet, so all of a footprint's are one piece
        drawn = [part for d in drawings for part in d]
        touched = [p for p in pads if contact(p.parts[layer], drawn)]
        for p in touched:
            others = sorted({q.net for q in touched if q.net != p.net
                             and frozenset((p.net, q.net)) not in board.tied})
            middle = np.mean(np.concatenate([core for core, _ in p.parts[layer]]), axis=0)
            if others and len(p.parts) == 1 and _gap(middle, drawn) < clearance_mm:
                free = max(_gap(q, drawn) + r for core, r in p.parts[layer]
                           for q in _outline(core))
                out[p.desc] = {"net": p.net, "joined_to": others, "layer": layer,
                               "free_mm": round(max(free, 0.0), 3)}
    return out


__all__ = ["covered_pads"]
