"""SR-2002 — a GND glyph left on a bare connector pin must be allowed a stub.

The sheet is five parts: J2 (a 1x5 header: ``+5V``, ``GND``, ``SDA``, ``SCL``,
``ALERT``, pins facing left on a 2.54 mm pitch), C11 across the supply, and three
pull-ups. What was measured on it, in order:

1. ``_place_power_keepout`` places J2's ``+5V`` glyph first, and jogs it one
   pitch down — into pin 2's row, where its stub's last segment ends.
2. Every one of the 20 candidates for pin 2's ``GND`` glyph then starts by
   crossing that ``+5V`` stub (``pwrstub``, a hard reject), so the placer falls
   back to the bare pin: ``sym_at == at``, no stub. The triangle hangs into pin
   3's row, over the ``SDA`` label — ``power_glyph_on_label`` and
   ``wire_over_power_glyph``, both LETHAL.
3. A later pass re-faces ``+5V`` straight out of pin 1, freeing the row. Nothing
   re-places ``GND``.
4. ``refine_glyph_off_label`` (SR-1991) does find the glyph, and two of the six
   candidates it scores take the sheet from 2 LETHAL to 0. It refused both for
   one SOFT that rose: ``wire_over_pin_text`` on J2's ``Pin_2`` — the new stub
   leaves pin 2's tip and grazes 0.06 mm² of that pin's name box.

``Connector_Generic`` hides its pin names; KiCad draws no ``Pin_2``.
``score_schematic`` has not modelled hidden pin names since SR-1290, but the gate
scored a pool from ``build_pool_from_geometry``, which had no way to say so. So
the gate held a lethal sheet in place over text that is not on it.

The gate now scores the sheet as it ships (SR-2034): hidden pin names dropped,
and the glyph-pierce count taken after the serializer's own glyph actors. On
that sheet this glyph's first spot is a TRADE — the two LETHALs for two
pierces: the glyph carries GND's flag, drawn above the anchor with the triangle
below it, and the L-stub comes down through the flag — and a CLEAN spot exists
with the flag on a short stub of its own, so the clean one is taken.

(SR-2002 shipped this as a second, stricter gate behind SR-1991's, plus a filter on
spots whose stub reaches the anchor through the triangle. SR-2034 measured both
gates' pools against the emitted file and collapsed them into one faithful gate;
the filter went with them — the faithful count refuses such a spot when it
ships a pierce.)
"""
from __future__ import annotations

import copy
from collections import Counter

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import build_pool_from_geometry
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol
from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification import netlist as N

_R = "Resistor_SMD:R_0603_1608Metric"
_SPEC = {
    "board": {"layers": 2, "size_mm": [60, 42], "origin_mm": [0, 0]},
    "parts": [
        {"ref": "J2", "value": "HOST", "symbol": "Connector_Generic:Conn_01x05",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
         "role": "connector"},
        {"ref": "C11", "value": "1uF", "symbol": "Device:C",
         "footprint": "Capacitor_SMD:C_0603_1608Metric"},
        *({"ref": r, "value": "4k7", "symbol": "Device:R", "footprint": _R}
          for r in ("R18", "R19", "R20")),
    ],
    "nets": [
        {"name": "+5V", "nodes": [["J2", "1"], ["C11", "1"]]},
        {"name": "GND", "nodes": [["J2", "2"], ["C11", "2"]]},
        {"name": "SDA", "nodes": [["J2", "3"], ["R18", "2"]]},
        {"name": "SCL", "nodes": [["J2", "4"], ["R19", "2"]]},
        {"name": "ALERT", "nodes": [["J2", "5"], ["R20", "2"]]},
        {"name": "+3V3", "nodes": [["R18", "1"], ["R19", "1"], ["R20", "1"]]},
    ],
    "draw": [
        {"place": "C11", "relative_to": "sheet", "side": "left", "rotation": 0},
        {"place": "J2", "relative_to": "C11", "side": "right", "gap_mm": 25.4, "rotation": 0},
    ],
}
_LETHAL_KINDS = ("power_glyph_on_label", "wire_over_power_glyph")


def _solve(**kw):
    spec = copy.deepcopy(_SPEC)
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag, label_outward_justify=True, **kw), diag


@pytest.fixture(scope="module")
def emitted():
    return _solve()


@pytest.fixture(scope="module")
def unrefined():
    """The same solve with the last-actor glyph passes off — what main shipped
    (with the pass ON, main kept no candidate, so the two were the same sheet)."""
    return _solve(glyph_pierce_refine=False)


def _j2_ground(res):
    """The power symbol on J2 pin 2 (GND): one pitch below the header's first pin."""
    (jx, jy), _rot = res.geometry.part_poses["J2"]
    gnd = [ps for ps in res.geometry.power_symbols
           if ps.net == "GND" and abs(ps.at[0] - (jx - 5.08)) < 0.01
           and abs(ps.at[1] - (jy - 2.54)) < 0.01]
    assert len(gnd) == 1, gnd
    return gnd[0]


def _rel(res, xy):
    (jx, jy), _rot = res.geometry.part_poses["J2"]
    return (round(xy[0] - jx, 2), round(xy[1] - jy, 2))


def _ship_score(res, tmp_path, name):
    """The SHIP frame (the serialize kwargs the goldens and the corpus floor use),
    scored with ``score_schematic``'s defaults."""
    sch = tmp_path / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, **gh.SERIALIZE_KW,
                      driven_power_nets=getattr(res, "driven_power_nets", frozenset()))
    got = score_schematic(sch).to_dict()
    kinds = sorted(v["kind"] for tier, vs in got["violations"].items()
                   for v in vs if tier.lower() in ("lethal", "hard", "soft"))
    return {k: got["summary"][k] for k in ("lethal", "hard", "soft")}, kinds


def test_the_emitted_sheet_has_no_lethal(emitted, tmp_path):
    _spec, res, _diag = emitted
    assert _ship_score(res, tmp_path, "fixed") == ({"lethal": 0, "hard": 0, "soft": 0}, [])
    assert gol.stuck_glyphs(res.geometry, gol.label_text_zones(res.geometry.labels)) == []


def test_without_the_pass_the_glyph_sits_on_the_bare_pin_with_two_lethals(unrefined, tmp_path):
    """The control: the placer's fallback (no stub at all) is what ships the
    findings, and it is this pass that removes them."""
    _spec, res, _diag = unrefined
    ps = _j2_ground(res)
    assert ps.stub == [] and _rel(res, ps.sym_at) == _rel(res, ps.at) == (-5.08, -2.54)
    assert gol.stuck_glyphs(res.geometry, gol.label_text_zones(res.geometry.labels)) == [ps]
    assert _ship_score(res, tmp_path, "main") == (
        {"lethal": 2, "hard": 0, "soft": 0}, sorted(_LETHAL_KINDS))


def test_the_glyph_is_stubbed_clear_of_the_label_and_nothing_else_moves(emitted, unrefined):
    _spec, res, diag = emitted
    _spec0, res0, _diag0 = unrefined
    ps = _j2_ground(res)
    # 5.08 out of pin 2, then one pitch down: left of the SDA text, above SCL's wire.
    assert _rel(res, ps.sym_at) == (-10.16, 0.0)
    assert [_rel(res, p) for p in ps.stub] == [(-5.08, -2.54), (-10.16, -2.54), (-10.16, 0.0)]
    # ... and GND's PWR_FLAG one pitch further out, off the stub that comes down.
    assert id(ps) in gol.flag_carriers(res.geometry.power_symbols)
    assert _rel(res, ps.flag_at) == (-12.7, 0.0)
    assert [_rel(res, p) for p in ps.flag_stub] == [(-10.16, 0.0), (-12.7, 0.0)]
    recs = [r for r in diag.records if r.component == "glyph_off_label"]
    assert [(r.subject, r.decision) for r in recs] == [("GND", "restubbed")]

    def others(r):
        return sorted((p.net, p.at, p.sym_at, tuple(p.stub)) for p in r.geometry.power_symbols
                      if p is not _j2_ground(r))

    assert others(res) == others(res0)
    assert ([(lab.net, lab.at, lab.rotation) for lab in res.geometry.labels]
            == [(lab.net, lab.at, lab.rotation) for lab in res0.geometry.labels])
    assert res.geometry.part_poses == res0.geometry.part_poses


def test_no_glyph_is_pierced_by_its_own_stub(emitted, unrefined, tmp_path):
    """The lens the legibility floor reads. Main's sheet has one such finding (a
    ``+5V`` stub through a GND glyph body); the fix must not add its own.

    SR-1939: that wire is coloured ``+5V`` and the glyph is GND, so the eyeball lens
    now reports the pair as the LETHAL foreign short ``wire_over_power_glyph``
    rather than the HARD ``wire_through_own_power_body`` (same items). Count a
    glyph pierce under either kind so this keeps gating SR-2002, not the tier."""

    def pierces(res, name):
        sch = tmp_path / f"{name}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, **gh.SERIALIZE_KW)
        got = score_schematic(sch, detect_glyph_pierce=True).to_dict()
        return sum(v["kind"] in ("wire_through_own_power_body", "wire_over_power_glyph")
                   for vs in got["violations"].values() for v in vs)

    assert pierces(unrefined[1], "main") == 1
    assert pierces(emitted[1], "fixed") == 0


def test_netlist_is_exact(emitted, tmp_path):
    spec, res, _diag = emitted
    nl, _meta = N.emitted_netlist_kicadcli(res, tmp_path, "t", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


# --- the gate's frame ---------------------------------------------------------

def _multiset(pool):
    c = Counter()
    for ob in pool.iter_obstacles():
        c[(ob.kind.value, tuple(round(v, 2) for v in ob.bbox), ob.name)] += 1
    return c


def _pin_text(pool):
    return sorted(ob.name for ob in pool.iter_obstacles() if ob.kind.value == "pin_text")


def test_the_geometry_pool_can_drop_hidden_pin_names_like_the_parser(unrefined, tmp_path):
    """``build_pool_from_geometry``'s contract is equality with
    ``build_pool_from_sch`` on the raw serialize. That must hold with the flag
    too, and the flag must be what removes J2's undrawn ``Pin_N``."""
    _spec, res, _diag = unrefined
    sch = tmp_path / "raw.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                      center_on_page=False, snap_wires=False, relocate_crossing_stubs=False)
    for drop in (False, True):
        parsed = build_pool_from_sch(sch, drop_hidden_pin_names=drop)
        direct = build_pool_from_geometry(res.geometry, res.parts, res.catalog,
                                          drop_hidden_pin_names=drop)
        assert _multiset(direct) == _multiset(parsed), drop
    default = build_pool_from_geometry(res.geometry, res.parts, res.catalog)
    assert [n for n in _pin_text(default) if n.startswith("Pin_")] == [
        f"Pin_{i}" for i in range(1, 6)]
    assert [n for n in _pin_text(direct) if n.startswith("Pin_")] == []


# --- the pieces, on this sheet's measured numbers (solve frame) -----------------

_PIN2 = (151.13, 102.87)                          # J2 pin 2's tip
_SDA = [LabelGlyph(at=(151.13, 105.41), net="SDA", rotation=180.0, justify="right")]
_R19 = (138.684, 102.87, 140.716, 107.95)
_FIVE_V = power_symbol_bbox("+5V", (148.59, 100.33), rotation=90)


def _gnd(sym_at, *via):
    return PowerSym(at=_PIN2, net="GND", outward=(-1.0, 0.0), sym_at=sym_at,
                    stub=[_PIN2, *via, sym_at])


def test_the_gate_takes_a_clean_spot_before_a_trade():
    """The first scored option clears both LETHALs for two pierces (a TRADE, which
    the lex accepts); a later one with the flag stepped aside is CLEAN. The gate
    takes the clean one — pinned by the emitted-sheet tests above; here, on the
    two predicates themselves."""
    base = Counter({"power_glyph_on_label": 1, "wire_over_power_glyph": 1,
                    "wire_through_own_power_body": 0, "L:power_glyph_on_label": 1,
                    "L:wire_over_power_glyph": 1, "#L": 2, "#H": 0, "#S": 0})
    trade = Counter({"wire_through_own_power_body": 2, "#L": 0, "#H": 0, "#S": 0})
    clean = Counter({"wire_through_own_power_body": 0, "#L": 0, "#H": 0, "#S": 0})
    assert not gol._clean(trade, base) and gol._trade(trade, base)
    assert gol._clean(clean, base)
    # a trade may not raise another LETHAL kind, however much the lex drops
    worse = Counter({"L:wire_through_body": 1, "wire_through_body": 1,
                     "#L": 1, "#H": 0, "#S": 0})
    assert not gol._trade(worse, base)


def test_the_flag_steps_off_the_leg_that_comes_down_to_the_glyph():
    zones = gol.label_text_zones(_SDA)
    sym, corner = (146.05, 105.41), (146.05, 102.87)
    ps = _gnd(sym, corner)
    spots = list(gol._flag_spots(ps, sym, ps.stub, zones, [_R19], [_FIVE_V], []))
    # left of the anchor only: one pitch right is the SDA text, two pitches left is R19.
    assert [(round(x, 2), round(y, 2)) for (x, y), _stub in spots] == [(143.51, 105.41)]
    assert spots[0][1] == [sym, spots[0][0]]
    # a wire where the flag's stub would run takes that spot away too
    wire = [((144.78, 104.14), (144.78, 106.68))]
    assert list(gol._flag_spots(ps, sym, ps.stub, zones, [_R19], [_FIVE_V], wire)) == []


def test_only_the_first_undriven_symbol_of_a_net_carries_its_flag():
    a, b = _gnd((146.05, 102.87)), _gnd((143.51, 102.87))
    rail = PowerSym(at=(0.0, 0.0), net="+5V")
    explicit = PowerSym(at=(0.0, 0.0), net="VBUS", lib="power:PWR_FLAG")
    vbus = PowerSym(at=(5.0, 0.0), net="VBUS")
    syms = [a, b, rail, explicit, vbus]
    assert gol.flag_carriers(syms) == {id(a), id(rail)}
    assert gol.flag_carriers(syms, frozenset({"GND"})) == {id(rail)}
