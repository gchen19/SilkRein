"""Honest via geometry in the openEMS exporter (issue SR-91 session 1).

`_parse_pcb` captures via ``size_mm`` / ``drill_mm`` and each zone's
``clearance_mm``; the exporter models each via as a plated **barrel** cylinder
(``drill/2`` + plating), an **annular pad** disk per copper layer (``size/2``),
and an **anti-pad** dielectric cylinder through any foreign-net pour it pierces
(``pad + zone clearance``) — so a signal via through a plane is isolated
instead of shorted.

The radius/anti-pad logic + the parse are pure (no engine), so those tests run
in CI; the CSX export checks are gated on the openEMS bindings; the full-wave
via-transition validation runs the solver and carries the ``openems`` marker.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb, _Via, _Zone
from kicad_mcp.openems.export import (
    _DEFAULT_ANTIPAD_CLEARANCE_MM,
    _DEFAULT_VIA_RADIUS_MM,
    _VIA_PLATING_MM,
    _via_antipads,
    _via_barrel_radius_mm,
    _via_radius_mm,
)
from tests._fdtd_gate_health import assert_run_healthy
from tests.conftest import requires_openems_bindings

#: SR-1177 — the shared bindings gate. This was a module-local
#: ``pytest.mark.skipif(not <bindings>, …)``, and a ``skipif`` can only ever
#: *skip*: on a runner that is supposed to carry CSXCAD these tests vanished
#: silently and the lane read green. Absence is now a hard FAILURE under
#: ``KICAD_MCP_OPENEMS_REQUIRED=1`` (SR-1112's convention).
requires_openems = requires_openems_bindings

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"
VIA_TRANSITION = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
                  / "via_transition.kicad_pcb")

_VIA_BOARD = (
    '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
    '\t(paper "A4")\n'
    '\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))\n'
    '\t(net 0 "") (net 1 "SIG") (net 2 "GND")\n'
    '\t(segment (start 1 1) (end 11 1) (width 0.3) (layer "F.Cu") (net 1) '
    '(uuid "00000000-0000-0000-0000-000000000001"))\n'
    '\t(via (at 11 1) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1) '
    '(uuid "00000000-0000-0000-0000-000000000003"))\n'
    '\t(zone (net 2) (net_name "GND") (layer "B.Cu") '
    '(uuid "00000000-0000-0000-0000-000000000002")\n'
    '\t\t(connect_pads (clearance 0.3))\n'
    '\t\t(polygon (pts (xy 0 0) (xy 12 0) (xy 12 5) (xy 0 5))))\n)\n'
)

_LAYERS_2 = ["F.Cu", "B.Cu"]


# --- radius logic (pure; runs in CI) ---------------------------------------


def test_via_radius_prefers_pad_then_drill_then_default():
    base = dict(at=(0.0, 0.0), layers=["F.Cu", "B.Cu"], net_id=1)
    assert _via_radius_mm(_Via(**base, size_mm=0.8, drill_mm=0.4)) == 0.4   # pad/2
    assert _via_radius_mm(_Via(**base, size_mm=0.0, drill_mm=0.5)) == 0.25  # drill/2
    assert _via_radius_mm(_Via(**base)) == _DEFAULT_VIA_RADIUS_MM           # neither


def test_via_barrel_radius_is_drill_plus_plating():
    base = dict(at=(0.0, 0.0), layers=["F.Cu", "B.Cu"], net_id=1)
    # drill known → plated-hole outer radius, NOT the pad radius
    v = _Via(**base, size_mm=0.8, drill_mm=0.4)
    assert _via_barrel_radius_mm(v) == pytest.approx(0.2 + _VIA_PLATING_MM)
    assert _via_barrel_radius_mm(v) < _via_radius_mm(v)
    # no drill → falls back to the pad radius
    assert _via_barrel_radius_mm(_Via(**base, size_mm=0.8)) == 0.4
    # neither → the default
    assert _via_barrel_radius_mm(_Via(**base)) == _DEFAULT_VIA_RADIUS_MM
    # degenerate (barrel would exceed pad) → clamped to the pad radius
    assert _via_barrel_radius_mm(_Via(**base, size_mm=0.4, drill_mm=0.39)) == 0.2


def test_parse_captures_via_size_and_drill(tmp_path):
    pcb = tmp_path / "via.kicad_pcb"
    pcb.write_text(_VIA_BOARD)
    vias = _parse_pcb(pcb)["vias"]
    assert len(vias) == 1
    assert vias[0].size_mm == pytest.approx(0.8)
    assert vias[0].drill_mm == pytest.approx(0.4)


def test_parse_captures_zone_clearance(tmp_path):
    pcb = tmp_path / "via.kicad_pcb"
    pcb.write_text(_VIA_BOARD)
    zones = _parse_pcb(pcb)["zones"]
    assert len(zones) == 1
    assert zones[0].clearance_mm == pytest.approx(0.3)


def test_parse_solar_charger_via_geometry():
    """Empirical parse check against the real 4-layer board: every via's
    drill/size must match what the file literally says (extracted here with an
    independent regex), and none may fall back to the default radius."""
    if not SOLAR.exists():
        pytest.skip("solar_charger board not present")
    text = SOLAR.read_text()
    expected = re.findall(
        r"\(via\s*\(at [^)]+\)\s*\(size ([\d.]+)\)\s*\(drill ([\d.]+)\)", text)
    assert expected, "no vias found in solar_charger by regex — fixture changed?"
    vias = _parse_pcb(SOLAR)["vias"]
    assert len(vias) == len(expected)
    assert sorted((round(v.size_mm, 4), round(v.drill_mm, 4)) for v in vias) \
        == sorted((float(s), float(d)) for s, d in expected)
    assert all(v.size_mm > 0 and v.drill_mm > 0 for v in vias)
    # zone clearance is carried too (board writes 0.16)
    zones = _parse_pcb(SOLAR)["zones"]
    assert zones and all(z.clearance_mm > 0 for z in zones)


# --- anti-pad derivation (pure; runs in CI) ---------------------------------

_LAYER_Z = {"F.Cu": (1.5, 1.535), "B.Cu": (0.0, 0.035)}


def test_antipad_carved_through_foreign_pour_only():
    via = _Via(at=(5.0, 2.0), layers=_LAYERS_2, net_id=1, size_mm=0.8, drill_mm=0.4)
    outline = [(0, 0), (12, 0), (12, 5), (0, 5)]
    foreign = _Zone(net_id=2, layers=["B.Cu"], outline=outline, clearance_mm=0.3)
    same = _Zone(net_id=1, layers=["B.Cu"], outline=outline, clearance_mm=0.3)
    aps = _via_antipads(via, [foreign, same], _LAYER_Z)
    assert len(aps) == 1                      # foreign pour only
    ap = aps[0]
    assert ap["layer"] == "B.Cu"
    assert (ap["z_bot"], ap["z_top"]) == _LAYER_Z["B.Cu"]
    assert ap["radius_mm"] == pytest.approx(0.4 + 0.3)   # pad + zone clearance
    assert ap["default_clearance"] is False


def test_antipad_skips_via_outside_pour_and_defaults_clearance():
    outline = [(0, 0), (12, 0), (12, 5), (0, 5)]
    outside = _Via(at=(20.0, 20.0), layers=_LAYERS_2, net_id=1,
                   size_mm=0.8, drill_mm=0.4)
    zone_noclr = _Zone(net_id=2, layers=["B.Cu"], outline=outline)
    assert _via_antipads(outside, [zone_noclr], _LAYER_Z) == []
    inside = _Via(at=(5.0, 2.0), layers=_LAYERS_2, net_id=1,
                  size_mm=0.8, drill_mm=0.4)
    aps = _via_antipads(inside, [zone_noclr], _LAYER_Z)
    assert len(aps) == 1
    assert aps[0]["default_clearance"] is True
    assert aps[0]["radius_mm"] == pytest.approx(0.4 + _DEFAULT_ANTIPAD_CLEARANCE_MM)


# --- exporter draws the honest geometry (needs CSXCAD) ----------------------


@requires_openems
def test_export_models_via_at_pad_radius(tmp_path):
    from kicad_mcp.openems import export_to_csxcad
    pcb = tmp_path / "via.kicad_pcb"
    pcb.write_text(_VIA_BOARD)
    m = export_to_csxcad(pcb)
    assert m.summary["vias"] == 1
    assert m.summary["via_radii_mm"] == [0.4]        # size 0.8 → pad radius 0.4
    assert m.summary["via_barrel_radii_mm"] == [pytest.approx(0.2 + _VIA_PLATING_MM)]
    assert m.summary["via_pads"] == 2                # F.Cu + B.Cu annular rings
    assert m.summary["via_antipads"] == 1            # SIG via through the GND pour
    # real geometry present → no "default radius" warning
    assert not any("default" in w and "radius" in w for w in m.warnings)


@requires_openems
def test_export_csx_primitives_carry_real_via_radii(tmp_path):
    """The honest radii reach the actual CSX primitives — barrel + pads on the
    via's net metal (above the anti-pad priority), anti-pad on the dielectric
    (above the plane-metal priority)."""
    from CSXCAD import CSPrimitives

    from kicad_mcp.openems import export_to_csxcad
    from kicad_mcp.openems.export import _PRIO_ANTIPAD, _PRIO_METAL, _PRIO_VIA

    pcb = tmp_path / "via.kicad_pcb"
    pcb.write_text(_VIA_BOARD)
    m = export_to_csxcad(pcb)

    def cylinders(prop_name: str):
        for prop in m.csx.GetAllProperties():
            if prop.GetName() == prop_name:
                return [pr for pr in prop.GetAllPrimitives()
                        if isinstance(pr, CSPrimitives.CSPrimCylinder)]
        raise AssertionError(f"property {prop_name!r} not in CSX")

    sig = cylinders(m.net_metals["SIG"])
    radii = sorted(round(c.GetRadius(), 4) for c in sig)
    assert radii == [0.225, 0.4, 0.4]        # barrel + 2 pad disks
    assert all(c.GetPriority() == _PRIO_VIA for c in sig)
    anti = cylinders("substrate_0")
    assert [round(c.GetRadius(), 4) for c in anti] == [0.7]   # pad 0.4 + clr 0.3
    assert anti[0].GetPriority() == _PRIO_ANTIPAD
    assert _PRIO_METAL < _PRIO_ANTIPAD < _PRIO_VIA
    # anti-pad + pad edges feed the thirds-rule mesher
    assert any(abs(x - (11 - 0.7)) < 1e-9 for x in m.metal_edges_x)
    assert any(abs(y - (1 + 0.4)) < 1e-9 for y in m.metal_edges_y)


@requires_openems
def test_export_via_transition_fixture_geometry():
    """The 4-layer via-transition fixture: the SIG via gets an anti-pad through
    each GND plane it pierces; the GND stitching vias (same net) don't."""
    from kicad_mcp.openems import export_to_csxcad
    m = export_to_csxcad(VIA_TRANSITION)
    assert m.summary["vias"] == 5                    # 1 signal + 4 stitch
    assert m.summary["via_antipads"] == 2            # SIG through In1 + In2 only
    assert m.summary["via_barrel_radii_mm"] == [pytest.approx(0.15 + _VIA_PLATING_MM)]
    assert m.summary["via_radii_mm"] == [0.3]
    assert len(m.layer_z_mm) == 4


# --- full-wave: the honest via transition actually transmits (solver) -------


@pytest.mark.openems
@requires_openems
def test_via_transition_fdtd_transmits():
    """F.Cu → via → B.Cu transition through two GND planes (stitched). With the
    honest anti-pad the line transmits (measured S21 ≈ 0 dB mid-band, S11 ≤
    −27 dB); with the pre-SR-91 geometry (solid pad-radius cylinder, no anti-pad)
    the via was galvanically shorted to both planes — measured S11 ≈ 0 dB /
    S21 ≈ −67…−106 dB on this same fixture. Runs the engine (~60 s).

    NOTE the resolution: 10 GHz / λ50 is the validated operating point for
    these 0.2 mm-gap lumped ports — at 5 GHz / λ33 the port integration is
    under-resolved and returns garbage (S21 > 0 dB even on a plain line)."""
    from kicad_mcp.openems import simulate_ports

    ports = [
        {"at": [2.0, 5.0], "width_mm": 0.35, "axis": "y",
         "signal_layer": "F.Cu", "ref_layer": "In1.Cu"},
        {"at": [18.0, 5.0], "width_mm": 0.35, "axis": "y",
         "signal_layer": "B.Cu", "ref_layer": "In2.Cu"},
    ]
    r = simulate_ports(VIA_TRANSITION, ports, f_max_hz=10e9, lambda_frac=50,
                       n_freq=201, end_criteria=1e-4)
    assert r["ok"], f"simulate_ports failed: {r.get('error')}"
    assert_run_healthy(r)                       # #257: grade the run first
    freq = r["freq_hz"]
    s21 = dict(zip(freq, r["s_db"]["S21"]))
    s11 = dict(zip(freq, r["s_db"]["S11"]))
    mid = [f for f in freq if 1e9 <= f <= 4e9]
    assert mid
    s21_mid = [s21[f] for f in mid]
    s11_mid = [s11[f] for f in mid]
    # transmits: an isolated (not shorted) via passes the signal.
    # (a shorted via measures ≈ −70 dB here; generous margin for mesh drift)
    assert max(s21_mid) > -3.0, f"S21 mid-band too low: {max(s21_mid):.1f} dB"
    # and reflection is low — a short would pin S11 at 0 dB
    assert max(s11_mid) < -10.0, f"S11 too high: {max(s11_mid):.1f} dB"
