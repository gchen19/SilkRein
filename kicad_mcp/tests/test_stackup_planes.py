"""SR-92 sessions 2-3 — plane-assignment policy, target-thickness solver,
per-layer copper weight.

Same three-tier discipline as ``test_nlayer_stackup.py`` (PR SR-133):

* **Regression canary** — 2/4/6-layer plane assignments are restated
  literally (the pre-SR-92 hardcoded behavior) and the pour output for those
  counts is pinned; default resolution takes the no-copy fast path so
  no-knob boards stay byte-identical.
* **Structural** — the N≥8 GND-adjacency policy satisfies its invariants
  (every signal layer adjacent to a GND plane, deterministic, symmetric
  outer pair); the thickness solver hits its target symmetrically, floors
  at 0.05 mm, and reports the feasible minimum when infeasible; copper
  weights resolve per-layer with board-level outer/inner defaults.
* **Empirical** — kicad-cli DRCs an 8-layer policy-poured board and an
  8-layer 2 oz/0.5 oz board clean; emitted stackups round-trip through
  ``impedance.parse_stackup`` with totals matching the target.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis import impedance
from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    FAB_PROFILES,
    StackupLayer,
    _base_stackup,
    assign_planes,
    copper_layer_names,
    parse_board_spec,
    resolve_stackup,
    solve_target_thickness,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.cli import KiCadCli

requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed",
)


def _spec(layers, board_extra=None, size=(40.0, 30.0)):
    board = {"layers": layers, "size_mm": list(size)}
    if board_extra:
        board.update(board_extra)
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100nF", "footprint": "0402"},
            {"ref": "C2", "value": "10uF", "footprint": "0805"},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["C2", "2"]]},
            {"name": "SIG", "nodes": [["U1", "1"], ["U1", "4"]]},
        ],
        "board": board,
    }


def _zone_layers(text: str) -> list[tuple[str, str]]:
    import re
    return re.findall(
        r'\(zone\s+\(net \d+\)\s+\(net_name "([^"]+)"\)\s+\(layer "([^"]+)"\)',
        text)


# --- plane-assignment policy: legacy canary ---------------------------------


def test_legacy_assignments_restated_literally():
    """The pre-SR-92 hardcoded assignment, restated as an independent copy."""
    a2 = assign_planes(2, want_power=True)
    assert a2.gnd_layers == ("B.Cu",)
    assert a2.power_layers == ()          # no inner layer to put power on
    assert a2.policy == "legacy"
    for n in (4, 6):
        a = assign_planes(n)
        assert a.gnd_layers == ("In1.Cu",)
        assert a.power_layers == ()
        assert a.policy == "legacy"
        ap = assign_planes(n, want_power=True)
        assert ap.gnd_layers == ("In1.Cu",)
        assert ap.power_layers == ("In2.Cu",)


def test_legacy_pour_output_pinned(tmp_path: Path):
    """4-/6-layer pour zones are exactly the pre-SR-92 set (byte-identity was
    additionally verified out-of-band against origin/main emissions)."""
    for n in (4, 6):
        out = tmp_path / f"l{n}.kicad_pcb"
        build_pcb(parse_spec(_spec(n)), out, generate_pours=True,
                  pour_power_planes=True)
        assert _zone_layers(out.read_text()) == \
            [("GND", "In1.Cu"), ("+3V3", "In2.Cu")], n
    out2 = tmp_path / "l2.kicad_pcb"
    build_pcb(parse_spec(_spec(2)), out2, generate_pours=True,
              pour_power_planes=True)
    assert _zone_layers(out2.read_text()) == [("GND", "B.Cu")]


def test_assign_planes_rejects_odd_counts():
    with pytest.raises(ValueError):
        assign_planes(5)


# --- plane-assignment policy: N>=8 ------------------------------------------


def test_8layer_assignment_pinned():
    a = assign_planes(8, want_power=True)
    assert a.policy == "gnd_adjacency"
    assert a.gnd_layers == ("In1.Cu", "In4.Cu", "In6.Cu")
    assert a.power_layers == ("In2.Cu",)
    assert a.signal_layers == ("F.Cu", "In3.Cu", "In5.Cu", "B.Cu")


def test_12layer_assignment_pinned():
    a = assign_planes(12)
    assert a.gnd_layers == ("In1.Cu", "In4.Cu", "In7.Cu", "In10.Cu")
    assert a.power_layers == ()
    ap = assign_planes(12, want_power=True)
    assert ap.power_layers == ("In2.Cu",)
    assert ap.gnd_layers == ("In1.Cu", "In4.Cu", "In7.Cu", "In10.Cu")


@pytest.mark.parametrize("want_power", [False, True])
@pytest.mark.parametrize("n", list(range(8, 34, 2)))
def test_gnd_adjacency_invariant(n, want_power):
    """Every signal layer has an adjacent GND plane; the outer inner pair is
    symmetric; power (when requested) pairs with the In1 GND plane; and the
    assignment is deterministic."""
    a = assign_planes(n, want_power=want_power)
    names = copper_layer_names(n)
    gnd = set(a.gnd_layers)
    assert "In1.Cu" in gnd and f"In{n - 2}.Cu" in gnd    # symmetric outer pair
    for s in a.signal_layers:
        i = names.index(s)
        neighbours = {names[j] for j in (i - 1, i + 1) if 0 <= j < len(names)}
        assert neighbours & gnd, (n, want_power, s)
    if want_power:
        assert a.power_layers == ("In2.Cu",)             # GND-paired power slot
    assert a == assign_planes(n, want_power=want_power)  # deterministic
    # Partition: every copper layer has exactly one role.
    assert sorted(list(a.gnd_layers) + list(a.power_layers)
                  + list(a.signal_layers)) == sorted(names)


def test_8layer_pours_follow_policy(tmp_path: Path):
    out = tmp_path / "l8.kicad_pcb"
    res = build_pcb(parse_spec(_spec(8)), out, generate_pours=True,
                    pour_power_planes=True)
    zones = _zone_layers(out.read_text())
    assert zones == [("GND", "In1.Cu"), ("GND", "In4.Cu"), ("GND", "In6.Cu"),
                     ("+3V3", "In2.Cu")]
    # The derived assignment is exposed on the compile result.
    pa = res["plane_assignment"]
    assert pa["policy"] == "gnd_adjacency"
    assert pa["gnd_layers"] == ["In1.Cu", "In4.Cu", "In6.Cu"]
    assert pa["power_layers"] == ["In2.Cu"]


def test_plane_assignment_exposed_for_legacy_counts(tmp_path: Path):
    out = tmp_path / "l4.kicad_pcb"
    res = build_pcb(parse_spec(_spec(4)), out)
    pa = res["plane_assignment"]
    assert pa["policy"] == "legacy"
    assert pa["gnd_layers"] == ["In1.Cu"]
    assert pa["power_layers"] == []      # pour_power_planes not requested
    assert res["board_thickness_mm"] == pytest.approx(1.58, abs=0.01)


def test_stitching_still_pours_all_layers_minus_power(tmp_path: Path):
    out = tmp_path / "l8s.kicad_pcb"
    build_pcb(parse_spec(_spec(8)), out, generate_stitching=True,
              pour_power_planes=True)
    zones = _zone_layers(out.read_text())
    gnd_layers = [ly for net, ly in zones if net == "GND"]
    assert gnd_layers == [ly for ly in copper_layer_names(8) if ly != "In2.Cu"]
    assert ("+3V3", "In2.Cu") in zones


# --- target-thickness solver -------------------------------------------------


def test_target_thickness_8layer_1p6():
    stack = resolve_stackup(BoardSpec(layers=8, target_thickness_mm=1.6))
    assert sum(l.thickness_mm for l in stack) == pytest.approx(1.6, abs=1e-4)
    d = [l.thickness_mm for l in stack if l.kind == "dielectric"]
    assert d == d[::-1]                                   # symmetric
    assert all(t >= 0.05 - 1e-9 for t in d)               # core floor


def test_target_thickness_12layer_2p0():
    stack = resolve_stackup(BoardSpec(layers=12, target_thickness_mm=2.0))
    assert sum(l.thickness_mm for l in stack) == pytest.approx(2.0, abs=1e-4)
    d = [l.thickness_mm for l in stack if l.kind == "dielectric"]
    assert d == d[::-1]


def test_target_thickness_scales_hand_stack():
    """The 2/4/6 hand stacks accept a target too (proportional scaling)."""
    stack = resolve_stackup(BoardSpec(layers=4, target_thickness_mm=1.2))
    assert sum(l.thickness_mm for l in stack) == pytest.approx(1.2, abs=1e-4)
    d = [l.thickness_mm for l in stack if l.kind == "dielectric"]
    assert d[0] == d[-1]                                  # prepregs stay equal
    # ... and the profile's shared default stack was NOT mutated.
    hand = FAB_PROFILES["generic_2layer"].default_stackups[4]
    assert [l.thickness_mm for l in hand if l.kind == "dielectric"] == \
        [0.1, 1.24, 0.1]


def test_target_thickness_infeasible_reports_feasible_min():
    with pytest.raises(ValueError, match=r"feasible minimum is 2\.6700 mm"):
        resolve_stackup(BoardSpec(layers=32, target_thickness_mm=1.0))
    # ... and the same failure surfaces at parse time.
    with pytest.raises(ValueError, match="feasible minimum"):
        parse_board_spec({"layers": 32, "target_thickness_mm": 1.0},
                         validate_fab=False)


def test_target_thickness_respects_floor_when_squeezed():
    """A tight-but-feasible target pins dielectrics at the floor instead of
    crushing them below it."""
    stack = solve_target_thickness(
        _base_stackup(BoardSpec(layers=8)), 0.63)
    d = [l.thickness_mm for l in stack if l.kind == "dielectric"]
    assert all(t >= 0.05 - 1e-9 for t in d)
    assert sum(l.thickness_mm for l in stack) == pytest.approx(0.63, abs=1e-4)


def test_target_thickness_parse_rejects_nonpositive():
    with pytest.raises(ValueError, match="target_thickness_mm"):
        parse_board_spec({"layers": 4, "target_thickness_mm": 0},
                         validate_fab=False)


# --- per-layer copper weight --------------------------------------------------


def test_board_level_outer_inner_weights():
    stack = resolve_stackup(BoardSpec(layers=8, copper_weight_oz=2.0,
                                      inner_copper_weight_oz=0.5))
    th = {l.name: l.thickness_mm for l in stack if l.kind == "copper"}
    assert th["F.Cu"] == th["B.Cu"] == pytest.approx(0.07)
    for i in range(1, 7):
        assert th[f"In{i}.Cu"] == pytest.approx(0.0175), i


def test_layer_weight_overrides_board_weight():
    layers = [
        StackupLayer(name="F.Cu", kind="copper", thickness_mm=0.035,
                     copper_weight_oz=3.0),
        StackupLayer(name="dielectric 1", kind="dielectric", thickness_mm=1.53,
                     material="FR4", epsilon_r=4.5),
        StackupLayer(name="B.Cu", kind="copper", thickness_mm=0.035),
    ]
    stack = resolve_stackup(BoardSpec(layers=2, stackup=layers,
                                      copper_weight_oz=1.0))
    th = {l.name: l.thickness_mm for l in stack if l.kind == "copper"}
    assert th["F.Cu"] == pytest.approx(0.105)   # layer weight wins
    assert th["B.Cu"] == pytest.approx(0.035)   # board weight (1 oz)


def test_no_weight_knobs_is_the_fast_path():
    """Back-compat: with no knobs set, resolution returns the *same* shared
    default stack object — the strongest no-behavior-change guarantee."""
    b = BoardSpec(layers=4)
    assert _base_stackup(b) is FAB_PROFILES["generic_2layer"].default_stackups[4]


def test_parse_stackup_layer_weight():
    b = parse_board_spec({
        "layers": 2,
        "stackup": [
            {"name": "F.Cu", "kind": "copper", "copper_weight_oz": 2},
            {"name": "dielectric 1", "kind": "dielectric",
             "thickness_mm": 1.46, "epsilon_r": 4.5, "material": "FR4"},
            {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035},
        ],
    }, validate_fab=False)
    assert b.stackup[0].copper_weight_oz == 2.0
    assert b.stackup[0].thickness_mm == pytest.approx(0.07)  # derived
    with pytest.raises(ValueError, match="copper_weight_oz"):
        parse_board_spec({"layers": 2, "copper_weight_oz": -1},
                         validate_fab=False)
    with pytest.raises(ValueError, match="only applies to copper"):
        parse_board_spec({"layers": 2, "stackup": [
            {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 1.0,
             "epsilon_r": 4.5, "copper_weight_oz": 1},
        ]}, validate_fab=False)


def test_weights_and_target_compose():
    """2 oz copper shrinks the dielectric budget; the target still lands."""
    stack = resolve_stackup(BoardSpec(layers=8, target_thickness_mm=1.6,
                                      copper_weight_oz=2.0,
                                      inner_copper_weight_oz=0.5))
    assert sum(l.thickness_mm for l in stack) == pytest.approx(1.6, abs=1e-4)
    th = {l.name: l.thickness_mm for l in stack if l.kind == "copper"}
    assert th["F.Cu"] == pytest.approx(0.07)
    assert th["In3.Cu"] == pytest.approx(0.0175)


# --- empirical: round-trip + real-KiCad DRC ----------------------------------


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def test_emitted_target_thickness_round_trips_parse_stackup(tmp_path: Path):
    for layers, target in ((8, 1.6), (12, 2.0)):
        out = tmp_path / f"t{layers}.kicad_pcb"
        build_pcb(parse_spec(_spec(
            layers, {"target_thickness_mm": target})), out)
        stack = impedance.parse_stackup(out)
        copper = [l for l in stack if l.kind == "copper"]
        assert [l.name for l in copper] == copper_layer_names(layers)
        total = sum(l.thickness_mm for l in stack)
        assert total == pytest.approx(target, abs=1e-3), layers
        assert f"(thickness {target:g})" in out.read_text()


def test_emitted_copper_weights_round_trip(tmp_path: Path):
    out = tmp_path / "w8.kicad_pcb"
    build_pcb(parse_spec(_spec(
        8, {"copper_weight_oz": 2, "inner_copper_weight_oz": 0.5})), out)
    stack = impedance.parse_stackup(out)
    th = {l.name: l.thickness_mm for l in stack if l.kind == "copper"}
    assert th["F.Cu"] == th["B.Cu"] == pytest.approx(0.07)
    assert th["In1.Cu"] == pytest.approx(0.0175)


@requires_kicad_cli
@pytest.mark.parametrize("layers", [8, 12])
def test_policy_pours_drc_clean(cli, tmp_path: Path, layers):
    """kicad-cli accepts an 8-/12-layer board with the policy's GND planes +
    power plane (no invalid_layer / malformed-zone errors)."""
    out = tmp_path / f"p{layers}.kicad_pcb"
    build_pcb(parse_spec(_spec(layers)), out, generate_pours=True,
              pour_power_planes=True)
    res = cli.drc(out, report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    assert "invalid_layer" not in types, sorted(types)


@requires_kicad_cli
def test_8layer_heavy_copper_drc_clean(cli, tmp_path: Path):
    """DRC runs clean on an emitted 8-layer with 2 oz outer / 0.5 oz inner
    (the SR-92 session-3 gate)."""
    out = tmp_path / "w8.kicad_pcb"
    build_pcb(parse_spec(_spec(
        8, {"copper_weight_oz": 2, "inner_copper_weight_oz": 0.5,
            "target_thickness_mm": 1.6})), out)
    res = cli.drc(out, report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert res.returncode == 0, res.stderr
    # Raw build_pcb (no .kicad_pro rule_severities), so the cosmetic
    # lib_footprint_issues warning fires — errors are the gate.
    errors = [v for v in (res.report.get("violations", []) or [])
              if v.get("severity") == "error"]
    assert errors == [], errors
