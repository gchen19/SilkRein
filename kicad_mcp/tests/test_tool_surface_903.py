"""#903 — ``.github/tool_surface.py``: which change to a tool's arguments is breaking,
what needs a reason, and how big a release bump it needs."""
from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

GITHUB = Path(__file__).resolve().parents[2] / ".github"


@pytest.fixture(scope="module")
def ts():
    before = list(sys.path)
    spec = importlib.util.spec_from_file_location("tool_surface_903", GITHUB / "tool_surface.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    yield mod
    sys.path[:] = before


OLD = {"check": {
    "pcb_path": {"required": True, "type": "string"},
    "limit": {"default": 20, "type": "integer"},
    "rise_c": {"default": 10.0, "type": "number"},
    "mode": {"default": "a", "enum": ["a", "b"], "type": "string"},
    "loads": {"anyOf": [{"type": "object"}, {"type": "null"}], "default": None}}}


def _rename(tools):
    tools["check"]["max_results"] = tools["check"].pop("limit")


@pytest.mark.parametrize(("change", "kind", "text"), [
    (lambda t: t.pop("check"), "breaking", "check: tool removed"),
    (_rename, "breaking", "check.limit: argument removed"),
    (lambda t: t["check"].update(net={"required": True, "type": "string"}),
     "breaking", "check.net: required argument added"),
    (lambda t: t["check"].update(limit={"required": True, "type": "integer"}),
     "breaking", "check.limit: argument is now required"),
    (lambda t: t["check"]["rise_c"].update(type="string"), "breaking", "check.rise_c: type "),
    (lambda t: t["check"]["mode"].update(enum=["a"]), "breaking", "check.mode: type "),
    (lambda t: t["check"].update(loads={"default": None, "type": "null"}),
     "breaking", "check.loads: type "),
    (lambda t: t["check"]["rise_c"].update(default=40.0),
     "default", "check.rise_c: default 10.0 -> 40.0"),
    (lambda t: t["check"]["limit"].update(type="number"), "addition", "check.limit: type "),
    (lambda t: t["check"]["mode"].update(enum=["a", "b", "c"]), "addition", "check.mode: type "),
    (lambda t: t["check"].update(net={"default": "", "type": "string"}),
     "addition", "check.net: optional argument added"),
    (lambda t: t.update(other={}), "addition", "other: tool added"),
])
def test_each_change_is_named_and_weighed(ts, change, kind, text):
    new = copy.deepcopy(OLD)
    change(new)
    first = ts.compare(OLD, new)[0]
    assert first.kind == kind
    assert first.text.startswith(text)


def test_no_change_is_no_change(ts):
    assert ts.compare(OLD, copy.deepcopy(OLD)) == []


def test_breaking_and_default_changes_need_a_reason_and_additions_do_not(ts):
    changes = [ts.Change("breaking", "a"), ts.Change("default", "b"), ts.Change("addition", "c")]
    assert [c.text for c in ts.unexplained(changes, {"a": "why", "b": " "})] == ["b"]


@pytest.mark.parametrize(("kind", "version", "fine"), [
    ("breaking", "0.0.3", False), ("breaking", "0.1.0", True), ("breaking", "0.0.2", True),
    ("default", "0.0.3", True), ("addition", "0.0.3", True),
])
def test_the_release_bump_covers_the_change(ts, kind, version, fine):
    said = ts.bump_problem([ts.Change(kind, "check.limit: x")], "0.0.2", version)
    assert (said is None) is fine
    assert fine or "check.limit: x" in said


def test_a_schema_loses_its_prose_and_keeps_an_argument_called_title(ts):
    got = ts.surface({"t": {
        "$defs": {"Pad": {"title": "Pad", "type": "object", "description": "prose",
                          "properties": {"title": {"title": "Title", "type": "string"}}}},
        "required": ["title"],
        "properties": {"title": {"title": "Title", "type": "string", "description": "prose"},
                       "pads": {"type": "array", "items": {"$ref": "#/$defs/Pad"}}}}})
    assert got == {"t": {
        "title": {"type": "string", "required": True},
        "pads": {"type": "array", "items": {
            "type": "object", "properties": {"title": {"type": "string"}}}}}}


def test_the_file_reads_back_as_written_with_one_line_per_argument(ts):
    text = ts.dumps(OLD, {"check.limit: argument removed": "why"})
    assert json.loads(text)["tools"] == OLD
    assert text.count("\n") == 1 + 1 + 3 + 1 + 7 + 1 + 1


def test_the_snapshot_is_what_this_server_serves(ts):
    stored = json.loads((GITHUB / "tool_surface.json").read_text(encoding="utf-8"))
    assert ts.compare(stored["tools"], ts.live()) == []


def test_a_default_beside_a_named_type_and_its_required_fields_are_kept(ts):
    def one(default, needs):
        return ts.surface({"t": {
            "$defs": {"Mode": {"enum": ["a", "b"], "type": "string"},
                      "Pad": {"type": "object", "required": needs,
                              "properties": {"x": {"type": "number"}, "y": {"type": "number"}}}},
            "properties": {"mode": {"$ref": "#/$defs/Mode", "default": default},
                           "pad": {"$ref": "#/$defs/Pad", "default": None}}}})
    changes = ts.compare(one("a", ["x"]), one("b", ["x", "y"]))
    said = [(c.kind, c.text.split(":")[0]) for c in changes]
    assert said == [("breaking", "t.pad"), ("default", "t.mode")]
    assert not one("a", ["x"])["t"]["pad"].get("required")
