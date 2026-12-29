"""Redirect #2 lever B — external-FET gate-net inner escape.

The recognized half-bridge's 2-node gate / PGND-return nets (controller
DRVH/DRVL/PGND ↔ FET) must cross the dense F.Cu companion ring the commutation
cluster sits beyond. :func:`generate_gate_escape_vias` drops a small via-in-pad at
both terminals so the router dives the connection onto a free inner/back layer
(measured tps59124 13→11 unrouted on real Freerouting;
design/powerstage_routability_scoping_2026-06-27.md). Auto-enabled on the exact
board class (a recognized external half-bridge) so every integrated / no-FET board
stays byte-identical.
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.half_bridge import recognize_half_bridges
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes.hot_loop import _half_bridge_gate_nets
from tests.conftest import seeded_footprints

_TPS59124 = (Path(__file__).parent
             / "datasets/hand_authored_references/tps59124/spec.json")


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def _cli_or_skip():
    try:
        from kicad_mcp.cli import KiCadCli
        return KiCadCli()
    except Exception as exc:                       # pragma: no cover - env-dependent
        pytest.skip(f"kicad-cli unavailable: {exc!r}")


def _tps_circuit():
    return parse_spec(json.loads(_TPS59124.read_text()), strict=True)


# --- pure recognition (no cli / no build) -----------------------------------

def test_half_bridge_gate_nets_finds_both_rails_gate_and_pgnd():
    """Each recognized rail contributes its DRVH/DRVL gate nets + the LS PGND
    return — the 2-node controller↔FET connections — and excludes the multi-node
    switch / input power nodes."""
    circuit = _tps_circuit()
    ic_refs = {p.ref for p in circuit.parts if p.ref.startswith("U")}
    bridges = recognize_half_bridges(circuit.nets, ic_refs)
    assert len(bridges) == 2                        # dual-rail external-FET buck
    nets = {n for (n, *_rest) in _half_bridge_gate_nets(circuit, bridges)}
    # both rails' gate-drive + PGND return, nothing else
    assert {"DRVH1", "DRVL1", "PGND1", "DRVH2", "DRVL2", "PGND2"} <= nets
    sw_in = {b.sw_net for b in bridges} | {b.in_net for b in bridges}
    assert not (nets & sw_in)                       # never the SW / input power nodes
    # every entry is a real controller↔FET pair
    for name, cr, cp, fr, fp in _half_bridge_gate_nets(circuit, bridges):
        assert cr.startswith("U") and fr.startswith("Q")


def test_no_half_bridge_yields_no_gate_nets():
    """An integrated converter (no discrete FETs recognized) ⇒ no gate nets ⇒ the
    stamp no-ops ⇒ byte-identical."""
    circuit = _tps_circuit()
    assert _half_bridge_gate_nets(circuit, []) == []


# --- the via generator (needs the DRC oracle) -------------------------------

def test_gate_escape_vias_empty_without_cli():
    """Without the DRC oracle the via-in-pad escape is empty (an unvetted via-in-pad
    on a fine-pitch pad would short) — never an unfiltered stamp."""
    from kicad_mcp.authoring.recipes import generate_gate_escape_vias
    circuit = _tps_circuit()
    # cli=None ⇒ [] even though the board path is irrelevant (returns before I/O)
    assert generate_gate_escape_vias(circuit, "/nonexistent.kicad_pcb",
                                     cli=None) == []


def test_external_fet_board_stamps_gate_escapes_under_hdi(tmp_path):
    """The gate escape is a microvia-class via-in-pad escape, so it is HDI-gated:
    with ``hdi_via_escape=True`` an external-FET buck stamps the gate escapes (every
    recognized gate/PGND net lands a DRC-clean via-in-pad at each terminal) AND the
    report is flagged ``requires_hdi``. Without the opt-in it stamps NONE (the
    standard-via default — a board you can fab without an HDI process)."""
    cli = _cli_or_skip()
    from kicad_mcp.authoring import build_project
    spec = json.loads(_TPS59124.read_text())
    # Default (standard vias): no microvia gate escape.
    r0 = build_project(spec, tmp_path / "std", project_name="tps59124",
                       place_board=True, layout_recipes=["tps59124"], schematic=False)
    assert "gate_escape_vias_stamped" not in r0["layout_recipes"]
    assert not r0["layout_recipes"].get("requires_hdi")
    # Opt into HDI: the escape fires and the bundle is flagged.
    r = build_project(spec, tmp_path / "hb", project_name="tps59124",
                      place_board=True, layout_recipes=["tps59124"],
                      hdi_via_escape=True, schematic=False)
    n = r["layout_recipes"].get("gate_escape_vias_stamped", 0)
    assert n > 0, "external-FET half-bridge did not stamp gate escapes under HDI"
    # two terminals per gate/PGND net, DRC-filtered ⇒ a healthy majority survive
    assert n >= 8
    assert r["layout_recipes"].get("requires_hdi") is True
    assert r["layout_recipes"].get("microvias_stamped", 0) >= n
    # The gate escape is stamped as a LASER MICROVIA (F.Cu↔In1.Cu) — In1 is a free
    # layer on this board (GND pours on B.Cu). KiCad checks it against the microvia
    # min-geometry (emitted in the HDI .kicad_pro), so the 0.15 mm drill no longer
    # fires drill_out_of_range. Assert both the syntax and the manufacturability.
    pcb_text = Path(r["files"]["pcb"]).read_text()
    assert "(via micro" in pcb_text, "gate escape via not typed as a microvia"
    assert 'In1.Cu' in pcb_text
    rep = cli.drc(Path(r["files"]["pcb"]), schematic_parity=False).report or {}
    drill_errs = [v for v in rep.get("violations", []) if v.get("type") == "drill_out_of_range"]
    assert not drill_errs, f"microvia should clear drill_out_of_range, got {len(drill_errs)}"


def test_integrated_board_stamps_no_gate_escapes(tmp_path):
    """An integrated converter (bq25622, no external FETs) recognizes no half-bridge
    ⇒ no gate-escape stamp ⇒ byte-identical (no report key)."""
    _cli_or_skip()
    import importlib.util
    from kicad_mcp.authoring import build_project
    _BQ = importlib.util.spec_from_file_location(
        "bqgen", Path(__file__).parent / "test_bq25622_genuine.py")
    _bq = importlib.util.module_from_spec(_BQ)
    _BQ.loader.exec_module(_bq)
    _bq._register()
    r = build_project(_bq._spec(), tmp_path / "intg", project_name="bq",
                      place_board=True, layout_recipes=["bq25622"],
                      extra_lib_symbols=_bq.LIB_SYMBOLS, schematic=False)
    assert "gate_escape_vias_stamped" not in r["layout_recipes"]


def test_gate_escape_flag_false_disables_the_stamp(tmp_path):
    """Explicit ``gate_escape=False`` overrides the auto-recognize even WITH the HDI
    opt-in on an external-FET board (escape hatch) ⇒ no stamp."""
    _cli_or_skip()
    from kicad_mcp.authoring import build_project
    spec = json.loads(_TPS59124.read_text())
    r = build_project(spec, tmp_path / "off", project_name="tps59124",
                      place_board=True, layout_recipes=["tps59124"],
                      hdi_via_escape=True, gate_escape=False, schematic=False)
    assert "gate_escape_vias_stamped" not in r["layout_recipes"]
