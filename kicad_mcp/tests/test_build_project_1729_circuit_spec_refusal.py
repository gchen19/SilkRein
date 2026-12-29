"""SR-1729 — ``engine="auto"`` never falls back silently on a ``CircuitSpec`` input.

``_resolve_engine`` used to send a ``CircuitSpec`` to the legacy schematic writer because
sch_gd's ``run_on_spec`` reads ``_lib_symbols`` and the placement / motif hints off the JSON
dict, none of which survive the ``CircuitSpec`` round-trip — so a dict cannot be recovered
without loss, and the caller who parsed it one call earlier got a different writer, held to
different strictness, with nothing in the result but ``engine: "legacy"`` to say so. The
build_project twin in ``build_multi_sheet_project`` did the same with no ``spec_dict``.
Both refuse now, with the remedy; explicit ``engine="legacy"`` and the board-only build
(SR-1728, which runs no schematic engine) are untouched.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.sch.hierarchy import build_multi_sheet_project

SPEC = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
              {"ref": "R2", "value": "10k", "footprint": "0402"}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}
TWO_SHEET = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402", "sheet": "a"},
              {"ref": "R2", "value": "10k", "footprint": "0402", "sheet": "b"}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}


def test_auto_on_a_circuit_spec_refuses_with_the_remedy_before_writing(tmp_path):
    circuit = pcb_writer.parse_spec(SPEC)
    with pytest.raises(ValueError) as e:
        pb.build_project(circuit, tmp_path / "out", project_name="p")
    msg = str(e.value)
    assert "got a CircuitSpec" in msg and "SR-1729" not in msg
    for remedy in ("Pass the dict", "schematic=False"):
        assert remedy in msg
    assert not (tmp_path / "out").exists()


def test_the_dict_it_was_parsed_from_takes_the_default_engine(tmp_path):
    r = pb.build_project(SPEC, tmp_path, project_name="p")
    assert r["ok"] and r["engine"] == "rule"                   # a small sheet, since #366


def test_explicit_legacy_refuses_too_since_1732(tmp_path):
    """The explicit-legacy escape hatch SR-1729 left for a CircuitSpec went with the writer."""
    circuit = pcb_writer.parse_spec(SPEC)
    with pytest.raises(ValueError, match="removed"):
        pb.build_project(circuit, tmp_path / "out", project_name="p", engine="legacy")
    assert not (tmp_path / "out").exists()


def test_board_only_builds_a_circuit_spec_without_an_engine(tmp_path):
    circuit = pcb_writer.parse_spec(SPEC)
    r = pb.build_project(circuit, tmp_path, project_name="p", schematic=False)
    assert r["ok"] and r["engine"] is None and r["schematic"] is False
    assert sorted(p.name for p in tmp_path.iterdir()) == ["p.kicad_mcp.board.json", "p.kicad_pcb",
                                                         "p.kicad_pro"]  # #251


def test_explicit_sch_gd_on_a_circuit_spec_still_refuses_as_before(tmp_path):
    with pytest.raises(ValueError, match="requires a dict spec"):
        pb.build_project(pcb_writer.parse_spec(SPEC), tmp_path, project_name="p",
                         engine="sch_gd")


def test_the_multi_sheet_twin_refuses_without_a_spec_dict_and_refuses_legacy(tmp_path):
    circuit = pcb_writer.parse_spec(TWO_SHEET)
    with pytest.raises(ValueError, match="needs spec_dict"):
        build_multi_sheet_project(circuit, tmp_path / "auto", project_name="p")
    assert not (tmp_path / "auto").exists()
    with pytest.raises(ValueError, match="removed"):
        build_multi_sheet_project(circuit, tmp_path / "legacy", project_name="p",
                                  engine="legacy", spec_dict=TWO_SHEET)
    r2 = build_multi_sheet_project(circuit, tmp_path / "gd", project_name="p",
                                   spec_dict=TWO_SHEET)                        # auto → sch_gd
    assert len(r2["sub_sheets"]) == 2
