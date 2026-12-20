"""#258 — ``verify_boot_sequence_tool`` must not pass a proposal it never checked.

Before #258 only an out-of-order prerequisite was a violation: an EMPTY
proposal, one that omitted most of the tree, or one whose every name was
misspelled all came back ``ok: True`` (omitted and unknown nodes were
warnings). These tests run the MCP tool on solar_charger, the integration
testbed, and pair each refusal with a control that passes.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import (
    CausalityGraph,
    NetGraph,
    verify_boot_sequence,
)
from kicad_mcp.server import derive_boot_sequence_tool, verify_boot_sequence_tool

REPO = Path(__file__).resolve().parents[2]
PROJECT = str(REPO / "solar_charger" / "solar_charger.kicad_pro")


@pytest.fixture(scope="module")
def derived() -> dict:
    seq = derive_boot_sequence_tool(PROJECT)
    assert seq["ok"], seq.get("reason")
    return seq


@pytest.fixture(scope="module")
def full(derived) -> list[dict]:
    return [{"step": s["step"], "nodes": list(s["nodes"])}
            for s in derived["steps"]]


@pytest.fixture(scope="module")
def required(derived) -> list[str]:
    return sorted(n for s in derived["steps"] for n in s["nodes"])


def test_derived_sequence_round_trips_ok(full, required):
    """Positive control: the tool's own derivation fed back in is ok."""
    r = verify_boot_sequence_tool(PROJECT, full)
    assert r["ok"] is True, r["violations"]
    assert r["complete"] is True and r["partial"] is False
    assert r["coverage"] == {"required": len(required),
                             "placed": len(required),
                             "missing": [], "unknown": [],
                             "unknown_to_graph": [], "pseudo": []}
    assert len(required) > 5  # the testbed has a real tree, not a stub


def test_empty_sequence_is_not_ok(required):
    r = verify_boot_sequence_tool(PROJECT, [])
    assert r["ok"] is False
    assert r["complete"] is False
    assert r["coverage"]["missing"] == required
    assert r["coverage"]["placed"] == 0
    assert any("empty" in v["reason"] for v in r["violations"])


def test_empty_sequence_is_not_ok_even_when_partial_allowed():
    r = verify_boot_sequence_tool(PROJECT, [], allow_partial=True)
    assert r["ok"] is False
    assert r["partial"] is True and r["complete"] is False


def test_omitted_node_fails(full):
    """Drop the last step: every node in it is a blocking omission."""
    dropped = full[-1]["nodes"]
    r = verify_boot_sequence_tool(PROJECT, full[:-1])
    assert r["ok"] is False
    assert r["complete"] is False
    assert r["coverage"]["missing"] == sorted(dropped)
    omitted = {v["node"] for v in r["violations"]
               if v["reason"].startswith("omitted")}
    assert omitted == set(dropped)


def test_one_misspelled_rail_is_unknown(full):
    """Rename one rail: ok false, the typo named under ``unknown``."""
    step_i, name = next((i, n) for i, s in enumerate(full)
                        for n in s["nodes"] if n.startswith("+"))
    typo = name + "_TYPO"
    bad = [{"step": s["step"],
            "nodes": [typo if (i == step_i and n == name) else n
                      for n in s["nodes"]]}
           for i, s in enumerate(full)]
    r = verify_boot_sequence_tool(PROJECT, bad)
    assert r["ok"] is False
    assert [u["node"] for u in r["coverage"]["unknown"]] == [typo]
    # The real rail it replaced is now missing too.
    assert name in r["coverage"]["missing"]
    # ...and an unknown name fails even under allow_partial.
    r2 = verify_boot_sequence_tool(PROJECT, bad, allow_partial=True)
    assert r2["ok"] is False
    assert [u["node"] for u in r2["coverage"]["unknown"]] == [typo]


def test_all_misspelled_is_not_ok(full):
    bad = [{"step": s["step"], "nodes": [n + "_x" for n in s["nodes"]]}
           for s in full]
    r = verify_boot_sequence_tool(PROJECT, bad)
    assert r["ok"] is False
    assert r["coverage"]["placed"] == 0
    assert len(r["coverage"]["unknown"]) == sum(len(s["nodes"]) for s in full)


def test_allow_partial_prefix_is_ok_but_labelled(full, required):
    """The opt-in: an upstream-closed prefix passes, but says it is partial."""
    prefix = full[:2]
    placed = sorted(n for s in prefix for n in s["nodes"])
    r = verify_boot_sequence_tool(PROJECT, prefix, allow_partial=True)
    assert r["ok"] is True, r["violations"]
    assert r["partial"] is True and r["complete"] is False
    assert r["coverage"]["placed"] == len(placed)
    assert r["coverage"]["missing"] == sorted(set(required) - set(placed))
    assert any("NOT verified" in w.get("reason", "") for w in r["warnings"])
    # Negative control: the same prefix without the opt-in fails.
    assert verify_boot_sequence_tool(PROJECT, prefix)["ok"] is False


def test_allow_partial_still_needs_prerequisites(full):
    """A partial proposal that skips an upstream step is still refused."""
    r = verify_boot_sequence_tool(PROJECT, full[-1:], allow_partial=True)
    assert r["ok"] is False
    assert any(v.get("missing_prereqs") for v in r["violations"])


def test_synthetic_graph_coverage_counts():
    """Unit check on a three-node chain, independent of the testbed."""
    g = NetGraph(components={"U1": {"ref": "U1"}}, nets={}, pin_to_net={})
    cg = CausalityGraph()
    cg.add_power_edge("+5V", "U1")
    cg.add_derive_edge("U1", "+3V3")
    ok = verify_boot_sequence(g, cg, [{"step": 1, "nodes": ["+5V"]},
                                      {"step": 2, "nodes": ["U1"]},
                                      {"step": 3, "nodes": ["+3V3"]}])
    assert ok["ok"] is True and ok["coverage"]["required"] == 3
    short = verify_boot_sequence(g, cg, [{"step": 1, "nodes": ["+5V"]}])
    assert short["ok"] is False
    assert short["coverage"]["missing"] == ["+3V3", "U1"]
