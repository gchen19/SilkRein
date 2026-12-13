"""SR-1715 — the ``rf.antennas`` static gate rides on EVERY ``build_project`` result.

The hierarchical result assembly ran the SR-767 static antenna rules and added
``result["antenna"]``; the single-sheet assembly had no such block, so a flat spec declaring
antennas — the common case for a small RF board — built with no antenna verdict, while the
same parts split across two sheets got one. The block is one stage now
(``_grade_antennas``, after the board exists) and both result builders carry what it made.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.project_builder_stages import _AntennaGrade, _grade_antennas

_FX = Path(__file__).resolve().parent / "datasets"
FLAT = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
              {"ref": "R2", "value": "10k", "footprint": "0402"}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}


def _with_antennas(spec: dict, *antennas: dict) -> dict:
    spec = copy.deepcopy(spec)
    spec["rf"] = {"antennas": list(antennas)}
    return spec


def _two_sheet() -> dict:
    return json.loads((_FX / "cross_sheet" / "two_sheet_signal_clean.spec.json").read_text())


def _check_block(result: dict, ref: str) -> None:
    ant = result["antenna"]
    assert set(ant) == {"antennas", "rules_ok", "note"}
    assert isinstance(ant["rules_ok"], bool) and "static rules only" in ant["note"]
    assert set(ant["antennas"]) == {ref} and isinstance(ant["antennas"][ref], dict)
    # every rule reason is also a warning in the ONE list a caller reads
    reasons = ant["antennas"][ref].get("reasons") or []
    assert [w for w in result["warnings"] if w.startswith(f"antenna {ref}:")] == \
        [f"antenna {ref}: {r}" for r in reasons]


def test_a_single_sheet_spec_declaring_antennas_gets_the_verdict(tmp_path):
    r = pb.build_project(_with_antennas(FLAT, {"ref": "R1", "f0_hz": 2.45e9}), tmp_path,
                         project_name="p")
    assert r["ok"] and "sub_sheets" not in r                     # the flat path
    _check_block(r, "R1")
    # the pipeline agrees with the stage run by hand on the board it emitted
    by_hand = _grade_antennas(_with_antennas(FLAT, {"ref": "R1", "f0_hz": 2.45e9}),
                              r["files"]["pcb"])
    assert isinstance(by_hand, _AntennaGrade)
    assert {**by_hand.block, "antennas": {k: {kk: vv for kk, vv in v.items()
                                              if kk != "pcb_sha256"}
                                          for k, v in by_hand.block["antennas"].items()}} == \
        {**r["antenna"], "antennas": {k: {kk: vv for kk, vv in v.items() if kk != "pcb_sha256"}
                                      for k, v in r["antenna"]["antennas"].items()}}


def test_a_multi_sheet_spec_keeps_the_verdict_it_always_had(tmp_path):
    spec = _two_sheet()
    ref = spec["parts"][0]["ref"]
    r = pb.build_project(_with_antennas(spec, {"ref": ref, "f0_hz": 2.45e9}), tmp_path,
                         project_name="p")
    assert r["ok"] and r["sub_sheets"]                            # the hierarchical path
    _check_block(r, ref)


def test_no_declaration_means_no_key_on_either_path(tmp_path):
    flat = pb.build_project(FLAT, tmp_path / "flat", project_name="p")
    multi = pb.build_project(_two_sheet(), tmp_path / "multi", project_name="p")
    assert "antenna" not in flat and "antenna" not in multi
    assert not [w for w in flat["warnings"] + multi["warnings"] if w.startswith("antenna ")]
    assert _grade_antennas(FLAT, tmp_path / "flat" / "p.kicad_pcb") is None
    assert _grade_antennas({**FLAT, "rf": {}}, tmp_path / "flat" / "p.kicad_pcb") is None
    circuit = pcb_writer.parse_spec(FLAT)                          # a CircuitSpec has no rf
    assert _grade_antennas(circuit, tmp_path / "flat" / "p.kicad_pcb") is None


def test_a_malformed_declaration_is_reported_never_fatal(tmp_path):
    r = pb.build_project(_with_antennas(FLAT, {"ref": "R1"}), tmp_path,      # no f0_hz
                         project_name="p")
    assert r["ok"] is True
    assert r["antenna"]["rules_ok"] is False
    assert r["antenna"]["antennas"]["R1"]["ok"] is False
    assert "f0_hz" in r["antenna"]["antennas"]["R1"]["error"]


def test_the_single_and_multi_sheet_verdicts_agree_on_the_same_board(tmp_path):
    """The stage reads the board, not the sheets: the same antenna declaration on the same
    parts grades the same whether the schematic is flat or split."""
    spec = _two_sheet()
    ref = spec["parts"][0]["ref"]
    flat = copy.deepcopy(spec)
    for p in flat["parts"]:
        p.pop("sheet", None)
    multi = pb.build_project(_with_antennas(spec, {"ref": ref, "f0_hz": 2.45e9}),
                             tmp_path / "multi", project_name="p")
    single = pb.build_project(_with_antennas(flat, {"ref": ref, "f0_hz": 2.45e9}),
                              tmp_path / "flat", project_name="p", auto_split=False)
    assert "sub_sheets" in multi and "sub_sheets" not in single
    strip = {"pcb", "pcb_sha256"}
    assert {k: v for k, v in multi["antenna"]["antennas"][ref].items() if k not in strip} == \
        {k: v for k, v in single["antenna"]["antennas"][ref].items() if k not in strip}
    assert multi["antenna"]["rules_ok"] == single["antenna"]["rules_ok"]
