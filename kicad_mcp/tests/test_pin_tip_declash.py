"""SR-1125 — the two invariants that keep a spec net partition intact when the
geometry LOOKS clean.

Both defects shipped on the held-out corpus with ERC at 0 and every legibility
detector quiet, because neither has anything to look at:

  * a net MERGE from two pin TIPS landing on one coordinate — no wire, no
    label, no glyph (sonde_u: C4.1 on C5.2, a 100 pF filter node shorted to
    ground);
  * a net SPLIT from a wire drawn straight ACROSS its own member's pin tip —
    KiCad bonds a pin only at a wire ENDPOINT (interf_u: the crystal node's
    wire ran over C2.1 and left it a 1-pin net).
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.pcb_writer import PartSpec, parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.glue import (
    _coincident_foreign_pin_tips,
    _declash_nudge,
)
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import (
    split_wires_at_own_pin_tips,
)

# --- (1) coincident foreign pin tips → a net MERGE ---------------------------
#
# Device:C spans 7.62 mm tip-to-tip, so two caps stacked exactly 7.62 mm apart
# put the lower cap's TOP tip on the upper cap's BOTTOM tip — the sonde_u
# geometry, reproduced at spec level.

def _two_cap_column(dy: float):
    spec = {
        "board": {"name": "t"},
        "parts": [
            {"ref": "C4", "symbol": "Device:C", "value": "100pF",
             "footprint": "C_0402_1005Metric"},
            {"ref": "C5", "symbol": "Device:C", "value": "100pF",
             "footprint": "C_0402_1005Metric"},
        ],
        "nets": [
            {"name": "GND", "nodes": [["C4", "2"], ["C5", "2"]]},
            {"name": "SIG", "nodes": [["C4", "1"], ["C5", "1"]]},
        ],
    }
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {
        "C4": PartSpec(ref="C4", symbol="Device:C", value="100pF",
                       footprint="C_0402_1005Metric", at_mm=(100.0, 100.0 + dy)),
        "C5": PartSpec(ref="C5", symbol="Device:C", value="100pF",
                       footprint="C_0402_1005Metric", at_mm=(100.0, 100.0)),
    }
    return parts, circuit, catalog


def test_stacked_caps_touching_tips_are_a_merge():
    """7.62 mm pitch = Device:C's own tip-to-tip span → C4.1 lands on C5.2,
    two DIFFERENT nets on one point. This is the class every other gate is
    blind to, so it must be reported here."""
    parts, circuit, catalog = _two_cap_column(7.62)
    clashes = _coincident_foreign_pin_tips(parts, circuit, catalog)
    assert len(clashes) == 1, clashes
    _pt, keys, nets = clashes[0]
    assert keys == [("C4", "1"), ("C5", "2")]
    assert nets == ["GND", "SIG"]


def test_one_grid_cell_of_clearance_is_clean():
    parts, circuit, catalog = _two_cap_column(7.62 + 1.27)
    assert _coincident_foreign_pin_tips(parts, circuit, catalog) == []


def test_same_net_touch_is_not_a_merge():
    """Two tips of the SAME net at one point are a legitimate connection —
    the gate must not chase it (that is how a power glyph grounds a pin)."""
    parts, circuit, catalog = _two_cap_column(7.62)
    # re-declare both facing pins onto one net
    spec_nets = [SimpleNamespace(name="GND", nodes=[("C4", "1"), ("C5", "2")]),
                 SimpleNamespace(name="SIG", nodes=[("C4", "2"), ("C5", "1")])]
    circuit = SimpleNamespace(nets=spec_nets, parts=list(parts.values()))
    assert _coincident_foreign_pin_tips(parts, circuit, catalog) == []


def test_declash_nudge_separates_the_column_along_its_own_axis():
    """The push is ONE grid cell along the axis that already separates the two
    centres, so a column stays a column — and it must actually clear the tips."""
    parts, circuit, catalog = _two_cap_column(7.62)
    clash = _coincident_foreign_pin_tips(parts, circuit, catalog)[0]
    ref, (dx, dy) = _declash_nudge(clash, parts, catalog, frozen=frozenset())
    assert ref == "C4" and (dx, dy) == (0.0, 1.27)
    parts["C4"] = PartSpec(**{**parts["C4"].__dict__,
                              "at_mm": (100.0, 100.0 + 7.62 + 1.27)})
    assert _coincident_foreign_pin_tips(parts, circuit, catalog) == []


def test_declash_nudge_declines_when_every_owner_is_frozen():
    """A frozen-on-both-sides clash has no repair — the caller must be told
    (a diag anomaly), never handed a silent no-op that looks like success."""
    parts, circuit, catalog = _two_cap_column(7.62)
    clash = _coincident_foreign_pin_tips(parts, circuit, catalog)[0]
    assert _declash_nudge(clash, parts, catalog,
                          frozen=frozenset({"C4", "C5"})) is None


# --- (2) a wire drawn ACROSS its own pin tip → a net SPLIT -------------------

def _circuit(nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=v)
                                 for n, v in nets.items()])


def test_wire_over_own_pin_tip_is_split_at_the_tip():
    """interf_u's crystal node: the wire runs (60.96,127)->(76.2,127) straight
    over C2.1 at (73.66,127). kicad-cli leaves C2.1 a 1-pin net; the repair is
    to make the tip an ENDPOINT."""
    g = Geometry(wires=[WireSeg((60.96, 127.0), (76.2, 127.0), "N")])
    circuit = _circuit({"N": [("U9", "82"), ("C2", "1"), ("R1", "2")]})
    tips = {("U9", "82"): (60.96, 127.0), ("C2", "1"): (73.66, 127.0),
            ("R1", "2"): (76.2, 127.0)}
    n = split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                    net_render={"N": "template"})
    assert n == 1
    assert sorted((w.a, w.b) for w in g.wires) == [
        ((60.96, 127.0), (73.66, 127.0)), ((73.66, 127.0), (76.2, 127.0))]


def test_tip_already_an_endpoint_is_left_alone():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "N")])
    circuit = _circuit({"N": [("A", "1"), ("B", "1")]})
    tips = {("A", "1"): (0.0, 0.0), ("B", "1"): (10.0, 0.0)}
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"N": "wire"}) == 0
    assert len(g.wires) == 1


def test_tip_attached_elsewhere_on_its_net_is_left_alone():
    """opamp_summing: Rin2.2 is an ENDPOINT of one NINV wire and interior to a
    second, redundant NINV wire. It was never floating, so splitting there is
    pure golden churn."""
    g = Geometry(wires=[WireSeg((0.0, 0.0), (0.0, -12.7), "NINV"),
                        WireSeg((0.0, -12.7), (0.0, 12.7), "NINV")])
    circuit = _circuit({"NINV": [("Rin2", "2"), ("U1", "2")]})
    tips = {("Rin2", "2"): (0.0, 0.0), ("U1", "2"): (0.0, 12.7)}
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"NINV": "wire"}) == 0


def test_tip_carrying_its_own_label_is_left_alone():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "N")],
                 labels=[LabelGlyph(at=(5.0, 0.0), net="N")])
    circuit = _circuit({"N": [("A", "1"), ("B", "1")]})
    tips = {("A", "1"): (5.0, 0.0), ("B", "1"): (10.0, 0.0)}
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"N": "wire"}) == 0


def test_tip_carrying_its_own_power_glyph_is_left_alone():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "GND")],
                 power_symbols=[PowerSym(at=(5.0, 0.0), net="GND",
                                         stub=(), sym_at=(5.0, 0.0))])
    circuit = _circuit({"GND": [("A", "1"), ("B", "1")]})
    tips = {("A", "1"): (5.0, 0.0), ("B", "1"): (10.0, 0.0)}
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"GND": "wire"}) == 0


def test_label_rendered_net_is_out_of_scope():
    """A label-rendered net connects BY NAME; its members are not expected to
    sit on a wire, so the gate must not touch it."""
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "N")])
    circuit = _circuit({"N": [("A", "1"), ("B", "1")]})
    tips = {("A", "1"): (5.0, 0.0), ("B", "1"): (10.0, 0.0)}
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"N": "label"}) == 0


def test_clean_geometry_is_untouched():
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "N")])
    circuit = _circuit({"N": [("A", "1"), ("B", "1")]})
    tips = {("A", "1"): (0.0, 0.0), ("B", "1"): (10.0, 0.0)}
    before = [(w.a, w.b, w.net) for w in g.wires]
    assert split_wires_at_own_pin_tips(g, circuit, pin_tips=tips,
                                       net_render={"N": "wire"}) == 0
    assert [(w.a, w.b, w.net) for w in g.wires] == before
