"""SR-2017 — which pin of a net carries its injected PWR_FLAG.

``_stage_flag_need`` (SR-319) gives every net that needs a driver flag and has no
rail glyph a standalone ``power:PWR_FLAG``. It anchors the flag on the net's
FIRST pin: a short clear stub when one of nine candidate spots clears, else
coincident with the pin. The coincident fallback is taken unchecked — it is the
"nothing cleared" branch — so the flag's body lands wherever that pin happens to
be.

On a pin whose neighbour 2.54 mm away carries a foreign rail's glyph that is a
flag drawn into the glyph: ATmega328P's AVCC (pin 18) beside the stacked VCC
pins 4/6, the AVCC flag overlapping both ``+5V`` arrows — the
``inter_net_power_symbol_overlap`` overlay short (rs485_node, SR-2017). A posed
wire is what makes it reachable: the wire leaves the pin along the pin's
outward, which rules out the outward stubs, and the neighbouring pins rule out
the lateral ones.

The repair here is deliberately the narrowest one: ONLY when the coincident
fallback would overlap a foreign net's power glyph is the anchor moved, to the
first other pin of the same net where the flag is clear of every foreign glyph
(on a stub if one clears, else coincident). Every other net keeps the anchor it
always had, so a sheet with no such overlap is byte-identical by construction.

The overlap test is the scorer's own: the two symbols' render footprints
(``bboxes_for_power_symbol_rotations``) sharing at least the cosmetic area
threshold, which is exactly when ``pair_classify`` reports the pair.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

from ...sch.boundary_score_model import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2
from ...sch.label_geometry import bboxes_for_power_symbol_rotations
from ...sch.power_symbols import power_symbol_for
from .._util import _XY

_FLAG_LIB = "power:PWR_FLAG"


def _glyph_bbox(lib: str, net: str, at: _XY, rotation: float) -> tuple:
    table = bboxes_for_power_symbol_rotations(net, at, lib_id=lib)
    return table.get(int(rotation or 0) % 360, table[0])


def flag_meets_foreign_glyph(power_symbols: Iterable, net: str, at: _XY) -> str | None:
    """Net name of a foreign power glyph the PWR_FLAG of ``net`` would overlap if
    drawn (rotation 0, as the serializer emits an injected flag) at ``at`` —
    ``None`` when it is clear of all of them."""
    fx0, fy0, fx1, fy1 = _glyph_bbox(_FLAG_LIB, net, at, 0)
    for ps in power_symbols:
        if ps.net == net:
            continue
        lib = getattr(ps, "lib", None) or power_symbol_for(ps.net) or _FLAG_LIB
        glyphs = [(lib, ps.sym_at if ps.sym_at is not None else ps.at,
                   getattr(ps, "rotation", 0))]
        if getattr(ps, "flag_at", None) is not None:      # its de-stacked own flag
            glyphs.append((_FLAG_LIB, ps.flag_at, 0))
        for glyph_lib, xy, rot in glyphs:
            x0, y0, x1, y1 = _glyph_bbox(glyph_lib, ps.net, xy, rot)
            w = min(fx1, x1) - max(fx0, x0)
            h = min(fy1, y1) - max(fy0, y0)
            if w > 0 and h > 0 and w * h >= DEFAULT_COSMETIC_AREA_THRESHOLD_MM2:
                return ps.net
    return None


def reanchor_off_foreign_glyph(
    power_symbols: Iterable,
    net: str,
    others: Iterable[tuple],                 # (ref, pad, pin_xy, outward) — the net's other pins
    stub_spot: Callable[[_XY, _XY], _XY | None],
) -> tuple | None:
    """First of ``others`` where the flag clears every foreign power glyph:
    ``(ref, pad, pin_xy, outward, flag_at)`` with ``flag_at`` the end of a clear
    stub, or ``None`` for a flag coincident with that pin. ``None`` overall when
    no other pin is clear — the caller keeps its original anchor."""
    power_symbols = list(power_symbols)
    for ref, pad, pin, outward in others:
        spot = stub_spot(pin, outward)
        if spot is not None and flag_meets_foreign_glyph(power_symbols, net, spot) is None:
            return ref, pad, pin, outward, spot
        if flag_meets_foreign_glyph(power_symbols, net, pin) is None:
            return ref, pad, pin, outward, None
    return None
