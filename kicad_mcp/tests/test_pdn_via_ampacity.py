"""Phase 7b — via ampacity + temperature-dependent resistivity tests.

Covers:

* ``copper_rho_at`` temperature scaling + byte-identity at the 20 °C reference,
  and that ``analyze_pdn(temp_c=…)`` raises track + via resistance with temp.
* ``check_via_ampacity`` formula ballpark + monotonicity (more current →
  higher density/ΔT; wider drill → lower density), the topology-aware
  (``loads``) path on a shared-trunk-with-vias board, the conservative
  (``net_currents``) path, and the missing-drill fallback.

All fixtures are pure-synthetic ``.kicad_pcb`` text — no external binaries — so
the file is CI-safe.
"""
from __future__ import annotations

import math
from pathlib import Path

from kicad_mcp.analysis.pdn import (
    COPPER_RHO_OHM_M, DEFAULT_COPPER_THICKNESS_M, DEFAULT_VIA_PLATING_UM,
    analyze_pdn, check_via_ampacity, copper_rho_at,
    _via_barrel_area_m2, _via_barrel_temp_rise,
)


# --- synthetic boards ------------------------------------------------------


def _write_via_pcb(path: Path, *, drill_mm: float = 0.3, n_vias: int = 1,
                   omit_drill: bool = False) -> None:
    """Two pads on a 4-layer board: R1.1 (source, F.Cu) → a through via (or two
    parallel vias) → R2.1 (sink, B.Cu). A short F.Cu stub feeds the via from R1
    and a short B.Cu stub carries it on to R2 so every node is in the graph.
    """
    drill = "" if omit_drill else f"(drill {drill_mm})"
    via_blocks = []
    for i in range(n_vias):
        # Stagger parallel vias by 0.2 mm so they're distinct graph nodes but
        # both bridge the same F.Cu→B.Cu stubs (we route a stub to each).
        vx = 105 + i * 0.2
        via_blocks.append(
            f'\t(via (at {vx} 50) (size {drill_mm + 0.3}) {drill} '
            f'(layers "F.Cu" "B.Cu") (net 1))'
        )
        # F.Cu stub from source pad region to this via, B.Cu stub from via to sink.
        via_blocks.append(
            f'\t(segment (start 100 50) (end {vx} 50) (width 0.5) (layer "F.Cu") (net 1) '
            f'(uuid "00000000-0000-0000-0000-0000000001{i:02d}"))'
        )
        via_blocks.append(
            f'\t(segment (start {vx} 50) (end 110 50) (width 0.5) (layer "B.Cu") (net 1) '
            f'(uuid "00000000-0000-0000-0000-0000000002{i:02d}"))'
        )
    body = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) '
        '(31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "VBUS")',
        '\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at 100 50)',
        '\t\t(property "Reference" "R1" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net 1 "VBUS")))',
        '\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at 110 50)',
        '\t\t(property "Reference" "R2" (at 0 -1.5 0) (layer "F.SilkS"))',
        '\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "B.Cu") (net 1 "VBUS")))',
        *via_blocks,
        ")",
    ]) + "\n"
    path.write_text(body)


def _write_shared_trunk_via_pcb(path: Path) -> None:
    """R1.1 (source, F.Cu) feeds a trunk via to B.Cu, then a B.Cu trunk to a
    junction at (110,50); from there two branch vias pop back to F.Cu feeding
    R2.1 and R3.1. The trunk via carries both sinks' current; each branch via
    carries one sink's. Topology-aware checking sees the difference.
    """
    seg = lambda a, b, layer, n: (
        f'\t(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width 0.5) '
        f'(layer "{layer}") (net 1) (uuid "00000000-0000-0000-0000-0000000003{n:02d}"))'
    )
    fp = lambda ref, x, y, layer: (
        f'\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at {x} {y})\n'
        f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
        f'\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "{layer}") (net 1 "VBUS")))'
    )
    via = lambda x, y, n: (
        f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) '
        f'(uuid "00000000-0000-0000-0000-0000000004{n:02d}"))'
    )
    body = "\n".join([
        "(kicad_pcb", '\t(version 20241229)', '\t(generator "kicad_mcp_test")',
        '\t(general (thickness 1.6))', '\t(paper "A4")',
        '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))',
        '\t(net 0 "")', '\t(net 1 "VBUS")',
        fp("R1", 100, 50, "F.Cu"), fp("R2", 120, 50, "F.Cu"), fp("R3", 120, 60, "F.Cu"),
        via(100, 50, 1),                       # trunk via (shared) at source
        seg((100, 50), (110, 50), "B.Cu", 1),  # B.Cu trunk to junction
        seg((110, 50), (120, 50), "B.Cu", 2),  # B.Cu branch → near R2
        seg((110, 50), (120, 60), "B.Cu", 3),  # B.Cu branch → near R3
        via(120, 50, 2),                       # branch via → R2 (F.Cu pad)
        via(120, 60, 3),                       # branch via → R3 (F.Cu pad)
        ")",
    ]) + "\n"
    path.write_text(body)


_TRUNK_LOAD = {
    "net": "VBUS",
    "source": {"ref": "R1", "pad": "1"},
    "sinks": [
        {"ref": "R2", "pad": "1", "current_a": 1.0},
        {"ref": "R3", "pad": "1", "current_a": 1.0},
    ],
    "rail_voltage_v": 5.0, "max_drop_pct": 50.0,
}


# --- Task 1: temperature-dependent resistivity -----------------------------


def test_copper_rho_at_reference_is_byte_identical():
    """At the 20 °C reference, ρ(T) == COPPER_RHO_OHM_M exactly."""
    assert copper_rho_at(20.0) == COPPER_RHO_OHM_M


def test_copper_rho_at_scales_0393_pct_per_c():
    """+100 °C → +39.3 % resistivity (0.393 %/°C)."""
    assert math.isclose(copper_rho_at(120.0), COPPER_RHO_OHM_M * 1.393, rel_tol=1e-12)
    # Below the reference resistivity drops.
    assert copper_rho_at(0.0) < COPPER_RHO_OHM_M


def test_analyze_pdn_temp_raises_resistance(tmp_path):
    """Higher temp_c → higher source→sink resistance (track + via both scale)."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    spec = {
        "net": "VBUS", "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 50.0,
    }
    r20 = analyze_pdn(pcb, spec, temp_c=20.0)["paths"][0]["resistance_mohm"]
    r120 = analyze_pdn(pcb, spec, temp_c=120.0)["paths"][0]["resistance_mohm"]
    # Whole path (track + via copper) scales by the resistivity ratio 1.393.
    assert math.isclose(r120, r20 * 1.393, rel_tol=1e-9)


def test_analyze_pdn_default_temp_unchanged(tmp_path):
    """temp_c default (20) reproduces the explicit-20 result exactly."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    spec = {
        "net": "VBUS", "source": {"ref": "R1", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 1.0}],
        "rail_voltage_v": 5.0, "max_drop_pct": 50.0,
    }
    assert (analyze_pdn(pcb, spec)["paths"][0]["resistance_mohm"]
            == analyze_pdn(pcb, spec, temp_c=20.0)["paths"][0]["resistance_mohm"])


# --- Task 2: via barrel formula sanity -------------------------------------


def test_barrel_area_annulus_formula():
    """A_annulus = π·((r+t)² − r²) for r = drill/2, t = plating."""
    drill = 0.3
    r = drill / 2 / 1000.0
    t = DEFAULT_VIA_PLATING_UM * 1e-6
    expected = math.pi * ((r + t) ** 2 - r ** 2)
    assert math.isclose(_via_barrel_area_m2(drill), expected, rel_tol=1e-12)


def test_barrel_area_missing_geometry_is_zero():
    assert _via_barrel_area_m2(0.0) == 0.0
    assert _via_barrel_area_m2(0.3, plating_um=0.0) == 0.0


def test_barrel_temp_rise_monotonic_in_current():
    """More current → more heat for the same barrel."""
    a = _via_barrel_area_m2(0.3)
    assert _via_barrel_temp_rise(5.0, a) > _via_barrel_temp_rise(2.0, a) > 0.0


def test_barrel_temp_rise_lower_for_wider_drill():
    """A wider drill = larger annulus = lower ΔT for the same current."""
    a_narrow = _via_barrel_area_m2(0.2)
    a_wide = _via_barrel_area_m2(0.6)
    assert a_wide > a_narrow
    assert _via_barrel_temp_rise(3.0, a_wide) < _via_barrel_temp_rise(3.0, a_narrow)


# --- check_via_ampacity: conservative path ---------------------------------


def test_conservative_net_currents_path(tmp_path):
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    res = check_via_ampacity(pcb, {"VBUS": 2.0})
    assert res["ok"], res
    assert len(res["nets"]) == 1
    net = res["nets"][0]
    assert net["current_model"] == "conservative"
    assert net["via_count"] == 1
    via = net["vias"][0]
    assert via["current_a"] == 2.0
    assert via["barrel_area_mm2"] > 0
    assert via["current_density_a_per_mm2"] > 0
    assert via["temp_rise_c"] > 0
    assert "within_budget" in via
    assert res["worst"]["net"] == "VBUS"


def test_higher_current_higher_density_and_temp(tmp_path):
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    lo = check_via_ampacity(pcb, {"VBUS": 1.0})["nets"][0]["vias"][0]
    hi = check_via_ampacity(pcb, {"VBUS": 5.0})["nets"][0]["vias"][0]
    assert hi["current_density_a_per_mm2"] > lo["current_density_a_per_mm2"]
    assert hi["temp_rise_c"] > lo["temp_rise_c"]


def test_wider_drill_lower_density(tmp_path):
    narrow = tmp_path / "narrow.kicad_pcb"
    wide = tmp_path / "wide.kicad_pcb"
    _write_via_pcb(narrow, drill_mm=0.2)
    _write_via_pcb(wide, drill_mm=0.6)
    n = check_via_ampacity(narrow, {"VBUS": 3.0})["nets"][0]["vias"][0]
    w = check_via_ampacity(wide, {"VBUS": 3.0})["nets"][0]["vias"][0]
    assert w["barrel_area_mm2"] > n["barrel_area_mm2"]
    assert w["current_density_a_per_mm2"] < n["current_density_a_per_mm2"]


def test_temp_c_raises_barrel_power(tmp_path):
    """Higher temp_c → higher barrel resistance → higher I²R power."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    cold = check_via_ampacity(pcb, {"VBUS": 3.0}, temp_c=20.0)["nets"][0]["vias"][0]
    hot = check_via_ampacity(pcb, {"VBUS": 3.0}, temp_c=120.0)["nets"][0]["vias"][0]
    assert hot["power_dissipated_mw"] > cold["power_dissipated_mw"]
    assert math.isclose(hot["power_dissipated_mw"],
                        cold["power_dissipated_mw"] * 1.393, rel_tol=1e-3)


# --- check_via_ampacity: topology-aware path -------------------------------


def test_topology_aware_trunk_via_hotter_than_branch(tmp_path):
    """The shared trunk via carries 2 A (both sinks); each branch via carries
    1 A. Topology-aware checking must show the trunk via hotter."""
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_via_pcb(pcb)
    res = check_via_ampacity(pcb, loads={"VBUS": {k: v for k, v in _TRUNK_LOAD.items()
                                                  if k != "net"}})
    assert res["ok"], res
    net = res["nets"][0]
    assert net["current_model"] == "per_via", net
    by_at = {tuple(v["at_mm"]): v for v in net["vias"]}
    trunk = by_at[(100.0, 50.0)]
    branch2 = by_at[(120.0, 50.0)]
    branch3 = by_at[(120.0, 60.0)]
    assert math.isclose(trunk["current_a"], 2.0, rel_tol=1e-6), trunk
    assert math.isclose(branch2["current_a"], 1.0, rel_tol=1e-6), branch2
    assert math.isclose(branch3["current_a"], 1.0, rel_tol=1e-6), branch3
    assert trunk["temp_rise_c"] > branch2["temp_rise_c"]


def test_loads_takes_precedence_over_net_currents(tmp_path):
    """A net in both uses the topology-aware loads model."""
    pcb = tmp_path / "trunk.kicad_pcb"
    _write_shared_trunk_via_pcb(pcb)
    res = check_via_ampacity(
        pcb, {"VBUS": 10.0},
        loads={"VBUS": {k: v for k, v in _TRUNK_LOAD.items() if k != "net"}},
    )
    assert len(res["nets"]) == 1
    assert res["nets"][0]["current_model"] == "per_via"
    # Trunk via at 2 A, not the conservative 10 A.
    by_at = {tuple(v["at_mm"]): v for v in res["nets"][0]["vias"]}
    assert math.isclose(by_at[(100.0, 50.0)]["current_a"], 2.0, rel_tol=1e-6)


def test_topology_fallback_when_source_unrouted(tmp_path):
    """Bad source ref → falls back to conservative full-net current + warns."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    res = check_via_ampacity(pcb, loads={"VBUS": {
        "source": {"ref": "NOPE", "pad": "1"},
        "sinks": [{"ref": "R2", "pad": "1", "current_a": 2.0}],
    }})
    assert res["ok"], res
    net = res["nets"][0]
    assert net["current_model"] == "conservative_fallback"
    assert net["vias"][0]["current_a"] == 2.0
    assert any("fell back" in w for w in res["warnings"])


# --- missing geometry + edge cases -----------------------------------------


def test_missing_drill_geometry_flagged_and_excluded(tmp_path):
    pcb = tmp_path / "nodrill.kicad_pcb"
    _write_via_pcb(pcb, omit_drill=True)
    res = check_via_ampacity(pcb, {"VBUS": 2.0})
    assert res["ok"], res
    net = res["nets"][0]
    via = net["vias"][0]
    assert via["geometry_missing"] is True
    assert via["within_budget"] is None
    assert net["vias_with_geometry"] == 0
    # No sized vias → vacuously within budget, but a warning is emitted.
    assert net["all_within_budget"] is True
    assert any("drill geometry" in w for w in res["warnings"])


def test_net_with_no_vias_warns(tmp_path):
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb)
    res = check_via_ampacity(pcb, {"NOSUCH": 1.0})
    assert res["ok"], res
    assert res["nets"] == []
    assert any("not found" in w for w in res["warnings"])


def test_bad_path_returns_structured_error(tmp_path):
    res = check_via_ampacity(tmp_path / "does_not_exist.kicad_pcb", {"VBUS": 1.0})
    assert res["ok"] is False
    assert "error" in res


def test_within_budget_flips_with_current(tmp_path):
    """A small drill at high current busts the ΔT budget; low current passes."""
    pcb = tmp_path / "via.kicad_pcb"
    _write_via_pcb(pcb, drill_mm=0.2)
    lo = check_via_ampacity(pcb, {"VBUS": 0.5}, allowed_temp_rise_c=10.0)
    hi = check_via_ampacity(pcb, {"VBUS": 20.0}, allowed_temp_rise_c=10.0)
    assert lo["all_within_budget"] is True
    assert hi["all_within_budget"] is False
