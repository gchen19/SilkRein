"""SR-3045 — ``vdda_supply_filter`` on a tall pin column.

The pose hung its caps below the anchor's lowest pin tip. On the 8-pin
fixtures that is 15–18 mm; on an 81-ball MCU it was 115 mm (ufbga81: C7 / C8
drawn 115 mm under VDDA), and on rs485_node's 32-pin MCU 72 mm. Past
``_MAX_DROP`` the pose is now chosen against the occupancy pool: a short drop,
the run stepped out until the columns touch nothing foreign. When no offset
inside ``_MAX_RUN`` is clear the long column is kept (the BGA fixtures).

The sheet here is synthetic on purpose: one MCU symbol with a 21-pin left
edge (VREF+ on top), so the long column is reproduced in milliseconds and
each obstacle is placed by the test rather than by a placer.
"""
from __future__ import annotations

import copy

import pytest

from kicad_mcp.authoring.sch_gd.ir import WireSeg
from kicad_mcp.authoring.sch_gd.layer2_templates import vdda_supply_filter as vsf
from kicad_mcp.authoring.sch_gd.verification import golden

_N_BELOW = 20          # signal pins under VREF+ on the left edge
_U1_AT = (149.86, 99.06)     # on the 1.27 mm grid


def _pin(name: str, number: str, x: float, y: float, angle: int,
         kind: str = "passive") -> str:
    font = "(effects (font (size 1.27 1.27)))"
    return (f'(pin {kind} line (at {x} {y} {angle}) (length 2.54) '
            f'(name "{name}" {font}) (number "{number}" {font}))')


def _tall_symbol() -> str:
    """An MCU whose left edge is VREF+ over ``_N_BELOW`` port pins."""
    top = 2.54 * (_N_BELOW / 2)
    pins = [_pin("VREF+", "1", -10.16, top, 0)]
    pins += [_pin(f"P{i}", str(i + 1), -10.16, top - 2.54 * i, 0)
             for i in range(1, _N_BELOW + 1)]
    pins.append(_pin("VDD", "30", 0, top + 5.08, 270, "power_in"))
    pins.append(_pin("GND", "31", 0, -top - 5.08, 90, "power_in"))
    prop = ('(property "{k}" "{v}" (at 0 0 0) '
            '(effects (font (size 1.27 1.27)){hide}))')
    return (
        '(symbol "TALL_SYM:TALL" (pin_names (offset 1.016)) '
        '(exclude_from_sim no) (in_bom yes) (on_board yes) '
        + prop.format(k="Reference", v="U", hide="")
        + prop.format(k="Value", v="TALL", hide="")
        + prop.format(k="Footprint", v="", hide=" (hide yes)")
        + prop.format(k="Datasheet", v="", hide=" (hide yes)")
        + f'(symbol "TALL_0_1" (rectangle (start -7.62 {top + 2.54}) '
          f'(end 7.62 {-top - 2.54}) (stroke (width 0.254) (type default)) '
          '(fill (type background))))'
        + '(symbol "TALL_1_1" ' + " ".join(pins) + "))")


def _part(ref: str, symbol: str, at: tuple, value: str = "100nF") -> dict:
    return {"ref": ref, "value": value, "symbol": symbol,
            "footprint": "Capacitor_SMD:C_0603_1608Metric",
            "subsystem": "analog_supply", "sheet": "main",
            "at_mm": list(at), "purpose": "test"}


def _spec(*, bead: bool = False) -> dict:
    parts = [_part("U1", "TALL_SYM:TALL", _U1_AT, "TALL"),
             _part("C1", "Device:C", (60.0, 40.0)),
             _part("C2", "Device:C", (70.0, 40.0), "1uF")]
    nets = [{"name": "+3V3", "nodes": [["U1", "30"]]},
            {"name": "VREF+", "nodes": [["C1", "1"], ["C2", "1"], ["U1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["U1", "31"]]}]
    if bead:
        parts.append(_part("FB1", "Device:FerriteBead", (80.0, 40.0), "600R"))
        nets[0]["nodes"].append(["FB1", "1"])
        nets[1]["nodes"].append(["FB1", "2"])
    return {"_lib_symbols": {"TALL_SYM:TALL": _tall_symbol()},
            "parts": parts, "nets": nets}


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=parts, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _emit(spec: dict, ctx=None):
    ctx = ctx or _ctx(spec)
    prim = vsf.VddaSupplyFilterPrimitive()
    (m,) = prim.detect(ctx)
    return m, ctx, prim.emit(m, ctx)


def _offsets(m, ctx, loc) -> dict:
    """Each posed member's centre relative to the anchor pin: ``(along the
    run, below the run)``, the run leaving the pin to the left here."""
    nx, ny = ctx.pin_world(m.meta["anchor_ref"], m.meta["anchor_pad"])
    return {ref: (round(nx - c[0], 2), round(c[1] - ny, 2))
            for ref, (c, _rot) in loc.placed_parts.items()}


def test_the_synthetic_sheet_reproduces_the_long_column():
    """Non-vacuity: this sheet is past the bound, so the pool-chosen pose is
    what the tests below exercise. Before SR-3045 its caps hung 58 mm down."""
    spec = _spec()
    ctx = _ctx(spec)
    tips = [ctx.pin_world("U1", str(n)) for n in range(1, _N_BELOW + 2)]
    ny = ctx.pin_world("U1", "1")[1]
    assert max(t[1] for t in tips) + 7.62 - ny > vsf._MAX_DROP


def test_a_tall_column_gets_the_short_drop_at_the_pin():
    m, ctx, loc = _emit(_spec(bead=True))
    off = _offsets(m, ctx, loc)
    assert set(off) == {"C1", "C2", "FB1"}
    # nothing else on the sheet: the first offset is clear, one pitch a cap
    assert off["C1"] == (7.62, vsf._SHORT_DROP)
    assert off["C2"] == (15.24, vsf._SHORT_DROP)
    assert off["FB1"][1] == 0.0 and off["FB1"][0] <= vsf._MAX_RUN
    assert loc.handled_nets == frozenset({"VREF+"})
    assert loc.wires and all(w.net == "VREF+" for w in loc.wires)


@pytest.mark.parametrize("bead", [False, True])
def test_the_drop_and_the_run_stay_inside_the_stated_bound(bead):
    spec = _spec(bead=bead)
    spec["nets"].append({"name": "SIG", "nodes": [["U1", "3"]]})
    m, ctx, loc = _emit(spec)
    off = _offsets(m, ctx, loc)
    assert off, "the motif declined a sheet with room for it"
    for ref, (along, below) in off.items():
        assert 0.0 <= below <= vsf._MAX_DROP, (ref, below)
        assert along <= vsf._MAX_RUN + 3.81, (ref, along)   # series centre


def test_the_columns_stand_past_a_neighbouring_pin_stub():
    """A connected pin two rows under VREF+ will be routed out to the left;
    a column inside that stub's reach would cross it."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import pose_corridor
    spec = _spec()
    spec["nets"].append({"name": "SIG", "nodes": [["U1", "3"]]})
    m, ctx, loc = _emit(spec)
    off = _offsets(m, ctx, loc)
    assert off["C1"][0] > pose_corridor._STUB_REACH
    assert off["C1"][1] == vsf._SHORT_DROP


def test_a_body_in_the_way_moves_the_pose_out_not_onto_it():
    spec = _spec()
    nx, ny = _ctx(spec).pin_world("U1", "1")
    # a part standing where the first column's cap would hang
    spec["parts"].append(_part("R9", "Device:R", (nx - 7.62, ny + 15.24), "1k"))
    # its lower pin is the connected one: that stub leaves downwards, off the run
    spec["nets"].append({"name": "OTHER", "nodes": [["R9", "2"]]})
    m, ctx, loc = _emit(spec)
    off = _offsets(m, ctx, loc)
    assert off and off["C1"][0] > 7.62


def test_a_wire_an_earlier_motif_drew_is_seen():
    spec = _spec()
    ctx = _ctx(spec)
    nx, ny = ctx.pin_world("U1", "1")
    # a foreign run across the first column, between the run and the cap
    ctx.wires_so_far.append(WireSeg(a=(nx - 12.7, ny + 5.08),
                                    b=(nx - 5.08, ny + 5.08), net="OTHER"))
    m, ctx, loc = _emit(spec, ctx)
    off = _offsets(m, ctx, loc)
    assert off and off["C1"][0] > 12.7


def test_no_clear_offset_keeps_the_long_column():
    """Every port pin under VREF+ connected, and a body across the run past
    their stubs: no pose inside the bound is clear. The motif then draws what
    it drew before SR-3045 (the BGA fixtures' case — declining there was
    measured worse, and it is the placement that has to make room)."""
    spec = _spec()
    for i in range(2, _N_BELOW + 2):
        spec["nets"].append({"name": f"S{i}", "nodes": [["U1", str(i)]]})
    nx, ny = _ctx(spec).pin_world("U1", "1")
    spec["parts"].append(_part("J9", "Connector_Generic:Conn_01x10",
                               (nx - 22.86, ny), "HDR"))
    spec["nets"].append({"name": "OTHER", "nodes": [["J9", "1"]]})
    m, ctx, loc = _emit(spec)
    assert vsf._bounded_plan(m.meta, ctx, (vsf._snap(nx), vsf._snap(ny)), -1.0) is None
    off = _offsets(m, ctx, loc)
    pins = [str(n) for n in range(1, _N_BELOW + 2)] + ["30", "31"]
    lowest = max(ctx.pin_world("U1", n)[1] for n in pins)
    # 7.62 mm under the anchor's lowest pin tip, first column one pitch out
    assert off["C1"] == (7.62, round(lowest + 7.62 - ny, 2))
    assert off["C2"][0] == 15.24 and off["C2"][1] == off["C1"][1]
    assert off["C1"][1] > vsf._MAX_DROP
    assert loc.handled_nets == frozenset({"VREF+"})


def _walled(symbol: str):
    """The sheet of the test above with ``symbol`` as the body across the run."""
    spec = _spec()
    for i in range(2, _N_BELOW + 2):
        spec["nets"].append({"name": f"S{i}", "nodes": [["U1", str(i)]]})
    nx, ny = _ctx(spec).pin_world("U1", "1")
    for k in range(3):
        spec["parts"].append(_part(f"R{k + 1}", symbol, (nx - 17.78 - 7.62 * k, ny), "10k"))
        spec["nets"].append({"name": f"O{k}", "nodes": [[f"R{k + 1}", "1"]]})
    return spec


def test_loose_resistors_in_the_way_step_off_a_reserved_room():
    """#55: only loose two-pin parts are in the way: the short pose is drawn over
    where they stand and asks for its room, which moves them."""
    m, ctx, loc = _emit(_walled("Device:R"))
    assert vsf._bounded_plan(m.meta, ctx, tuple(map(vsf._snap, ctx.pin_world("U1", "1"))),
                             -1.0) is None
    assert _offsets(m, ctx, loc)["C1"][1] == vsf._SHORT_DROP
    (room,) = loc.reserved
    for (x, y), _rot in loc.placed_parts.values():
        assert room[0] < x < room[2] and room[1] < y < room[3]


def test_a_part_another_motif_placed_and_a_capacitor_still_block():
    spec = _walled("Device:R")
    ctx = _ctx(spec)
    ctx.placed_so_far.update({f"R{k}": (ctx.part_at[f"R{k}"].at_mm, 0.0) for k in (1, 2, 3)})
    for s, c in ((spec, ctx), (_walled("Device:C"), None)):
        m, c, loc = _emit(s, c)
        assert not loc.reserved and _offsets(m, c, loc)["C1"][1] > vsf._MAX_DROP


def test_a_pose_with_nothing_in_the_way_reserves_nothing():
    _m, _ctx_, loc = _emit(_spec())
    assert loc.placed_parts and loc.reserved == ()


@pytest.mark.parametrize("fx,drop", [("vdda_bead_filter", 17.78),
                                     ("vdda_0r_filter", 17.78),
                                     ("vref_caps", 15.24)])
def test_a_short_column_keeps_the_pose_it_had(fx, drop):
    """The 8-pin carriers are inside the bound: the pin-column-clearing pose,
    first column one pitch out, is unchanged (their goldens pin the bytes)."""
    from tests.test_sch_gd_vdda_supply_filter import _ctx as fixture_ctx
    ctx = fixture_ctx(copy.deepcopy(golden.load_spec(fx)))
    prim = vsf.VddaSupplyFilterPrimitive()
    (m,) = prim.detect(ctx)
    loc = prim.emit(m, ctx)
    nx, ny = ctx.pin_world(m.meta["anchor_ref"], m.meta["anchor_pad"])
    snap = vsf._snap
    caps = [c["ref"] for c in m.meta["caps"]]
    for k, ref in enumerate(caps):
        (cx, cy), _rot = loc.placed_parts[ref]
        assert abs(abs(cx - snap(nx)) - 7.62 * (k + 1)) < 1e-6
        assert abs(cy - snap(snap(ny) + drop)) < 1e-6
