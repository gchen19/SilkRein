"""SR-1730 — ``engine="auto"`` no longer falls back to legacy on a multi-unit (duplicate-ref) spec.

The rule sent the SR-229 per-unit form (`ecc83` / `pic_programmer` ``spec_units.json``) to the
legacy writer citing SR-968 ("the sch_gd net_merge oracle is blind on multi-unit netlists").
That is stale: sch_gd places the per-unit form as independent bodies since SR-1038, and
``tests/test_demo_regen_canary.py::test_per_unit_sch_gd_exact`` holds it to EXACT netlist
partitions and zero ERC errors on both demos — legacy's own emit of them is the one that is
ratcheted, not exact. The one multi-unit shape sch_gd cannot emit (a single entry whose extra
units have congruent pin positions) is refused by ``check_multi_unit_emission``, which keys
on that geometry, not on duplicate refs. With SR-1729 this leaves ``"auto"`` with no fallback.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.multi_unit_gate import MultiUnitEmissionError, check_multi_unit_emission
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.project_builder_options import _BuildOptions, _resolve_engine
from tests.test_demo_regen_canary import _KICAD_CLI, _partitions, _spec, _stage

_FIX = Path(__file__).resolve().parent / "fixtures" / "demo_regen"


def test_a_duplicate_ref_dict_spec_resolves_to_sch_gd():
    spec = json.loads((_FIX / "ecc83" / "spec_units.json").read_text())
    refs = [p["ref"] for p in spec["parts"]]
    assert len(refs) != len(set(refs))                       # the per-unit form, U1 x3
    opts, _sd, warns, gd = _resolve_engine(_BuildOptions(), spec)
    assert opts.engine == "sch_gd" and gd is spec and warns == []
    with pytest.raises(ValueError, match="removed"):
        _resolve_engine(_BuildOptions(engine="legacy"), spec)


@pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not installed")
@pytest.mark.parametrize(("sheet_layout", "engines"), [
    ("search", {"sch_gd"}),
    ("auto", {"rule", "sch_gd"}),  # the rule layout may draw it (#366), as exactly
])
def test_ecc83_per_unit_builds_with_an_exact_netlist(
        tmp_path, monkeypatch, sheet_layout, engines):
    """The re-measurement SR-1730 asked for: the canary pins its levers (recorded cell);
    ``auto`` is the literally bare ``build_project`` an agent makes."""
    _stage("ecc83", monkeypatch)
    spec = _spec("ecc83", "per_unit")
    r = pb.build_project(spec, tmp_path, project_name="ecc83", place_board=True,
                         sheet_layout=sheet_layout)
    assert r["ok"] and r["engine"] in engines
    total, matched, extra = _partitions(spec, Path(r["files"]["sch"]), tmp_path)
    assert (matched, extra) == (total, 0), (total, matched, extra)
    assert r["lethal_net_merge"].get("total", 0) == 0 if isinstance(r["lethal_net_merge"], dict) \
        else not r["lethal_net_merge"]


def test_the_gates_remedy_no_longer_offers_the_legacy_engine():
    """A single-entry LM358 wiring both gates: sch_gd's congruent-unit refusal names the two
    remedies that survive the retirement — one ref per gate, or the per-unit form."""
    spec = {
        "parts": [{"ref": "U1", "value": "LM358", "footprint": "SOIC-8",
                   "symbol": "Amplifier_Operational:LM358"},
                  {"ref": "R1", "value": "10k", "footprint": "0402"},
                  {"ref": "R2", "value": "10k", "footprint": "0402"}],
        "nets": [{"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]},
                 {"name": "B", "nodes": [["U1", "7"], ["R2", "1"]]}],
    }
    circuit = parse_spec(spec, strict=False)
    with pytest.raises(MultiUnitEmissionError) as ei:
        check_multi_unit_emission(circuit, {}, "sch_gd")
    msg = str(ei.value)
    assert "one spec entry per used unit" in msg and "SR-1038" not in msg
    assert "engine='legacy'" not in msg
