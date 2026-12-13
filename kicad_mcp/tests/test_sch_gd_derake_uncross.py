"""derake_uncross lever (S3) — the two LETHAL wire kinds.

A wire net whose trunk RAKES a foreign IC pin stub (``wire_over_pin_stub``) or
CROSSES a different net's wire the default L3 pass left
(``inter_net_wire_crossing``) is converted to per-pin net-name LABELS
(connect-by-name → the trunk is dropped → its rake/crossing vanishes), GATED on
the full diagnose lex (targeted lethal strictly drops, tier tuple no-rise,
netlist partition unchanged). Default OFF ⇒ byte-identical.

Carriers (design/sch_gd_legibility_remaining_slices_2026-07-07.md S3):
  * wire_over_pin_stub = 3  → tps546c25 (net EN rakes U1.21/22/23)
  * inter_net_wire_crossing = 1 → tps7h4012 (net COMP crosses GND at (137.16,161.29))
"""
import json
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    raking_wire_nets, pierced_trunk_nets)


# --- unit: the pure raking-net detector (synthetic geometry) -----------------
# A vertical pin column at x=0 whose foreign pins' tips sit at y=0,2.54,5.08 with
# stubs running left→right into a body at x>=1.0. A wire raking DOWN that tip line
# (x slightly left of the tips) crosses the stubs; a wire routed BEYOND the tips
# (further left) does not. Mirrors the tps546c25 EN geometry (a trunk on the
# pin-tip line raking sibling pins of the IC it connects to).

def _column_stubs():
    # three left-side pins: tip at (0, y), body edge at (1.0, y) → horizontal stub
    return [((0.0, 0.0), ((0.0, 0.0), (1.0, 0.0))),
            ((0.0, 2.54), ((0.0, 2.54), (1.0, 2.54))),
            ((0.0, 5.08), ((0.0, 5.08), (1.0, 5.08)))]


def test_raking_wire_nets_counts_raked_stubs():
    # a vertical trunk at x=0.5 (in the stub band, between tip x=0 and body x=1.0)
    # spanning y=-1..6 rakes all three stubs.
    g = Geometry()
    g.wires = [WireSeg(a=(0.5, -1.0), b=(0.5, 6.0), net="NET")]
    rk = raking_wire_nets(g, _column_stubs())
    assert rk == {"NET": 3}


def test_raking_wire_nets_beyond_tips_is_clean():
    # a vertical trunk at x=-0.5 (LEFT of the tips, beyond the pin column) rakes none
    g = Geometry()
    g.wires = [WireSeg(a=(-0.5, -1.0), b=(-0.5, 6.0), net="NET")]
    assert raking_wire_nets(g, _column_stubs()) == {}


def test_raking_wire_nets_own_tip_exempt():
    # a wire that CONNECTS at a tip (shares its endpoint) is not a rake of that pin
    g = Geometry()
    g.wires = [WireSeg(a=(0.0, 2.54), b=(3.0, 2.54), net="NET")]  # ends on the middle tip
    # runs right (into/over the body), never crosses another stub perpendicular → 0
    assert raking_wire_nets(g, _column_stubs()) == {}


def test_pierced_trunk_nets_finds_crossing():
    # a horizontal NET_A and a vertical NET_B crossing interior to both
    g = Geometry()
    g.wires = [WireSeg(a=(0.0, 0.0), b=(10.0, 0.0), net="A"),
               WireSeg(a=(5.0, -5.0), b=(5.0, 5.0), net="B")]
    got = pierced_trunk_nets(g, eligible={"A", "B"}, min_crossings=1)
    assert got == {"A": 1, "B": 1}


# --- integration: the full gated lever on the real corpus carriers -----------
# (slow: cold-builds the buck fixtures; mirrors the label-grouping lever test.)

def _erc_errors(sch: Path) -> int:
    kc = shutil.which("kicad-cli") or os.path.expanduser("~/.local/bin/kicad-cli")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "erc.json"
        subprocess.run([kc, "sch", "erc", "--exit-code-violations", "--format",
                        "json", "-o", str(out), str(sch)],
                       capture_output=True, text=True)
        j = json.loads(out.read_text())
        return sum(1 for s in j.get("sheets", []) for v in s.get("violations", [])
                   if v.get("severity") == "error")


def _build_ab(fx: str):
    """(_run_once off, _run_once on) diagnose kind-Counters + ERC for a carrier.
    Both runs share the empty base combo (the floor-baseline path), so only the
    derake_uncross flag differs."""
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec

    spec = load_spec(fx)
    circ = parse_spec(spec, strict=False)
    out = Path(tempfile.mkdtemp())

    def build(flag: bool):
        res = _run_once(spec, derake_uncross=flag)
        sch = out / f"{fx}_{flag}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                          hide_placeholder_pin_numbers=True,
                          driven_power_nets=getattr(res, "driven_power_nets", None))
        kinds = Counter(v["kind"] for v in diagnose(sch, circ)["violations"])
        return sch, kinds

    s_off, k_off = build(False)
    s_on, k_on = build(True)
    return (s_off, k_off), (s_on, k_on)


@pytest.mark.slow
def test_derake_clears_wire_over_pin_stub_tps546c25(monkeypatch):
    """On tps546c25 the lever drops the carrier's wire_over_pin_stub rakes to 0,
    stays ERC-clean, and raises no higher tier (lethal strictly down).

    SR-1433: the carrier was 3 rakes when this was written and is 1 now — other
    work fixed two of them. MEASURED before re-recording, because the nightly
    log reads misleadingly: it prints ``wire_over_pin_stub: 1`` and the issue
    read that as "the thing the test is named for has not been cleared". It is
    the OFF count. The guard below aborts before ``k_on`` is ever looked at, so
    the log said nothing about whether the lever still works.

    It does — 1 -> 0, ERC 0/0, no lethal kind risen. So this is a carrier
    re-record and nothing else.

    SR-2429: SR-2385 (1cb3ff25) took the last rake. ``reroute_dirty_hops`` now vets
    every polyline serialize may write for a run (SR-2375), so the EN trunk no longer
    ships on U1's stub band, and none of ten buck fixtures rakes a pin in its base
    build. The carrier is restored on purpose: ``_polyline_clean`` runs without
    its ship-variant vetting (the pre-SR-2385 hygiene), which gives back exactly the
    1 rake, and the lever must still clear it.
    """
    from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup
    monkeypatch.setattr(wire_cleanup, "_polyline_clean",
                        wire_cleanup._polyline_clean.__wrapped__)
    (s_off, k_off), (s_on, k_on) = _build_ab("tps546c25")
    assert k_off["wire_over_pin_stub"] == 1, f"carrier drifted: {k_off}"
    assert k_on["wire_over_pin_stub"] == 0, (
        f"lever did not clear the rakes: {k_off['wire_over_pin_stub']} -> "
        f"{k_on['wire_over_pin_stub']}")
    assert _erc_errors(s_off) == 0
    assert _erc_errors(s_on) == 0, "lever broke the netlist (ERC errors)"
    # LETHAL must strictly drop; no new lethal/HARD kind introduced.
    for lethal in ("inter_net_wire_crossing", "net_merge", "inter_net_wire_overlap"):
        assert k_on[lethal] <= k_off[lethal]


@pytest.mark.slow
def test_uncross_clears_inter_net_wire_crossing_tps7h4012():
    """On tps7h4012 the lever drops the 1 inter_net_wire_crossing to 0, stays
    ERC-clean, and raises no higher tier."""
    (s_off, k_off), (s_on, k_on) = _build_ab("tps7h4012")
    assert k_off["inter_net_wire_crossing"] == 1, f"carrier drifted: {k_off}"
    assert k_on["inter_net_wire_crossing"] == 0, (
        f"lever did not clear the crossing: {k_off['inter_net_wire_crossing']} -> "
        f"{k_on['inter_net_wire_crossing']}")
    assert _erc_errors(s_off) == 0
    assert _erc_errors(s_on) == 0, "lever broke the netlist (ERC errors)"
    for lethal in ("wire_over_pin_stub", "net_merge", "inter_net_wire_overlap"):
        assert k_on[lethal] <= k_off[lethal]
