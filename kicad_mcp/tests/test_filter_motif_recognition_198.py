"""#198: synthesized active filters are claimed by the motif that draws them.

With #191's real op-amp symbol the op-amp motifs can fire on the filter corpus,
and three of the four active fixtures were claimed by the WRONG one: the
Sallen-Key high-pass by ``rc_highpass`` (its C2/R2 pair on +IN), the MFB
low-pass by ``opamp_integrator`` and the MFB band-pass by
``opamp_differentiator`` — seen from −IN alone, an MFB stage is a series element
plus one feedback element. These tests pin the network signatures that tell
them apart (never part refs), recognizer by recognizer, and then the build.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import filter_fixtures as ff
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.symbol_lib import SymbolNotFound
from tests._lazy_cases import LazyCases


def _lib_present() -> bool:
    from silkrein.authoring.authoring.filter_synth_emit import GENERIC_OPAMP_SYMBOL
    try:
        SymbolCatalog().ensure(GENERIC_OPAMP_SYMBOL)
    except SymbolNotFound:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")

# The motifs that compete for an op-amp filter stage.
COMPETING = ("opamp_inverting", "opamp_integrator", "opamp_differentiator",
             "opamp_sallen_key", "opamp_mfb", "rc_highpass", "rc_lowpass")


def _ctx(spec: dict):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext

    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=catalog, part_at=parts,
                           pin_world=pin_world,
                           symbol_of=lambda r: parts[r].symbol if r in parts else None)


def _matches(spec: dict) -> dict[str, list]:
    """``{motif: [Match, ...]}`` for every competing motif that detects anything."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import iter_primitives

    ctx = _ctx(spec)
    out = {}
    for prim in iter_primitives():
        if prim.name in COMPETING:
            got = prim.detect(ctx)
            if got:
                out[prim.name] = got
    return out


def _fixture_spec(name: str) -> dict:
    return ff.load_fixture(name)["circuit_spec"]


def test_sallen_key_highpass_is_posed_by_sallen_key_not_rc_highpass():
    got = _matches(_fixture_spec("sk_hp_10k"))
    assert set(got) == {"opamp_sallen_key"}, sorted(got)
    (m,) = got["opamp_sallen_key"]
    assert m.anchor.ref == "U1"
    assert m.meta["response"] == "highpass"
    # Roles, not kinds: r1/r2 are the series pair (caps here), c1 the bootstrap
    # to OUT and c2 the shunt to GND (resistors here).
    assert (m.meta["r1_ref"], m.meta["r2_ref"], m.meta["c1_ref"], m.meta["c2_ref"]) == \
        ("C1", "C2", "R1", "R2")


def test_sallen_key_lowpass_unchanged():
    got = _matches(_fixture_spec("sk_lp_10k"))
    assert set(got) == {"opamp_sallen_key"}, sorted(got)
    assert sorted(m.anchor.ref for m in got["opamp_sallen_key"]) == ["U1", "U2"]
    assert {m.meta["response"] for m in got["opamp_sallen_key"]} == {"lowpass"}
    m1 = next(m for m in got["opamp_sallen_key"] if m.anchor.ref == "U1")
    assert (m1.meta["r1_ref"], m1.meta["r2_ref"], m1.meta["c1_ref"], m1.meta["c2_ref"]) == \
        ("R1", "R2", "C1", "C2")


@pytest.mark.parametrize(("name", "response", "anchors"), [
    ("mfb_lp_10k", "lowpass", ["U1"]),
    ("mfb_bp_10k", "bandpass", ["U1", "U2"]),
])
def test_mfb_is_claimed_by_opamp_mfb_only(name, response, anchors):
    got = _matches(_fixture_spec(name))
    # Before #198 the integrator (LP) / differentiator (BP) claimed these.
    assert set(got) == {"opamp_mfb"}, sorted(got)
    assert sorted(m.anchor.ref for m in got["opamp_mfb"]) == anchors
    assert {m.meta["response"] for m in got["opamp_mfb"]} == {response}


def test_mfb_lowpass_slots():
    (m,) = _matches(_fixture_spec("mfb_lp_10k"))["opamp_mfb"]
    # IN→R1→A1, A1→C1→GND, A1→R2→OUT, A1→R3→V1(−IN), V1→C2→OUT.
    assert [m.meta[f"z{i}_ref"] for i in range(1, 6)] == ["R1", "C1", "R2", "R3", "C2"]
    assert (m.meta["a_net"], m.meta["inn_net"], m.meta["out_net"]) == ("A1", "V1", "OUT")
    assert m.meta["in_external"] is True


def test_mfb_cascade_shares_the_interstage_net():
    got = {m.anchor.ref: m for m in _matches(_fixture_spec("mfb_bp_10k"))["opamp_mfb"]}
    assert got["U1"].meta["out_shared"] is True       # ST1 feeds stage 2's R4
    assert got["U1"].meta["in_external"] is True
    assert got["U2"].meta["in_external"] is False     # fed by U1's OUT
    assert got["U2"].meta["in_net"] == got["U1"].meta["out_net"] == "ST1"


def _opamp(ref: str, x: float) -> dict:
    return {"ref": ref, "symbol": "Amplifier_Operational:OPA197xD", "value": "OPAMP",
            "footprint": "SOIC-8", "at_mm": [x, 60.0]}


def _two_pin(ref: str, x: float) -> dict:
    sym = "Device:R" if ref.startswith("R") else "Device:C"
    return {"ref": ref, "symbol": sym, "value": "1k" if sym == "Device:R" else "1n",
            "footprint": "0603", "at_mm": [x, 60.0]}


def _integrator_with_prefilter() -> dict:
    """An integrator whose input node also carries an RC prefilter (R1 in, C1 to
    GND) — but NO second feedback to OUT. Not an MFB: the guard must not fire."""
    nets = [
        ("VCC", [("U1", "7")]), ("VEE", [("U1", "4")]),
        ("IN", [("R1", "1")]),
        ("A1", [("R1", "2"), ("C1", "1"), ("R2", "1")]),
        ("GND", [("C1", "2"), ("U1", "3")]),
        ("V1", [("R2", "2"), ("C2", "1"), ("U1", "2")]),
        ("OUT", [("C2", "2"), ("U1", "6")]),
    ]
    return {"parts": [_opamp("U1", 100.0), _two_pin("R1", 114.0), _two_pin("C1", 122.0),
                      _two_pin("R2", 130.0), _two_pin("C2", 138.0)],
            "nets": [{"name": n, "nodes": [list(x) for x in nodes]} for n, nodes in nets]}


def test_integrator_without_second_feedback_still_fires():
    got = _matches(_integrator_with_prefilter())
    assert "opamp_mfb" not in got
    (m,) = got["opamp_integrator"]
    assert (m.meta["rin_ref"], m.meta["cf_ref"]) == ("R2", "C2")


def test_mfb_second_feedback_helper():
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_inverting import (
        _mfb_second_feedback,
    )
    nodes = {
        "A": [("R1", "2"), ("R3", "1"), ("R4", "1"), ("C1", "1")],
        "OUT": [("R3", "2"), ("C2", "2"), ("U1", "6")],
        "V": [("R4", "2"), ("C2", "1"), ("U1", "2")],
        "IN": [("R1", "1")],
        "GND": [("C1", "2")],
    }
    assert _mfb_second_feedback("A", "R4", "OUT", nodes)
    nodes["OUT"].remove(("R3", "2"))
    nodes["GND"].append(("R3", "2"))       # R3 now a shunt, not a feedback
    assert not _mfb_second_feedback("A", "R4", "OUT", nodes)


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    def build(name: str) -> dict:
        return ff.build_fixture_board(ff.load_fixture(name), tmp_path_factory.mktemp(name),
                                      sheet_layout="search")   # the motifs are the search's
    return LazyCases(("sk_lp_10k", "sk_hp_10k", "mfb_lp_10k", "mfb_bp_10k"), build)


@pytest.mark.parametrize(("name", "motif"), [
    ("sk_lp_10k", "opamp_sallen_key"),
    ("sk_hp_10k", "opamp_sallen_key"),
    ("mfb_lp_10k", "opamp_mfb"),
    ("mfb_bp_10k", "opamp_mfb"),
])
def test_build_engages_the_right_motif_with_nothing_left_over(built, name, motif):
    res = built[name]
    layer2 = res["layer2"]
    opamp_motifs = {e["template"] for e in layer2["engaged"] if e["anchor_ref"].startswith("U")}
    assert opamp_motifs == {motif}, layer2["engaged"]
    assert layer2["fell_back_to_generic"] == []
    assert res["netlist_partition"]["ok"] is True
