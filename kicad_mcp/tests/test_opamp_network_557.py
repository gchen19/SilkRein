"""#557 — one motif for a whole op-amp network.

``opamp_net_graph`` reads the parts between op-amp pins as series / parallel branches,
``opamp_net_layout`` draws them (feedback wires back in rows on its input's side), and
``opamp_network`` tries each op-amp both ways up and keeps a clean drawing or none.
The carriers are the eight circuits of ``design/motif_gap_review``.
"""
from __future__ import annotations

import copy
import itertools
import json
from collections import Counter
from pathlib import Path

import pytest
from silkrein.parts.authoring import symbol_lib
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch_gd.layer2_templates import opamp_net_graph as graph
from silkrein.schematic.authoring.sch_gd.layer2_templates import opamp_network as on
from silkrein.schematic.authoring.sch_gd.layer2_templates.primitive import TemplateContext

REVIEW = Path(__file__).resolve().parents[2] / "design" / "motif_gap_review"
CIRCUITS = ("ac_noninv_single_supply", "howland_current_pump", "precision_rectifier",
            "rc_phase_shift_osc", "tow_thomas_biquad", "twin_t_notch",
            "virtual_ground_splitter", "wien_bridge_osc")


def _stock() -> bool:
    try:
        symbol_lib.extract_symbol_block("Amplifier_Operational:OPA197xD")
    except Exception:
        return False
    return True


pytestmark = pytest.mark.skipif(not _stock(), reason="KiCad stock symbols not installed")


def _spec(name: str) -> dict:
    return json.loads((REVIEW / name / "spec.json").read_text())


def _ctx(spec: dict) -> TemplateContext:
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(circuit=circuit, catalog=SymbolCatalog(), part_at=parts,
                           pin_world=lambda _r, _p: None,
                           symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _match(spec: dict):
    ctx, prim = _ctx(spec), on.OpampNetworkPrimitive()
    return prim, ctx, prim.detect(ctx)


def _show(tree) -> str:
    if isinstance(tree, graph.Part):
        return tree.ref
    if isinstance(tree, graph.Series):
        return "(" + "-".join(_show(i) for i in tree.items) + ")"
    return "{" + "|".join(_show(i) for i in tree.items) + "}"


# --- reading -----------------------------------------------------------------

def test_a_branch_is_read_as_a_chain_with_its_shunts_on_the_joints():
    _p, _c, (m,) = _match(_spec("rc_phase_shift_osc"))
    net = m.meta["network"]
    assert {_show(t) for _a, _b, t in net.branches} == {"Rf", "(R3-C3-C2-C1)"}
    assert {n: [_show(t) for t, _r in s] for n, s in net.shunts.items()} \
        == {"PS1": ["R1"], "PS2": ["R2"]}


def test_a_parallel_group_inside_a_chain():
    _p, _c, (m,) = _match(_spec("wien_bridge_osc"))
    assert {_show(t) for _a, _b, t in m.meta["network"].branches} \
        == {"(Rf1-{Rf2|D1|D2})", "(C1-R1)"}


def test_gates_are_in_signal_order_and_the_loop_does_not_confuse_it():
    _p, _c, (m,) = _match(_spec("tow_thomas_biquad"))
    assert [g.ref for g in m.meta["network"].gates] == ["U1", "U2", "U3"]


@pytest.mark.parametrize("change", ["foreign ic", "bridge"])
def test_what_is_not_of_this_shape_is_declined(change):
    spec = copy.deepcopy(_spec("wien_bridge_osc"))
    nets = {n["name"]: n["nodes"] for n in spec["nets"]}
    if change == "foreign ic":
        spec["parts"].append({**spec["parts"][0], "ref": "U9",
                              "symbol": "Connector_Generic:Conn_01x08"})
        nets["WA"].append(["U9", "3"])
    else:                                   # a resistor between the two arms' midpoints
        spec["parts"].append({**spec["parts"][0], "ref": "R9", "symbol": "Device:R"})
        nets["WA"].append(["R9", "1"])
        nets["FBM"].append(["R9", "2"])
    assert _match(spec)[2] == []


@pytest.mark.parametrize("fixture", ["opamp_buffer", "opamp_inverting", "opamp_noninverting",
                                     "opamp_difference", "opamp_sallen_key", "opamp_summing",
                                     "opamp_integrator", "opamp_differentiator"])
def test_a_network_an_op_amp_motif_draws_whole_stays_with_it(fixture):
    from silkrein.schematic.authoring.sch_gd.verification import golden
    assert _match(golden.load_spec(fixture))[2] == []


# --- drawing -----------------------------------------------------------------

@pytest.mark.parametrize("name", CIRCUITS)
def test_every_signal_net_is_drawn_and_nothing_is_left_out(name):
    prim, ctx, (m,) = _match(_spec(name))
    got = prim.emit(m, ctx)
    assert got.handled_nets == set(m.meta["network"].nodes)
    assert all(any(w.net == n for w in got.wires) for n in m.meta["network"].nodes)
    assert m.meta["network"].refs() <= set(got.placed_parts)
    assert all(w.a[0] == w.b[0] or w.a[1] == w.b[1] for w in got.wires)


@pytest.mark.parametrize("name", ["precision_rectifier", "twin_t_notch", "rc_phase_shift_osc",
                                  "wien_bridge_osc", "tow_thomas_biquad"])
def test_either_input_may_be_on_top(name):
    """The op-amp turned over, its inputs exchanged, is drawn as cleanly; it costs more,
    so the symbol's own way up is what ships when both are clean."""
    prim, ctx, (m,) = _match(_spec(name))
    n = len(m.meta["network"].gates)
    drawn = {mir: prim._draw(m.meta, ctx, mir) for mir in itertools.product((None, "x"), repeat=n)}
    assert all(g is not None for g in drawn.values())
    over = drawn[("x",) * n][1]
    assert set(over.placed_mirror.values()) == {"x"} and len(over.placed_mirror) == n
    assert prim.emit(m, ctx).placed_mirror == {}


def _row_of(local, ref) -> float:
    return local.placed_parts[ref][0][1]


@pytest.mark.parametrize("mirror", [None, "x"])
def test_feedback_returns_on_its_inputs_side(mirror):
    """Wien bridge: the gain arm goes to -IN, the RC arm to +IN; turning the op-amp
    over exchanges the sides."""
    prim, ctx, (m,) = _match(_spec("wien_bridge_osc"))
    _cost, local = prim._draw(m.meta, ctx, (mirror,))
    gain, rc, gate = (_row_of(local, r) for r in ("Rf1", "R1", "U1"))
    assert (rc < gate < gain) if mirror is None else (gain < gate < rc)


def test_feedback_from_further_along_the_output_is_outside():
    """Precision rectifier: D1 comes from the op-amp, R2 from behind D2."""
    prim, ctx, (m,) = _match(_spec("precision_rectifier"))
    local = prim.emit(m, ctx)
    assert _row_of(local, "U1") < _row_of(local, "D1") < _row_of(local, "R2")


# --- net names ---------------------------------------------------------------

@pytest.mark.parametrize("name", CIRCUITS)
def test_every_net_is_named_once_and_names_lie_flat(name):
    """As in the redraws: on a column or at the end of a lead, text sideways. PS2, between
    two ladder rungs, has no clear flat spot and is left to the naming pass."""
    prim, ctx, (m,) = _match(_spec(name))
    got = prim.emit(m, ctx)
    left = {"PS2"} if name == "rc_phase_shift_osc" else set()
    assert sorted(lab.net for lab in got.labels) == sorted(set(m.meta["network"].nodes) - left)
    assert all(lab.rotation in (0.0, 180.0) for lab in got.labels)
    for lab in got.labels:                      # each on a wire of its own net
        assert any(on._on(tuple(lab.at), w.a, w.b) for w in got.wires if w.net == lab.net)


def test_a_name_goes_on_a_column_before_a_lead_and_keeps_off_what_is_there():
    from silkrein.schematic.authoring.sch_gd.layer2_templates.opamp_net_names import Namer
    column = ("A", (0.0, 0.0), (0.0, 7.62))
    at, rot, just, legs = Namer([column], [], {}, {}).place("A", 1)
    assert (at[0], rot, just, legs) == (0.0, 0, "left", [])
    at, rot, just, legs = Namer([column], [], {}, {}).place("A", -1)
    assert (at[0], rot, just, legs) == (0.0, 180, "right", [])
    # a body all along the wanted side sends it to the other one
    wall = (1.0, -20.0, 30.0, 20.0)
    assert Namer([column], [wall], {}, {}).place("A", 1)[1] == 180
    # a net with one pin: a lead out along the pin, the name at its end
    tip = (0.0, 0.0)
    got = Namer([], [], {("R1", "1"): tip}, {("R1", "1"): "A"}).place("A", -1, (tip, (-1, 0)))
    assert got == ((-2.54, 0.0), 180, "right", [(tip, (-2.54, 0.0))])
    everywhere = (-99.0, -99.0, 99.0, 99.0)
    assert Namer([column], [everywhere], {}, {}).place("A", 1) is None


# --- the check that lets a drawing ship --------------------------------------

def test_faults_sees_a_short_a_crossing_a_body_and_an_open():
    pins = {("R1", "1"): (0.0, 0.0), ("R2", "1"): (10.0, 0.0), ("R3", "1"): (5.0, 0.0)}
    net_of = {("R1", "1"): "A", ("R2", "1"): "A", ("R3", "1"): "B"}
    want = {"A": [("R1", "1"), ("R2", "1")]}
    run = ("A", (0.0, 0.0), (10.0, 0.0))
    ok = {p: xy for p, xy in pins.items() if p[0] != "R3"}
    assert on.faults([run], ok, net_of, {}, want) == []
    assert on.faults([run], pins, net_of, {}, want) == ["A touches R3.1"]
    assert on.faults([run, ("B", (5.0, -5.0), (5.0, 5.0))], ok, net_of, {}, want) == ["A meets B"]
    assert on.faults([run], ok, net_of, {"R9": (4.0, -1.0, 6.0, 1.0)}, want) \
        == ["A runs through R9"]
    assert on.faults([("A", (0.0, 0.0), (4.0, 0.0))], ok, net_of, {}, want) \
        == ["A is not one wire"]


# --- the sheet that ships ----------------------------------------------------

@pytest.mark.parametrize("name", CIRCUITS)
def test_the_shipped_sheet_is_clean_and_wired(name, tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.schematic.schematic_inspect import score_schematic_report
    r = build_project(_spec(name), str(tmp_path), project_name=name, place_board=False,
                      sheet_layout="search")
    assert r["netlist_partition"]["ok"], r["netlist_partition"]
    assert "opamp_network" in {e["template"] for e in r["layer2"]["engaged"]}
    found = score_schematic_report(str(tmp_path / f"{name}.kicad_sch"),
                                   lens="eyeball")["violations"]
    bad = Counter(v["kind"] for t in ("lethal", "hard") for v in found.get(t) or [])
    assert not bad, bad
    # no second flag beside the motif's own (it drew one where a name was grazed)
    text = (tmp_path / f"{name}.kicad_sch").read_text()
    for net in {n["name"] for n in _spec(name)["nets"]} - {"GND", "+5V", "+9V", "+12V", "-12V"}:
        assert text.count(f'label "{net}"') == 1, net
