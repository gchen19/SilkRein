"""SR-1230 — an un-annotated spec gets its bypass caps inferred from the netlist.

A two-terminal capacitor with one pad on a ground net and the other on a net that
carries an IC (no switch node, crystal or reset/enable net) is a decoupler —
on a rail shared between ICs, of the LOAD pins (SR-2709,
``test_infer_decouples_2709``); the cascade snaps it to that pin instead of
packing it into a grid.
Explicit ``decouples``, user-fixed caps, and any spec with a recipe/relative
anchor are left untouched (recipe builds stay byte-identical)."""
from __future__ import annotations

import warnings

import pytest

from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, _infer_decouples, place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec


def _spec():
    return {
        "board": {"layers": 2},
        "parts": [
            {"ref": "U1", "value": "TOYBUCK", "footprint": "SOIC-8"},
            {"ref": "L1", "value": "4.7u", "footprint": "1206"},
            {"ref": "C1", "value": "10u", "footprint": "0805"},      # VIN bypass
            {"ref": "C2", "value": "22u", "footprint": "0805"},      # VOUT (inductor far pad)
            {"ref": "C3", "value": "100n", "footprint": "0603"},     # explicit annotation
            {"ref": "C4", "value": "1u", "footprint": "0603"},       # on SW → never
            {"ref": "R1", "value": "10k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "1"], ["U1", "2"], ["C1", "1"], ["C3", "1"]]},
            {"name": "SW", "nodes": [["U1", "3"], ["L1", "1"], ["C4", "1"]]},
            {"name": "VOUT", "nodes": [["L1", "2"], ["C2", "1"], ["U1", "6"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                                      ["C4", "2"], ["R1", "2"]]},
        ],
    }


def test_infers_bypass_caps_only():
    c = parse_spec(_spec())
    got = _infer_decouples(c.parts, c.nets, None)
    # C4 on SW: never. SR-2709: the two VIN caps are spread over VIN's two pins,
    # the smaller (C3, 100n) first.
    assert got == {"C1": "U1.2", "C2": "U1.6", "C3": "U1.1"}


@pytest.mark.parametrize("ground", ["PGND1", "GND2", "GND_ISO", "0V", "PSADC_AGND"])
def test_a_ground_is_read_by_its_name_as_everywhere_else(ground):
    """#1345: the input capacitor of a buck whose power ground is ``PGND1`` was no bypass one.
    The last name is a signal by the shared rule and stays the ground it was for the placer."""
    spec = _spec()
    next(n for n in spec["nets"] if n["name"] == "GND")["name"] = ground
    c = parse_spec(spec)
    assert _infer_decouples(c.parts, c.nets, None) == {"C1": "U1.2", "C2": "U1.6", "C3": "U1.1"}


def test_explicit_annotation_and_recipe_anchor_win():
    spec = _spec()
    spec["parts"][4]["decouples"] = "U1.2"
    c = parse_spec(spec)
    got = _infer_decouples(c.parts, c.nets, None)
    assert "C3" not in got and got["C1"] == "U1.1"

    from types import SimpleNamespace as NS
    cons = NS(fixed={"C1": NS(relative_to="U1")})
    assert _infer_decouples(c.parts, c.nets, cons) == {}   # recipe owns the caps


def test_cascade_snaps_the_inferred_caps_and_reports_them():
    c = parse_spec(_spec())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        on = place_board(c)
        off = place_board(c, config=BoardPlacerConfig(infer_decouples=False))
    assert on.report["decouples_inferred"] == {"C1": "U1.2", "C2": "U1.6", "C3": "U1.1"}
    # SR-2564: snapped = ended within the bound; a cap the legalizer carried
    # farther is in decouplers_far, with its distance.
    near_or_far = set(on.report["decouplers_snapped"]) | set(on.report["decouplers_far"])
    assert near_or_far >= {"C1", "C2"}
    assert set(on.report["decoupler_distances"]) >= {"C1", "C2"}
    assert off.report["decouples_inferred"] == {} and off.report["decouplers_snapped"] == []
    assert on.score.hpwl < off.score.hpwl
