"""#276 — ``verify_boot_sequence`` judges its input instead of trusting it.

One small board: ``+5V -> U1 -> +3V3 -> U2``, plus ``U9`` / ``+1V8`` that the
schematic has and the derived tree does not.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis import (
    CausalityGraph,
    NetGraph,
    derive_boot_sequence,
    verify_boot_sequence,
)

GOOD = [{"step": 1, "nodes": ["+5V"]}, {"step": 2, "nodes": ["U1"]},
        {"step": 3, "nodes": ["+3V3"]}, {"step": 4, "nodes": ["U2"]}]


@pytest.fixture
def board():
    g = NetGraph(components={r: {"ref": r} for r in ("U1", "U2", "U9")},
                 nets={"+5V": [], "+3V3": [], "/core/+1V8": []}, pin_to_net={})
    cg = CausalityGraph()
    cg.add_external_entry("EXT_SOURCE", "+5V")
    cg.add_power_edge("+5V", "U1")
    cg.add_derive_edge("U1", "+3V3")
    cg.add_power_edge("+3V3", "U2")
    return g, cg


def _reasons(r: dict) -> str:
    return " | ".join(v["reason"] for v in r["violations"])


def test_control_is_ok(board):
    r = verify_boot_sequence(*board, GOOD)
    assert r["ok"] is True, r["violations"]
    assert r["cycles"] == [] and r["warnings"] == []


def test_duplicate_node_fails_and_the_early_listing_is_checked(board):
    """U2 wrongly in step 1, then correctly in step 4: the later listing used
    to win and the result was ok."""
    r = verify_boot_sequence(*board, [{"step": 1, "nodes": ["U2"]}, *GOOD])
    assert r["ok"] is False
    dup = next(v for v in r["violations"] if v.get("steps"))
    assert dup["node"] == "U2" and dup["steps"] == [1, 4]
    order = next(v for v in r["violations"] if v["missing_prereqs"])
    assert (order["node"], order["step"]) == ("U2", 1)


@pytest.mark.parametrize("allow_partial", [False, True])
@pytest.mark.parametrize("entry, needle", [
    ({"nodes": ["U2"]}, "no 'step' key"),
    ({"step": "4", "nodes": ["U2"]}, "must be an integer, got '4'"),
    ({"step": 4.5, "nodes": ["U2"]}, "must be an integer, got 4.5"),
    ({"step": None, "nodes": ["U2"]}, "must be an integer, got None"),
    ({"step": True, "nodes": ["U2"]}, "must be an integer, got True"),
    ({"step": 4}, "'nodes' must be a list of names"),
    ({"step": 4, "nodes": "U2"}, "'nodes' must be a list of names"),
    ({"step": 4, "nodes": [["U2"]]}, "'nodes' must be a list of names"),
    (["U2"], "expected an object, got list"),
])
def test_malformed_entry_is_a_violation_not_an_exception(board, entry, needle,
                                                         allow_partial):
    r = verify_boot_sequence(*board, [*GOOD[:3], entry], allow_partial=allow_partial)
    assert r["ok"] is False
    bad = [v for v in r["violations"] if v["reason"].startswith("malformed entry 3")]
    assert len(bad) == 1 and needle in bad[0]["reason"]
    assert r["coverage"]["missing"] == ["U2"]      # it was not placed


@pytest.mark.parametrize("proposed", [None, {"step": 1, "nodes": ["+5V"]}, "U1"])
def test_a_proposal_that_is_not_a_list(board, proposed):
    r = verify_boot_sequence(*board, proposed)
    assert r["ok"] is False and "malformed proposal" in _reasons(r)


@pytest.mark.parametrize("allow_partial", [False, True])
def test_cycle_is_named_as_derive_names_it(board, allow_partial):
    g, cg = board
    cg.add_enable_edge("U2", "U1")                 # U1 -> +3V3 -> U2 -> U1
    r = verify_boot_sequence(g, cg, GOOD, allow_partial=allow_partial)
    assert r["ok"] is False
    assert r["cycles"] == derive_boot_sequence(g, cg)["cycles"] == [
        {"members": ["+3V3", "U1", "U2"], "size": 3}]
    assert "cyclic" in _reasons(r)
    # ... even when the proposal stays clear of the cycle
    clear = verify_boot_sequence(g, cg, GOOD[:1], allow_partial=True)
    assert clear["ok"] is False and "cyclic" in _reasons(clear)


def test_a_self_dependency_is_a_cycle_for_both(board):
    g, cg = board
    cg.add_enable_edge("U1", "U1")
    want = [{"members": ["U1"], "size": 1}]
    derived = derive_boot_sequence(g, cg)          # networkx used to raise here
    assert derived["ok"] is False and derived["cycles"] == want
    assert verify_boot_sequence(g, cg, GOOD)["cycles"] == want


def test_pseudo_nodes_are_listed_and_not_counted(board):
    r = verify_boot_sequence(*board, [{"step": 9, "nodes": ["EXT_SOURCE"]}, *GOOD])
    assert r["ok"] is True
    cov = r["coverage"]
    assert cov["pseudo"] == ["EXT_SOURCE"] and cov["placed"] == cov["required"] == 4
    assert any("NOT checked" in w["reason"] for w in r["warnings"])
    # alone, they are a proposal that checks nothing
    only = verify_boot_sequence(*board, [{"step": 1, "nodes": ["EXT_SOURCE"]}],
                                allow_partial=True)
    assert only["ok"] is False and "nothing was checked" in _reasons(only)


def test_a_name_the_derivation_missed_is_not_called_a_typo(board):
    r = verify_boot_sequence(*board, [*GOOD, {"step": 5, "nodes": ["U9", "+1V8", "U99"]}])
    assert r["ok"] is False
    cov = r["coverage"]
    assert [(u["node"], u["kind"]) for u in cov["unknown_to_graph"]] == [
        ("U9", "component"), ("+1V8", "net")]
    assert "analyze_power_tree" in cov["unknown_to_graph"][0]["hint"]
    assert [u["node"] for u in cov["unknown"]] == ["U99"]
