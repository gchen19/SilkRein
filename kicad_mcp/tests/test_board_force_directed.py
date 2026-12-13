"""Phase 15 idea C: force-directed global placement.

Fast (no-routing) tests for the global placer: it produces a legal,
deterministic, lower-wirelength floorplan, and stays default-off byte-identical
(``global_place=False`` reproduces the cascade exactly). The oracle comparison
(does it route cleaner/shorter than the cascade?) is the slow ``freerouting``
matter handled by the scratch harness + the Phase 15 slice-3 design note.
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board
from kicad_mcp.authoring.pcb.board_score import board_hpwl


def _spec():
    # connector + two ICs each with a decoupler + a couple of passives + a
    # cross-cluster signal — enough connectivity for springs to do something.
    return parse_spec({
        "parts": [
            {"ref": "J1", "value": "PWR", "footprint": "0805", "role": "connector"},
            {"ref": "U1", "value": "U1", "footprint": "SOIC-8", "subsystem": "a"},
            {"ref": "C1", "value": "100n", "footprint": "0402", "subsystem": "a", "decouples": "U1.8"},
            {"ref": "R1", "value": "1k", "footprint": "0603", "subsystem": "a"},
            {"ref": "U2", "value": "U2", "footprint": "SOIC-8", "subsystem": "b"},
            {"ref": "C2", "value": "100n", "footprint": "0402", "subsystem": "b", "decouples": "U2.8"},
            {"ref": "R2", "value": "1k", "footprint": "0603", "subsystem": "b"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["J1", "1"], ["U1", "1"], ["U2", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"], ["U2", "5"], ["C2", "2"]]},
            {"name": "VDD1", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "VDD2", "nodes": [["U2", "8"], ["C2", "1"]]},
            {"name": "SIG", "direction": "out", "driver": "U1/3", "nodes": [["U1", "3"], ["U2", "2"]]},
            {"name": "O1", "nodes": [["U1", "4"], ["R1", "1"]]},
            {"name": "O2", "nodes": [["U2", "4"], ["R2", "1"]]},
        ],
        "board": {"layers": 2, "fab_profile": "generic_2layer"},
    })


def test_global_place_default_off_is_cascade():
    """global_place defaults False ⇒ place_board reproduces the cascade exactly."""
    spec = _spec()
    a = place_board(spec, config=BoardPlacerConfig())
    b = place_board(spec, config=BoardPlacerConfig(global_place=False))
    assert a.positions == b.positions
    assert a.rotations == b.rotations


def test_global_place_is_deterministic():
    spec = _spec()
    a = place_board(spec, config=BoardPlacerConfig(global_place=True))
    b = place_board(spec, config=BoardPlacerConfig(global_place=True))
    assert a.positions == b.positions


def test_global_place_is_legal():
    """Force-directed + legalize ⇒ no courtyard overlaps, all parts on-board."""
    spec = _spec()
    pl = place_board(spec, config=BoardPlacerConfig(global_place=True))
    assert len(pl.score.courtyard_overlaps) == 0
    assert len(pl.score.off_board_parts) == 0
    assert pl.report["global_place"]["enabled"] is True
    assert pl.report["global_place"]["iters"] >= 1


def test_global_place_lowers_wirelength():
    """The global spring optimisation finds a shorter-wirelength layout than the
    constructive cascade (the whole point of idea C)."""
    spec = _spec()
    casc = place_board(spec, config=BoardPlacerConfig())
    glob = place_board(spec, config=BoardPlacerConfig(global_place=True))
    hp_c = board_hpwl(spec.parts, casc.positions, casc.rotations, spec.nets)
    hp_g = board_hpwl(spec.parts, glob.positions, glob.rotations, spec.nets)
    assert hp_g < hp_c


def test_fd_adaptive_default_off_is_slice3_global():
    """fd_adaptive defaults False ⇒ global_place reproduces the slice-3 fixed-band
    layout exactly (the escalation is opt-in)."""
    spec = _spec()
    a = place_board(spec, config=BoardPlacerConfig(global_place=True))
    b = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=False))
    assert a.positions == b.positions
    assert "adaptive" not in a.report["global_place"]


def test_fd_adaptive_is_legal_and_deterministic():
    """The adaptive global placer always returns a legal (0 courtyard-overlap)
    board, reports its chosen clearance + escalation schedule, and is
    deterministic."""
    spec = _spec()
    a = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=True))
    b = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=True))
    assert a.positions == b.positions
    assert len(a.score.courtyard_overlaps) == 0
    ad = a.report["global_place"]["adaptive"]
    assert ad["overlaps"] == 0
    assert ad["clearance_mm"] >= BoardPlacerConfig().fd_clearance_mm
    assert ad["schedule"] and ad["schedule"][0][0] == BoardPlacerConfig().fd_clearance_mm


def test_fd_adaptive_unescalated_when_already_clear():
    """A board that already legalizes cleanly at the default band is returned
    *unescalated* — byte-identical to the fixed-band global place (so the
    slice-3 small-board wins are preserved; the escalation only fires when the
    default band leaves residual overlaps, i.e. a crowded large board)."""
    spec = _spec()
    fixed = place_board(spec, config=BoardPlacerConfig(global_place=True))
    adaptive = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=True))
    # _spec() is small and clears at the default band ⇒ no escalation.
    assert adaptive.report["global_place"]["adaptive"]["clearance_mm"] == \
        BoardPlacerConfig().fd_clearance_mm
    assert adaptive.positions == fixed.positions


def test_margin_bands_escalated_only_byte_identical_on_small_board():
    """5c: ``fd_adaptive_margin_bands`` is escalated-only — a board that clears at
    the default band gets NO extra margin, so a small board is byte-identical
    regardless of the value (the small-board win is preserved)."""
    spec = _spec()  # clears at the default band (test_fd_adaptive_unescalated_*)
    base = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=True))
    for n in (1, 2, 3):
        pl = place_board(spec, config=BoardPlacerConfig(
            global_place=True, fd_adaptive=True, fd_adaptive_margin_bands=n))
        assert pl.positions == base.positions
        assert pl.rotations == base.rotations
        # report records that no margin band was applied (escalated-only)
        assert pl.report["global_place"]["adaptive"]["margin_bands"] == 0


def test_global_place_with_routability_refine_clears_most_deficit():
    """FD over-compacts (springs win); the routability refine recovers clearance
    so the composed result keeps low wirelength without leaving pads crowded."""
    from kicad_mcp.authoring.pcb import routability as rb
    spec = _spec()
    glob = place_board(spec, config=BoardPlacerConfig(global_place=True))
    composed = place_board(spec, config=BoardPlacerConfig(
        global_place=True, refine=True, refine_objective="routability"))
    ed_g = rb.escape_deficit(spec.parts, glob.positions, glob.rotations, spec.nets, target_mm=2.0)
    ed_c = rb.escape_deficit(spec.parts, composed.positions, composed.rotations, spec.nets, target_mm=2.0)
    assert ed_c <= ed_g  # refine never worsens clearance
