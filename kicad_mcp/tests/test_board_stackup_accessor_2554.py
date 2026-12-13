"""SR-2554 — one stackup accessor; every analysis tool reads the same substrate.

Two boards, identical copper:

* ``declared`` carries a ``(stackup)`` with 2 oz copper (0.07 mm) and a
  0.8 mm εr 3.66 core — nothing about it is the default, so a tool that ignores
  the stackup shows up as a wrong number;
* ``bare`` carries no ``(stackup)`` at all (the default no-``board``-block
  build). Every tool must solve it on the SAME assumed stack — the emitter's
  default 2-layer stack (1.53 mm FR4 εr 4.5, 1 oz) — and say so.

Before SR-2554: ampacity / DC PDN / thermal ignored the declared 2 oz copper;
openEMS assumed 0.2 mm εr 4.4 for ``bare``; ``analyze_impedance`` could not
solve ``bare``; the AC PDN cap loop height was a fixed 0.2 mm.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn
from kicad_mcp.analysis.board_stackup import (
    STACKUP_SOURCE_ASSUMED,
    STACKUP_SOURCE_BOARD,
    assumed_default_stackup,
    copper_thickness_map_m,
    resolve_board_stackup,
)
from kicad_mcp.analysis.impedance import analyze_impedance, analyze_length_match
from kicad_mcp.analysis.pdn import (
    analyze_pdn,
    check_ampacity,
    check_via_ampacity,
    segment_currents,
)
from kicad_mcp.analysis.thermal import analyze_thermal
from kicad_mcp.openems.run_board import (
    _copper_thickness_mm,
    _dielectric_gap,
    _extract_microstrip,
)

_DECLARED_STACKUP = """\t(setup
\t\t(stackup
\t\t\t(layer "F.Cu" (type "copper") (thickness 0.07))
\t\t\t(layer "dielectric 1" (type "core") (thickness 0.8) (material "FR408HR")
\t\t\t\t(epsilon_r 3.66) (loss_tangent 0.0092))
\t\t\t(layer "B.Cu" (type "copper") (thickness 0.07))
\t\t)
\t)
"""


def _fp(ref: str, x: float, pad1_net: tuple[int, str],
        pad2_net: tuple[int, str] | None, lib: str, value: str = "1k") -> str:
    p2 = (f'(net {pad2_net[0]} "{pad2_net[1]}")' if pad2_net else "")
    return f"""\t(footprint "{lib}"
\t\t(layer "F.Cu")
\t\t(at {x} 50)
\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "{value}" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste")
\t\t\t(net {pad1_net[0]} "{pad1_net[1]}"))
\t\t(pad "2" smd rect (at 0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") {p2})
\t)
"""


def _board(path: Path, *, declared: bool) -> Path:
    vcc, gnd = (1, "VCC"), (2, "GND")
    thickness = "0.94" if declared else "1.6"
    text = (
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        f"\t(general (thickness {thickness}))\n\t(paper \"A4\")\n"
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) '
        '(13 "F.Mask" user) (9 "F.Paste" user) (44 "Edge.Cuts" user))\n'
        + (_DECLARED_STACKUP if declared else "")
        + '\t(net 0 "")\n\t(net 1 "VCC")\n\t(net 2 "GND")\n\t(net 3 "SIG")\n'
        + _fp("R1", 100, vcc, None, "kicad_mcp:R_0603")
        + _fp("R2", 120, vcc, None, "kicad_mcp:R_0603")
        + _fp("C1", 110, vcc, gnd, "Capacitor_SMD:C_0603_1608Metric", "100n")
        + '\t(segment (start 99.175 50) (end 119.175 50) (width 0.3) '
          '(layer "F.Cu") (net 1) (uuid "00000000-0000-0000-0000-000000000001"))\n'
        + '\t(segment (start 100 60) (end 120 60) (width 0.3) (layer "F.Cu") '
          '(net 3) (uuid "00000000-0000-0000-0000-000000000002"))\n'
        + '\t(zone (net 2) (net_name "GND") (layer "B.Cu") '
          '(uuid "00000000-0000-0000-0000-000000000003")\n'
          '\t\t(polygon (pts (xy 90 40) (xy 130 40) (xy 130 70) (xy 90 70))))\n'
        + '\t(zone (net 1) (net_name "VCC") (layer "F.Cu") '
          '(uuid "00000000-0000-0000-0000-000000000004")\n'
          '\t\t(polygon (pts (xy 90 64) (xy 130 64) (xy 130 70) (xy 90 70))))\n'
        + '\t(gr_rect (start 90 40) (end 130 70) (layer "Edge.Cuts") '
          '(uuid "00000000-0000-0000-0000-000000000005"))\n'
        + ")\n")
    path.write_text(text)
    return path


@pytest.fixture
def declared(tmp_path):
    return _board(tmp_path / "declared.kicad_pcb", declared=True)


@pytest.fixture
def bare(tmp_path):
    return _board(tmp_path / "bare.kicad_pcb", declared=False)


_LOAD = {"net": "VCC", "source": {"ref": "R1", "pad": "1"},
         "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
         "rail_voltage_v": 3.3}


# --- the accessor ------------------------------------------------------------


def test_accessor_reads_declared_stackup(declared):
    st = resolve_board_stackup(declared)
    assert st.source == STACKUP_SOURCE_BOARD and not st.assumed
    assert st.copper_thickness_m_by_layer() == {"F.Cu": pytest.approx(70e-6),
                                                "B.Cu": pytest.approx(70e-6)}
    diel = [ly for ly in st.layers if ly.kind == "dielectric"]
    assert [(d.thickness_mm, d.eps_r) for d in diel] == [(0.8, 3.66)]
    assert st.provenance() == {"stackup_source": "board"}


def test_accessor_assumes_the_emitter_default_and_says_so(bare):
    st = resolve_board_stackup(bare)
    assert st.source == STACKUP_SOURCE_ASSUMED and st.assumed
    got = [(ly.name, ly.thickness_mm, ly.eps_r) for ly in st.layers]
    assert got == [("F.Cu", 0.035, None), ("dielectric 1", 1.53, 4.5),
                   ("B.Cu", 0.035, None)]
    assert "declares no (stackup)" in st.note and st.warnings == (st.note,)
    assert st.provenance()["stackup_source"] == "assumed_default"


def test_assumed_default_is_what_the_emitter_writes():
    """Not a second copy of the table: the 4-layer assumption is the emitter's
    own default for ``{"board": {"layers": 4}}``."""
    from kicad_mcp.authoring.board_spec_impedance import resolve_stackup
    from kicad_mcp.authoring.board_spec_model import BoardSpec
    emitted = resolve_stackup(BoardSpec(layers=4))
    assumed = assumed_default_stackup(4)
    assert [(a.name, a.thickness_mm, a.eps_r) for a in assumed] == [
        (e.name, e.thickness_mm, e.epsilon_r) for e in emitted]
    # A 0.8 mm 2-layer board keeps its stated thickness.
    thin = assumed_default_stackup(2, 0.8)
    assert sum(ly.thickness_mm for ly in thin) == pytest.approx(0.8)


def test_copper_map_overrides(declared):
    by_layer, prov = copper_thickness_map_m(declared, outer_m=35e-6)
    assert by_layer == {"F.Cu": 35e-6, "B.Cu": 35e-6}
    assert prov["copper_source"] == "argument"
    assert prov["stackup_source"] == "board"
    _, prov = copper_thickness_map_m(declared)
    assert prov["copper_source"] == "stackup"


# --- every migrated consumer reads the declared stackup ----------------------


def test_ampacity_reads_declared_copper_weight(declared):
    got = check_ampacity(declared, {"VCC": 2.0})
    one_oz = check_ampacity(declared, {"VCC": 2.0}, copper_thickness_m=35e-6)
    assert got["copper_thickness_m"] == pytest.approx(70e-6)
    assert got["stackup_source"] == "board"
    assert got["copper_source"] == "stackup"
    assert one_oz["copper_source"] == "argument"
    dt_2oz = got["nets"][0]["worst"]["temp_rise_c"]
    dt_1oz = one_oz["nets"][0]["worst"]["temp_rise_c"]
    assert dt_2oz < 0.4 * dt_1oz       # (½)^(0.725/0.44) ≈ 0.32


def test_pdn_reads_declared_copper_weight(declared):
    got = analyze_pdn(declared, _LOAD, include_zones=False)
    one_oz = analyze_pdn(declared, _LOAD, include_zones=False,
                         copper_thickness_m=35e-6)
    assert got["ok"] and one_oz["ok"]
    assert got["stackup_source"] == "board"
    assert got["copper_thickness_m"] == pytest.approx(70e-6)
    r2, r1 = (r["paths"][0]["resistance_mohm"] for r in (got, one_oz))
    assert r2 == pytest.approx(r1 / 2, rel=1e-3)


def test_segment_currents_and_via_ampacity_report_the_source(declared):
    sc = segment_currents(declared, _LOAD)
    assert sc["ok"] and sc["stackup_source"] == "board"
    via = check_via_ampacity(declared, {"VCC": 1.0})
    assert via["ok"] and via["stackup_source"] == "board"
    assert via["copper_thickness_m"] == pytest.approx(70e-6)


def test_thermal_reads_declared_copper_weight(declared):
    res = analyze_thermal(declared, {"C1": 0.1}, board_area_mm2=1200.0)
    assert res["stack"]["copper_thickness_um"] == {"F.Cu": 70.0, "B.Cu": 70.0}
    assert res["stackup_source"] == "board"


def test_thermal_inner_copper_is_the_stackups_not_half_an_ounce(tmp_path):
    """The board-path default used to be 0.5 oz inner copper whatever the board
    said; the emitter's default 4-layer stack is 1 oz on every layer."""
    from kicad_mcp.analysis.thermal import extract_stack
    pcb = tmp_path / "four.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) '
        '(31 "B.Cu" signal) (44 "Edge.Cuts" user))\n\t(net 0 "")\n)\n')
    stack, _, _ = extract_stack(pcb, board_area_mm2=100.0)
    assert stack.copper_thickness_m["In1.Cu"] == pytest.approx(35e-6)
    assert stack.provenance["stackup_source"] == "assumed_default"
    stack, _, _ = extract_stack(pcb, board_area_mm2=100.0, inner_cu_um=17.5)
    assert stack.copper_thickness_m["In1.Cu"] == pytest.approx(17.5e-6)


def test_ac_pdn_loop_height_comes_from_the_stackup(declared, bare):
    geo = {"C1": {"pin_to_cap_mm": 2.0, "cap_to_via_mm": 1.0}}
    d = analyze_ac_pdn(declared, "VCC", v_ripple_v=0.05, i_transient_a=1.0,
                       cap_geometry=geo)
    b = analyze_ac_pdn(bare, "VCC", v_ripple_v=0.05, i_transient_a=1.0,
                       cap_geometry=geo)
    assert d["stackup_source"] == "board"
    assert d["return_plane"]["depth_mm"] == pytest.approx(0.8)
    assert d["return_plane"]["layer"] == "B.Cu"
    assert b["stackup_source"] == "assumed_default"
    assert b["return_plane"]["depth_mm"] == pytest.approx(1.53)
    assert any("declares no (stackup)" in w for w in b["warnings"])
    # The deeper loop is the larger mounted ESL — the depth is actually used.
    esl = [r["branches"]["caps"][0]["esl_h"] for r in (b, d)]
    assert esl[0] > esl[1]


def test_openems_microstrip_gap_reads_the_accessor(declared, bare):
    assert _dielectric_gap(declared) == (3.66, 0.8)
    assert _copper_thickness_mm(declared) == pytest.approx(0.07)
    assert _dielectric_gap(bare) == (4.5, 1.53)      # was (4.4, 0.2)
    assert _extract_microstrip(bare, "SIG")["stackup_source"] == "assumed_default"
    assert _extract_microstrip(declared, "SIG")["stackup_source"] == "board"


def test_impedance_solves_a_bare_board_on_the_assumed_stack(bare):
    res = analyze_impedance(bare)
    assert res["stackup_source"] == "assumed_default"
    assert res["has_stackup"] is False
    sig = next(n for n in res["nets"] if n["net"] == "SIG")
    assert (sig["height_mm"], sig["eps_r"]) == (1.53, 4.5)
    assert any("declares no (stackup)" in w for w in res["warnings"])
    over = analyze_impedance(bare, dielectric_height_mm=0.2, dielectric_eps_r=4.5)
    assert over["stackup_source"] == "argument"
    assert analyze_length_match(bare, {"g": ["SIG", "VCC"]})["stackup_source"] \
        == "assumed_default"


# --- consistency: one board, every consumer, one substrate -------------------


def _report(pcb: Path) -> dict:
    imp = next(n for n in analyze_impedance(pcb)["nets"] if n["net"] == "SIG")
    eps_oe, h_oe = _dielectric_gap(pcb)
    ac = analyze_ac_pdn(pcb, "VCC", v_ripple_v=0.05, i_transient_a=1.0)
    amp = check_ampacity(pcb, {"VCC": 1.0})
    pdn = analyze_pdn(pcb, _LOAD, include_zones=False)
    th = analyze_thermal(pcb, {"C1": 0.1}, board_area_mm2=1200.0)
    return {
        "height_mm": {imp["height_mm"], h_oe, round(ac["return_plane"]["depth_mm"], 4)},
        "eps_r": {imp["eps_r"], eps_oe},
        "copper_um": {round(amp["copper_thickness_m"] * 1e6, 3),
                      round(pdn["copper_thickness_m"] * 1e6, 3),
                      round(imp["width_mm"] * 0 + _copper_thickness_mm(pcb) * 1e3, 3),
                      th["stack"]["copper_thickness_um"]["F.Cu"]},
        "source": {ac["stackup_source"], amp["stackup_source"],
                   pdn["stackup_source"], th["stackup_source"],
                   analyze_impedance(pcb)["stackup_source"],
                   _extract_microstrip(pcb, "SIG")["stackup_source"]},
    }


@pytest.mark.parametrize("which, height, eps, cu, source", [
    ("declared", 0.8, 3.66, 70.0, "board"),
    ("bare", 1.53, 4.5, 35.0, "assumed_default"),
])
def test_every_consumer_agrees_on_the_substrate(which, height, eps, cu, source,
                                                 declared, bare):
    rep = _report(declared if which == "declared" else bare)
    assert rep == {"height_mm": {height}, "eps_r": {eps}, "copper_um": {cu},
                   "source": {source}}


def test_the_mcp_tools_default_to_the_board_stackup(declared):
    """The seam an agent calls: the tool wrappers used to pin 35 µm / 17.5 µm
    defaults of their own, so the library fix alone would not have reached them."""
    from kicad_mcp.server import (
        analyze_pdn_tool,
        analyze_thermal_tool,
        check_ampacity_tool,
        check_via_ampacity_tool,
    )
    amp = check_ampacity_tool(str(declared), {"VCC": 2.0})
    assert amp["copper_thickness_m"] == pytest.approx(70e-6)
    pdn = analyze_pdn_tool(str(declared), _LOAD, include_zones=False)
    assert pdn["copper_thickness_m"] == pytest.approx(70e-6)
    assert check_via_ampacity_tool(str(declared), {"VCC": 1.0})["stackup_source"] == "board"
    th = analyze_thermal_tool(str(declared), {"C1": 0.1}, board_area_mm2=1200.0)
    assert th["stack"]["copper_thickness_um"]["F.Cu"] == 70.0


def test_the_thermal_tools_import_their_own_modules():
    """``tools/analysis.py`` imported ``.analysis.thermal`` (→ the non-existent
    ``kicad_mcp.tools.analysis.thermal``) so all three thermal MCP tools raised
    ModuleNotFoundError on every call; found while wiring the seam test above."""
    import importlib

    from kicad_mcp.server import rank_thermal_via_arrays_tool
    res = rank_thermal_via_arrays_tool(pad_size_mm=[3, 3], power_w=1.0,
                                       via_counts=[0, 4])
    assert res["candidates"]
    importlib.import_module("kicad_mcp.datasheets.thermal_table")
