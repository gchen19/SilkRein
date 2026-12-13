"""SR-1326 — ``build_project(place_board=True)`` must report what the placer DID.

`design/pcb_pipeline_kickoff_next_2026-08-29.md` prescribes a single
``build_project(spec, out, place_board=True, …)`` call as *the* loop an agent
runs. On the SR-1312 walkthrough that call came back carrying ``placed_refs`` — a
list of NAMES — and nothing else about placement. No clusters, no
``decouplers_snapped``, no HPWL.

Those all exist: they are on ``BoardPlacement.report``, which ``place_board``
returns. ``board_emit`` was chaining ``_place_board(…).apply_to(circuit)`` and
dropping the result on the floor. So the SR-1230 headline — "4 decouplers
inferred from the netlist, HPWL 69.7 -> 53.5" — was invisible from the
prescribed call, and on the bare arm of that walkthrough there was no way to
tell whether decouple inference had fired at all.

The recipe arm never had this problem: it has always carried ``placement_modes``
/ ``objective_engaged`` / ``anchored_refs`` under ``layout_recipes``. This is
the bare arm getting its equivalent.
"""
from __future__ import annotations

import json
import warnings

import pytest

from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.project_builder import build_project


def _spec():
    """A buck whose bypass caps are NOT annotated — so the netlist pre-pass
    (SR-1230) has something to infer, and the report has something to say."""
    return {
        "board": {"layers": 2},
        "parts": [
            {"ref": "U1", "value": "TOYBUCK", "footprint": "SOIC-8"},
            {"ref": "L1", "value": "4.7u", "footprint": "1206"},
            {"ref": "C1", "value": "10u", "footprint": "0805"},
            {"ref": "C2", "value": "22u", "footprint": "0805"},
            {"ref": "R1", "value": "10k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "1"], ["U1", "2"], ["C1", "1"]]},
            {"name": "SW", "nodes": [["U1", "3"], ["L1", "1"]]},
            {"name": "VOUT", "nodes": [["L1", "2"], ["C2", "1"], ["U1", "6"],
                                       ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["C2", "2"],
                                      ["R1", "2"]]},
        ],
    }


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("p1326")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(_spec(), str(out), project_name="p1326",
                             place_board=True)


def test_the_prescribed_call_now_answers_what_the_placer_did(built):
    """The issue in one assertion. Before this, ``placed_refs`` was the only
    placement-shaped key and it is a list of names."""
    assert "placement" in built, sorted(built)
    p = built["placement"]
    for key in ("clusters", "decouplers_snapped", "decouples_inferred", "hpwl"):
        assert key in p, f"{key} missing from placement report: {sorted(p)}"


def test_decouple_inference_is_visible_from_the_one_call(built):
    """The SR-1230 headline, which was the specific thing that could not be seen.
    C1 and C2 are un-annotated bypass caps; the pre-pass finds them and the
    cascade snaps them to a pin."""
    p = built["placement"]
    assert p["decouples_inferred"] == {"C1": "U1.1", "C2": "U1.6"}, \
        p["decouples_inferred"]
    # SR-2564: ``decouplers_snapped`` now holds only the caps that ENDED near their
    # pin; one the legalizer carried past the bound is in ``decouplers_far``.
    # Either way the inferred cap was placed as a decoupler, with its distance.
    near_or_far = set(p["decouplers_snapped"]) | set(p["decouplers_far"])
    assert near_or_far >= {"C1", "C2"}, (p["decouplers_snapped"], p["decouplers_far"])
    assert set(p["decoupler_distances"]) >= {"C1", "C2"}


def test_hpwl_reports_before_and_after_when_the_refine_runs(tmp_path):
    """The SR-1230-shaped headline — "HPWL 69.7 -> 53.5" — from the one call.

    Must build with ``refine_board=True``: ``BoardPlacerConfig.refine`` is
    False by default, so the module fixture has no "before" and asserting
    against it would pass vacuously.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = build_project(_spec(), str(tmp_path), project_name="refined",
                          place_board=True, refine_board=True)
    h = r["placement"]["hpwl"]
    assert h["before"] > h["after"] > 0, h
    assert h["improvement_pct"] == pytest.approx(
        100.0 * (h["before"] - h["after"]) / h["before"], abs=0.05)
    # and it is the placer's own seed length, not a re-derivation
    assert h["before"] == r["placement"]["refine"]["seed_hpwl"]


def test_no_before_is_reported_as_absent_not_as_zero_improvement(built):
    """With refine off there IS no "before" — and off is the DEFAULT, so this
    is the common case rather than a corner.

    Reporting the final number twice would read as "0 % improvement, the refine
    did nothing" when the truth is "refine never ran". So ``before`` is None
    and ``improvement_pct`` is absent, which is a distinguishable answer.
    """
    h = built["placement"]["hpwl"]
    assert built["placement"]["refine"]["enabled"] is False, "fixture drifted"
    assert h["before"] is None, h
    assert "improvement_pct" not in h, h
    assert h["after"] > 0, h


def test_a_build_without_the_placer_keeps_its_historical_shape(tmp_path):
    """The control, and the compatibility contract: ``place_board=False`` emits
    a hand-placed board, nothing ran, and the key must be ABSENT rather than
    present-and-empty. Without this the test above would pass for a change that
    stamps a hollow report onto every build."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        r = build_project(_spec(), str(tmp_path), project_name="noplace",
                          place_board=False)
    assert "placement" not in r, sorted(r)


def test_the_forwarded_report_is_the_placers_own(built):
    """No drift between the two surfaces: what ``build_project`` forwards is
    what a direct ``place_board`` call reports, not a re-derived summary that
    can quietly diverge from it."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        direct = place_board(parse_spec(_spec())).report
    fwd = built["placement"]
    for key in ("clusters", "cluster_order", "decouplers_snapped",
                "decouples_inferred", "connectors"):
        assert fwd[key] == direct[key], key


def test_the_report_is_json_serialisable(built):
    """It rides out over MCP. A tuple key or a dataclass in there is a runtime
    failure at the tool boundary, not here, so assert it at the source."""
    json.dumps(built["placement"])
