"""SR-1812 — ``board_emit.build_pcb`` is a driver over ten ``_pcb_*`` stages.

The byte gate for the extraction is SR-1668's harness (``scratchpad/characterize_1668.py``, 307
build_project cases, every emitted byte). These tests pin the seam itself: the driver calls
each stage once, in order, and the spied emit is byte-identical; plus direct, hand-checkable
tests of the small stages on synthetic inputs.
"""
from __future__ import annotations

import ast
import inspect
from dataclasses import replace

import pytest

from kicad_mcp.authoring.pcb import board_emit
from kicad_mcp.authoring.pcb.board_emit import (
    _pcb_drop_unregistered,
    _pcb_load_circuit,
    _pcb_net_tables,
    _pcb_outline,
)
from kicad_mcp.authoring.pcb.footprint_registry import UnregisteredFootprintError
from kicad_mcp.authoring.pcb_writer import parse_spec

STAGES = ["_pcb_load_circuit", "_pcb_drop_unregistered", "_pcb_place", "_pcb_net_tables",
          "_pcb_outline", "_pcb_fiducials_and_stackup", "_pcb_header_lines", "_pcb_pours",
          "_pcb_footprint_lines", "_pcb_result"]


def _spec(**extra):
    spec = {
        "parts": [{"ref": "R1", "footprint": "0603", "value": "10k"},
                  {"ref": "R2", "footprint": "0603", "value": "1k"},
                  {"ref": "C1", "footprint": "0402", "value": "100n"}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["C1", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]}],
    }
    spec.update(extra)
    return spec


# --- the driver ----------------------------------------------------------------------------

def _pcb_calls(fn) -> list[str]:
    tree = ast.parse(inspect.getsource(fn)).body[0]
    calls = sorted((c for c in ast.walk(tree) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name) and c.func.id.startswith("_pcb_")),
                   key=lambda c: c.lineno)
    return [c.func.id for c in calls]


# SR-3447: the first five stages (parse to outline verdict) moved, verbatim, into
# ``_pcb_plan`` so ``build_project`` can take the outline verdict before the schematic
# without writing the board; ``build_pcb`` calls it, then the rest.
_PLAN_STAGES = STAGES[:5]


def test_the_stage_list_is_the_driver():
    assert _pcb_calls(board_emit.build_pcb) == ["_pcb_plan", *STAGES[5:]]
    assert _pcb_calls(board_emit._pcb_plan) == _PLAN_STAGES


def test_build_pcb_calls_each_stage_once_in_order(tmp_path, monkeypatch):
    plain = tmp_path / "plain.kicad_pcb"
    board_emit.build_pcb(_spec(), plain, emit_project=False)
    calls: list[str] = []
    for name in STAGES:
        real = getattr(board_emit, name)

        def spy(*a, _real=real, _name=name, **k):
            calls.append(_name)
            return _real(*a, **k)
        monkeypatch.setattr(board_emit, name, spy)
    spied = tmp_path / "spied.kicad_pcb"
    board_emit.build_pcb(_spec(), spied, emit_project=False)
    assert calls == STAGES
    assert spied.read_text() == plain.read_text()


def test_build_pcb_is_a_short_driver():
    src = inspect.getsource(board_emit.build_pcb)
    assert len(src.splitlines()) < 400


# --- synthetic stages ----------------------------------------------------------------------

def test_load_circuit_rejects_an_unknown_silk_mode():
    with pytest.raises(ValueError, match="silk_label_pins"):
        _pcb_load_circuit(silk_label_pins="most", spec=_spec(), strict_footprints=True)


def test_load_circuit_parses_a_dict_and_passes_a_circuit_through():
    circuit = _pcb_load_circuit(silk_label_pins=None, spec=_spec(), strict_footprints=True)
    assert [p.ref for p in circuit.parts] == ["R1", "R2", "C1"]
    assert _pcb_load_circuit(silk_label_pins=None, spec=circuit,
                             strict_footprints=True) is circuit       # no multi-unit: identity


def _with_unregistered():
    circuit = parse_spec(_spec(), strict=False)
    return replace(circuit, parts=[replace(p, footprint="NOT_A_FOOTPRINT_1812")
                                   if p.ref == "R2" else p for p in circuit.parts])


def test_drop_unregistered_refuses_under_strict():
    with pytest.raises(UnregisteredFootprintError):
        _pcb_drop_unregistered(circuit=_with_unregistered(), strict_footprints=True)


def test_drop_unregistered_drops_the_part_and_its_nodes_and_says_so():
    warnings, skipped, circuit = _pcb_drop_unregistered(circuit=_with_unregistered(),
                                                        strict_footprints=False)
    assert [p.ref for p in circuit.parts] == ["R1", "C1"]
    assert all(r != "R2" for n in circuit.nets for r, _pad in n.nodes)
    assert skipped == [{"ref": "R2", "footprint": "NOT_A_FOOTPRINT_1812",
                        "reason": "unregistered_footprint"}]
    assert len(warnings) == 1 and "R2" in warnings[0] and "DROPPED" in warnings[0]


def test_drop_unregistered_is_identity_when_all_registered():
    circuit = parse_spec(_spec(), strict=True)
    warnings, skipped, out = _pcb_drop_unregistered(circuit=circuit, strict_footprints=True)
    assert (warnings, skipped) == ([], []) and out is circuit


def test_net_tables_number_nets_in_spec_order_after_the_sentinel():
    circuit = parse_spec(_spec(), strict=True)
    entries, per_part = _pcb_net_tables(circuit=circuit)
    assert entries == [(0, ""), (1, "VIN"), (2, "MID"), (3, "GND")]
    assert per_part == {"R1": {"1": (1, "VIN"), "2": (2, "MID")},
                        "R2": {"1": (2, "MID"), "2": (3, "GND")},
                        "C1": {"1": (2, "MID"), "2": (3, "GND")}}


def test_net_tables_give_an_unconnected_part_an_empty_map():
    spec = _spec()
    spec["parts"].append({"ref": "R9", "footprint": "0603", "value": "0"})
    _entries, per_part = _pcb_net_tables(circuit=parse_spec(spec, strict=True))
    assert per_part["R9"] == {}


def test_outline_explicit_size_has_no_margin():
    circuit = parse_spec(_spec(board={"size_mm": [40.0, 30.0]}), strict=True)
    board, bbox, poly, margin, edge = _pcb_outline(circuit=circuit, outline_margin_mm=5.0,
                                                   emit_outline=True)
    ox, oy = board.origin_mm
    assert bbox == (ox, oy, ox + 40.0, oy + 30.0)
    assert poly is None and margin == 0.0 and edge == bbox


def test_outline_bbox_path_puts_the_edge_a_margin_outside_the_pads():
    circuit = parse_spec(_spec(), strict=True)
    board, bbox, poly, margin, edge = _pcb_outline(circuit=circuit, outline_margin_mm=5.0,
                                                   emit_outline=True)
    assert board is None and poly is None and margin == 5.0
    assert edge == (bbox[0] - 5.0, bbox[1] - 5.0, bbox[2] + 5.0, bbox[3] + 5.0)


def test_outline_off_and_no_board_means_no_outline():
    circuit = parse_spec(_spec(), strict=True)
    assert _pcb_outline(circuit=circuit, outline_margin_mm=5.0, emit_outline=False) == \
        (None, None, None, 5.0, None)
