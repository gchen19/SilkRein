"""The MCP tool that writes a board for a catalog chip antenna (#352).

``openems_chip_antenna_check`` grades a board holding a catalog chip antenna;
this is how an agent gets one over MCP. It wraps
:func:`~silkrein.em.openems.chip_antenna_static.emit_chip_antenna_board`,
which until #352 only tests called. It lives beside ``server.py`` rather than
in it because that module is past the size ratchet's threshold;
:func:`silkrein.em.openems.server.register` attaches it with the rest.
"""
from __future__ import annotations

__all__ = ["openems_emit_chip_antenna_board"]


# Decisions behind it: #352
def openems_emit_chip_antenna_board(
    mpn: str,
    out_pcb: str,
    board_mm: list | None = None,
    clearance_mm: list | None = None,
    position: str = "corner",
    matching: bool = True,
    h_mm: float = 1.0,
    eps_r: float = 4.4,
    loss_tangent: float | None = 0.02,
    gnd_vias: int = 6,
    solder_mask: dict | bool | None = None,
    fab_profile: str | None = None,
) -> dict:
    """Emit a 2-layer ``.kicad_pcb`` with a catalog CHIP antenna in its vendor evaluation-board
    arrangement.

    From ``find_antennas``, for ``openems_chip_antenna_check`` to grade. No solver; ~1 s.

    The board: the chip (ref ``AE1``) in a copperpour keepout, a 50 Ω feed, a
    tee matching chain and a GND pour on both layers with ``gnd_vias``
    stitching vias. ``board_mm`` = ``[length, width]`` (default 50 × 30).
    ``clearance_mm`` = ``[length, width]`` draws a keepout other than the
    catalog's (the check refuses a smaller one). ``position``: ``"corner"``
    (bottom-right), ``"edge"`` (bottom edge, centred), ``"end"`` (middle of a
    short side) or ``"centre"``; the check refuses a location the vendor does
    not allow. ``land.basis`` says where the pads come from: anything but
    ``vendor_drawing`` is a stand-in to replace before fab.

    ``matching=True`` draws the part's own catalog EVB values
    (``matching.evb_values``) as a series–shunt–series tee, reported in
    ``matching_drawn``. A part whose catalog network is another shape (pi, L,
    one shunt) or records none is REFUSED rather than drawn with wrong values;
    ``matching=False`` gives the bare feed. The vendor says EVB values differ
    on a client's board: they are placeholders for the slots, not a match.

    Stackup: ``h_mm`` of FR4-like ``eps_r`` / ``loss_tangent``. Solder mask:
    ``fab_profile``'s published coat, or ``solder_mask``
    (``{thickness_mm, epsilon_r}``, ``False`` = bare); with neither the board
    is bare copper and ``warnings`` says so. The feed width reads 50 Ω under
    whichever is declared.

    No ``.kicad_pro`` is written: before DRC, call ``ensure_project_file``
    on the board. Returns ``{ok, path, antenna_ref, board_mm, clearance,
    chip, land, feed_width_mm, matching_drawn, position, catalog, warnings,
    next}`` or
    ``{ok: False, error}``.
    """
    from pathlib import Path

    from .chip_antenna_static import emit_chip_antenna_board, resolve_entry

    try:
        e = resolve_entry(mpn)
        out = emit_chip_antenna_board(
            e, Path(out_pcb), board_mm=tuple(board_mm or (50.0, 30.0)),
            clearance_mm=tuple(clearance_mm) if clearance_mm else None,
            position=position, matching=matching, h_mm=h_mm, eps_r=eps_r,
            loss_tangent=loss_tangent, gnd_vias=gnd_vias,
            solder_mask=solder_mask, fab_profile=fab_profile)
    except (ValueError, KeyError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    gc = e.ground_clearance
    return {"ok": True, **out, "catalog": {
        "mpn": e.mpn, "clearance_mm": [gc.length_mm, gc.width_mm] if gc else None,
        "mounting": (e.mounting or {}).get("locations"),
        "evb_board_mm": (e.raw.get("evb") or {}).get("board_mm")},
        "next": [f"openems_chip_antenna_check(pcb_path, mpn={e.mpn!r}, antenna_ref='AE1')",
                 "ensure_project_file(pcb_path, fab_profile=...) before any DRC"]}
