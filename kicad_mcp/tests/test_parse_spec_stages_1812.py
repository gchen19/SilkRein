"""SR-1812 — ``spec_parse.parse_spec`` is a driver over named stages and two per-item loop bodies.

The byte gate is SR-1668's harness (307 build_project cases, including the deliberate error
cases, whose messages are recorded). These tests pin the seam and test the small stages
directly on synthetic input.
"""
from __future__ import annotations

import ast
import inspect

import pytest

from kicad_mcp.authoring.pcb import spec_parse
from kicad_mcp.authoring.pcb.spec_parse import (
    _parse_check_decouples,
    _parse_net_endpoints,
    _parse_net_nodes,
    _parse_part_unit,
    _parse_sheet_extras,
    parse_spec,
)

DRIVER = ["_parse_part_entry", "_parse_check_decouples", "_parse_net_entry",
          "_parse_sheet_extras"]


def _calls(fn, prefix="_parse_"):
    tree = ast.parse(inspect.getsource(fn)).body[0]
    return [c.func.id for c in sorted(
        (c for c in ast.walk(tree) if isinstance(c, ast.Call)
         and isinstance(c.func, ast.Name) and c.func.id.startswith(prefix)),
        key=lambda c: c.lineno)]


def test_the_driver_calls_its_stages_in_order():
    calls = [c for c in _calls(parse_spec) if c in DRIVER]
    assert calls == DRIVER


def test_parse_spec_is_a_short_driver():
    assert len(inspect.getsource(parse_spec).splitlines()) < 400


def test_each_item_is_parsed_once_in_order(monkeypatch):
    seen = []
    for name in ("_parse_part_entry", "_parse_net_entry"):
        real = getattr(spec_parse, name)

        def spy(*a, _real=real, _name=name, **k):
            seen.append((_name, k["i"]))
            return _real(*a, **k)
        monkeypatch.setattr(spec_parse, name, spy)
    parse_spec({"parts": [{"ref": "R1", "footprint": "0603", "value": ""},
                          {"ref": "R2", "footprint": "0603", "value": ""}],
                "nets": [{"name": "A", "nodes": [["R1", "1"]]},
                         {"name": "B", "nodes": [["R2", "1"]]}]}, strict=True)
    assert seen == [("_parse_part_entry", 0), ("_parse_part_entry", 1),
                    ("_parse_net_entry", 0), ("_parse_net_entry", 1)]


# --- nets ----------------------------------------------------------------------------------

def test_net_nodes_record_the_pad_owner():
    owner: dict = {}
    nodes = _parse_net_nodes(n={"name": "A", "nodes": [["R1", "1"], ["R2", "2"]]}, i=0,
                             seen_units={"R1": {}, "R2": {}}, pad_owner=owner,
                             allow_pad_conflicts=False)
    assert nodes == [("R1", "1"), ("R2", "2")]
    assert owner == {("R1", "1"): "A", ("R2", "2"): "A"}


@pytest.mark.parametrize("node, msg", [(["R1"], "must be \\[ref, pad\\]"),
                                       (["R9", "1"], "unknown part 'R9'")])
def test_net_nodes_refuse_a_malformed_or_unknown_node(node, msg):
    with pytest.raises(ValueError, match=msg):
        _parse_net_nodes(n={"name": "A", "nodes": [node]}, i=3, seen_units={"R1": {}},
                         pad_owner={}, allow_pad_conflicts=False)


def test_net_nodes_refuse_a_pad_on_two_nets_unless_allowed():
    owner = {("R1", "1"): "A"}
    with pytest.raises(ValueError, match="two different nets"):
        _parse_net_nodes(n={"name": "B", "nodes": [["R1", "1"]]}, i=1,
                         seen_units={"R1": {}}, pad_owner=owner, allow_pad_conflicts=False)
    assert _parse_net_nodes(n={"name": "B", "nodes": [["R1", "1"]]}, i=1,
                            seen_units={"R1": {}}, pad_owner=owner,
                            allow_pad_conflicts=True) == [("R1", "1")]


def test_net_endpoints_must_be_nodes_of_the_net():
    nodes = [("U1", "3"), ("R1", "1")]
    assert _parse_net_endpoints(nodes=nodes, i=0, n={"driver": "U1/3",
                                                      "consumers": ["R1/1"]}) == \
        ("U1/3", ["R1/1"])
    assert _parse_net_endpoints(nodes=nodes, i=0, n={}) == (None, [])
    with pytest.raises(ValueError):
        _parse_net_endpoints(nodes=nodes, i=0, n={"driver": "U2/1"})
    with pytest.raises(ValueError):
        _parse_net_endpoints(nodes=nodes, i=0, n={"consumers": "R1/1"})


# --- parts ---------------------------------------------------------------------------------

def test_part_unit_records_the_unit_and_refuses_an_undeclared_repeat():
    seen: dict = {}
    explicit: dict = {}
    assert _parse_part_unit(p={"ref": "U1"}, seen_units=seen, explicit_unit=explicit,
                            parts=[]) == ("U1", 1)
    assert "U1" in seen
    with pytest.raises(ValueError):
        _parse_part_unit(p={"ref": "U1"}, seen_units=seen, explicit_unit=explicit, parts=[])


def _pp(ref, decouples=None):
    return type("P", (), {"ref": ref, "decouples": decouples})()


def test_check_decouples_needs_a_real_target_and_the_pin_of_a_multi_unit_one():
    _parse_check_decouples(parts=[_pp("C1", "U1.7"), _pp("U1")], seen_units={"U1": {1: 0}})
    with pytest.raises(ValueError, match="not in the spec"):
        _parse_check_decouples(parts=[_pp("C1", "U9.7")], seen_units={})
    per_unit = {"U1": {1: 0, 2: 1}}
    _parse_check_decouples(parts=[_pp("C1", "U1.7"), _pp("U1")], seen_units=per_unit)   # #1176
    for bare in ("U1", "U1."):
        with pytest.raises(ValueError, match=r"multi-unit part .*name the supply pin"):
            _parse_check_decouples(parts=[_pp("C1", bare), _pp("U1")], seen_units=per_unit)


# --- sheet extras --------------------------------------------------------------------------

def test_sheet_extras_default_to_empty():
    assert _parse_sheet_extras(obj={}) == (None, [], [])


@pytest.mark.parametrize("key", ["annotations", "junctions"])
def test_sheet_extras_refuse_a_non_list(key):
    with pytest.raises(ValueError):
        _parse_sheet_extras(obj={key: {"not": "a list"}})


def test_the_soft_limit_warning_blames_parse_specs_caller():
    """The purpose soft-limit warning is attributed to whoever called parse_spec (its
    ``stacklevel`` skips the parser's own frames). SR-1812 put ``_parse_part_entry`` between
    the two; the gate caught the warning moving into spec_parse.py."""
    long = "x" * 210
    with pytest.warns(UserWarning, match="soft limit") as rec:
        parse_spec({"parts": [{"ref": "R1", "footprint": "0603", "value": "",
                               "purpose": long}], "nets": []}, strict=True)
    assert rec[0].filename == __file__
