"""The pads of a net that no track may reach, because a keep-out covers them (#40).

A switching regulator's keep-out (``switcher_ko_L1``) bars tracks for every net, the switch
node's own included: that node is meant to be joined by copper pour alone. A confirming trace
(:mod:`.pour_confirm`) can then never reach the pad, and the net stays ``unconfirmed``. This
says which area and which pads are the cause, so the reader does not look for congestion. The
owner's decision (2027-01-01) is to accept that: no rule is loosened here or in the board.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from silkrein.core.analysis.pdn_parse import _parse_pcb, copper_layers_on, pad_rect_of
from silkrein.core.authoring.board_spec_rules import point_in_polygon
from silkrein.core.keepout_zone_flags import allowed_areas


def _covers(area: Any, pad: Any, copper_layers: list[str]) -> bool:
    """No track can end on ``pad``: the area holds its centre and its corners on every layer
    it is on, and no via may drop through the area to a layer that is free."""
    if not set(copper_layers_on(pad.layers, copper_layers)) <= set(area.layers):
        return False              # a through-hole pad's layers are written "*.Cu"
    if not area.blocks_vias and set(area.layers) < set(copper_layers):
        return False
    return all(point_in_polygon(area.outline, x, y)
               for x, y in (pad.world_at, *pad_rect_of(pad).corners()))


def _let_in(board: Path) -> dict[str, list[str]]:
    """``{area: nets its rule lets in}`` from the ``.kicad_dru`` beside ``board``."""
    dru = board.with_suffix(".kicad_dru")
    text = dru.read_text(errors="replace") if dru.is_file() else ""
    return {name: area["nets"] for name, area in allowed_areas(text).items()}


def tracks_barred(board: Path, nets: list[str]) -> dict[str, list[dict]]:
    """``{net: [{"keepout": name, "pads": ["L1.1", …]}]}`` for the nets of ``nets`` with a pad
    that a keep-out of ``board`` puts out of reach of every track of that net."""
    geo = _parse_pcb(board)
    let_in = _let_in(board)
    out: dict[str, list[dict]] = {}
    for area in (a for a in geo["keepouts"] if a.blocks_tracks):
        found: dict[str, set[str]] = {}
        for pad in geo["all_pads"]:
            net = geo["net_names"].get(pad.net_id, "")
            if (net in nets and net not in let_in.get(area.name, ())
                    and _covers(area, pad, geo["copper_layers"])):
                found.setdefault(net, set()).add(f"{pad.ref}.{pad.number}")
        for net, pads in found.items():
            out.setdefault(net, []).append({"keepout": area.name, "pads": sorted(pads)})
    return out


def barred_reason(barred: list[dict]) -> str:
    """The sentence that goes in front of an open net's ``reason``."""
    areas = "; ".join(f"{b['keepout'] or 'an unnamed keep-out'} at {', '.join(b['pads'])}"
                      for b in barred)
    return (f"the board's keep-out allows no track, this net's own included ({areas}): "
            "copper pour alone joins it there, and the keep-out is left as it is")


__all__ = ["barred_reason", "tracks_barred"]
