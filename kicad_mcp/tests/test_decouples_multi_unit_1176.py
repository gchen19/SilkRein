"""#1176 — a ``decouples`` that names a pin of a dual op-amp is followed, however the part is
listed. It was refused either way, though the build asks for it. One that names no pin stays
refused, says what to write instead, and ``check_spec`` forecasts it for both ways of listing.
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path

import pytest
from silkrein.authoring.authoring.spec_check import check_spec

from kicad_mcp.authoring.multi_unit_gate import MultiUnitEmissionError
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder import build_project

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

NETS = {"+5V": [["U1", "8"], ["U2", "8"], ["C1", "1"], ["C2", "1"], ["J1", "1"]],
        "GND": [["U1", "4"], ["U2", "4"], ["C1", "2"], ["C2", "2"], ["J1", "2"]],
        "IN": [["U1", "3"], ["J1", "3"]],
        "A": [["U1", "1"], ["U1", "2"], ["U1", "5"]],
        "B": [["U1", "7"], ["U1", "6"], ["U2", "3"]],
        "D": [["U2", "1"], ["U2", "2"], ["U2", "5"]],
        "OUT": [["U2", "7"], ["U2", "6"], ["J1", "4"]]}
#: The other way round than the build guesses, so a build that drops the key does not pass.
WANT = {"C1": "U2", "C2": "U1"}
LISTED = pytest.mark.parametrize("units", [(), (1, 2, 3)], ids=["listed_once", "once_per_unit"])


def _spec(units=(), pin: str = ".8") -> dict:
    amps = [{"ref": r, "value": "LM358", "symbol": "Amplifier_Operational:LM358",
             "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"} for r in ("U1", "U2")]
    if units:
        amps = [{**a, "unit": u} for a in amps for u in units]
    caps = [{"ref": c, "value": "100nF", "symbol": "Device:C", "decouples": f"{u}{pin}",
             "footprint": "Capacitor_SMD:C_0603_1608Metric"} for c, u in WANT.items()]
    header = {"ref": "J1", "value": "IO", "symbol": "Connector:Conn_01x04_Pin",
              "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"}
    return {"parts": [*amps, *caps, header],
            "nets": [{"name": n, "nodes": p} for n, p in NETS.items()]}


def _nearest_amp(pcb: Path) -> dict[str, str]:
    at = {}
    for block in pcb.read_text().split("\n\t(footprint ")[1:]:
        x, y = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+)", block).groups()
        at[re.search(r'"Reference" "([^"]+)"', block)[1]] = (float(x), float(y))
    return {c: min(("U1", "U2"), key=lambda u, c=c: math.dist(at[c], at[u])) for c in WANT}


@needs_cli
@LISTED
def test_the_build_puts_each_capacitor_by_the_op_amp_it_names(tmp_path, units):
    spec = _spec(units)
    assert check_spec(spec)["ok"]
    res = build_project(spec, tmp_path, project_name="p")
    assert res["ok"] and res["netlist_partition"]["ok"], res["netlist_partition"]
    assert _nearest_amp(tmp_path / "p.kicad_pcb") == WANT
    to = {c: row["to"] for c, row in res["placement"]["decoupler_distances"].items()}
    assert to == {"C1": "U2.8", "C2": "U1.8"}


def test_the_board_is_the_same_for_every_way_of_giving_the_circuit(tmp_path):
    """A ``CircuitSpec`` has its own expansion of a part listed once."""
    boards = []
    for i, spec in enumerate((_spec(), _spec((1, 2, 3)), parse_spec(_spec()))):
        build_project(spec, tmp_path / str(i), project_name="p", schematic=False)
        boards.append((tmp_path / str(i) / "p.kicad_pcb").read_bytes())
    assert boards[0] == boards[1] == boards[2]
    assert _nearest_amp(tmp_path / "0" / "p.kicad_pcb") == WANT


@LISTED
def test_a_target_without_a_pin_is_refused_and_forecast(tmp_path, units):
    spec = _spec(units, pin="")
    with pytest.raises(ValueError, match=r"[Nn]ame the supply pin") as refused:
        build_project(spec, tmp_path, project_name="p")
    assert not list(tmp_path.glob("p.*"))
    if not units:       # listed once: the pin is known, and listing it per unit is no way out
        assert isinstance(refused.value, MultiUnitEmissionError)
        assert "C2 (write 'U1.8')" in str(refused.value)
        assert "one spec entry" not in str(refused.value)
    check = check_spec(spec)
    errors = [f["message"] for f in check["findings"] if f["severity"] == "error"]
    assert not check["ok"] and all("ame the supply pin" in m for m in errors) and errors


def test_a_board_only_check_is_silent_where_the_board_builds(tmp_path):
    spec = _spec(pin="")
    assert check_spec(spec, schematic=False)["ok"]
    assert build_project(spec, tmp_path, project_name="p", schematic=False)["ok"]
