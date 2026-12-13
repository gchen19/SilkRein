"""SR-1637 follow-up (epic SR-1852) — four-side IC synthesis is reachable, and OPT-IN.

``ic_symbol_synth`` merged opt-in (SR-1650) behind a lever no ``build_project`` /
MCP caller could reach without pinning a lever (which bypasses lever selection).
It now resolves per build: an explicit lever wins, then the spec's own
``synth_ic_symbols`` key (what ``build_project(synth_ic_symbols=...)`` writes);
unset is OFF for posed and unposed specs alike. AUTO-on for posed specs was
measured and held: on 41 posed strip-IC fixtures lethal/hard/soft went
20/71/102 -> 18/113/512 with 8 fixtures gaining a lethal — the label/wire stage
still assumes one-sided pins (SR-1638).

Pose contract (when opted in): pins keep their PAD numbers, so
``anchor``/``to``/``align`` references resolve unchanged. The one pose a side
change could break is a chain ``anchor`` on a pin the synthesiser puts on the
rail row (vertical => the chain declines); such a pad is kept on left/right.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.sch_gd.ic_symbol_synth import (
    plan_sides,
    resolve_synth_ic_symbols,
    strip_ic_refs,
    synthesize_ic_symbols,
)


def _big_strip_spec(draw=None):
    """A 12-pad strip IC (rails go on TOP at >= 12 pads) with a decap on VIN."""
    nets = [
        {"name": "VIN", "nodes": [["U1", "1"], ["U1", "2"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "3"], ["U1", "4"], ["C1", "2"], ["R2", "2"]]},
        {"name": "SW", "nodes": [["U1", "5"], ["U1", "6"]]},
        {"name": "FB", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
        {"name": "VOUT", "nodes": [["U1", "8"], ["R1", "1"]]},
        {"name": "EN", "nodes": [["U1", "9"]]},
        {"name": "PG", "nodes": [["U1", "10"]]},
    ]
    spec = {
        "parts": [
            {"ref": "U1", "value": "BUCK12", "footprint": "QFN-12",
             "symbol": "Connector_Generic:Conn_01x12"},
            {"ref": "C1", "value": "10uF", "footprint": "0603", "symbol": "Device:C"},
            {"ref": "R1", "value": "100k", "footprint": "0402", "symbol": "Device:R"},
            {"ref": "R2", "value": "22k", "footprint": "0402", "symbol": "Device:R"},
        ],
        "nets": nets,
    }
    if draw is not None:
        spec["draw"] = draw
    return spec


_VIN_DECAP = [{"anchor": "U1.1", "override": True,
               "chain": [{"gap_mm": 5.08}, {"shunt_down": "C1"}]}]


# --- resolution ---------------------------------------------------------------

def test_default_is_off_for_posed_and_unposed_specs_alike():
    assert resolve_synth_ic_symbols(_big_strip_spec()) is False
    assert resolve_synth_ic_symbols(_big_strip_spec(draw=[])) is False
    assert resolve_synth_ic_symbols(_big_strip_spec(draw=_VIN_DECAP)) is False


def test_spec_key_turns_it_on_and_the_lever_overrides_the_key():
    on = {**_big_strip_spec(draw=_VIN_DECAP), "synth_ic_symbols": True}
    off = {**_big_strip_spec(), "synth_ic_symbols": False}
    assert resolve_synth_ic_symbols(on) is True
    assert resolve_synth_ic_symbols({**_big_strip_spec(), "synth_ic_symbols": True}) is True
    assert resolve_synth_ic_symbols(off) is False
    assert resolve_synth_ic_symbols(on, False) is False
    assert resolve_synth_ic_symbols(off, True) is True


def test_unopted_spec_is_returned_untouched_by_the_stage():
    from kicad_mcp.authoring.sch_gd.glue_stages_frame import _maybe_synth_ic_symbols
    for spec in (_big_strip_spec(), _big_strip_spec(draw=_VIN_DECAP)):
        assert _maybe_synth_ic_symbols(spec, None, None) is spec
    on = {**_big_strip_spec(draw=_VIN_DECAP), "synth_ic_symbols": True}
    assert _maybe_synth_ic_symbols(on, None, None) is not on
    assert _maybe_synth_ic_symbols(on, False, None) is on
    # opted in but every IC has a real symbol (the SR-1814 sealed set, the SR-1852
    # bench): the SAME spec object comes back, so those builds are byte-identical
    real = {**_big_strip_spec(draw=_VIN_DECAP), "synth_ic_symbols": True}
    real["parts"][0]["symbol"] = "Regulator_Switching:LMR33630ADDA"
    assert _maybe_synth_ic_symbols(real, None, None) is real


def test_no_routine_corpus_spec_opts_in_so_goldens_cannot_move():
    from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec
    on = [fx for fx in list_fixtures("routine") if resolve_synth_ic_symbols(load_spec(fx))]
    assert on == []
    # ... while the synthesiser still has 41 corpus fixtures to act on when asked.
    assert sum(1 for fx in list_fixtures("routine") if strip_ic_refs(load_spec(fx))) >= 40


# --- pose resolution ------------------------------------------------------------

def test_an_anchored_rail_pad_is_kept_off_the_rail_row():
    spec = _big_strip_spec()
    pads = [str(i) for i in range(1, 13)]
    net_of = {str(p): n["name"] for n in spec["nets"] for r, p in n["nodes"] if r == "U1"}
    plain = plan_sides(pads, net_of)
    assert "1" in [p for p, _ in plain["top"]]            # VIN rides the rail row ...
    kept = plan_sides(pads, net_of, horizontal=frozenset({"1"}))
    assert "1" not in [p for p, _ in kept["top"]]         # ... unless a chain anchors on it
    assert "1" in [p for p, _ in kept["left"] + kept["right"]]
    assert "2" in [p for p, _ in kept["top"]]             # its unanchored twin stays put
    # every pad still has exactly one side (nothing dropped, nothing duplicated)
    flat = sorted(p for side in kept.values() for p, _ in side)
    assert flat == sorted(pads)


def test_synthesis_reads_the_anchors_from_draw():   # synthesize_ic_symbols itself is unconditional
    out = synthesize_ic_symbols(_big_strip_spec(draw=_VIN_DECAP))
    block = out["_lib_symbols"][out["parts"][0]["symbol"]]
    from kicad_mcp.authoring.symbol_lib import parse_pins_from_symbol_block
    rot = {p["number"]: p["at"][2] for p in parse_pins_from_symbol_block(block)}
    assert rot["1"] in (0, 180)          # horizontal: the chain can hang off it
    assert rot["2"] in (90, 270)         # the unanchored VIN twin is on the rail row


def test_opted_in_posed_build_draws_the_chain_off_a_synthesised_rail_pin(tmp_path):
    """End to end through the ``build_sch`` seam the MCP tool uses: opted in, the
    VIN chain is POSED (not declined as vertical), the netlist is exact."""
    from kicad_mcp.authoring.sch.entry import build_sch
    spec = {**_big_strip_spec(draw=_VIN_DECAP), "synth_ic_symbols": True}
    res = build_sch(spec, tmp_path / "t.kicad_sch", preserve_edits=False, engine="sch_gd",
                    sch_gd_levers={"use_plan": True})
    assert res["synth_ic_symbols"] == ["U1"]
    assert [e["decision"] for e in res["draw"]["entries"]] == ["posed"]
    assert res["netlist_partition"]["ok"] is True
    text = (tmp_path / "t.kicad_sch").read_text()
    assert "kicad_mcp_synth:BUCK12" in text and "Conn_01x12" not in text


def test_posed_build_by_default_keeps_the_strip(tmp_path):
    from kicad_mcp.authoring.sch.entry import build_sch
    res = build_sch(_big_strip_spec(draw=_VIN_DECAP), tmp_path / "t.kicad_sch",
                    preserve_edits=False, engine="sch_gd", sch_gd_levers={"use_plan": True})
    assert "synth_ic_symbols" not in res
    assert "Connector_Generic:Conn_01x12" in (tmp_path / "t.kicad_sch").read_text()


# --- reachability -----------------------------------------------------------------

@pytest.mark.parametrize("fn_path", [
    "kicad_mcp.authoring.project_builder:build_project",
    "kicad_mcp.tools.authoring:build_project",
])
def test_build_project_and_the_mcp_tool_take_the_knob(fn_path):
    import importlib
    mod, name = fn_path.split(":")
    fn = getattr(importlib.import_module(mod), name)
    fn = getattr(fn, "fn", fn)                   # an MCP tool wrapper, if any
    param = inspect.signature(fn).parameters["synth_ic_symbols"]
    assert param.default is None


def test_build_project_writes_the_choice_into_the_spec(monkeypatch, tmp_path):
    """The kwarg travels IN the spec (so every sub-sheet reads it and it is not a
    lever override); the caller's dict is not mutated."""
    from kicad_mcp.authoring import project_builder
    seen = {}

    def fake(opts, spec):
        seen["spec"] = spec
        raise RuntimeError("stop")
    monkeypatch.setattr(project_builder, "_resolve_engine", fake)
    spec = _big_strip_spec()
    with pytest.raises(RuntimeError):
        project_builder.build_project(spec, tmp_path, project_name="t", synth_ic_symbols=True)
    assert seen["spec"]["synth_ic_symbols"] is True
    assert "synth_ic_symbols" not in spec
    with pytest.raises(RuntimeError):
        project_builder.build_project(spec, tmp_path, project_name="t")
    assert "synth_ic_symbols" not in seen["spec"]


def _two_sheet_spec():
    """Two sheets, a strip IC on each, joined by VIN/GND."""
    def ic(ref, sheet):
        return {"ref": ref, "value": "LMR33630", "footprint": "SOIC-8-EP",
                "symbol": "Connector_Generic:Conn_01x09", "sheet": sheet}
    return {
        "parts": [ic("U1", "a"), ic("U2", "b"),
                  {"ref": "C1", "value": "10uF", "footprint": "0603", "symbol": "Device:C",
                   "sheet": "a"},
                  {"ref": "C2", "value": "10uF", "footprint": "0603", "symbol": "Device:C",
                   "sheet": "b"}],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "2"], ["U2", "2"], ["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["U2", "1"], ["C1", "2"], ["C2", "2"]]},
            {"name": "FB1", "nodes": [["U1", "5"]]},
            {"name": "FB2", "nodes": [["U2", "5"]]},
        ],
    }


def test_explicit_true_reaches_every_sub_sheet(tmp_path):
    """``build_project(synth_ic_symbols=True)`` on a hierarchy: the key rides the
    spec into each sub-sheet's emit, so BOTH strip ICs are redrawn."""
    from kicad_mcp.authoring.project_builder import build_project
    res = build_project(_two_sheet_spec(), tmp_path, project_name="t", engine="sch_gd",
                        synth_ic_symbols=True, sch_gd_levers={"use_plan": True})
    subs = [p for p in tmp_path.glob("*.kicad_sch") if p.name != "t.kicad_sch"]
    assert len(subs) == 2, res.get("warnings")
    for sub in subs:
        text = sub.read_text()
        assert "kicad_mcp_synth:LMR33630" in text, sub.name
        assert "Connector_Generic:Conn_01x09" not in text, sub.name
