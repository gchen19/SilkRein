"""Phase 14d, Thread B — controlled-impedance auto-stackup.

When a ``BoardSpec`` sets ``controlled_impedance=True`` + ``impedance_targets`` and
``impedance_solve="height"`` (the default until #831; ``_ci_board`` states it),
the emitter back-solves the dielectric heights so each named net hits its target
Z0 — the thing only hand-authored boards could do before. The oracle is the
repo's real-emit-real-measure discipline, board-side:

    build the board → ``impedance.parse_stackup`` → ``layer_geometry`` →
    ``microstrip_z0`` / ``stripline_z0`` with the target's routed width →
    assert it lands within tolerance of the requested Z0.

Plus the structural invariants: total board thickness is preserved, the shared
profile defaults are never mutated, CI-off output is byte-identical, and a
target that forces an out-of-range height / a conflict is flagged not silently
mis-emitted.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.impedance import (
    layer_geometry, line_z0_for, microstrip_z0, parse_stackup, solve_height_for_z0,
    stripline_z0,
)
from kicad_mcp.authoring import build_pcb, build_project
from kicad_mcp.authoring.board_spec import (
    BoardSpec, FAB_PROFILES, resolve_stackup, solve_impedance_stackup,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# A two-part link with a high-speed net (HS_CLK) + ground; the net we control.
LINK = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "J1", "value": "USB", "footprint": "0603", "at_mm": [110, 50]},
    ],
    "nets": [
        {"name": "HS_CLK", "nodes": [["U1", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
    ],
}


def _ci_board(targets: list[dict], **kw) -> dict:
    board = {"layers": 4, "fab_profile": "jlcpcb_4layer",
             "controlled_impedance": True, "impedance_solve": "height",
             "impedance_targets": targets, **kw}
    return {**LINK, "board": board}


def _measure_z0(pcb: Path, layer: str, width_mm: float) -> float:
    """Read the emitted stackup back and compute the trace's Z0 — the same
    closed-form path ``analyze_impedance`` uses, minus the routed-track read."""
    geo = layer_geometry(parse_stackup(pcb), layer)
    assert geo is not None, f"no geometry for {layer}"
    if geo["kind"] == "microstrip":
        # SR-3120: the line's impedance — under the mask a jlcpcb_4layer board
        # declares (JLCPCB's), which is what the height solve targets.
        return line_z0_for(geo, width_mm)
    return stripline_z0(width_mm, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])


# --- solve_height_for_z0 unit cover ----------------------------------------

def test_solve_height_round_trips_microstrip():
    h = solve_height_for_z0(50.0, 0.2, 0.035, 4.5, kind="microstrip")
    assert abs(microstrip_z0(0.2, h, 0.035, 4.5) - 50.0) < 0.05


def test_solve_height_round_trips_stripline():
    b = solve_height_for_z0(50.0, 0.2, 0.035, 4.5, kind="stripline")
    assert abs(stripline_z0(0.2, b, 0.035, 4.5) - 50.0) < 0.05


def test_solve_height_monotonic_in_target():
    """A higher target impedance needs more dielectric separation."""
    lo = solve_height_for_z0(40.0, 0.2, 0.035, 4.5)
    hi = solve_height_for_z0(60.0, 0.2, 0.035, 4.5)
    assert hi > lo


# --- the oracle: emitted board hits the target Z0 --------------------------

def test_microstrip_target_hits_z0_in_emitted_board(tmp_path: Path):
    pcb = tmp_path / "ci.kicad_pcb"
    build_pcb(_ci_board([{"net": "HS_CLK", "z0": 50, "kind": "microstrip",
                          "width_mm": 0.2}]), pcb)
    z0 = _measure_z0(pcb, "F.Cu", 0.2)
    assert abs(z0 - 50.0) / 50.0 <= 0.05, z0


@pytest.mark.parametrize("target_z0", [45.0, 50.0, 60.0, 75.0])
def test_microstrip_various_targets(tmp_path: Path, target_z0: float):
    pcb = tmp_path / f"ci{target_z0:.0f}.kicad_pcb"
    build_pcb(_ci_board([{"net": "HS_CLK", "z0": target_z0, "width_mm": 0.2}]), pcb)
    z0 = _measure_z0(pcb, "F.Cu", 0.2)
    assert abs(z0 - target_z0) / target_z0 <= 0.05, (target_z0, z0)


def test_stripline_target_hits_z0_in_emitted_board(tmp_path: Path):
    pcb = tmp_path / "strip.kicad_pcb"
    build_pcb(_ci_board([{"net": "DDR", "z0": 50, "layer": "In1.Cu",
                          "width_mm": 0.15}]), pcb)
    z0 = _measure_z0(pcb, "In1.Cu", 0.15)
    assert abs(z0 - 50.0) / 50.0 <= 0.05, z0


def test_default_width_from_design_rules(tmp_path: Path):
    """A target with no width_mm uses the resolved Default-class track width."""
    pcb = tmp_path / "dw.kicad_pcb"
    res = build_pcb(_ci_board([{"net": "HS_CLK", "z0": 50}]), pcb)
    tgt = res["controlled_impedance"]["targets"][0]
    assert tgt["width_mm"] == pytest.approx(0.20)  # jlcpcb default track
    assert abs(_measure_z0(pcb, "F.Cu", 0.20) - 50.0) / 50.0 <= 0.05


# --- report surfaced on the build result -----------------------------------

def test_build_result_carries_ci_report(tmp_path: Path):
    res = build_pcb(_ci_board([{"net": "HS_CLK", "z0": 50, "width_mm": 0.2}]),
                    tmp_path / "r.kicad_pcb")
    ci = res["controlled_impedance"]
    assert "stackup" not in ci  # StackupLayer objects stripped for JSON
    tgt = ci["targets"][0]
    assert tgt["net"] == "HS_CLK" and tgt["ok"] is True
    assert tgt["achieved_z0_ohm"] == pytest.approx(50.0, abs=0.5)
    assert ci["warnings"] == []


# --- structural invariants -------------------------------------------------

def test_total_thickness_preserved(tmp_path: Path):
    res = build_pcb(_ci_board([{"net": "HS_CLK", "z0": 75, "width_mm": 0.2}]),
                    tmp_path / "thk.kicad_pcb")
    ci = res["controlled_impedance"]
    assert ci["thickness_mm"] == pytest.approx(ci["base_thickness_mm"], abs=1e-6)


def test_profile_default_not_mutated():
    """Solving must copy the stackup, never edit the shared profile default."""
    before = FAB_PROFILES["jlcpcb_4layer"].default_stackups[4][1].thickness_mm
    solve_impedance_stackup(BoardSpec(
        layers=4, fab_profile="jlcpcb_4layer", controlled_impedance=True,
        impedance_solve="height", impedance_targets=[{"net": "X", "z0": 50, "width_mm": 0.2}]))
    after = FAB_PROFILES["jlcpcb_4layer"].default_stackups[4][1].thickness_mm
    # SR-2553: the shared default is the published JLC04161H-3313 prepreg
    # (0.0994 mm), where the generic table had 0.1.
    assert before == after == 0.0994


def test_ci_off_is_base_stackup():
    """controlled_impedance False ⇒ resolve_stackup returns the base stackup."""
    base = BoardSpec(layers=4, fab_profile="jlcpcb_4layer")
    off = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                    impedance_targets=[{"net": "HS_CLK", "z0": 50}])  # CI flag off
    assert [(l.name, l.thickness_mm) for l in resolve_stackup(off)] == \
           [(l.name, l.thickness_mm) for l in resolve_stackup(base)]


def test_empty_targets_is_base_stackup():
    """CI on but no targets ⇒ no-op, base stackup unchanged."""
    base = BoardSpec(layers=4, fab_profile="jlcpcb_4layer")
    on = BoardSpec(layers=4, fab_profile="jlcpcb_4layer",
                   controlled_impedance=True, impedance_targets=[])
    assert [(l.name, l.thickness_mm) for l in resolve_stackup(on)] == \
           [(l.name, l.thickness_mm) for l in resolve_stackup(base)]


def test_ci_off_bytes_identical(tmp_path: Path):
    """A 4-layer board emits byte-for-byte the same with the CI fields absent
    vs. present-but-disabled."""
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb({**LINK, "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"}}, a)
    build_pcb({**LINK, "board": {"layers": 4, "fab_profile": "jlcpcb_4layer",
                                 "controlled_impedance": False,
                                 "impedance_targets": [{"net": "HS_CLK", "z0": 50}]}}, b)
    assert a.read_bytes() == b.read_bytes()


# --- warnings: conflicts + out-of-range ------------------------------------

def test_conflict_first_writer_wins(tmp_path: Path):
    """Two targets on the same layer that demand different heights: the first
    is applied, the second flagged."""
    res = build_pcb(_ci_board([
        {"net": "A", "z0": 50, "width_mm": 0.2},
        {"net": "B", "z0": 90, "width_mm": 0.2},
    ]), tmp_path / "conf.kicad_pcb")
    ci = res["controlled_impedance"]
    by_net = {t["net"]: t for t in ci["targets"]}
    assert by_net["A"]["applied"] is True and by_net["A"]["ok"] is True
    assert by_net["B"]["applied"] is False
    assert any("already set by net 'A'" in w for w in ci["warnings"])


def test_out_of_range_height_warns(tmp_path: Path):
    """A too-low target on a thin trace forces a sub-30µm dielectric the fab
    can't laminate; it is still emitted but flagged."""
    res = build_pcb(_ci_board([{"net": "Z", "z0": 12, "width_mm": 0.1}]),
                    tmp_path / "oor.kicad_pcb")
    ci = res["controlled_impedance"]
    assert any("manufacturable range" in w for w in ci["warnings"])


# --- end-to-end: the emitted CI board is still DRC-clean -------------------

@pytest.mark.parametrize(("solve", "width"), [("height", 0.2), ("width", 0.155)])
def test_ci_board_drc_clean(cli: KiCadCli, tmp_path: Path, solve: str, width: float):
    """The solved stackup keeps the board structurally valid — kicad-cli DRC
    sees no invalid layer / outline / stackup."""
    build_project(_ci_board([{"net": "HS_CLK", "z0": 50, "width_mm": 0.2}],
                            impedance_solve=solve), tmp_path, project_name="cidrc")
    pcb = tmp_path / "cidrc.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    for bad in ("invalid_outline", "invalid_layer", "malformed_courtyard"):
        assert bad not in types, f"{bad} present: {sorted(types)}"
    # The emitted stackup still round-trips the solver.
    assert abs(_measure_z0(pcb, "F.Cu", width) - 50.0) / 50.0 <= 0.05
