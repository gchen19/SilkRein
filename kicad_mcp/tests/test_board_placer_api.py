"""Phase 15 slice 5a: the placement-strategy seam through the public API.

The validated placer knobs (force-directed global placement + self-tuning
adaptive clearance) are reachable from ``build_pcb`` / ``build_project`` via a
``placer`` config (or the ``placement`` strategy name on the MCP tools). These
tests pin:

* the ``placer_config`` factory mapping (nothing → None, the build picks;
  ``"cascade"`` → ``CASCADE``; ``"global"`` → the adaptive global config; bad
  name raises),
* ``build_pcb(place_board=True)`` is byte-identical with ``placer=None`` and
  with the explicit ``"cascade"`` config (the integration is default-safe), and
* ``build_pcb(place_board=True, placer="global")`` emits the *adaptive global
  floorplan* — proven by equivalence to an externally-placed-then-emitted board
  and by differing from the cascade.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig, place_board, placer_config,
)
from kicad_mcp.authoring.pcb.placer_types import CASCADE


def _spec():
    # Same 7-part fixture as test_board_force_directed: connector + two ICs each
    # with a decoupler + a passive + a cross-cluster signal — enough for the
    # springs to move parts away from the cascade.
    return {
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
    }


# --- the factory ----------------------------------------------------------

def test_placer_config_tells_the_default_from_the_cascade():
    """``None`` is "nobody chose": the build picks (#162). The cascade by name is the cascade
    with its own defaults, known by identity."""
    assert placer_config() is None and placer_config("auto") is None
    assert placer_config("cascade") is CASCADE == BoardPlacerConfig()


def test_placer_config_cascade_refine_is_config():
    cfg = placer_config("cascade", refine=True)
    assert cfg is not None
    assert cfg.global_place is False and cfg.fd_adaptive is False
    assert cfg.refine is True


def test_placer_config_global_is_adaptive():
    cfg = placer_config("global")
    assert cfg.global_place is True
    assert cfg.fd_adaptive is True
    assert cfg.fd_adaptive_margin_bands == 1  # slice-5c: +1 escalated-only band
    assert cfg.refine is False  # not paired with refine by default (slice-4 P2)


def test_placer_config_global_byte_identical_small_board():
    """5c margin is escalated-only, so on a small board (clears at the default
    band) the "global" strategy == the bare slice-4 P2 adaptive global place."""
    spec = parse_spec(_spec())
    bare = place_board(spec, config=BoardPlacerConfig(global_place=True, fd_adaptive=True))
    strat = place_board(spec, config=placer_config("global"))
    assert strat.positions == bare.positions
    assert strat.rotations == bare.rotations


def test_placer_config_objective_passthrough():
    cfg = placer_config("global", refine=True, refine_objective="routability")
    assert cfg.refine is True and cfg.refine_objective == "routability"


def test_placer_config_rejects_unknown_strategy():
    with pytest.raises(ValueError):
        placer_config("force-directed")


# --- build_pcb integration ------------------------------------------------

def test_build_pcb_place_board_default_byte_identical(tmp_path):
    """place_board=True with no placer == placer=None == explicit cascade."""
    spec = _spec()
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    c = tmp_path / "c.kicad_pcb"
    build_pcb(spec, a, place_board=True)
    build_pcb(spec, b, place_board=True, placer=None)
    build_pcb(spec, c, place_board=True, placer=placer_config("cascade"))
    assert a.read_bytes() == b.read_bytes() == c.read_bytes()


def test_build_pcb_global_emits_adaptive_floorplan(tmp_path):
    """build_pcb(placer="global") emits exactly the adaptive global placement.

    Proven by equivalence: emitting through build_pcb's internal global path is
    byte-identical to placing externally (place_board + apply_to) then emitting
    the already-placed circuit — i.e. build_pcb really runs the global placer.
    """
    spec = _spec()
    cfg = placer_config("global")

    internal = tmp_path / "internal.kicad_pcb"
    build_pcb(spec, internal, place_board=True, placer=cfg, center_on_page=False)

    circuit = parse_spec(spec)
    placed = place_board(circuit, config=cfg).apply_to(circuit)
    external = tmp_path / "external.kicad_pcb"
    build_pcb(placed, external, place_board=False, center_on_page=False)

    assert internal.read_bytes() == external.read_bytes()


def test_build_pcb_global_differs_from_cascade(tmp_path):
    """The global floorplan is genuinely different from the cascade."""
    spec = _spec()
    casc = tmp_path / "cascade.kicad_pcb"
    glob = tmp_path / "global.kicad_pcb"
    build_pcb(spec, casc, place_board=True, center_on_page=False)
    build_pcb(spec, glob, place_board=True, placer=placer_config("global"),
              center_on_page=False)
    assert casc.read_bytes() != glob.read_bytes()


def test_build_pcb_no_place_board_ignores_placer(tmp_path):
    """placer is inert when place_board is off (no floorplan run at all).

    Explicitly off: this spec has no positions, so with ``place_board`` left
    unset the SR-1794 stacked guard WOULD run the placer (and honour ``placer``)."""
    spec = _spec()
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(spec, a, place_board=False)
    build_pcb(spec, b, place_board=False, placer=placer_config("global"))
    assert a.read_bytes() == b.read_bytes()


# --- MCP server tools (the JSON-facing `placement` string seam) -----------

def test_server_placer_config_maps_strategy():
    from kicad_mcp import server
    assert server._placer_config() is None
    assert server._placer_config("cascade") is CASCADE
    assert server._placer_config("global").global_place is True
    assert server._placer_config("cascade", refine=True).refine is True


def test_server_build_pcb_tool_threads_placement(tmp_path):
    """The MCP build_pcb tool's `placement` string reaches the floorplanner."""
    from kicad_mcp import server
    spec = _spec()
    casc = tmp_path / "casc.kicad_pcb"
    glob = tmp_path / "glob.kicad_pcb"
    server.build_pcb(spec, str(casc), place_board=True, placement="cascade")
    server.build_pcb(spec, str(glob), place_board=True, placement="global")
    assert casc.exists() and glob.exists()
    assert casc.read_bytes() != glob.read_bytes()


def test_server_place_board_tool_global_strategy(tmp_path):
    """The MCP place_board tool runs the global placer when asked."""
    from kicad_mcp import server
    spec = _spec()
    casc = server.place_board(spec, str(tmp_path / "c.kicad_pcb"))
    glob = server.place_board(spec, str(tmp_path / "g.kicad_pcb"), placement="global")
    assert casc["report"]["global_place"]["enabled"] is False
    assert glob["report"]["global_place"]["enabled"] is True
    assert "adaptive" in glob["report"]["global_place"]
