"""#684 — a key nothing reads is named, never dropped in silence.

A misspelled key and a net with no nodes are refused; any other unknown key is warned
about, by ``parse_spec`` / ``parse_board_spec``, in ``check_spec``'s findings and in the
build result's ``warnings``.
"""
from __future__ import annotations

import ast
import contextlib
import copy
import dataclasses
import inspect
import json
import warnings
from pathlib import Path

import pytest
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.core.authoring import (
    board_spec_parse,
    diff_pair_impedance,
    impedance_width,
    isolation,
    net_constraints,
    outline_shape,
)
from silkrein.core.authoring.board_spec_model import DesignRules
from silkrein.core.authoring.board_spec_parse import parse_board_spec
from silkrein.core.authoring.sch import pose
from silkrein.core.authoring.spec_keys import (
    KEYS,
    SpecKeyError,
    ignored_key_warnings,
    spec_key_findings,
)
from silkrein.parts.authoring.pcb import spec_parse
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

TESTS = Path(__file__).parent


def _spec() -> dict:
    return {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603", "symbol": "Device:R",
             "at_mm": [100, 50]},
            {"ref": "R2", "value": "1k", "footprint": "0603", "symbol": "Device:R",
             "at_mm": [110, 50]}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"layers": 2, "size_mm": [40, 30], "origin_mm": [85, 35],
                  "mounting_holes": [{"at_mm": [88, 38], "diameter_mm": 3.2}]},
    }


def _at(spec: dict, level: str) -> dict:
    return {"parts[]": spec["parts"][0], "nets[]": spec["nets"][0], "spec": spec,
            "board": spec["board"],
            "board.mounting_holes[]": spec["board"]["mounting_holes"][0]}[level]


def _said(spec: dict) -> str:
    """What ``parse_spec`` warns about on a spec it accepts."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parse_spec(spec)
    return " | ".join(str(w.message) for w in caught)


# --- refused --------------------------------------------------------------------

def test_a_net_written_with_pins_is_refused_by_both_modes_and_by_check_spec():
    spec = _spec()
    spec["nets"][0]["pins"] = spec["nets"][0].pop("nodes")
    for strict in (True, False):
        with pytest.raises(SpecKeyError, match=r"nets\[0\] \('A'\).*'pins'.*'nodes'"):
            parse_spec(spec, strict=strict)
    res = check_spec(spec, forecast=False)
    assert res["ok"] is False
    assert {f["rule"] for f in res["findings"] if f["severity"] == "error"} == {
        "structure.misspelled_key", "structure.empty_net"}
    assert all(f["nets"] == ["A"] for f in res["findings"])


@pytest.mark.parametrize(("level", "key", "value", "meant"), [
    ("parts[]", "DNP", True, "dnp"),
    ("parts[]", "do_not_populate", True, "dnp"),
    ("parts[]", "rotation", 90, "rotation_deg"),
    ("parts[]", "at", [1, 2], "at_mm"),
    ("parts[]", "Pin-Labels", {}, "pin_labels"),
    ("parts[]", "purpse", "x", "purpose"),
    ("nets[]", "current", 3.0, "current_a"),
    ("nets[]", "current_ma", 300, "current_a"),
    ("nets[]", "voltage", 5, "voltage_v"),
    ("nets[]", "netclass", "Fast", "net_class"),
    ("board", "size", [40, 30], "size_mm"),
    ("board", "Layers", 4, "layers"),
    ("board.mounting_holes[]", "diameter", 3.2, "diameter_mm"),
    ("spec", "placement_pref", {}, "placement_prefs"),
])
def test_a_misspelled_key_is_refused_with_the_key_it_means(level, key, value, meant):
    spec = _spec()
    _at(spec, level)[key] = value
    with pytest.raises(SpecKeyError) as err:
        parse_spec(spec)
    assert f"unknown key {key!r} - did you mean {meant!r}?" in str(err.value)
    if level.startswith("board"):
        with pytest.raises(SpecKeyError, match=meant):
            parse_board_spec(spec["board"])


def test_one_refusal_names_every_misspelled_key():
    spec = _spec()
    spec["parts"][0]["DNP"] = spec["parts"][1]["DNP"] = True
    spec["nets"][0]["current"] = 3
    spec["board"]["size"] = [1, 1]
    with pytest.raises(SpecKeyError) as err:
        parse_spec(spec)
    assert len(err.value.problems) == 3
    assert "parts[0] ('R1'), parts[1] ('R2')" in str(err.value)


@pytest.mark.parametrize("net", [{"name": "C"}, {"name": "C", "nodes": []}])
def test_a_net_with_no_nodes_is_refused(net):
    spec = _spec()
    spec["nets"].append(net)
    with pytest.raises(SpecKeyError, match=r"nets\[2\] \('C'\) has no nodes"):
        parse_spec(spec)


def test_the_build_refuses_before_it_writes_a_file(tmp_path):
    spec = _spec()
    spec["parts"][1]["DNP"] = True
    with pytest.raises(SpecKeyError, match="'dnp'"):
        build_project(spec, tmp_path / "out", project_name="p", schematic=False)
    assert not list(tmp_path.rglob("*.kicad_*"))


# --- warned about ---------------------------------------------------------------

@pytest.mark.parametrize(("level", "key", "hint"), [
    ("parts[]", "tolerance", "'properties'"),
    ("nets[]", "width_mm", "board.impedance_targets"),
    ("nets[]", "z0", "impedance_ohm"),
    ("nets[]", "diff_pair", "diff_pair_with"),
    ("spec", "net_classes", "current_a"),
    ("spec", "variants", "accepted: "),
    ("spec", "fab_profile", "belongs in 'board'"),
    ("board", "width_mm", "'size_mm': [width, height]"),
    ("board", "placement_prefs", "belongs at the top level"),
    ("board.mounting_holes[]", "countersink_mm", "accepted: "),
])
def test_an_unknown_key_is_ignored_by_name(level, key, hint):
    spec = _spec()
    _at(spec, level)[key] = 1
    said = _said(spec)
    assert said.count(f"{key!r} - ") == 1, said
    assert hint in said
    (finding,) = [f for f in check_spec(spec, forecast=False)["findings"]
                  if f["rule"] == "structure.unknown_key"]
    assert finding["severity"] == "warning" and hint in finding["message"]


def test_the_build_result_carries_the_ignored_keys(tmp_path):
    spec = _spec()
    spec["parts"][0]["tolerance"] = "1%"
    spec["board"]["mounting_holes"][0]["countersink_mm"] = 6.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(spec, tmp_path, project_name="p", schematic=False)
    said = [w for w in res["warnings"] if w.startswith("spec: ")]
    assert len(said) == 2
    assert "'tolerance'" in said[0]
    assert "'countersink_mm'" in said[1]


def test_clean_specs_and_private_keys_say_nothing():
    spec = _spec()
    spec["_comment"] = spec["parts"][0]["_note"] = spec["board"]["_why"] = "mine"
    assert spec_key_findings(spec) == []
    assert _said(spec) == ""
    before = copy.deepcopy(spec)
    ignored_key_warnings(spec)
    assert spec == before


def test_the_mark_a_plan_leaves_is_known_and_never_offered():
    """#162: ``_by_shape`` is written by ``apply_placement_plan``, not by hand."""
    assert _said(_spec() | {"_by_shape": True}) == ""
    for key in ("by_shape", "by_shapes", "zzz"):
        said = _said(_spec() | {key: True})
        assert repr(key) in said and "_by_shape" not in said


def test_malformed_blocks_are_left_to_their_own_parser():
    assert spec_key_findings({"parts": [1, None], "nets": "x", "board": [3]}) == []
    assert spec_key_findings(None) == []


# --- the tables -----------------------------------------------------------------

#: Level → the name the raw block has in its parser functions, and those functions.
READERS = {
    "parts[]": ("p", [spec_parse._parse_part_entry, spec_parse._parse_part_unit,
                      spec_parse._parse_part_footprint, pose.parse_sch_pose]),
    "nets[]": ("n", [spec_parse._parse_net_entry, spec_parse._parse_net_endpoints,
                     spec_parse._parse_net_nodes, net_constraints.parse_net_constraints]),
    "spec": ("obj", [spec_parse.parse_spec, spec_parse._parse_sheet_extras]),
    "metadata": ("metadata_raw", [spec_parse._parse_sheet_extras]),
    "annotations[]": ("a", [spec_parse._parse_sheet_extras]),
    "placement_prefs": ("raw", [spec_parse._parse_placement_prefs,
                                spec_parse._parse_grouping_prefs]),
    "board": ("raw", [board_spec_parse.parse_board_spec, board_spec_parse.parse_stackup_source,
                      impedance_width.parse_impedance_solve, outline_shape.parse_outline]),
    "board.cutouts[]": ("raw", [outline_shape.parse_cutout]),
    "board.keepouts[]": ("raw", [board_spec_parse._parse_keepout]),
    "board.mounting_holes[]": ("raw", [board_spec_parse._parse_mounting_hole]),
    "board.fiducials[]": ("raw", [board_spec_parse._parse_fiducial]),
    "board.stackup[]": ("raw", [board_spec_parse._parse_stackup_layer]),
    "board.impedance_targets[]": ("t", [diff_pair_impedance.is_differential_target,
                                        diff_pair_impedance.diff_pair_targets]),
    "isolation": ("raw", [isolation.parse_isolation]),
    "isolation.pairs[]": ("p", [isolation._parse_pair]),
    "parts[].isolation_rating": ("raw", [isolation.parse_barrier_rating]),
}


def _keys_read(fn, name: str) -> set[str]:
    """The constant keys ``fn`` reads as ``name.get("k")`` or ``name["k"]``."""
    out = set()
    for node in ast.walk(ast.parse(inspect.getsource(fn))):
        key = None
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and node.args
                and getattr(node.func.value, "id", None) == name):
            key = node.args[0]
        elif isinstance(node, ast.Subscript) and getattr(node.value, "id", None) == name:
            key = node.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            out.add(key.value)
    return out


@pytest.mark.parametrize("level", sorted(READERS))
def test_every_key_a_parser_reads_is_in_the_table(level):
    """A new spec field that is not added to ``KEYS`` would be reported as unknown."""
    name, readers = READERS[level]
    read = set().union(*(_keys_read(fn, name) for fn in readers))
    assert read, "the reader scan found nothing: a parameter was renamed"
    assert read <= KEYS[level], sorted(read - KEYS[level])


def test_the_design_rule_keys_are_the_fields_the_parser_fills():
    """``min_hole_to_hole_mm`` is a model field the parser does not read: it is reported."""
    fields = {f.name for f in dataclasses.fields(DesignRules)}
    assert fields - KEYS["board.design_rules"] == {"min_hole_to_hole_mm"}
    rules = board_spec_parse._parse_design_rules(dict.fromkeys(fields, 1.0))
    filled = {k for k, v in dataclasses.asdict(rules).items() if v is not None}
    assert filled == KEYS["board.design_rules"]


def test_the_part_keys_the_rule_layout_reads_are_known():
    """``layout_spec`` writes ``units`` for a part listed per unit; read as a typo of
    ``unit``, it cost such a sheet the rule layout."""
    spec = _spec()
    spec["parts"][0] |= {"units": [1, 2], "pins": {"1": {"type": "passive"}}}
    assert spec_key_findings(spec) == []


def test_the_specs_in_the_test_tree_are_not_refused():
    """Every ``spec.json`` / fixture spec under tests/ parses past the key gate."""
    seen, bad = 0, []

    def walk(node, path):
        nonlocal seen
        if isinstance(node, dict):
            parts, nets = node.get("parts"), node.get("nets")
            if (isinstance(parts, list) and isinstance(nets, list)
                    and any(isinstance(p, dict) and "footprint" in p for p in parts)):
                seen += 1
                bad.extend(f"{path}: {f['message']}" for f in spec_key_findings(node)
                           if f["refused"])
                return
            for value in node.values():
                walk(value, path)
        elif isinstance(node, list):
            for value in node:
                walk(value, path)

    for root in ("datasets", "fixtures", "data"):
        for path in sorted((TESTS / root).rglob("*.json")):
            with contextlib.suppress(ValueError):      # a truncated or non-JSON fixture
                walk(json.loads(path.read_text(encoding="utf-8")), path.name)
    assert seen > 100
    assert not bad, bad


def test_the_pair_limits_of_an_impedance_target_are_known_keys():
    """#687 reads them; unregistered, the build said they were ignored."""
    assert {"max_uncoupled_mm", "max_skew_mm"} <= KEYS["board.impedance_targets[]"]
