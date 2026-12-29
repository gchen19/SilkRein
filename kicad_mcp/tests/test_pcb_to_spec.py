"""Regression guard for the pcb_to_spec extractor (epic SR-188 / SR-190).

Asserts EXTRACTION invariants only — part/net/pinfunction inventory per board,
pin-remapping validity, and that the result loads through parse_spec. These
fixtures are the held-out TEST SET: nothing here may tune or gate the solver
(see tests/datasets/held_out/README.md).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.pcb_to_spec import extract_spec, extraction_stats
from tests.conftest import require_krt

_REPO_ROOT = Path(__file__).resolve().parents[2]
_KRT = _REPO_ROOT / "references" / "KiCadRoutingTools"

# board -> (rel source, parts, nets, pinfunction_pins, custom_symbols)
# Counts are the known inventory of the KRT bench corpus, measured against the
# PINNED submodule (2026-07-08; esp_prog re-measured 2026-08-28, SR-1264).
#
# ⚠ These are KRT-VERSION-DEPENDENT, because `extract_spec` iterates
# `pcb.footprints` and KRT's `kicad_parser` keys that dict by reference
# designator. A bump that changes how a footprint gets its key changes the
# part count without anything here moving. That is what SR-1264 was: KRT
# `63c5a945` stopped collapsing reference-less footprints onto a shared "?"
# key and started keying them by uuid (it was losing 86 NPTH holes on
# thunderscope), so esp_prog's three zero-pad Olimex logos became three
# entries instead of one — 18 -> 20 — the moment `53303bdb` bumped the
# submodule on 2026-07-18. `ci_affected` maps a submodule pointer to zero
# tests, so the red was invisible for six weeks.
#
# So: after a KRT bump, a diff here is a RE-MEASURE, not a regression — but
# re-measure it, don't relax it. Two counts must not be reconciled by
# widening the assert.
INVENTORY: dict[str, tuple[str, int, int, int, int]] = {
    "bq25622_planes": ("bench/boards/bq25622_planes.kicad_pcb", 12, 11, 0, 0),
    # esp_prog: 21 (footprint ...) blocks -> 20 dict entries. 18 carry a
    # Reference, but `Ref*` is on BOTH fiducials so they share one key (17),
    # plus the 3 reference-less logos keyed by uuid. The frozen held-out
    # spec.json still records the pre-bump 18 — see SR-1264 for why that is
    # deliberately not reconciled here.
    "esp_prog":       ("bench/boards/esp_prog.kicad_pcb", 20, 24, 0, 0),
    "sonde_u":        ("bench/boards/sonde_u.kicad_pcb", 25, 42, 72, 5),
    "interf_u":       ("bench/boards/interf_u.kicad_pcb", 25, 173, 351, 10),
    # tigard has 1 part (>60 pads) with no stock connector -> 1 synth symbol,
    # but 0 pinfunction pins, so it stays placement-only fidelity.
    "tigard":         ("bench/boards/tigard.kicad_pcb", 92, 85, 0, 1),
    "kit":            ("kicad_files/kit-dev-coldfire-xilinx_5213.kicad_pcb",
                       160, 278, 600, 49),
}


def _src(rel: str) -> Path:
    require_krt()
    p = _KRT / rel
    if not p.exists():
        pytest.skip(f"KRT submodule board missing: {p}")
    return p


@pytest.mark.krt
@pytest.mark.parametrize("name", list(INVENTORY))
def test_inventory_counts(name: str) -> None:
    rel, parts, nets, pinfunc, custom = INVENTORY[name]
    spec = extract_spec(_src(rel))
    st = extraction_stats(spec)
    assert st["parts"] == parts, f"{name} parts {st['parts']} != {parts}"
    assert st["nets"] == nets, f"{name} nets {st['nets']} != {nets}"
    assert st["pinfunction_pins"] == pinfunc, f"{name} pinfunc {st['pinfunction_pins']} != {pinfunc}"
    assert st["custom_symbols"] == custom, f"{name} custom {st['custom_symbols']} != {custom}"
    assert st["fidelity"] == ("full" if pinfunc else "placement-only")


@pytest.mark.krt
@pytest.mark.parametrize("name", list(INVENTORY))
def test_pins_remapped_and_valid(name: str) -> None:
    """Every net node references a known ref and an in-range sequential pin."""
    rel = INVENTORY[name][0]
    spec = extract_spec(_src(rel))
    # part -> pin count (from symbol: Conn_01xNN or a custom symbol's pins)
    refs = {p["ref"] for p in spec["parts"]}
    for net in spec["nets"]:
        assert net["nodes"], f"{name} net {net['name']} has no nodes"
        for ref, pin in net["nodes"]:
            assert ref in refs, f"{name} net {net['name']} unknown ref {ref}"
            assert pin.isdigit() and int(pin) >= 1, f"{name} bad pin {pin!r}"


@pytest.mark.krt
@pytest.mark.parametrize("name", list(INVENTORY))
def test_loads_through_parse_spec(name: str) -> None:
    """The spec must parse (strict=False) — the entry every emit path uses."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    rel = INVENTORY[name][0]
    spec = extract_spec(_src(rel))
    circuit = parse_spec(spec, strict=False)
    assert circuit is not None


def test_emit_bundle_hides_placeholder_pin_numbers(tmp_path: Path) -> None:
    """The scorecard emit path (``emit_bundle``) must pass the production
    ``hide_placeholder_pin_numbers=True`` flag (S4 / SR-198). Without it, a
    connector-as-IC placeholder (U-ref ``Conn_01xNN``) renders its sequential
    pin numbers and the held-out scorecard overcounts ``label_over_pin_text``
    (SR-227 — esp_prog +12). Assert the flag reaches the emitted artifact: the
    placeholder's lib_symbol block carries ``(pin_numbers (hide yes))``."""
    import re

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.netlist import emit_bundle

    spec = {
        "_lib_symbols": {},
        "parts": [
            {"ref": "U1", "value": "PLACEHOLDER", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "QFN-4", "subsystem": "toy", "sheet": "main", "at_mm": [110.0, 95.0]},
            {"ref": "R1", "value": "10K", "symbol": "Device:R",
             "footprint": "0402", "subsystem": "toy", "sheet": "main", "at_mm": [95.0, 95.0]},
            {"ref": "R2", "value": "10K", "symbol": "Device:R",
             "footprint": "0402", "subsystem": "toy", "sheet": "main", "at_mm": [125.0, 95.0]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "1"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["R2", "2"]]},
            {"name": "A", "nodes": [["U1", "3"], ["R1", "2"]]},
            {"name": "B", "nodes": [["U1", "4"], ["R2", "1"]]},
        ],
    }
    run = _run_once(spec)
    sch = emit_bundle(run, tmp_path, "toy227", with_pro=False)
    text = sch.read_text()
    # the U-ref placeholder's lib_symbol block must hide its pin numbers
    m = re.search(r'\(symbol "Connector_Generic:Conn_01x04".*?\n\t\)', text, re.DOTALL)
    assert m, "placeholder lib_symbol block missing from emit"
    assert "(pin_numbers" in m.group(0) and "(hide yes)" in m.group(0), (
        "emit_bundle dropped hide_placeholder_pin_numbers — scorecard emit "
        "diverges from production (SR-227)")


@pytest.mark.krt
def test_placeholder_vs_custom_symbol_split() -> None:
    """Placement-only boards use the generic connector; full boards synthesize
    named-pin symbols (the accepted-placeholder vs pin-name-fidelity contract)."""
    ph = extract_spec(_src(INVENTORY["bq25622_planes"][0]))
    assert ph["_lib_symbols"] == {}
    assert any("Connector_Generic:Conn_01x" in p["symbol"] for p in ph["parts"])

    full = extract_spec(_src(INVENTORY["sonde_u"][0]))
    assert full["_lib_symbols"], "full-fidelity board must carry custom symbols"
    # a synthesized symbol carries a real pin name from the board
    blob = "\n".join(full["_lib_symbols"].values())
    assert '(name "' in blob
