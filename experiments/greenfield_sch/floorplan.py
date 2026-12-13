"""2D floorplan layer — distribute appendage GROUPS around the IC.

Per-side allocation (placer.py) fixes one edge, but a dense IC like bq has power
AND signal pins on the same edge, so every group competes for it. The floorplan
sends groups to different REGIONS of the 2D plane and connects relocated groups
by NET LABEL rather than a routed wire across the pin field:

  - power decaps stay AT their power pins (decoupling intent — wired, fan-out);
  - the signal cluster (I2C pull-ups, status indicator) moves to open space below
    the IC, tied to its pins by labels (conventional for signals).

This is the gold's organizing move: power local, signals labeled to their own area.
"""
from __future__ import annotations

from dataclasses import replace

from kicad_mcp.authoring.sch.geometry import (
    pin_world_position, pin_outward_unit, body_world_bbox,
)
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.ir import WireSeg, PowerSym, LabelGlyph

from motifs import rail_marker, _snap, _snap_pt


def label_pin(geom, parts, catalog, ic_ref, pin, net):
    """Tie an IC pin to `net` by a label at the pin tip (the signal exits by name)."""
    T = _snap_pt(pin_world_position(parts[ic_ref], pin, catalog))
    geom.labels.append(LabelGlyph(at=T, net=net))


def _vertical_2pin(geom, parts, catalog, ref, center, *, rot=0.0):
    """Place a 2-pin part vertical at center; return (top_pin, bottom_pin) world."""
    parts[ref] = replace(parts[ref], at_mm=center, rotation_deg=rot)
    p1 = _snap_pt(pin_world_position(parts[ref], "1", catalog))
    p2 = _snap_pt(pin_world_position(parts[ref], "2", catalog))
    geom.part_poses[ref] = (center, rot)
    return (p1, p2) if p1[1] < p2[1] else (p2, p1)


def signal_block(geom, parts, catalog, ic_ref, *, pullups, indicator=None,
                 rail_net="+3V3", gnd_net="GND", pitch=10.16, drop=15.24):
    """Place the signal cluster in open space below the IC, label-connected.

    pullups: list of (r_ref, ic_pin, io_net) — R pulled to rail_net, IO by label.
    indicator: (r_ref, led_ref, ic_pin, mid_net) or None — rail--R--tap--LED--GND,
               tap (mid_net) labeled to its IC pin.
    Each IC pin involved also gets a matching label (connect by name).
    """
    ic = parts[ic_ref]
    bx0, by0, bx1, by1 = body_world_bbox(ic, _lib_id(ic), catalog)
    row_y = _snap(by1 + drop)
    items = list(pullups) + ([indicator] if indicator else [])
    start_x = _snap((bx0 + bx1) / 2 - (len(items) - 1) * pitch / 2)

    x = start_x
    for r_ref, ic_pin, io_net in pullups:
        top, bot = _vertical_2pin(geom, parts, catalog, r_ref, (x, row_y))
        # R pin1 (rail) must be the top; flip if not
        if _snap_pt(pin_world_position(parts[r_ref], "1", catalog))[1] != top[1]:
            top, bot = _vertical_2pin(geom, parts, catalog, r_ref, (x, row_y), rot=180.0)
        rail_marker(geom, top, rail_net, (0.0, -1.0))     # rail up
        geom.labels.append(LabelGlyph(at=bot, net=io_net))  # signal label down
        label_pin(geom, parts, catalog, ic_ref, ic_pin, io_net)
        x = _snap(x + pitch)

    if indicator:
        r_ref, led_ref, ic_pin, mid_net = indicator
        # R on top (rail up, bottom = tap), LED below (anode=tap, cathode=GND down)
        rtop, rbot = _vertical_2pin(geom, parts, catalog, r_ref, (x, _snap(row_y - 5.08)))
        if _snap_pt(pin_world_position(parts[r_ref], "1", catalog))[1] != rtop[1]:
            rtop, rbot = _vertical_2pin(geom, parts, catalog, r_ref, (x, _snap(row_y - 5.08)), rot=180.0)
        # LED is horizontal at rot 0 -> rotate 90 to stand vertical
        dtop, dbot = _vertical_2pin(geom, parts, catalog, led_ref, (x, _snap(row_y + 5.08)), rot=90.0)
        if _snap_pt(pin_world_position(parts[led_ref], "1", catalog))[1] != dtop[1]:
            dtop, dbot = _vertical_2pin(geom, parts, catalog, led_ref, (x, _snap(row_y + 5.08)), rot=270.0)
        tap = (x, row_y)
        geom.wires.append(WireSeg(a=rbot, b=tap, net=mid_net))
        geom.wires.append(WireSeg(a=tap, b=dtop, net=mid_net))
        rail_marker(geom, rtop, rail_net, (0.0, -1.0))
        geom.power_symbols.append(PowerSym(at=dbot, net=gnd_net, outward=(0.0, 1.0)))
        geom.labels.append(LabelGlyph(at=tap, net=mid_net))
        label_pin(geom, parts, catalog, ic_ref, ic_pin, mid_net)
