"""The branches of ``_generate_switcher_keepout_zones`` the #327 corpus cannot reach.

The corpus executes 211 of the function's 219 statements. These tests pin the
other eight, and the two mutants the corpus leaves alive, through the public
function, so they hold on the function before its extraction into stages as
well as after. What a stage computed is read off the arguments the function
hands ``layout_rules.switcher_keepout_geometry``: ``exclude_rect`` is the
aggressor-IC rectangle, and ``escape_clips`` is the inductor clips (first
call per keep-out: the boot-cap rule's own gate polygon) and the inductor plus
boot-cap clips (the last call: the emitted zone).

The board is hand-placed and hand-checkable. U1 (SOIC-8) at (100, 100): its
courtyard grown by 0.3 mm is x 95.975..104.025, y 97..103. L1 (0805) at
(106, 100), unturned: pad 1 (SW) at x 105.05, pad 2 (VOUT) at x 106.95, each
1.2 mm wide, so the one inductor clip keeps x <= 106.95 - 0.6 - 0.3 = 106.05.
A two-pad 0402 at (103, 98) sits just outside the quiet zone, on the far side
of it from U1's left-hand pins, which is the dragged-boot-cap signature.
"""
from __future__ import annotations

import pytest
from tests import switcher_keepout_corpus_327 as corpus

from kicad_mcp.analysis import layout_rules
from kicad_mcp.analysis.layout_rules import SwitcherKeepout
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.stitching import _generate_switcher_keepout_zones
from kicad_mcp.authoring.pcb_writer import parse_spec

LAYERS = ("F.Cu", "B.Cu")
IC_RECT = (95.975, 97.0, 104.025, 103.0)
INDUCTOR_CLIP = (0, 106.05, -1)
DRAGGED = (103.0, 98.0)


def _board(spec_name: str = "syn_buck_bootcap", **at):
    """The synthetic spec with U1 and L1 at their fixed poses, ``at`` overriding,
    and every other part parked far away."""
    circuit = parse_spec(corpus.SYNTHETIC_SPECS[spec_name])
    poses = {"U1": (100.0, 100.0), "L1": (106.0, 100.0), **at}
    for i, part in enumerate(circuit.parts):
        part.pcb_at_mm = poses.get(part.ref, (200.0 + 6.0 * i, 200.0))
        part.pcb_rotation_deg = 0.0
    return circuit


@pytest.fixture
def geometry_calls(monkeypatch):
    """Every ``switcher_keepout_geometry`` call the function makes, in order."""
    calls: list[dict] = []
    real = layout_rules.switcher_keepout_geometry

    def spy(ko, positions, *args, **kwargs):
        calls.append({"ref": ko.ref, **kwargs})
        return real(ko, positions, *args, **kwargs)

    monkeypatch.setattr(layout_rules, "switcher_keepout_geometry", spy)
    return calls


def _keepout(**overrides) -> SwitcherKeepout:
    base = {"ref": "L1", "value": "", "kind": "buck", "switch_nets": ["SW"],
            "inductors": ["L1"], "loop_components": ["C5", "L1", "R9", "U1"],
            "bootstrap_nets": [], "keepout_radius_mm": 3.0,
            "sensitive_nets": ["RESET"], "rationale": "hand-made"}
    base.update(overrides)
    return SwitcherKeepout(**base)


def _rounded(rect):
    return tuple(round(v, 6) for v in rect)


def test_the_control_board_reads_as_the_docstring_says(geometry_calls):
    """The numbers every other test here leans on."""
    zones, areas = _generate_switcher_keepout_zones(_board(), layers=LAYERS)
    assert [a["name"] for a in areas] == ["switcher_ko_L1"] and len(zones) == 1
    assert len(geometry_calls) == 2
    assert all(_rounded(c["exclude_rect"]) == IC_RECT for c in geometry_calls)
    assert [_rounded(clip) for clip in geometry_calls[0]["escape_clips"]] == [INDUCTOR_CLIP]
    assert geometry_calls[1]["escape_clips"] == geometry_calls[0]["escape_clips"]


def test_a_dragged_boot_cap_adds_one_clip_past_the_ic_pin(geometry_calls):
    """C5 (BST to SW) at the dragged pose: its SW pad is at (103.53, 98) and
    U1's SW pin 1 at (97.3, 98.095). The corridor runs along x, so the clip is
    on y. The zone centre (y 100) lies above both ends, so the zone keeps
    y >= 98.095 + 0.4 and the corridor below that line is free."""
    _generate_switcher_keepout_zones(_board(C5=DRAGGED), layers=LAYERS)
    gate, emitted = geometry_calls[0]["escape_clips"], geometry_calls[-1]["escape_clips"]
    assert emitted[:len(gate)] == gate
    assert [_rounded(clip) for clip in emitted[len(gate):]] == [(1, 98.495, 1)]


def test_an_ic_whose_courtyard_cannot_be_read_gets_no_exclusion_rect(
        monkeypatch, geometry_calls):
    def refuse(*_a, **_k):
        raise RuntimeError("no courtyard")

    monkeypatch.setattr(geom, "courtyard_rect_world", refuse)
    _zones, areas = _generate_switcher_keepout_zones(_board(), layers=LAYERS)
    assert [a["name"] for a in areas] == ["switcher_ko_L1"]
    assert [c["exclude_rect"] for c in geometry_calls] == [None, None]


def _refuse_pads_of(monkeypatch, ref: str) -> None:
    real = geom.pad_world_positions

    def pads(part, *args, **kwargs):
        if part.ref == ref:
            raise RuntimeError(f"no pads for {ref}")
        return real(part, *args, **kwargs)

    monkeypatch.setattr(geom, "pad_world_positions", pads)


def test_an_ic_whose_pads_cannot_be_placed_ends_the_boot_cap_rule_before_its_gate(
        monkeypatch, geometry_calls):
    """With U1's pads unreadable the boot-cap rule returns before it resolves
    its gate polygon: one geometry call, the emitted zone's, inductor clip only."""
    _refuse_pads_of(monkeypatch, "U1")
    _generate_switcher_keepout_zones(_board(C5=DRAGGED), layers=LAYERS)
    assert len(geometry_calls) == 1
    assert [_rounded(c) for c in geometry_calls[0]["escape_clips"]] == [INDUCTOR_CLIP]


def test_a_boot_cap_whose_pads_cannot_be_placed_is_skipped(monkeypatch, geometry_calls):
    _refuse_pads_of(monkeypatch, "C5")
    _generate_switcher_keepout_zones(_board(C5=DRAGGED), layers=LAYERS)
    assert len(geometry_calls) == 2
    assert geometry_calls[1]["escape_clips"] == geometry_calls[0]["escape_clips"]


def test_a_two_pad_part_that_does_not_bridge_the_switch_node_is_no_boot_cap(
        monkeypatch, geometry_calls):
    """Gate 2. R1 (RESET to GND, both nets on U1) sits at the dragged pose and is
    named as a loop component, but it has no pad on SW: no clip. The corpus never
    lists such a part in a loop, so the gate's skip is only reached here."""
    monkeypatch.setattr(layout_rules, "derive_switcher_keepouts", lambda _graph: [
        _keepout(loop_components=["L1", "R1", "U1"])])
    _generate_switcher_keepout_zones(_board(R1=DRAGGED), layers=LAYERS)
    assert len(geometry_calls) == 2
    assert geometry_calls[1]["escape_clips"] == geometry_calls[0]["escape_clips"]


def test_refs_the_circuit_does_not_have_are_skipped_by_every_stage(monkeypatch):
    """A detector may name a ref the circuit lacks (a hierarchical or DNP part).
    Each stage steps over it: the result is the one the clean keep-out gives."""
    board = {"C5": DRAGGED}

    def run(keepout):
        monkeypatch.setattr(layout_rules, "derive_switcher_keepouts",
                            lambda _graph: [keepout])
        return _generate_switcher_keepout_zones(_board(**board), layers=LAYERS)

    clean = run(_keepout())
    ghosted = run(_keepout(inductors=["L1", "L404"],
                           loop_components=["C404", "C5", "L1", "L404", "R9", "U1"]))
    assert clean[1] and ghosted == clean


def test_a_switch_net_found_twice_makes_one_zone(monkeypatch):
    """Pin-function detection and name detection both find ``SW``. The first
    wins (here: its 5 mm radius and its own victim), the second is dropped."""
    monkeypatch.setattr(layout_rules, "derive_switcher_keepouts", lambda _graph: [
        _keepout(keepout_radius_mm=5.0, sensitive_nets=["BST"])])
    zones, areas = _generate_switcher_keepout_zones(_board(), layers=LAYERS)
    assert len(zones) == 1
    assert [(a["radius_mm"], a["sensitive_nets"]) for a in areas] == [(5.0, ["BST"])]
