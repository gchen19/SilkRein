"""#1296 — each whole-project spec says which KiCad read its nets, and is the spec it says.

kicad-cli 10.0.9 joins bus members across sheets that 10.0.0 kept apart, so two committed specs
no longer matched the netlist of their own, unchanged, drawing. A spec's nets are KiCad's, so its
record has to name the version. TEST specs are hashed here, not opened.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

_HIER = Path(__file__).resolve().parents[2] / "experiments" / "hier_corpus_157"
_PROJECTS = sorted(p.parent for p in (_HIER / "corpus").glob("*/provenance.json"))
#: The two whose nets moved between 10.0.0 and 10.0.9 with the sheets unchanged.
_REREAD = {"jetson_agx_thor_baseboard": 893, "royalblue54l_feather": 68}


def _record(folder: Path) -> dict:
    return json.loads((folder / "provenance.json").read_text())


@pytest.fixture(scope="module")
def build_corpus():
    spec = importlib.util.spec_from_file_location("_build_corpus_1296",
                                                  _HIER / "build_corpus.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("folder", _PROJECTS, ids=lambda p: p.name)
def test_a_record_names_its_kicad_and_its_spec(folder):
    record = _record(folder)
    assert re.fullmatch(r"\d+\.\d+\.\d+", record["kicad_cli_version"])
    assert record["netlist_check"]["exact"] is True
    assert record["spec_sha256"] == hashlib.sha256((folder / "spec.json").read_bytes()).hexdigest()


def test_the_table_has_the_version_of_every_record():
    rows = {r["spec"].split("/")[1]: r for r in json.loads(
        (_HIER / "results.json").read_text())["rows"] if "spec" in r}
    assert {name: r["kicad_cli_version"] for name, r in rows.items()} == {
        p.name: _record(p)["kicad_cli_version"] for p in _PROJECTS}


@pytest.mark.parametrize(("name", "nets"), _REREAD.items())
def test_the_two_that_moved_are_read_with_the_kicad_that_joins_their_buses(name, nets):
    record = _record(_HIER / "corpus" / name)
    assert record["kicad_cli_version"] == "10.0.9"
    count = record["netlist_check"]["nets"]
    assert (count["identical"], count["kicad"]) == (nets, nets)


def test_the_version_is_the_one_in_the_netlist(build_corpus):
    netlist = ET.fromstring("<export><design><tool>Eeschema 10.0.9~ubuntu24.04.1</tool></design>"
                            "</export>")
    assert build_corpus.kicad_version(netlist) == "10.0.9"
    assert build_corpus.kicad_version(ET.fromstring("<export/>")) is None


def test_a_run_for_one_project_keeps_the_rows_of_the_others(build_corpus, tmp_path):
    results = tmp_path / "results.json"
    results.write_text(json.dumps({"rows": [
        {"project": "a", "n": 1}, {"project": "b", "n": 1}, {"project": "c", "n": 1}]}))
    rows = build_corpus.with_kept_rows([{"project": "b", "n": 2}], results, only=["b"])
    assert rows == [{"project": "a", "n": 1}, {"project": "b", "n": 2}, {"project": "c", "n": 1}]
    assert build_corpus.with_kept_rows([{"project": "b", "n": 2}], results, only=None) == [
        {"project": "b", "n": 2}]
