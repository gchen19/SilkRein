"""The set of 300 strangers' circuits keeps the rules it was selected by (#366). Offline."""
from __future__ import annotations

import collections
import copy
import importlib.util
import json
from pathlib import Path

import pytest

HOME = Path(__file__).resolve().parents[2] / "experiments" / "open_schematics_366"


@pytest.fixture(scope="module")
def corpus():
    spec = importlib.util.spec_from_file_location("open_schematics_366", HOME / "corpus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_manifest_is_300_circuits_in_four_equal_groups(corpus):
    manifest = json.loads((HOME / "manifest.json").read_text())
    circuits = manifest["circuits"]
    assert manifest["revision"] == corpus.REVISION
    assert collections.Counter((c["split"], c["band"]) for c in circuits) == {
        (split, band): 75 for split in ("dev", "test") for band in ("3-9", "10-15")}
    assert all(c["parts"] in corpus.BANDS[c["band"]] for c in circuits)
    assert {c["licence"] for c in circuits} <= corpus.OPEN
    assert len({c["id"] for c in circuits}) == len({c["sha256"] for c in circuits}) == 300


def test_one_circuit_per_owner_and_none_that_was_tried_before(corpus):
    projects = [c["project"] for c in json.loads((HOME / "manifest.json").read_text())["circuits"]]
    assert len({p.split("/")[0].lower() for p in projects}) == 300
    assert not set(projects) & set(json.loads((HOME / "excluded.json").read_text())["projects"])


def test_no_circuit_is_committed():
    assert {p.name for p in HOME.iterdir() if p.name != "__pycache__"} == {
        "README.md", "corpus.py", "excluded.json", "manifest.json", "score.py"}


_GOOD = {"ok": True, "netlist_check": {"exact": True}, "spec": {
    "_meta": {"missing_symbols": []},
    "parts": [{"ref": r, "symbol": "Device:R"} for r in ("R1", "R2", "R3")],
    "nets": [{"name": "A", "nodes": [["R1", "2"], ["R2", "1"]]},
             {"name": "B", "nodes": [["R2", "2"], ["R3", "1"]]}]}}


def test_a_finished_circuit_is_taken_and_an_unfinished_one_is_not(corpus):
    def refused(change):
        got = copy.deepcopy(_GOOD)
        change(got, got["spec"])
        return corpus.refusal(got)

    assert refused(lambda g, s: None) == ""
    assert "cannot read" in refused(lambda g, s: g.update(ok=False))
    assert "netlist" in refused(lambda g, s: g["netlist_check"].update(exact=False))
    assert "number" in refused(lambda g, s: s["parts"][0].update(ref="R?"))
    assert "share" in refused(lambda g, s: s["parts"].append(dict(s["parts"][0])))
    assert "share" in refused(lambda g, s: s["nets"][1]["nodes"].append(["R1", "2"]))
    assert "3 to 15" in refused(lambda g, s: s["parts"].pop())
    assert "symbol" in refused(lambda g, s: s["_meta"]["missing_symbols"].append("x:Y"))
    assert "unconnected" in refused(lambda g, s: s["nets"].pop())


def test_two_copies_of_one_circuit_have_one_shape(corpus):
    other = copy.deepcopy(_GOOD["spec"])
    for part, ref in zip(other["parts"], ("R7", "R8", "R9"), strict=True):
        part.update(ref=ref, symbol="elsewhere:R")
    assert corpus.shape_of(other) == corpus.shape_of(_GOOD["spec"])
    other["nets"][0]["nodes"].append(["R9", "2"])
    assert corpus.shape_of(other) != corpus.shape_of(_GOOD["spec"])
