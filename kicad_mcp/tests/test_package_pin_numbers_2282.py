"""SR-2282 — after SR-1922 the BOARD binds a letter-pin discrete's G/S/D (B/E/C) to
its SOT-23 pads 1/2/3, but the schematic kept the letters, so ``kicad-cli pcb
drc --schematic-parity`` reported "No pad found for pin G" per pin and KiCad's
Update-PCB-from-Schematic would strip those nets. The emitted sheet now points
such a part at a ``lib_symbols`` copy numbered like its pads, from the same
pin→pad rule the board uses, so schematic and board agree.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch.package_pin_numbers import renumber_package_pins

SOT23 = "Package_TO_SOT_SMD:SOT-23"
REFERENCES = Path(__file__).parent / "datasets" / "hand_authored_references"


def _cli():
    try:
        from kicad_mcp.cli import find_kicad_cli
        return find_kicad_cli()
    except FileNotFoundError:
        return None


def _parity(pcb: Path) -> list[dict]:
    cli = _cli()
    if cli is None:
        pytest.skip("kicad-cli not available")
    out = pcb.with_name("parity.json")
    subprocess.run([cli, "pcb", "drc", "--schematic-parity", "--format", "json",
                    "-o", str(out), str(pcb)], capture_output=True, check=False,
                   stdin=subprocess.DEVNULL)
    return json.loads(out.read_text()).get("schematic_parity", [])


def _spec(symbol: str, pin_nets: dict[str, str], **q_extra) -> dict:
    nets: dict[str, list] = {}
    for pin, net in pin_nets.items():
        nets.setdefault(net, []).append(["Q1", pin])
    parts = [{"ref": "Q1", "value": "Q", "symbol": symbol, "footprint": SOT23,
              "at_mm": [100.0, 50.0], **q_extra}]
    for i, net in enumerate(sorted(nets), start=1):
        parts.append({"ref": f"R{i}", "value": "10k", "symbol": "Device:R",
                      "footprint": "Resistor_SMD:R_0402_1005Metric",
                      "at_mm": [100.0 + 5 * i, 60.0]})
        nets[net].append([f"R{i}", "1"])
    return {"parts": parts,
            "nets": [{"name": n, "nodes": nodes} for n, nodes in sorted(nets.items())]}


def _lib_pin_numbers(sch_text: str, lib_id: str) -> dict[str, str]:
    """``{pin name: pin number}`` of the ``lib_symbols`` entry ``lib_id``."""
    from kicad_mcp.authoring.symbol_lib import _matching_close, parse_pins_from_symbol_block
    start = sch_text.index(f'(symbol "{lib_id}"')
    block = sch_text[start:_matching_close(sch_text, start)]
    return {p["name"]: p["number"] for p in parse_pins_from_symbol_block(block)}


def test_level_shifter_schematic_numbers_q1_like_its_pads(tmp_path):
    spec = json.loads((REFERENCES / "level_shifter" / "spec.json").read_text())
    res = build_project(spec, tmp_path, project_name="ls")
    assert res["ok"]
    assert res["package_pin_numbers"]["renumbered"] == [
        {"ref": "Q1", "lib_id": "Device:Q_NMOS", "variant": "Device:Q_NMOS_GSD",
         "pins": {"G": "1", "S": "2", "D": "3"}}]
    sch = (tmp_path / "ls.kicad_sch").read_text()
    assert '(lib_id "Device:Q_NMOS_GSD")' in sch
    assert '(symbol "Device:Q_NMOS"' not in sch           # nothing uses the stock copy
    assert '(symbol "Q_NMOS_GSD_1_1"' in sch               # unit sub-symbols renamed too
    assert _lib_pin_numbers(sch, "Device:Q_NMOS_GSD") == {"G": "1", "S": "2", "D": "3"}
    assert '"MCP_NetDriver:SDA_HV" "Q1/3"' in sch
    # The partition check compares the renumbered sheet, and verifies every pin.
    part = res["netlist_partition"]
    assert part["ok"] and part["checked"] and part["unverified_pins"] == 0
    assert part["pins_without_pad"] == 0
    assert _parity(tmp_path / "ls.kicad_pcb") == []


def test_explicit_pin_map_numbers_the_schematic_too(tmp_path):
    """The author's pin_map is the one source of truth for both copies."""
    res = build_project(_spec("Device:Q_NMOS", {"G": "CTRL", "D": "OUT", "S": "GND"},
                              pin_map={"G": "1", "D": "2", "S": "3"}),
                        tmp_path, project_name="pm")
    (entry,) = res["package_pin_numbers"]["renumbered"]
    assert entry["variant"] == "Device:Q_NMOS_GDS"
    assert entry["pins"] == {"G": "1", "D": "2", "S": "3"}
    sch = (tmp_path / "pm.kicad_sch").read_text()
    assert _lib_pin_numbers(sch, "Device:Q_NMOS_GDS") == {"G": "1", "D": "2", "S": "3"}
    assert not [v for v in _parity(tmp_path / "pm.kicad_pcb")
                if "No pad found" in v["description"]
                or "No corresponding pin" in v["description"]]


def test_bjt_takes_the_sot23_bjt_pinout(tmp_path):
    res = build_project(_spec("Device:Q_NPN", {"B": "CTRL", "C": "OUT", "E": "GND"}),
                        tmp_path, project_name="bjt")
    (entry,) = res["package_pin_numbers"]["renumbered"]
    assert entry["variant"] == "Device:Q_NPN_BEC"
    assert entry["pins"] == {"B": "1", "E": "2", "C": "3"}


def test_sheet_without_letter_pins_is_not_rewritten(tmp_path):
    spec = {"parts": [{"ref": f"R{i}", "value": "1k", "symbol": "Device:R",
                       "footprint": "Resistor_SMD:R_0402_1005Metric",
                       "at_mm": [100.0 + 5 * i, 50.0]} for i in (1, 2)],
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}]}
    res = build_project(spec, tmp_path, project_name="r")
    assert "package_pin_numbers" not in res
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    sch = tmp_path / "r.kicad_sch"
    before = sch.read_bytes()
    assert renumber_package_pins([sch], parse_spec(spec)) is None
    assert sch.read_bytes() == before


def test_renumber_is_idempotent(tmp_path):
    """A second pass over an already-renumbered sheet finds nothing to do."""
    spec = json.loads((REFERENCES / "level_shifter" / "spec.json").read_text())
    build_project(spec, tmp_path, project_name="ls")
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    sch = tmp_path / "ls.kicad_sch"
    before = sch.read_bytes()
    assert renumber_package_pins([sch], parse_spec(spec)) is None
    assert sch.read_bytes() == before


def test_reused_sheet_is_left_alone(tmp_path):
    """A sheet reused from disk is the user's file: never rewritten (SR-1231)."""
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    from kicad_mcp.authoring.project_builder_stages import _renumber_package_pins
    spec = json.loads((REFERENCES / "level_shifter" / "spec.json").read_text())
    circuit = parse_spec(spec)
    report, partition = _renumber_package_pins([tmp_path / "absent.kicad_sch"], circuit,
                                               reused=True)
    assert report is None and partition is circuit


def test_unused_letter_pin_and_board_only_build_agree(tmp_path):
    """An unconnected letter pin is named by its PAD (``unconnected-(Q1-S-Pad2)``),
    and a board-only build (SR-1969) predicts the renumbered sheet: same board bytes."""
    spec = _spec("Device:Q_NMOS", {"G": "CTRL", "D": "OUT"})
    build_project(spec, tmp_path / "full", project_name="q", sheet_layout="search")
    full = (tmp_path / "full" / "q.kicad_pcb").read_text()
    assert 'unconnected-(Q1-S-Pad2)' in full
    assert not [v for v in _parity(tmp_path / "full" / "q.kicad_pcb")
                if "Q1" in v["description"]]
    build_project(spec, tmp_path / "bo", project_name="q", schematic=False)
    assert (tmp_path / "bo" / "q.kicad_pcb").read_text() == full
