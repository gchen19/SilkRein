"""Rail-based layout.

⚠️ TASTE LIMIT (user, 2026-06-18): a rail is legitimate ONLY for a SINGLE power
net with MULTIPLE decaps (e.g. VBUS with C1+C2), placed LOCALLY at that net's pin.
The `decoupling_bank` below routes EVERY decap onto a shared GND rail — that loses
the decoupling intent (which pin each cap bypasses) and is the WRONG approach for a
mixed-rail IC. DEMOTED: do not use it as the decap strategy. The intent-preserving
base is the FAN-OUT (placer.py) — each decap wired to its own power pin. Kept here
only as the reference for what NOT to do, and as a starting point for a properly
SCOPED single-net local rail. See CONCLUSIONS 2026-06-18 01:10.
"""
from __future__ import annotations

from dataclasses import replace

from kicad_mcp.authoring.sch.geometry import (
    pin_world_position, pin_outward_unit, body_world_bbox,
)
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.ir import WireSeg, PowerSym

from motifs import rail_marker, gnd_pin_glyph, _snap, _snap_pt


def decoupling_bank(geom, parts, catalog, ic_ref, cap_specs, *, gnd_net="GND",
                    gnd_pin=None, pitch=8.89, drop=12.7):
    """Lay caps out as a rail-based decoupling bank below the IC.

    cap_specs: list of (cap_ref, power_net, ic_power_pin).
      - caps placed VERTICAL in a row (rail up / GND down), evenly spaced;
      - ONE drawn GND rail ties every cap bottom (+ a GND symbol);
      - each cap top carries its power net (symbol if recognised, else label);
      - each IC power pin carries the same net marker → ties to the bank BY NAME;
      - the IC GND pin (if given) gets a GND symbol (ties to the rail by name).
    """
    ic = parts[ic_ref]
    bx0, by0, bx1, by1 = body_world_bbox(ic, _lib_id(ic), catalog)
    n = len(cap_specs)
    start_x = _snap((bx0 + bx1) / 2 - (n - 1) * pitch / 2)
    row_y = _snap(by1 + drop)

    bottoms = []
    for i, (cap_ref, pnet, _ppin) in enumerate(cap_specs):
        center = (_snap(start_x + i * pitch), row_y)
        parts[cap_ref] = replace(parts[cap_ref], at_mm=center, rotation_deg=0.0)
        p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
        p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
        if p1[1] > p2[1]:  # rail pin (1) must be the TOP
            parts[cap_ref] = replace(parts[cap_ref], rotation_deg=180.0)
            p1 = _snap_pt(pin_world_position(parts[cap_ref], "1", catalog))
            p2 = _snap_pt(pin_world_position(parts[cap_ref], "2", catalog))
        geom.part_poses[cap_ref] = (center, parts[cap_ref].rotation_deg)
        rail_marker(geom, p1, pnet, (0.0, -1.0))   # power net up off the cap top
        bottoms.append(p2)

    # GND rail BELOW the cap row; each cap bottom stubs DOWN to it, so every tap is
    # a 3-wire T (stub + rail-left + rail-right) → serialize auto-dots a junction
    # (KiCad won't connect a pin mid-wire). A pin mid-rail would leave the interior
    # caps unconnected.
    rail_y = _snap(bottoms[0][1] + 2.54)
    xs = sorted(p[0] for p in bottoms)
    for p2 in bottoms:
        geom.wires.append(WireSeg(a=p2, b=(p2[0], rail_y), net=gnd_net))  # stub down
    for x0, x1 in zip(xs, xs[1:]):
        geom.wires.append(WireSeg(a=(x0, rail_y), b=(x1, rail_y), net=gnd_net))  # rail segs
    geom.power_symbols.append(PowerSym(at=(xs[0], rail_y), net=gnd_net, outward=(0.0, 1.0)))

    # IC power pins reach the bank BY NAME (a marker on each pin, no routed wire)
    for cap_ref, pnet, ppin in cap_specs:
        T = _snap_pt(pin_world_position(ic, ppin, catalog))
        o = pin_outward_unit(ic, ppin, catalog)
        rail_marker(geom, T, pnet, o)
    if gnd_pin is not None:
        gnd_pin_glyph(geom, parts, catalog, ic_ref, gnd_pin, gnd_net)
