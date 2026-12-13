"""Per-part keepout half-extent calculation (Phase 4c-keepout-1).

The placer's body-aware repulsion (K22) and intra-subsystem
separation pass (K23) both consume ``keepout_half_extents`` as their
"how far apart do these two anchors need to be?" metric. Stage 4 of
the modular split lifts the placer itself out alongside this; the
audit walk + push-axis selection currently live inline in
``_place_parts`` and follow when that moves.
"""
from __future__ import annotations

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .geometry import pin_outward_unit, rotate_2d

# Phase 4c-keepout-1/2 (Decision #1): minimum clear space between any two
# parts' effective bboxes (body + pin extent + this margin on each side).
# 3.0 mm is the proposed default — wide enough to leave breathing room for
# label stubs and ref/value text, narrow enough that a tight subsystem can
# still pack 30+ parts on A3.
MIN_PART_CLEARANCE_MM = 3.0

# Extra space reserved on each pin-bearing side of a multi-pin part so the
# emitter has room for the label stub (PIN_STUB_LENGTH ≈ 5 mm) plus the
# label text following it. 8 mm covers stub + 4-char net name; the chunky
# names (``DISPLAY_SPI_DATA``) still overflow but the label_aware_half_extents
# halo combined with the per-label dedup resolver keeps them off bodies.
# Smaller halos (≤3 mm) buy nothing; larger halos (≥12 mm) inflate the
# sheet to where FR can't pack all parts (verified empirically on
# solar_charger: 12.5 mm → 65 body-overlap pairs, 8 mm → 8 pairs).
LABEL_AND_STUB_ALLOWANCE_MM = 8.0


def keepout_half_extents(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
    *, clearance: float = MIN_PART_CLEARANCE_MM,
) -> tuple[float, float]:
    """Return ``(half_width, half_height)`` of the part's effective keepout
    bbox in world axes, centered on the part's anchor.

    Effective bbox = library body bbox unioned with all pin tip positions
    (so the pin extent is included), then padded by ``clearance`` on every
    side. The result is symmetric around ``part.at_mm`` even if the symbol's
    body is asymmetric — we conservatively take the max-magnitude extent
    on each axis. This matches the FR loop's needs: we only care about
    "how far apart do these two anchors need to be?" not "where exactly
    is the body?".

    Library lookup failures fall back to a tiny 5 mm half-extent so the
    placer keeps moving even if the catalog can't resolve a symbol.
    Phase 4c-keepout-1 (Decision #1).
    """
    try:
        bx0, by0, bx1, by1 = catalog.body_bbox(lib_id)
    except Exception:
        return (5.0 + clearance, 5.0 + clearance)

    # Library bbox is Y-up; rotate corners then flip-Y to world.
    xs: list[float] = []
    ys: list[float] = []
    for lx, ly in ((bx0, by0), (bx0, by1), (bx1, by0), (bx1, by1)):
        rx, ry = rotate_2d(lx, -ly, part.rotation_deg)
        xs.append(rx)
        ys.append(ry)
    # Include pin tips so a 2-pin passive's pin extent (≈ 3.81 mm) is part
    # of the keepout; otherwise its body bbox alone (±0.76 mm) understates
    # the real footprint. Mirrors `body_world_y_extent`'s approach.
    try:
        for pad_num in catalog.pin_numbers(lib_id):
            try:
                lx, ly = catalog.pin_local(lib_id, pad_num)
            except Exception:
                continue
            rx, ry = rotate_2d(lx, -ly, part.rotation_deg)
            xs.append(rx)
            ys.append(ry)
    except Exception:
        pass

    # Half-extent = max distance from the anchor along each axis + clearance.
    half_w = max(abs(min(xs)), abs(max(xs))) + clearance
    half_h = max(abs(min(ys)), abs(max(ys))) + clearance
    return (half_w, half_h)


def label_aware_half_extents(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
    *,
    clearance: float = MIN_PART_CLEARANCE_MM,
    label_allowance: float = LABEL_AND_STUB_ALLOWANCE_MM,
    multi_pin_threshold: int = 6,
) -> tuple[float, float]:
    """Like :func:`keepout_half_extents` but also reserves space for the
    label stub + net label text that follows each pin.

    The base keepout covers body + pin tips + ``clearance``. Beyond
    that, the emitter draws a ``PIN_STUB_LENGTH`` wire and a label past
    the stub on every pin.

    Only applied to multi-pin parts (>= ``multi_pin_threshold`` pads),
    on a per-axis basis: an axis only earns the ``label_allowance``
    halo if at least ``multi_pin_threshold/2`` pins point that way.
    2- and 3-pin passives don't suffer label column-pileup — their
    labels naturally spread because the body's small. Giving every
    resistor a 12.5 mm halo just inflates the sheet without helping
    legibility; the cost is real (FR can't fit all parts inside the
    sheet bbox and bodies start overlapping).

    Library lookup failures fall back to ``keepout_half_extents``'s
    pessimistic 5 mm default; we don't add the label allowance in
    that case because we have no pin directions to consult.
    """
    base_w, base_h = keepout_half_extents(part, lib_id, catalog, clearance=clearance)
    try:
        pin_numbers = list(catalog.pin_numbers(lib_id))
    except Exception:
        return (base_w, base_h)
    if len(pin_numbers) < multi_pin_threshold:
        return (base_w, base_h)

    side_threshold = max(2, multi_pin_threshold // 2)
    x_pins = y_pins = 0
    for pad in pin_numbers:
        try:
            ux, uy = pin_outward_unit(part, pad, catalog)
        except Exception:
            continue
        if abs(ux) > 0.5:
            x_pins += 1
        if abs(uy) > 0.5:
            y_pins += 1

    extra_w = label_allowance if x_pins >= side_threshold else 0.0
    extra_h = label_allowance if y_pins >= side_threshold else 0.0
    return (base_w + extra_w, base_h + extra_h)
