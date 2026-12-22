"""triage_parts names its own vocabulary (#497).

The failing first call: offline op-amp candidates keyed ``supply_current`` /
``gain_bandwidth`` and constraints on the same names. Every candidate came
back *marginal — candidate is missing this field*, and nothing said which
names the class reads. All offline.
"""
from __future__ import annotations

from silkroute.parts.footprints.triage_vocabulary import (
    class_vocabulary,
    unrecognised_parameters,
)

from kicad_mcp.footprints.triage import triage_parts

_WRONG_KEYS = {"mpn": "OPA-WRONG",
               "parameters": {"supply_current": "50µA", "gain_bandwidth": "1MHz"}}
_RIGHT_KEYS = {"mpn": "OPA-RIGHT",
               "parameters": {"Current - Supply": "50µA",
                              "Gain Bandwidth Product": "1MHz"}}


def _spec(*fields: str) -> dict:
    units = {"quiescent_current": (100, "uA", "<="),
             "supply_current": (100, "uA", "<="),
             "gain_bandwidth_hz": (0.5, "MHz", ">="),
             "gain_bandwidth": (0.5, "MHz", ">=")}
    return {"part_class": "opamp",
            "constraints": [{"field": f, "op": units[f][2], "value": units[f][0],
                             "unit": units[f][1]} for f in fields]}


# ---- 1. a constraint on a field the class lacks is refused -----------------

def test_unknown_constraint_field_is_an_error_listing_the_fields():
    res = triage_parts(_spec("supply_current", "gain_bandwidth"), [_RIGHT_KEYS])
    assert res["ok"] is False
    assert res["unknown_fields"] == ["supply_current", "gain_bandwidth"]
    assert "quiescent_current" in res["error"]
    assert "gain_bandwidth_hz" in res["error"]
    assert res["did_you_mean"] == {"supply_current": "quiescent_current",
                                   "gain_bandwidth": "gain_bandwidth_hz"}
    fields = res["vocabulary"]["fields"]
    assert fields["quiescent_current"] == ["Current - Supply"]
    assert fields["gain_bandwidth_hz"] == ["Gain Bandwidth Product"]


def test_unknown_constraint_field_refused_before_any_search():
    """The refusal needs no candidates and no distributor."""
    built = []

    def boom():
        built.append(1)
    res = triage_parts(_spec("supply_current"), None, backend_factory=boom)
    assert res["ok"] is False and res["unknown_fields"] == ["supply_current"]
    assert built == []


def test_datasheet_quantity_allowed_only_with_tables(tmp_path):
    """``cmrr_db`` is no opamp distributor field, but a datasheet table can
    supply it — so it is refused without tables and accepted with them."""
    spec = {"part_class": "opamp",
            "constraints": [{"field": "cmrr_db", "op": ">=", "value": 80}]}
    assert triage_parts(spec, [_RIGHT_KEYS])["unknown_fields"] == ["cmrr_db"]
    res = triage_parts(spec, [_RIGHT_KEYS], electrical_characteristics=str(tmp_path))
    assert res["ok"] is True


def test_known_fields_still_triage():
    res = triage_parts(_spec("quiescent_current", "gain_bandwidth_hz"), [_RIGHT_KEYS])
    assert res["ok"] is True
    assert res["counts"]["meets"] == 1
    assert "unrecognised_parameters" not in res
    assert "vocabulary" not in res


# ---- 2. candidate keys no field reads are named ----------------------------

def test_unrecognised_parameter_keys_are_named_with_the_nearest_field():
    res = triage_parts(_spec("quiescent_current", "gain_bandwidth_hz"),
                       [_WRONG_KEYS, _RIGHT_KEYS])
    assert res["ok"] is True
    assert res["counts"]["marginal"] == 1  # the wrong-keyed one: fields missing
    rows = {r["key"]: r for r in res["unrecognised_parameters"]}
    assert set(rows) == {"supply_current", "gain_bandwidth"}
    assert rows["supply_current"] == {"key": "supply_current", "candidates": 1,
                                      "nearest_field": "quiescent_current",
                                      "parameter_key": "Current - Supply"}
    assert rows["gain_bandwidth"]["nearest_field"] == "gain_bandwidth_hz"
    assert rows["gain_bandwidth"]["parameter_key"] == "Gain Bandwidth Product"
    assert "vocabulary" in res


def test_field_name_used_as_parameter_key_points_at_its_key():
    rows = unrecognised_parameters(
        "opamp", [{"parameters": {"quiescent_current": "50µA"}}])
    assert rows == [{"key": "quiescent_current", "candidates": 1,
                     "nearest_field": "quiescent_current",
                     "parameter_key": "Current - Supply"}]


def test_far_key_gets_no_nearest_field():
    rows = unrecognised_parameters("opamp", [{"parameters": {"Colour": "blue"}},
                                             {"parameters": {"Colour": "red"}}])
    assert rows == [{"key": "Colour", "candidates": 2}]


# ---- 3. the vocabulary without a failed call -------------------------------

def test_empty_candidate_list_returns_the_vocabulary():
    res = triage_parts({"part_class": "ldo"}, [])
    assert res["ok"] is True and res["counts"]["candidates"] == 0
    assert res["vocabulary"] == class_vocabulary("ldo")
    assert "dropout_voltage" in res["vocabulary"]["fields"]


def test_every_class_vocabulary_lists_keys_for_every_field():
    from kicad_mcp.footprints.triage import CLASS_ATTRIBUTE_MAPS
    for part_class, cmap in CLASS_ATTRIBUTE_MAPS.items():
        fields = class_vocabulary(part_class)["fields"]
        assert set(fields) == {s.field for s in cmap["fields"]}
        assert all(fields.values()), part_class


def test_tool_docstring_within_budget_counted_raw():
    """Counted with its indentation, as a client on Python < 3.13 gets it."""
    import ast
    import importlib.util
    from pathlib import Path
    path = importlib.util.find_spec("silkroute.server.tools.parts").origin
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    raw = next(ast.get_docstring(n, clean=False) for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "triage_parts")
    assert len(raw) < 2000
    assert "vocabulary" in raw and "unrecognised_parameters" in raw
