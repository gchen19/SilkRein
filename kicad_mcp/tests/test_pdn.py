"""Phase 7b — PDN analyzer tests.

Validates the DC voltage-drop analyzer against:

1. Analytical ground truth: a synthetic one-segment track with known geometry.
   R must equal ρ·L/(w·t) to high precision.
2. Phase 8's routed 2-stage LPF: every sink on STAGE1 is reachable from R1.2
   and within budget at the filter's design current (~10 mA).
3. Failure modes: missing pad, unrouted net, net not in the PCB at all —
   each surfaces a structured error, never a bare exception.
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import (
    COPPER_RHO_OHM_M, DEFAULT_COPPER_THICKNESS_M, DEFAULT_VIA_RESISTANCE_OHM,
    _parse_pcb, analyze_pdn,
)


REPO = Path(__file__).resolve().parents[2]
PHASE_8_PCB = REPO / "kicad_mcp" / "examples" / "phase_8" / "two_stage_lpf.kicad_pcb"
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"


# --- analytical ground truth -----------------------------------------------


def test_track_resistance_matches_formula(tmp_path):
    """Hand-crafted PCB: one 10 mm × 0.2 mm F.Cu track between two pads."""
    # ρ·L/(w·t) for L=10mm, w=0.2mm, t=35µm →
    #   1.72e-8 * 0.01 / (2e-4 * 35e-6) = 24.57 mΩ
    pcb_path = tmp_path / "hand.kicad_pcb"
    _write_synthetic_pcb(pcb_path)

    result = analyze_pdn(pcb_path, {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0,
        "max_drop_pct": 10.0,
    })
    assert result["ok"], result
    path = result["paths"][0]
    assert path["reachable"]
    expected_r_mohm = COPPER_RHO_OHM_M * 0.01 / (0.0002 * DEFAULT_COPPER_THICKNESS_M) * 1000
    assert abs(path["resistance_mohm"] - expected_r_mohm) < 1e-6, (
        f"got {path['resistance_mohm']:.4f} mΩ, expected {expected_r_mohm:.4f}"
    )
    # V_drop = I·R
    assert abs(path["voltage_drop_mv"] - expected_r_mohm) < 1e-6
    # Power = I²·R
    assert abs(path["power_dissipated_mw"] - expected_r_mohm) < 1e-6


def test_wider_track_has_lower_resistance(tmp_path):
    """Doubling the track width halves the DC resistance."""
    narrow = tmp_path / "narrow.kicad_pcb"
    wide = tmp_path / "wide.kicad_pcb"
    _write_synthetic_pcb(narrow, track_width_mm=0.2)
    _write_synthetic_pcb(wide, track_width_mm=0.4)

    spec = {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
    }
    narrow_r = analyze_pdn(narrow, spec)["paths"][0]["resistance_mohm"]
    wide_r = analyze_pdn(wide, spec)["paths"][0]["resistance_mohm"]
    assert abs(wide_r * 2 - narrow_r) < 1e-6


def test_copper_thickness_scales_inversely(tmp_path):
    """2 oz copper (70 µm) halves the resistance vs 1 oz (35 µm)."""
    pcb = tmp_path / "thick.kicad_pcb"
    _write_synthetic_pcb(pcb)
    spec = {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
    }
    r1oz = analyze_pdn(pcb, spec, copper_thickness_m=35e-6)["paths"][0]["resistance_mohm"]
    r2oz = analyze_pdn(pcb, spec, copper_thickness_m=70e-6)["paths"][0]["resistance_mohm"]
    assert abs(r2oz * 2 - r1oz) < 1e-6


def test_budget_flag_flips_with_current(tmp_path):
    """same geometry, higher current → eventually exceeds budget."""
    pcb = tmp_path / "budget.kicad_pcb"
    _write_synthetic_pcb(pcb)
    # R ≈ 24.57 mΩ. Budget 5% of 5V = 250 mV. So I_limit ≈ 250/24.57 ≈ 10 A.
    lo = analyze_pdn(pcb, {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 5.0,
    })
    hi = analyze_pdn(pcb, {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 20.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 5.0,
    })
    assert lo["all_within_budget"] is True
    assert hi["all_within_budget"] is False
    assert lo["paths"][0]["within_budget"] is True
    assert hi["paths"][0]["within_budget"] is False


# --- integration against the Phase 8 routed PCB ----------------------------


@pytest.mark.skipif(
    not PHASE_8_PCB.is_file(),
    reason="Phase 8 routed PCB missing — re-run examples/phase_8/build_example.py",
)
def test_phase_8_stage1_reachable_within_budget():
    """STAGE1 (Freerouting-routed) delivers R1.2 → C1.1 + R2.1 under 1 mV drop at 10 mA."""
    result = analyze_pdn(PHASE_8_PCB, {
        "net": "STAGE1",
        "source": {"ref": "R1", "pad": "2"},
        "sinks": [
            {"ref": "C1", "pad": "1", "current_a": 0.01},
            {"ref": "R2", "pad": "1", "current_a": 0.01},
        ],
        "rail_voltage_v": 1.0,
        "max_drop_pct": 5.0,
    })
    assert result["ok"], result
    assert result["all_within_budget"]
    for path in result["paths"]:
        assert path["reachable"]
        # At 10 mA the filter's few-mm tracks should drop well under 1 mV.
        assert path["voltage_drop_mv"] < 1.0, path


@pytest.mark.skipif(
    not PHASE_8_PCB.is_file(),
    reason="Phase 8 routed PCB missing",
)
def test_phase_8_freerouting_format_parses():
    """Freerouting's SES writeback stores nets as quoted names, not ids.
    `_parse_pcb` should synthesize a net-id table from inline string refs.
    """
    pcb = _parse_pcb(PHASE_8_PCB)
    assert "STAGE1" in set(pcb["net_names"].values())
    assert pcb["tracks"], "expected routed tracks"
    # Every track should have a resolved net_id (not None / 0 via fallback).
    net_ids = {t.net_id for t in pcb["tracks"]}
    assert 0 not in net_ids


# --- failure surfacing -----------------------------------------------------


def test_missing_net_returns_structured_error(tmp_path):
    pcb = tmp_path / "tiny.kicad_pcb"
    _write_synthetic_pcb(pcb)
    result = analyze_pdn(pcb, {
        "net": "GHOST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
    })
    assert result["ok"] is False
    assert "not found" in result["error"]


def test_missing_source_pad_returns_structured_error(tmp_path):
    pcb = tmp_path / "tiny.kicad_pcb"
    _write_synthetic_pcb(pcb)
    result = analyze_pdn(pcb, {
        "net": "TEST",
        "source": {"ref": "R99", "pad": "1"},  # no R99
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
    })
    assert result["ok"] is False
    assert "R99" in result["error"]


# --- auto-source resolution ------------------------------------------------


@pytest.mark.skipif(
    not SOLAR_PCB.is_file(),
    reason="solar_charger PCB missing",
)
def test_auto_source_finds_external_connector():
    """solar_charger's +BATT is an external rail — resolver picks J3.1
    (battery connector) as the source pad when source is omitted.
    """
    from kicad_mcp.analysis import analyze_pdn
    result = analyze_pdn(SOLAR_PCB, {
        "net": "+BATT",
        "sinks": [{"ref": "U3", "pad": "8", "current_a": 2.0}],
    })
    assert result["ok"], result
    src = result["source"]
    assert src["auto_resolved"] is True
    assert src["ref"] == "J3"
    assert src["pad"] == "1"


@pytest.mark.skipif(
    not SOLAR_PCB.is_file(),
    reason="solar_charger PCB missing",
)
def test_auto_source_finds_regulator_output():
    """solar_charger's +3V0 is U4 (LDO)'s output — resolver should find
    U4's power_out pin via the Phase 12a regulator tree."""
    from kicad_mcp.analysis import analyze_pdn
    result = analyze_pdn(SOLAR_PCB, {
        "net": "+3V0",
        "sinks": [{"ref": "U1", "pad": "1", "current_a": 0.05}],
    })
    # Path may fail (rail distributes through a plane), but the auto-resolver
    # still reports what it picked — even in the failure message.
    assert ("U4" in result.get("error", "")) or (
        result.get("ok") and result["source"]["ref"] == "U4"
    ), f"expected U4 as auto-resolved source, got: {result}"


def test_auto_source_fails_structurally_on_signal_net(tmp_path):
    """STAGE1 is a signal — no regulator, no connector — resolver should
    return a structured error, not raise.
    """
    from kicad_mcp.analysis import analyze_pdn
    # Use the Phase 8 routed LPF as a fixture (STAGE1 is just a node).
    if not PHASE_8_PCB.is_file():
        pytest.skip("Phase 8 routed PCB missing")
    result = analyze_pdn(PHASE_8_PCB, {
        "net": "STAGE1",
        "sinks": [{"ref": "C1", "pad": "1", "current_a": 0.01}],
    })
    assert result["ok"] is False
    assert "auto-resolution failed" in result["error"]


# --- batch analysis --------------------------------------------------------


@pytest.mark.skipif(
    not SOLAR_PCB.is_file(),
    reason="solar_charger PCB missing",
)
def test_analyze_all_power_rails_infers_voltage():
    """+BATT at 3.7 V nominal should flow through without voltage override."""
    from kicad_mcp.analysis import analyze_all_power_rails
    result = analyze_all_power_rails(SOLAR_PCB, currents={
        "+BATT": [{"ref": "U3", "pad": "8", "current_a": 2.0}],
    })
    assert result["ok"]
    batt = result["rails"][0]
    assert batt["ok"]
    assert abs(batt["rail_voltage_v"] - 3.7) < 1e-9
    # Source was auto-resolved, not provided by caller.
    assert batt["source"]["auto_resolved"] is True


@pytest.mark.skipif(
    not SOLAR_PCB.is_file(),
    reason="solar_charger PCB missing",
)
def test_analyze_all_power_rails_rail_voltage_override():
    """Explicit rail_voltages overrides the inferred value."""
    from kicad_mcp.analysis import analyze_all_power_rails
    result = analyze_all_power_rails(
        SOLAR_PCB,
        currents={"+BATT": [{"ref": "U3", "pad": "8", "current_a": 2.0}]},
        rail_voltages={"+BATT": 4.2},   # fully-charged Li-ion cell
    )
    assert result["rails"][0]["rail_voltage_v"] == 4.2


def test_analyze_all_power_rails_survives_per_rail_failures(tmp_path):
    """A single rail failure shouldn't take down the batch call.

    Mixes a valid rail with a bogus one; the result should report both,
    top-level ok=True, all_within_budget=False.
    """
    pcb = tmp_path / "tiny.kicad_pcb"
    _write_synthetic_pcb(pcb)
    from kicad_mcp.analysis import analyze_all_power_rails
    result = analyze_all_power_rails(pcb, currents={
        "TEST":  [{"ref": "R2", "pad": "1", "current_a": 0.1}],
        "GHOST": [{"ref": "R1", "pad": "1", "current_a": 0.1}],  # net doesn't exist
    })
    assert result["ok"] is True
    by_net = {r["net"]: r for r in result["rails"]}
    # TEST: auto-resolve will fail because synthetic PCB has no .kicad_pro
    # sibling to walk the regulator tree, so the net-level result is ok=False
    # with a clear "source omitted" message. GHOST: net-not-found error.
    assert by_net["GHOST"]["ok"] is False
    assert "not found" in by_net["GHOST"]["error"]
    # Batch roll-up reflects the per-rail failures.
    assert result["all_within_budget"] is False


def test_unrouted_sink_reports_reachable_false(tmp_path):
    """Sink in PCB footprint list but not electrically connected."""
    pcb = tmp_path / "tiny.kicad_pcb"
    _write_synthetic_pcb(pcb)
    result = analyze_pdn(pcb, {
        "net": "TEST",
        "source": {"ref": "R1", "pad": "1"},
        "sinks": [
            {"ref": "R2", "pad": "1", "current_a": 1.0},     # reachable
            {"ref": "R3", "pad": "1", "current_a": 1.0},     # isolated — R3 is on the board but no track to it
        ],
    })
    assert result["ok"]  # overall analysis still returns
    r2 = next(p for p in result["paths"] if p["sink"]["ref"] == "R2")
    r3 = next(p for p in result["paths"] if p["sink"]["ref"] == "R3")
    assert r2["reachable"]
    assert r3["reachable"] is False
    assert result["all_within_budget"] is False  # missing sink invalidates


# --- helper: write a hand-crafted .kicad_pcb ------------------------------


def _write_synthetic_pcb(path: Path, track_width_mm: float = 0.2) -> None:
    """Two 0603 pads + one 10 mm F.Cu track between them + an isolated R3.

    Uses KiCad 10's native format shape (numeric net table + integer inline
    net refs) so `_parse_pcb`'s native-file path exercises cleanly.
    """
    pcb = f'''(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(5 "F.SilkS" user "F.Silkscreen")
\t\t(7 "B.SilkS" user "B.Silkscreen")
\t\t(9 "F.Paste" user)
\t\t(11 "B.Paste" user)
\t\t(13 "F.Mask" user)
\t\t(15 "B.Mask" user)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "TEST")
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 100 50)
\t\t(property "Reference" "R1" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "1k" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "TEST"))
\t\t(pad "2" smd rect (at 0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t)
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 110 50)
\t\t(property "Reference" "R2" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "1k" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "TEST"))
\t\t(pad "2" smd rect (at 0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t)
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 130 50)
\t\t(property "Reference" "R3" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "1k" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at -0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "TEST"))
\t\t(pad "2" smd rect (at 0.825 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste"))
\t)
\t(segment
\t\t(start 99.175 50)
\t\t(end 109.175 50)
\t\t(width {track_width_mm})
\t\t(layer "F.Cu")
\t\t(net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001")
\t)
)
'''
    path.write_text(pcb)


# --- plane-aware PDN (zone meshing) ----------------------------------------


def _write_plane_pcb(path: Path) -> None:
    """A GND pour on F.Cu spanning (100,85)→(180,113) with two pads sitting on
    it and NO track between them. Track-only analysis can't connect them; the
    pour can.
    """
    pcb = '''(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "GND")
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 105 90)
\t\t(property "Reference" "J1" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "src" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "GND"))
\t)
\t(footprint "kicad_mcp:R_0603"
\t\t(layer "F.Cu")
\t\t(at 175 90)
\t\t(property "Reference" "U1" (at 0 -1.5 0) (layer "F.SilkS"))
\t\t(property "Value" "snk" (at 0 1.5 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu" "F.Mask" "F.Paste") (net 1 "GND"))
\t)
\t(zone
\t\t(net 1)
\t\t(net_name "GND")
\t\t(layer "F.Cu")
\t\t(uuid "00000000-0000-0000-0000-0000000000aa")
\t\t(hatch edge 0.5)
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 100 85) (xy 180 85) (xy 180 113) (xy 100 113)
\t\t\t)
\t\t)
\t)
)
'''
    path.write_text(pcb)


_PLANE_LOAD = {
    "net": "GND",
    "source": {"ref": "J1", "pad": "1"},
    "sinks": [{"ref": "U1", "pad": "1", "current_a": 1.0}],
    "rail_voltage_v": 3.3,
    "max_drop_pct": 50.0,
}


def test_plane_connects_what_tracks_cannot(tmp_path):
    """With no track, the pour bridges source→sink; disabling zones breaks it."""
    pcb = tmp_path / "plane.kicad_pcb"
    _write_plane_pcb(pcb)

    # Zones on (default): reachable through the plane.
    res = analyze_pdn(pcb, _PLANE_LOAD)
    assert res["ok"], res
    assert res["plane_aware"] is True
    assert res["mesh"]["zones_meshed"] >= 1
    path = res["paths"][0]
    assert path["reachable"], path
    assert path.get("through_plane") is True
    assert path["resistance_mohm"] > 0

    # Zones off: same board, sink is now unreachable (no track).
    res_off = analyze_pdn(pcb, _PLANE_LOAD, include_zones=False)
    # Source pad itself has no conductor → whole-net error, or sink unreachable.
    if res_off["ok"]:
        assert not res_off["paths"][0]["reachable"]
    else:
        assert "unrouted" in res_off["error"].lower()


def test_plane_resistance_scales_inverse_thickness(tmp_path):
    """Doubling copper thickness halves the plane's effective resistance —
    exact, since every mesh edge conductance is linear in thickness."""
    pcb = tmp_path / "plane.kicad_pcb"
    _write_plane_pcb(pcb)
    r1 = analyze_pdn(pcb, _PLANE_LOAD, copper_thickness_m=35e-6)["paths"][0]["resistance_mohm"]
    r2 = analyze_pdn(pcb, _PLANE_LOAD, copper_thickness_m=70e-6)["paths"][0]["resistance_mohm"]
    assert abs(r1 - 2 * r2) < 1e-6 * r1, (r1, r2)


def test_mesh_busbar_matches_series_parallel_formula():
    """Mesh a rectangle, tie each end-column to a busbar super-node, and check
    the effective resistance is the sheet's own, R = L/W · R_sheet. The grid is
    closed (#270): its first and last rows lie on the edges and carry half a
    strip, so this holds at any step."""
    import networkx as nx
    from kicad_mcp.analysis.pdn import (
        _Zone, _add_zones_to_graph, _effective_resistances, _qkey, _node_xy,
        COPPER_RHO_OHM_M,
    )

    t = 35e-6
    r_sheet = COPPER_RHO_OHM_M / t
    # 20 mm × 10 mm rectangle, 1 mm grid → 21 cols × 11 rows of nodes.
    zone = _Zone(net_id=1, layers=["F.Cu"],
                 outline=[(0, 0), (20, 0), (20, 10), (0, 10)])
    g = nx.Graph()
    info = _add_zones_to_graph(g, [zone], 1, resolution_mm=1.0, copper_thickness_m=t)
    assert info["meshed"] == 1

    # Busbars: tie min-x column to S, max-x column to T with ~0 Ω edges.
    xs = [round(_node_xy(n)[0]) for n in g.nodes]
    xmin, xmax = min(xs), max(xs)
    g.add_node("S"); g.add_node("T")
    cols = {"S": xmin, "T": xmax}
    for n in list(g.nodes):
        if n in ("S", "T"):
            continue
        x = round(_node_xy(n)[0])
        if x == xmin:
            g.add_edge("S", n, resistance=1e-9)
        elif x == xmax:
            g.add_edge("T", n, resistance=1e-9)
    ncols = len({round(_node_xy(n)[0]) for n in g.nodes if n not in ("S", "T")})
    nrows = len({round(_node_xy(n)[1]) for n in g.nodes if n not in ("S", "T")})

    r_eff = _effective_resistances(g, "S", ["T"])["T"]
    assert (ncols, nrows) == (21, 11)
    expected = 20 / 10 * r_sheet
    assert r_eff == pytest.approx(expected, rel=1e-5)


@pytest.mark.skipif(
    not SOLAR_PCB.is_file(),
    reason="solar_charger PCB missing",
)
def test_solar_charger_plane_resolves_through_pour():
    """+BATT distributes through a copper pour. U3.8 (on the F.Cu +BATT pour)
    now resolves to the auto-resolved J3.1 battery source *through the plane* —
    the case that reported "no path" before zone meshing. Also exercises the
    multi-layer GND plane to confirm the node cap keeps it fast."""
    from kicad_mcp.analysis import analyze_pdn

    res = analyze_pdn(SOLAR_PCB, {
        "net": "+BATT",
        "sinks": [{"ref": "U3", "pad": "8", "current_a": 2.0}],
        "rail_voltage_v": 3.7, "max_drop_pct": 5.0,
    })
    assert res["ok"], res
    assert res["plane_aware"] is True
    assert res["mesh"]["zones_meshed"] >= 1
    path = res["paths"][0]
    assert path["reachable"], path
    assert path.get("through_plane") is True
    # A few-mm hop across a poured plane is sub-milliohm — sanity bound, not a
    # tight spec (mesh resolution + outline approximation move the exact value).
    assert 0 < path["resistance_mohm"] < 50


# --- coupled multi-sink nodal solve ----------------------------------------


def _write_shared_trunk_pcb(path: Path) -> None:
    """R1.1 (source) feeds a 10 mm trunk to a junction at (110,50); two branch
    tracks fan out from the junction to R2.1 (10 mm) and R3.1 (14.14 mm). The
    trunk carries both sinks' current, so a simultaneous solve sees a larger
    drop than treating each sink alone. All on F.Cu, 0.25 mm wide.
    """
    seg = lambda a, b, n: (
        f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.25) '
        f'(layer "F.Cu") (net 1) (uuid "00000000-0000-0000-0000-0000000000{n:02d}"))'
    )
    fp = lambda ref, x, y: (
        f'\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at {x} {y})\n'
        f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
        f'\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "TEST")))'
    )
    pcb = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "TEST")',
        fp("R1", 100, 50), fp("R2", 120, 50), fp("R3", 120, 60),
        seg((100, 50), (110, 50), 1),   # trunk (shared)
        seg((110, 50), (120, 50), 2),   # branch → R2
        seg((110, 50), (120, 60), 3),   # branch → R3
        ")",
    ]) + "\n"
    path.write_text(pcb)


_TRUNK_LOAD = {
    "net": "TEST",
    "source": {"ref": "R1", "pad": "1"},
    "sinks": [
        {"ref": "R2", "pad": "1", "current_a": 1.0},
        {"ref": "R3", "pad": "1", "current_a": 1.0},
    ],
    "rail_voltage_v": 5.0, "max_drop_pct": 50.0,
}


def test_coupled_single_sink_matches_independent(tmp_path):
    """With one sink there's nothing to couple, so coupled == default exactly."""
    pcb = tmp_path / "single.kicad_pcb"
    _write_synthetic_pcb(pcb)
    spec = {
        "net": "TEST", "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 10.0,
    }
    base = analyze_pdn(pcb, spec)["paths"][0]
    cou = analyze_pdn(pcb, spec, coupled=True)["paths"][0]
    assert abs(base["voltage_drop_mv"] - cou["voltage_drop_mv"]) < 1e-9
    assert abs(cou["coupling_mv"]) < 1e-9


def test_coupled_shared_trunk_adds_neighbour_ir(tmp_path):
    """Two sinks share a 10 mm / 0.25 mm trunk. The trunk's own resistance is
    R = ρ·L/(w·t) ≈ 19.66 mΩ; with the *other* sink also pulling 1 A through it,
    each sink picks up exactly that extra IR vs. the isolated model."""
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_pcb(pcb)

    r_trunk_mohm = COPPER_RHO_OHM_M * 0.010 / (0.00025 * DEFAULT_COPPER_THICKNESS_M) * 1000
    ind = {p["sink"]["ref"]: p for p in analyze_pdn(pcb, _TRUNK_LOAD)["paths"]}
    cou_res = analyze_pdn(pcb, _TRUNK_LOAD, coupled=True)
    assert cou_res["coupled"] is True
    cou = {p["sink"]["ref"]: p for p in cou_res["paths"]}

    for ref in ("R2", "R3"):
        # Coupled headline drop exceeds the isolated drop by the neighbour's
        # 1 A through the shared trunk.
        extra = cou[ref]["voltage_drop_mv"] - ind[ref]["voltage_drop_mv"]
        assert abs(extra - r_trunk_mohm) < 1e-6, (ref, extra, r_trunk_mohm)
        # self_voltage_drop_mv reproduces the isolated model; coupling_mv is the
        # rest, and equals the neighbour's trunk IR.
        assert abs(cou[ref]["self_voltage_drop_mv"] - ind[ref]["voltage_drop_mv"]) < 1e-6
        assert abs(cou[ref]["coupling_mv"] - r_trunk_mohm) < 1e-6
        assert cou[ref]["resistance_method"] == "coupled_nodal"


# --- IPC-2221 trace ampacity -----------------------------------------------


def _write_ampacity_pcb(path: Path) -> None:
    """Four nets exercising the ampacity check:
      OUTER  — one 0.5 mm F.Cu segment (external cooling).
      INNER  — one 0.5 mm In1.Cu segment (buried; hotter for the same current).
      MIXED  — two F.Cu segments, 0.2 mm (under-sized) + 1.0 mm (ample).
      POURNET — no tracks (a pour-only net; ampacity should skip + warn).
    """
    pcb = '''(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(1 "In1.Cu" signal)
\t\t(2 "In2.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "OUTER")
\t(net 2 "INNER")
\t(net 3 "MIXED")
\t(net 4 "POURNET")
\t(segment (start 10 10) (end 20 10) (width 0.5) (layer "F.Cu") (net 1) (uuid "00000000-0000-0000-0000-000000000001"))
\t(segment (start 10 20) (end 20 20) (width 0.5) (layer "In1.Cu") (net 2) (uuid "00000000-0000-0000-0000-000000000002"))
\t(segment (start 10 30) (end 20 30) (width 0.2) (layer "F.Cu") (net 3) (uuid "00000000-0000-0000-0000-000000000003"))
\t(segment (start 10 40) (end 20 40) (width 1.0) (layer "F.Cu") (net 3) (uuid "00000000-0000-0000-0000-000000000004"))
\t(zone
\t\t(net 4)
\t\t(net_name "POURNET")
\t\t(layer "F.Cu")
\t\t(uuid "00000000-0000-0000-0000-0000000000ee")
\t\t(polygon (pts (xy 50 50) (xy 60 50) (xy 60 60) (xy 50 60)))
\t)
)
'''
    path.write_text(pcb)


def test_ampacity_matches_ipc2221_formula(tmp_path):
    """0.5 mm external trace at 2 A on 1 oz copper rises ~20.9 °C (IPC-2221
    ground truth, hand-computed: ΔT = (I/(k·A^0.725))^(1/0.44) ≈ 20.87)."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "amp.kicad_pcb"
    _write_ampacity_pcb(pcb)
    res = check_ampacity(pcb, {"OUTER": 2.0}, allowed_temp_rise_c=10.0)
    assert res["ok"], res
    net = res["nets"][0]
    assert net["net"] == "OUTER"
    row = net["widths"][0]
    assert abs(row["temp_rise_c"] - 20.87) < 0.1, row
    assert row["within_budget"] is False           # 20.9 °C > 10 °C budget
    # The reported min width, run back through the model, must hit the budget.
    from kicad_mcp.analysis.pdn import _ipc2221_temp_rise
    dt_at_min = _ipc2221_temp_rise(2.0, row["min_width_mm"], 35e-6, external=True)
    assert abs(dt_at_min - 10.0) < 0.2, (row["min_width_mm"], dt_at_min)


def test_ampacity_inner_layer_runs_hotter(tmp_path):
    """Same trace + current on a buried inner layer rises far more than on an
    outer layer — the IPC-2221 inner/outer k ratio is 0.024/0.048."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "amp.kicad_pcb"
    _write_ampacity_pcb(pcb)
    res = check_ampacity(pcb, {"OUTER": 2.0, "INNER": 2.0})
    by_net = {n["net"]: n for n in res["nets"]}
    outer_dt = by_net["OUTER"]["worst"]["temp_rise_c"]
    inner_dt = by_net["INNER"]["worst"]["temp_rise_c"]
    assert inner_dt > outer_dt
    # Halving k multiplies ΔT by 2^(1/0.44) ≈ 4.83.
    assert abs(inner_dt / outer_dt - 2 ** (1 / 0.44)) < 0.05
    assert by_net["INNER"]["worst"]["within_budget"] is False
    assert by_net["INNER"]["widths"][0]["external"] is False


def test_ampacity_groups_widths_and_picks_worst(tmp_path):
    """A net with a thin + a wide segment yields two width groups; the worst is
    the thin one, and the wide one is within budget at a modest current."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "amp.kicad_pcb"
    _write_ampacity_pcb(pcb)
    res = check_ampacity(pcb, {"MIXED": 1.0}, allowed_temp_rise_c=10.0)
    net = res["nets"][0]
    assert net["segment_count"] == 2
    widths = {r["width_mm"]: r for r in net["widths"]}
    assert set(widths) == {0.2, 1.0}
    assert widths[0.2]["temp_rise_c"] > widths[1.0]["temp_rise_c"]
    assert widths[1.0]["within_budget"] is True
    assert net["worst"]["width_mm"] == 0.2          # sorted hottest-first
    assert net["all_within_budget"] is False


def test_ampacity_pour_only_net_warns(tmp_path):
    """A net carried only by a copper pour has no trace width to check — it's
    skipped with a structured warning, not an error."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "amp.kicad_pcb"
    _write_ampacity_pcb(pcb)
    res = check_ampacity(pcb, {"POURNET": 5.0})
    assert res["ok"] is True
    assert res["nets"] == []
    assert any("POURNET" in w and "no track" in w for w in res["warnings"]), res["warnings"]


def test_ampacity_missing_net_warns(tmp_path):
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "amp.kicad_pcb"
    _write_ampacity_pcb(pcb)
    res = check_ampacity(pcb, {"NOPE": 1.0})
    assert res["ok"] is True
    assert any("NOPE" in w and "not found" in w for w in res["warnings"])


# --- per-segment current (coupled solve) -----------------------------------


def test_segment_currents_shared_trunk(tmp_path):
    """The shared trunk carries the summed sink current (2 A); each branch
    carries only its own leaf current (1 A)."""
    from kicad_mcp.analysis.pdn import segment_currents
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_pcb(pcb)
    sc = segment_currents(pcb, _TRUNK_LOAD)
    assert sc["ok"] and len(sc["segments"]) == 3
    by_mid = {tuple(s["at_mm"]): s["current_a"] for s in sc["segments"]}
    assert abs(by_mid[(105.0, 50.0)] - 2.0) < 1e-9      # trunk
    assert abs(by_mid[(115.0, 50.0)] - 1.0) < 1e-9      # branch → R2
    assert abs(by_mid[(115.0, 55.0)] - 1.0) < 1e-9      # branch → R3


def test_segment_currents_requires_source(tmp_path):
    from kicad_mcp.analysis.pdn import segment_currents
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_pcb(pcb)
    res = segment_currents(pcb, {"net": "TEST",
                                 "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}]})
    assert res["ok"] is False and "source" in res["error"]


def test_ampacity_loads_beats_conservative_on_branches(tmp_path):
    """Topology-aware ampacity flags only the trunk (which truly carries 2 A),
    not the 1 A branches the conservative full-net model over-reports."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_pcb(pcb)
    # Budget chosen so 2 A over-budgets a 0.25 mm trace but 1 A does not.
    cons = check_ampacity(pcb, {"TEST": 2.0}, allowed_temp_rise_c=20.0)
    topo = check_ampacity(pcb, loads={"TEST": _TRUNK_LOAD}, allowed_temp_rise_c=20.0)
    cons_net = cons["nets"][0]
    topo_net = topo["nets"][0]
    assert topo_net["current_model"] == "per_segment"
    # Conservative pushes 2 A through all three identical segments → all hot.
    assert cons_net["widths"][0]["count"] == 3 and not cons_net["widths"][0]["within_budget"]
    # Topology-aware: only the trunk is hot; the two branches pass at 1 A.
    assert len(topo_net["hot_segments"]) == 1
    assert abs(topo_net["hot_segments"][0]["current_a"] - 2.0) < 1e-9
    assert topo_net["all_within_budget"] is False


def test_ampacity_loads_takes_precedence_over_net_currents(tmp_path):
    """A net given in both inputs is analyzed topology-aware, not conservatively."""
    from kicad_mcp.analysis.pdn import check_ampacity
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_pcb(pcb)
    res = check_ampacity(pcb, {"TEST": 2.0}, loads={"TEST": _TRUNK_LOAD},
                         allowed_temp_rise_c=20.0)
    assert len(res["nets"]) == 1
    assert res["nets"][0]["current_model"] == "per_segment"
