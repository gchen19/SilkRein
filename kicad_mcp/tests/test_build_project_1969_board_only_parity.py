"""SR-1969 — a board-only build (``schematic=False``) writes the board a full build writes.

It did not. The SR-1797 parity sync copies two things from the emitted schematic onto the
board — each symbol's fields, and KiCad's ``unconnected-(…)`` name on a no-connect pad —
and a board-only build has no schematic to copy from, so its ``.kicad_pcb`` came out
short: 356 lines (44 fields, 2 pad nets) on the issue's ``rp2040_min``. Paired with the full
build's schematic that is 42 schematic-parity items. ``test_build_project_1728`` could not
see it: its byte-equality fixture is two bare resistors — no hint field, no unused pin —
the one shape on which the sync has nothing to write.

Both are functions of the spec and the symbol library, so the board-only build now
predicts them (``authoring/spec_schematic_identity.py``). These tests hold the prediction
to the real thing: the bytes of the two boards.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring import spec_schematic_identity as ssi
from kicad_mcp.authoring.pcb import schematic_parity_sync as sps
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.cli import find_kicad_cli

_KM = Path(__file__).resolve().parents[1]
_FX = _KM / "tests" / "datasets"
_R4 = _KM.parent / "experiments" / "authoring_ab_1792" / "runs_r4"


def _cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


_needs_cli = pytest.mark.skipif(not _cli(), reason="kicad-cli not installed")


def _hand(name: str) -> dict:
    return json.loads((_FX / "hand_authored_references" / name / "spec.json").read_text())


def _pair(spec: dict, tmp_path: Path, name: str = "p", **kw) -> tuple[dict, dict, bytes, bytes]:
    full = pb.build_project(spec, tmp_path / "full", project_name=name,
                            preserve_edits=False, **kw)
    bo = pb.build_project(spec, tmp_path / "bo", project_name=name, schematic=False, **kw)
    return (full, bo, (tmp_path / "full" / f"{name}.kicad_pcb").read_bytes(),
            (tmp_path / "bo" / f"{name}.kicad_pcb").read_bytes())


# --- the board: byte for byte ----------------------------------------------------------------

@_needs_cli
@pytest.mark.parametrize("fixture, fields, pads", [
    ("mcu_reset_button", 10, 5),       # hint fields + five unused MCU pins
    ("boot_strap_button", 7, 5),
])
def test_board_only_bytes_equal_a_full_builds_when_the_schematic_has_something_to_say(
        tmp_path, fixture, fields, pads):
    # A rule-drawn sheet names its bare wires after a pin, which a board-only build cannot know.
    full, bo, full_pcb, bo_pcb = _pair(_hand(fixture), tmp_path, sheet_layout="search")
    # control: this is NOT the two-resistor shape — the full build's sync wrote things
    assert full["schematic_sync"] == {"synced": True, "fields_added": fields,
                                      "pads_named": pads}
    assert bo_pcb == full_pcb
    assert bo["schematic_sync"] == {"synced": True, "source": "spec",
                                    "fields_added": fields, "pads_named": pads}
    assert b'(property "Subsystem"' in bo_pcb and b'"unconnected-(' in bo_pcb
    assert not [w for w in bo["warnings"] if "parity sync" in w or "SR-1969" in w]


@_needs_cli
def test_a_subsystem_the_writers_grouping_assigned_reaches_neither_board(tmp_path):
    """The spec gives no part a subsystem. The schematic used to say ``Subsystem:
    subsystem_0`` on two of them anyway — ``build_layout_plan`` folds a support-only block
    into its host, and wrote that over ``part.subsystem`` — and this prediction rebuilt the
    layout plan to say the same. SR-1992: the fold lives on ``part.layout_group``, so neither
    the schematic's board nor the predicted one carries it. A per-unit quad op-amp, so the
    unit aliases are in it too."""
    spec = json.loads((_FX / "draw_corpus" / "to_gate_unit_pin_1861" / "spec.json").read_text())
    assert not [p for p in spec["parts"] if p.get("subsystem")]
    full, _bo, full_pcb, bo_pcb = _pair(spec, tmp_path)
    assert b'(property "Subsystem"' not in full_pcb
    assert b'(property "Subsystem"' not in Path(full["files"]["sch"]).read_bytes()
    assert bo_pcb == full_pcb


@_needs_cli
def test_a_hierarchical_board_is_the_same_board_too(tmp_path):
    """Net intent is carried per SHEET (the driver's symbol on the sheet that has it), so
    the prediction has to partition the spec the way the hierarchy emitter does."""
    spec = json.loads((_FX / "cross_sheet" / "two_sheet_signal_clean.spec.json").read_text())
    full, bo, full_pcb, bo_pcb = _pair(spec, tmp_path)
    assert full["files"]["sub_sheets"], "control: this spec is hierarchical"
    assert full["schematic_sync"]["pads_named"] > 0
    assert bo_pcb == full_pcb
    assert bo["schematic_sync"]["pads_named"] == full["schematic_sync"]["pads_named"]


@_needs_cli
@pytest.mark.slow          # the full build is sch_gd on a 40-part sheet: ~50 s
def test_the_issues_repro_rp2040_min(tmp_path):
    """The build SR-1969 was filed on, with its options and its constraints file."""
    src = _R4 / "rp2040_min" / "E_opus"
    spec = json.loads((src / "rp2040_min.spec.json").read_text())
    for d in ("full", "bo"):
        (tmp_path / d).mkdir()
        (tmp_path / d / "rp2040_min.constraints.json").write_bytes(
            (src / "rp2040_min.constraints.json").read_bytes())
    full, bo, full_pcb, bo_pcb = _pair(
        spec, tmp_path, "rp2040_min", auto_split=False, place_board=True,
        generate_pours=True, pour_thermal=False)
    assert full["schematic_sync"] == {"synced": True, "fields_added": 44, "pads_named": 2}
    assert bo_pcb == full_pcb
    assert bo["schematic_sync"] == {"synced": True, "source": "spec",
                                    "fields_added": 44, "pads_named": 2}
    assert bo["placement"] == full["placement"]
    for net in (b"unconnected-(J1-SBU1-PadA8)", b"unconnected-(J1-SBU2-PadB8)"):
        assert net in bo_pcb


# --- the prediction against KiCad's own netlist ----------------------------------------------

@_needs_cli
@pytest.mark.parametrize("fixture", ["mcu_reset_button", "debug_header_cortex10"])
def test_the_predicted_identity_is_what_kicad_reads_off_the_emitted_schematic(
        tmp_path, fixture):
    """Stronger than bytes on one board: every field of every part and every no-connect
    name, compared as data — a pad the footprint lacks cannot hide a wrong name."""
    spec = _hand(fixture)
    full = pb.build_project(spec, tmp_path, project_name="p", preserve_edits=False)
    real = sps.read_schematic_identity(full["files"]["sch"])
    guess = ssi.identity_from_spec(parse_spec(spec), spec,
                                   extra_lib_symbols=spec.get("_lib_symbols"))
    assert guess["not_derived"] == []
    assert guess["fields"] == real["fields"]
    unconnected = {k: v for k, v in real["single_pin_nets"].items()
                   if v.startswith("unconnected-(")}
    assert unconnected, "control: the fixture leaves pins unused"
    assert guess["single_pin_nets"] == unconnected


def test_a_pin_name_is_spelled_the_way_kicad_stores_it():
    assert ssi._unconnected_name("U1", "", "PA13/SWDIO", "34") == \
        "unconnected-(U1-PA13{slash}SWDIO-Pad34)"
    assert ssi._unconnected_name("J1", "", "~", "3") == "unconnected-(J1-Pad3)"
    assert ssi._unconnected_name("J1", "", "", "3") == "unconnected-(J1-Pad3)"
    assert ssi._unconnected_name("U2", "B", "+", "5") == "unconnected-(U2B-+-Pad5)"


# --- what is NOT the same, said ---------------------------------------------------------------

def test_a_symbol_that_cannot_be_loaded_is_named_in_the_result_and_warned_about(tmp_path):
    """The board needs no symbol library, so the build goes on; the part's fields still come
    from the spec, its pads are left netless, and the result says which part and why."""
    spec = {"parts": [{"ref": "R1", "value": "10k", "footprint": "0402", "role": "filter"},
                      {"ref": "U9", "value": "X", "footprint": "0402",
                       "symbol": "NoSuchLib_1969:Nothing", "subsystem": "core"}],
            "nets": [{"name": "N1", "nodes": [["R1", "1"], ["U9", "1"]]}]}
    ident = ssi.identity_from_spec(parse_spec(spec), spec)
    assert ident["not_derived"] == ["U9"]
    assert ident["fields"] == {"R1": {"Role": "filter"}, "U9": {"Subsystem": "core"}}
    assert ident["single_pin_nets"] == {("R1", "2"): "unconnected-(R1-Pad2)"}
    r = pb.build_project(spec, tmp_path, project_name="p", schematic=False)
    assert r["schematic_sync"] == {"synced": True, "source": "spec", "fields_added": 2,
                                   "pads_named": 1, "not_derived": ["U9"]}
    hits = [w for w in r["warnings"] if "could not be loaded" in w]
    assert len(hits) == 1 and "symbol of U9 could not be loaded" in hits[0]


def test_a_prediction_that_fails_outright_leaves_the_board_and_says_so(tmp_path, monkeypatch):
    spec = {"parts": [{"ref": "R1", "value": "10k", "footprint": "0402", "role": "filter"},
                      {"ref": "R2", "value": "10k", "footprint": "0402"}],
            "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]}]}

    def boom(*a, **k):
        msg = "no library"
        raise OSError(msg)
    monkeypatch.setattr(ssi, "identity_from_spec", boom)
    r = pb.build_project(spec, tmp_path, project_name="p", schematic=False)
    assert r["ok"] is True
    assert r["schematic_sync"]["synced"] is False and "no library" in r["schematic_sync"]["reason"]
    hits = [w for w in r["warnings"] if "parity sync NOT run" in w]
    assert len(hits) == 1 and "could not be derived from the spec" in hits[0]
    assert b'(property "Role"' not in (tmp_path / "p.kicad_pcb").read_bytes()


@_needs_cli
def test_a_schematic_already_beside_the_board_is_read_not_predicted(tmp_path):
    """The SR-1728 loop — the schematic stays, the board is rebuilt — keeps KiCad's own
    netlist as the source: it is the only one that sees a hand-edited field."""
    spec = _hand("mcu_reset_button")
    pb.build_project(spec, tmp_path, project_name="p", preserve_edits=False)
    sch = tmp_path / "p.kicad_sch"
    sch.write_text(sch.read_text().replace('(property "Role" "filter"',
                                           '(property "Role" "hand-edited"', 1))
    bo = pb.build_project(spec, tmp_path, project_name="p", schematic=False)
    assert "source" not in bo["schematic_sync"] and bo["schematic_sync"]["synced"] is True
    assert b'(property "Role" "hand-edited"' in (tmp_path / "p.kicad_pcb").read_bytes()
