"""Connector-as-IC compact placement lever (opt-in, ``connector_ic_compact``).

A small IC with no KiCad library symbol renders as a generic single-row
``Connector_Generic:Conn_01xNN`` PLACEHOLDER (see
``circuit_to_spec.map_ic_footprint``). Seeded from coincident points, the
force-directed solver scatters the placeholder's few passive companions —
flinging the EN pull-up ~40 mm off the connector on ``tlv70033``, which drags the
pin-1 (VIN) / pin-3 (EN) wires into long runs along the body edge and pierces the
NC→GND stub through its own GND glyph (the tracked ``wire_through_own_power_body``).

This lever DETECTS such a placeholder and DETERMINISTICALLY places its companions
in a compact arrangement flush against the pin side, then the caller PINs the
cluster (``fixed=True``) so the solver leaves it alone — the same
scatter-guard shape as ``pullup_column``/``lane_arbiter``.

STRICT trigger (``detect_connector_ic``): ref ``U*``, a ``Conn_01x`` placeholder
symbol, 3..6 connected pins ALL on one HORIZONTAL edge, and every companion a
2-pin ``R``/``C`` (no second IC, no transistor). A real ``J`` connector, a big IC
(≥7 pins), or a divider/gate-drive chain fails it. On the corpus this fires only
on ``tlv70033``; default OFF ⇒ byte-identical everywhere else.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _lib_id, _snap_grid, power_symbol_for

# Placement anchor for the placeholder IC (centre-on-page recentres the sheet
# afterwards, so the absolute point only needs elbow room to the pin side). MUST
# be on the 1.27 mm grid: the Conn_01x pin offsets are grid multiples, so an
# on-grid anchor keeps the IC pins on-grid and coincident with the (snapped)
# companion stubs — an off-grid anchor lands the pins a fraction off, and the
# downstream centre-and-snap then rounds IC vs companions differently, knocking
# the pin-row alignment out (the pull-up jog).
_ANCHOR = (152.4, 101.6)   # 120 · 1.27, 80 · 1.27
# Outboard reach (mm) from a pin TIP to a companion column, per role. The input
# cap sits at the far end of the power rail, the pull-up in a mid lane, the output
# cap flush against the IC — a horizontal spread (not a flush stack) so bodies +
# Reference/Value text never collide (5 pins span only 10 mm; three vertical
# companions can't share one column). Matches the hand-drawn tlv70033 topology.
_INPUT_CAP_REACH_MM = 30.48
_BRIDGE_REACH_MM = 15.24
_OUTPUT_CAP_REACH_MM = 10.16
_COL_PITCH_MM = 10.16   # extra outboard step per additional cap sharing a role.
_CAP_HALF_MM = 3.81     # Device:C / Device:R pad is ±3.81 from body centre (rot0).
_PIN_PITCH_MM = 2.54    # Conn_01x pin pitch (the rail floats one pitch above pins).

_CONN_PREFIX = "Connector_Generic:Conn_01x"


def _net_index(circuit):
    """``(pin_counts, nets_of)``: connected-pin count per ref and the list of
    ``(net, pad)`` each ref sits on. Mirrors ``lane_arbiter._net_index`` but keeps
    the pad so we can map a companion pad → the IC pin sharing its net."""
    pin_counts: dict[str, int] = {}
    nets_of: dict[str, list] = {}
    for net in circuit.nets:
        for ref, pad in net.nodes:
            pin_counts[ref] = pin_counts.get(ref, 0) + 1
            nets_of.setdefault(ref, []).append((net, str(pad)))
    return pin_counts, nets_of


def _cardinal_out(part, pad, catalog) -> Optional[tuple[int, int]]:
    try:
        ox, oy = pin_outward_unit(part, pad, catalog)
    except Exception:
        return None
    if abs(ox) >= abs(oy):
        return (1 if ox >= 0 else -1, 0)
    return (0, 1 if oy >= 0 else -1)


def _ic_pin_on_net(net, ic) -> Optional[str]:
    for r, pad in net.nodes:
        if r == ic:
            return str(pad)
    return None


def _is_ground(net) -> bool:
    """True for the GND return net. The IC's own GND pins sit on it, so a shunt
    cap's GND pad would otherwise read as a second IC link and mis-classify the
    cap as a pin-to-pin bridge — ground must be excluded from the link count."""
    sym = power_symbol_for(net.name)
    return (sym is not None and sym.endswith(":GND")) or \
        net.name.upper().strip() in ("GND", "GNDA", "AGND", "DGND", "VSS", "GNDPWR")


def _links_of(nets_of, ref, ic) -> dict:
    """{ic_pad: comp_pad} over ``ref``'s NON-ground nets that touch the IC (ground
    excluded — see :func:`_is_ground`)."""
    links = {}
    for net, pad in nets_of.get(ref, []):
        if _is_ground(net):
            continue
        icp = _ic_pin_on_net(net, ic)
        if icp is not None:
            links[icp] = str(pad)
    return links


def _classify(nets_of, ic, companions):
    """Partition ``companions`` into ``(shunts, bridges)`` for the LDO/regulator
    shape, or ``None`` if the shape doesn't fit.

    * shunt  = ``(ref, ic_pad, comp_pad)`` — a CAP (``C*``) on exactly one non-ground
      IC pin whose other pad is GROUND (an input/output stability cap).
    * bridge = ``(ref, {ic_pad: comp_pad})`` — a part on exactly TWO non-ground IC
      pins (the enable pull-up wiring a signal pin to the power rail).

    Returns ``None`` unless EVERY companion is one of these, there is at least one
    shunt cap, and at most ONE bridge — the strict signature that keeps the lever
    to the small decoupled-regulator class and off op-amp feedback nets / I²C
    pull-up fans / resistor dividers (those carry a non-cap 'shunt' or >1 bridge)."""
    shunts, bridges = [], []
    for ref in sorted(companions):
        links = _links_of(nets_of, ref, ic)
        if len(links) == 1 and str(ref)[:1].upper() == "C" and \
                any(_is_ground(net) for net, _ in nets_of.get(ref, [])):
            icp = next(iter(links))
            shunts.append((ref, icp, links[icp]))
        elif len(links) == 2:
            bridges.append((ref, links))
        else:
            return None
    if not shunts or len(bridges) > 1:
        return None
    return shunts, bridges


def detect_connector_ic(parts, circuit, catalog):
    """The small connector-as-IC placeholder of the decoupled-regulator shape, or
    ``None``. Returns ``(ic_ref, out, companions)`` — ``out`` the shared HORIZONTAL
    pin outward cardinal ``(±1, 0)``, ``companions`` the frozenset of 2-pin R/C
    companion refs. STRICT: see :func:`_classify` for the shape gate."""
    pin_counts, nets_of = _net_index(circuit)
    for ic in sorted(parts):
        if str(ic)[:1].upper() != "U":
            continue
        if not _lib_id(parts[ic]).startswith(_CONN_PREFIX):
            continue
        pads = sorted({p for (net, p) in nets_of.get(ic, [])})
        if not (3 <= len(pads) <= 6):        # small placeholder only
            continue
        outs = {_cardinal_out(parts[ic], p, catalog) for p in pads}
        if len(outs) != 1 or None in outs:   # all connected pins on one edge
            continue
        out = next(iter(outs))
        if out[1] != 0:                      # horizontal edge only (GND-down math)
            continue
        # Every part sharing a net with the IC must be a 2-pin R/C.
        companions: set[str] = set()
        ok = True
        for net in circuit.nets:
            refs = {r for r, _ in net.nodes}
            if ic not in refs:
                continue
            for r in refs:
                if r == ic:
                    continue
                if pin_counts.get(r, 0) != 2 or str(r)[:1].upper() not in ("R", "C"):
                    ok = False
                    break
                companions.add(r)
            if not ok:
                break
        if not ok or not companions:
            continue
        if _classify(nets_of, ic, companions) is None:   # LDO shape gate
            continue
        return ic, out, frozenset(companions)
    return None


def place_connector_ic(parts, circuit, catalog, *, diag=None) -> set:
    """Compact-place a detected connector-as-IC placeholder's companions on the
    pin side and return the owned ref set (``{ic, *companions}``) for the caller
    to PIN. No-op (empty set) when the trigger doesn't fire. Mutates ``parts``."""
    det = detect_connector_ic(parts, circuit, catalog)
    if det is None:
        return set()
    ic, out, companions = det
    _pin_counts, nets_of = _net_index(circuit)

    # Anchor the IC and read its pin tips at that pose.
    parts[ic] = replace(parts[ic], at_mm=_ANCHOR, rotation_deg=0.0)
    icpart = parts[ic]
    tips: dict[str, tuple[float, float]] = {}
    for net in nets_of.get(ic, []):
        pad = net[1]
        if pad not in tips:
            try:
                tips[pad] = pin_world_position(icpart, pad, catalog)
            except Exception:
                return set()

    # Classify into shunt caps + the optional single bridge pull-up (same strict
    # partition the detector gates on). ``shunt_pins`` = every IC pin that carries
    # a shunt cap, so the bridge's rail pad is the one flush with a decoupled rail.
    cl = _classify(nets_of, ic, companions)
    if cl is None:
        return set()
    shunts, bridge_raw = cl
    shunt_pins = {ic_pad for _r, ic_pad, _c in shunts}

    bridges = []   # (ref, rail_pad, rail_cpad, sig_pad, sig_cpad)
    for ref, links in bridge_raw:
        ic_pads = sorted(links, key=lambda p: int(p))
        rail = next((p for p in ic_pads if p in shunt_pins), ic_pads[0])
        sig = ic_pads[1] if rail == ic_pads[0] else ic_pads[0]
        bridges.append((ref, rail, links[rail], sig, links[sig]))

    rail_pin = bridges[0][1] if bridges else None
    # An input shunt shares the bridge's rail pin; the rest are output shunts.
    input_shunts = [s for s in shunts if s[1] == rail_pin]
    output_shunts = [s for s in shunts if s[1] != rail_pin]

    owned = {ic}
    # The power RAIL floats one pitch ABOVE the topmost pin so it never runs along
    # a pin row — the IC's interspersed GND pins (pin 2/4) then get their glyphs on
    # a clear row instead of being clipped by the rail (the residual pierce that
    # boxed glyph_pierce_refine in). Input caps + pull-up tops attach here.
    rail_row = _snap_grid(min(t[1] for t in tips.values()) - _PIN_PITCH_MM)

    def _place_cap(ref, ic_pad, comp_pad, reach, top_row=None):
        """Vertical cap: IC-net pad = TOP pad on ``top_row`` (its own pin row by
        default; the floating rail row for input caps), GND pad below (GND-down).
        ``reach`` = mm outboard of the pin tip."""
        tip = tips[ic_pad]
        row = tip[1] if top_row is None else top_row
        cx = _snap_grid(tip[0] + out[0] * reach)
        cy = _snap_grid(row + _CAP_HALF_MM)        # top pad lands on ``row``
        rot = 0.0 if comp_pad == "1" else 180.0    # IC-net pad = TOP pad
        parts[ref] = replace(parts[ref], at_mm=(cx, cy), rotation_deg=rot)
        owned.add(ref)

    # Input shunt cap(s): far end of the floating rail (leftmost / most outboard).
    for i, (ref, ic_pad, comp_pad) in enumerate(sorted(input_shunts)):
        _place_cap(ref, ic_pad, comp_pad, _INPUT_CAP_REACH_MM + i * _COL_PITCH_MM,
                   top_row=rail_row)
    # Output shunt cap(s): flush against the IC at their own pin rows.
    for i, (ref, ic_pad, comp_pad) in enumerate(sorted(output_shunts)):
        _place_cap(ref, ic_pad, comp_pad, _OUTPUT_CAP_REACH_MM + i * _COL_PITCH_MM)

    # Bridge pull-up(s): a mid lane, TOP pad on the floating rail, body hanging
    # toward the signal pin so its bottom pad lands on (or one short jog from) the
    # signal pin row.
    for ref, rail_pad, rail_cpad, sig_pad, _sig_cpad in bridges:
        rail_tip = tips[rail_pad]
        cx = _snap_grid(rail_tip[0] + out[0] * _BRIDGE_REACH_MM)
        cy = _snap_grid(rail_row + _CAP_HALF_MM)   # top pad on the rail row
        rot = 0.0 if rail_cpad == "1" else 180.0   # rail pad = TOP pad
        parts[ref] = replace(parts[ref], at_mm=(cx, cy), rotation_deg=rot)
        owned.add(ref)

    if diag is not None:
        diag.record(component="placement", subject=ic, decision="compact",
                    rule="connector_ic_compact",
                    rationale=f"connector-as-IC placeholder + {sorted(companions)} "
                              f"placed on the pin side (input cap far, pull-up mid, "
                              f"output cap flush; scatter guard)")
    return owned
