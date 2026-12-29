"""P0 — placement↔routing feedback loop (``authoring/pcb/route_feedback.py``).

Closes the stage 3↔4 seam: KRT's placement-bound diagnosis drives a placement
perturbation, accepted only when the *real* KRT probe says routability improved.
KRT's probe is deterministic, so these assertions are stable.

Gated on KRT availability (the submodule + built grid_router). When KRT isn't
present the loop returns ``available=False`` and the tests skip — never a hard
failure (diagnosis is advisory).

**Every ``build_project`` here pins ``engine="legacy"`` (SR-1034).** These are PCB
tests — the subject is ``route_feedback.py``, and the schematic writer is
orthogonal to every assertion in the file. On the default ``sch_gd`` engine the
build spends its whole wall-clock in ``_auto_select_levers`` →
``select_lever_combo_registry`` → ``refine_for_legibility``, and two of the
fixtures here (``tps59124``, ``mcu_decoupling_congestion``) are exactly the
25-51 min-per-test fixtures of SR-940. The file carries no ``slow`` marker and is
not in ``ci_deselect``, so the canonical train *runs* it: measured, the
half-bridge test did not terminate inside 600 s on sch_gd and takes ~85 s pinned
to legacy — same assertions, same PCB path. Pinning keeps the PCB lane off the
sch_gd cost curve; SR-940 owns making that curve cheap.
"""

import importlib.util
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.pcb.route_feedback import (
    refine_pcb_by_routability, offending_refs, _set_footprint_at,
    _resolve_probe_rules, _ProbeRules,
)
from kicad_mcp.authoring.recipes.ground_truth_runner import parse_pcb
from kicad_mcp.autorouter.routability import diagnose_routability
from tests.conftest import require_krt, seeded_footprints

# Reuse the genuine bq25622 spec/build helpers (not importable as a package).
_BQ = importlib.util.spec_from_file_location(
    "bqgen", Path(__file__).parent / "test_bq25622_genuine.py")
_bq = importlib.util.module_from_spec(_BQ)
_BQ.loader.exec_module(_bq)


# --- pure helpers (no KRT) --------------------------------------------------

@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        yield


def test_set_footprint_at_moves_only_the_footprint_anchor():
    """A move without a turn rewrites the footprint position, not the local pad/property
    ``(at …)`` — pads stay footprint-local. A turn: ``test_footprint_turn_1028.py``."""
    text = (
        '(kicad_pcb\n(footprint "kicad_mcp:R_0603"\n'
        '\t(layer "F.Cu")\n\t(uuid "x")\n\t(at 10.0 20.0 180)\n\t(attr smd)\n'
        '\t(property "Reference" "C3"\n\t\t(at 0 -1.5 0)\n\t)\n'
        '\t(pad "1" smd roundrect (at -0.8 0)\n\t)\n))\n')
    out = _set_footprint_at(text, "C3", 12.5, 20.0, 180.0)
    assert "(at 12.5000 20.0000 180)" in out
    assert "(at 0 -1.5 0)" in out          # property local at untouched
    assert "(at -0.8 0)" in out            # pad local at untouched
    assert out.count("(at ") == text.count("(at ")


def test_offending_refs_excludes_ground_and_anchor_ics():
    _bq._register()
    circuit = pcb_writer.parse_spec(_bq._spec(), strict=True)
    by_ref = {p.ref: p for p in circuit.parts}
    diag = {
        "placement_bound": ["SYS", "GND"],
        "failed": [
            {"net": "SYS", "failed_pads": [{"component": "L1"}], "blockers": ["U1"]},
            {"net": "GND", "failed_pads": [{"component": "C1"}], "blockers": []},
        ],
    }
    refs = offending_refs(diag, circuit, by_ref)
    assert "L1" in refs            # the failed-pad component is actionable
    assert "U1" not in refs        # anchor IC (>= 8 pads) never moved
    assert "C1" not in refs        # GND is excluded


# --- the loop (needs KRT) ---------------------------------------------------

@pytest.fixture(scope="module")
def _bq_pcb(tmp_path_factory):
    _bq._register()
    td = tmp_path_factory.mktemp("bq_route_feedback")
    return _bq._build(td, place_intent=True)


def _movable_spec(ring_r: float = 1.2, victim=(20.0, 15.0)) -> dict:
    """A deterministic placement-bound + MOVABLE fixture for the loop.

    A 2-pad victim ``R1`` (``SIG`` to a far ``J1`` + ``GND``) is boxed by a tight
    ring of foreign-net caps, so its ``SIG`` pad can't escape — KRT marks the net
    placement-bound, and the loop opens it by relocating the ring (the probe key
    strictly improves). Positions are PINNED (``place_board=False``) so the box is
    exact and the accept gate is stable. This replaces the bq25622 SYS demo: the
    rotation-corrected switcher keep-out now routes bq's SYS without any move (the
    old placement-bound condition was a keep-out-rotation-bug artifact — see
    ``test_corrected_keepout_routes_bq_sys_without_a_move`` + the pcb_writer
    ``_free_trapped_pads`` fix)."""
    vx, vy = victim
    parts = [
        {"ref": "J1", "value": "CONN", "footprint": "0402", "pcb_at_mm": [6.0, 15.0]},
        {"ref": "R1", "value": "1k", "footprint": "0402", "pcb_at_mm": [vx, vy]},
    ]
    nets = {"SIG": [["J1", "1"], ["R1", "1"]], "GND": [["J1", "2"], ["R1", "2"]]}
    ring = [(vx, vy - ring_r), (vx, vy + ring_r), (vx - ring_r, vy), (vx + ring_r, vy),
            (vx - ring_r, vy - ring_r), (vx + ring_r, vy + ring_r),
            (vx - ring_r, vy + ring_r), (vx + ring_r, vy - ring_r)]
    for i, (bx, by) in enumerate(ring):
        r = f"C{i + 1}"
        parts.append({"ref": r, "value": "1u", "footprint": "0402",
                      "pcb_at_mm": [bx, by]})
        nets[f"B{i + 1}"] = [[r, "1"], [r, "2"]]
    return {"board": {"layers": 2, "size_mm": [30, 30]}, "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


@pytest.fixture
def _movable(tmp_path):
    """``(pcb_path, circuit)`` for the pinned placement-bound+movable fixture."""
    spec = _movable_spec()
    res = build_project(spec, tmp_path / "mv", project_name="mv", place_board=False,
                        schematic=False)
    return Path(res["files"]["pcb"]), pcb_writer.parse_spec(spec, strict=True)


@pytest.mark.krt
def test_loop_closes_a_placement_bound_net(_movable):
    """The loop closes a genuinely placement-bound net by relocating the parts
    that box it (real KRT probe accept gate): the placement-bound set strictly
    drops and the probe key strictly improves."""
    require_krt()
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16)

    assert res.available
    assert res.accepted, res.to_dict()
    assert "SIG" in res.placement_bound_before          # the victim net was boxed
    assert len(res.placement_bound_after) < len(res.placement_bound_before)
    assert tuple(res.after) < tuple(res.before)         # strictly better key
    assert res.moves                                     # at least one part moved


@pytest.mark.krt
def test_corrected_keepout_routes_bq_sys_without_a_move(_bq_pcb):
    """The genuine bq25622 used to ship SYS placement-bound, and the loop closed
    it by moving the inductor. That bound condition was an ARTIFACT of the
    switcher keep-out's escape-clip computing pad corridors at the schematic
    rotation instead of the placed one — it walled the inductor's own SYS (output)
    pad in. With the rotation-correct clip (+ the ``_free_trapped_pads``
    corrective) bq's SYS pad escapes, so SYS is no longer placement-bound and the
    loop correctly finds nothing to move. Guards that the fix un-boxed SYS rather
    than the loop silently regressing."""
    require_krt()
    circuit = pcb_writer.parse_spec(_bq._spec(), strict=True)
    res = refine_pcb_by_routability(_bq_pcb, circuit, max_iters=16)
    assert res.available
    assert "SYS" not in res.placement_bound_before      # the keep-out fix un-boxed it
    assert not res.accepted and res.moves == []         # nothing placement-bound to move


@pytest.mark.krt
def test_loop_writes_a_parseable_refined_board(_movable):
    """The in-file footprint surgery yields a valid pcb: it parses back, keeps
    the full footprint set, and actually relocates the moved part. The input is
    never mutated."""
    require_krt()
    pcb, circuit = _movable
    before = parse_pcb(pcb.read_text())["footprints"]
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16)
    assert res.accepted and res.out_pcb
    out = Path(res.out_pcb)
    after = parse_pcb(out.read_text())["footprints"]
    assert set(after) == set(before)                 # no footprint lost/duper
    moved = next(mv["ref"] for mv in res.moves)
    assert after[moved]["at"] != before[moved]["at"]  # part relocated
    # input board untouched
    assert parse_pcb(pcb.read_text())["footprints"][moved]["at"] == \
        before[moved]["at"]


def test_build_project_flag_off_is_a_noop(tmp_path):
    """``route_feedback=False`` (default) never runs the loop: no report key, and
    the inductor stays where the placer put it (byte-path unchanged)."""
    from kicad_mcp.authoring import build_project
    _bq._register()
    r = build_project(_bq._spec(), tmp_path / "off", project_name="bq",
                      place_board=True, layout_recipes=["bq25622"],
                      extra_lib_symbols=_bq.LIB_SYMBOLS, schematic=False)
    assert "route_feedback" not in r["layout_recipes"]


@pytest.mark.krt
def test_half_bridge_board_auto_enables_route_feedback(tmp_path):
    """A recognized discrete half-bridge (external-FET buck controller) AUTO-enables
    the loop without ``route_feedback=True`` — the dense commutation cluster is the
    board class it is validated to help (tps59124 20→13 unrouted on real FR;
    design/powerstage_routability_scoping_2026-06-27.md). Integrated / no-FET boards
    stay opt-in (``test_build_project_flag_off_is_a_noop`` — bq25622 carries no key)."""
    require_krt()
    import json
    from kicad_mcp.authoring import build_project
    spec = json.loads((Path(__file__).parent
                       / "datasets/hand_authored_references/tps59124/spec.json").read_text())
    r = build_project(spec, tmp_path / "hb", project_name="tps59124",
                      place_board=True, layout_recipes=["tps59124"],
                      schematic=False)
    rf = r["layout_recipes"].get("route_feedback")
    assert rf is not None, "external-FET half-bridge did not auto-enable route_feedback"
    assert rf["available"]                          # the loop ran (KRT probe present)


@pytest.mark.krt
def test_build_project_flag_on_runs_the_loop_and_reports(tmp_path):
    """``route_feedback=True`` runs the loop in-build (after emit, before the via
    stamps) and records its result under ``layout_recipes.route_feedback``. On the
    genuine bq25622 — whose SYS the corrected keep-out now routes without a move —
    the loop runs, finds nothing placement-bound, and reports a clean no-op
    (``available`` + the full delta keys). The flag-OFF build carries no such key
    (``test_build_project_flag_off_is_a_noop``)."""
    require_krt()
    from kicad_mcp.authoring import build_project
    _bq._register()
    on = build_project(_bq._spec(), tmp_path / "on", project_name="bq",
                       place_board=True, layout_recipes=["bq25622"],
                       extra_lib_symbols=_bq.LIB_SYMBOLS, route_feedback=True,
                       schematic=False)
    rf = on["layout_recipes"]["route_feedback"]
    assert rf["available"]
    assert rf["placement_bound_before"] == []      # the keep-out fix routes SYS
    assert rf["moves"] == [] and not rf["accepted"]
    assert {"before", "after", "probe_rules"} <= set(rf)   # the full delta is reported


@pytest.mark.krt
def test_drc_guard_admits_a_clean_move(_movable):
    """A routability-improving move that introduces no actionable DRC violation is
    admitted by the hard-DRC guard (on by default): the move lands and nothing is
    DRC-vetoed. The guard only bites a move that adds a *real*
    clearance/overlap/short."""
    require_krt()
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16, drc_guard=True)
    assert res.accepted
    assert len(res.placement_bound_after) < len(res.placement_bound_before)
    assert res.drc_rejected == 0           # the legit win is not vetoed


@pytest.mark.krt
def test_drc_guard_does_not_worsen_hard_drc(_movable):
    """End-to-end: with the guard on, the refined board has no more actionable
    (non-cosmetic) DRC violations than the input."""
    require_krt()
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.authoring.pcb.route_feedback import _DRC_IGNORE
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16, drc_guard=True)
    if not res.accepted:
        pytest.skip("no move accepted")
    cli = KiCadCli()

    def hard(p):
        # rules_from=pcb (SR-1202): both boards' rules, if any, live beside the
        # input board — grading one under KiCad's defaults and the other under
        # the board's own would make the comparison meaningless.
        rep = cli.drc(Path(p), report_path=Path(p).with_suffix(".drc.json"),
                      schematic_parity=False, rules_from=pcb).report or {}
        return sum(1 for v in rep.get("violations", [])
                   if v.get("type") not in _DRC_IGNORE)
    assert hard(res.out_pcb) <= hard(pcb)


# Canonical congestion fixture: the routing thread's hand-authored reference for
# the same recipe (paired with a gold-WIP placement). The route-feedback test
# applies the tight-board override below to create the congestion condition.
_CONGESTION_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references"
                    / "mcu_decoupling_congestion" / "spec.json")


@pytest.mark.krt
def test_fan_across_pins_congested_mcu_probes_at_the_boards_own_rules(tmp_path):
    """The MCU 12-decoupler board on a tight 15×15 2-layer poured route, probed
    HONESTLY at the board's own design rules.

    History (read this — the assertion flipped on purpose): the decap fan spreads
    U1's 12 VDD caps across its four VDD pins (1/8/17/24) instead of columning
    them on pin 1. Against the *old* route-feedback probe — pinned at 0.15/0.2 mm
    fines regardless of the board — that came back 0 placement-bound, and this
    test asserted the fan made the route "clean → loop no-op." But that 0 was an
    ARTIFACT of probing a coarse economy board at fine rules. The probe now tracks
    the board's real rules (``324b529``); this 2-layer board ships economy
    0.25/0.3 mm, and at those honest rules the fan does NOT clear the congestion —
    +3V3/IO0-3 stay placement-bound and one refine iteration finds no accepted
    move. That corroborates the at-scale finding (``cb8205b``) that the per-pin
    fan was over-credited, beneficial only on this synthetic MCU when probed
    optimistically. This test now guards the HONEST behavior: the probe uses the
    board's rules, and the residual congestion is reported rather than hidden.
    See design/placement_routing_loop_p0_2026-06-21.md (root-cause b) +
    design/decap_fan_validation_p1_2026-06-22.md."""
    require_krt()
    spec = json.loads(_CONGESTION_SPEC.read_text())
    # tight 2-layer board → the congestion condition the fan was meant to clear
    spec["board"] = {**spec.get("board", {}), "layers": 2, "size_mm": [15, 15]}
    res = build_project(spec, tmp_path / "p", project_name="mcu",
                        place_board=True, schematic=False,
                        layout_recipes=["mcu_decoupling_congestion"])
    pcb = Path(res["files"]["pcb"])
    # real route: GND is actually poured (this is not a bare board)
    assert "(zone" in pcb.read_text()
    circ = pcb_writer.parse_spec(spec, strict=True)
    rf = refine_pcb_by_routability(pcb, circ, max_iters=1)
    assert rf.available
    # The probe honors the board's OWN economy rules (0.25/0.3), not pinned fines —
    # the whole point of 324b529. (The old probe forced 0.15/0.2 here.)
    assert rf.probe_rules is not None
    assert rf.probe_rules["track_mm"] == 0.3 and rf.probe_rules["clearance_mm"] == 0.25, \
        f"probe should track the board's economy rules, got {rf.probe_rules}"
    # At the board's real rules the fan does NOT clear it: the IO0-3 signal nets
    # remain placement-bound (honest residual, not the optimistic 0).
    #
    # SR-1078 — this set used to include +3V3, and SR-1050 ("the placer keeps parts
    # and their snapped decouplers inside an explicit outline") removed it. That
    # is an IMPROVEMENT, not a regression, and the probe key says so on both of
    # its components — same fixture, same 0.25/0.3 probe rules:
    #
    #     90c48d05 (pre-SR-1050)   key (5, 2)   +3V3, IO0, IO1, IO2, IO3
    #     be610155 (SR-1050)       key (4, 0)         IO0, IO1, IO2, IO3
    #
    # One fewer placement-bound net AND two fewer unconnected pads — strictly
    # lower under ``_Probe.key``, the loop's own lexicographic objective. This
    # board sets an explicit 15x15 outline, which is exactly what SR-1050 changed:
    # the parts that boxed +3V3 are now kept inside it.
    #
    # The red hid for as long as it did because this test HUNG rather than failed
    # until SR-1049 pinned engine="legacy" here (it built mcu_decoupling_congestion
    # through sch_gd, a SR-940 fixture). If this set shrinks again, check the probe
    # KEY before assuming a regression — a smaller residual with no new unconnected
    # pads is the placer getting better.
    # SR-1450 — the residual is a KRT READING, and it inverts by version (the
    # SR-1143 lesson): 0.18.2 leaves IO0-3 boxed at these rules; 0.22's global
    # plan + `--escalation board` routes the fan at the SAME economy rules
    # (measured 2026-09-06: 0 placement-bound, 0 DRC errors). Assert the
    # reading that belongs to the checkout in use, never a bare literal.
    # SR-1567 — the calibration is TWO points (0.18.2 and 0.22.0), and a bare
    # `else` claimed every older version as well. On a box resolving 0.15.11
    # (a git worktree does not populate submodules, so discovery falls back to
    # ~/.local/opt — the SR-1315 shape) this asserted the 0.18.2 answer against a
    # 0.15.11 route, and the extra `+3V3` in that residual is 0.15.11 behaviour
    # that SR-1050 had already removed. It read as a branch regression. Outside the
    # measured set, say so instead of asserting.
    # #908 — measured on 0.25.0 as well: 0 placement-bound, as on 0.22.
    from tests.util.krt_calibration import krt_version_calibrated
    krt_ver = krt_version_calibrated(
        {(0, 18), (0, 22), (0, 25)},
        what="fan_across_pins_congested_mcu placement-bound residual")
    expected = set() if krt_ver >= (0, 22) else {"IO0", "IO1", "IO2", "IO3"}
    assert set(rf.placement_bound_before) == expected, \
        f"KRT {krt_ver}: expected {expected or 'nothing boxed'}, got {rf.placement_bound_before}"


_ECONOMY_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_decoupling_congestion" / "spec.json")


# --- probe rules track the board's design rules (the no-op-on-economy fix) ---

def test_probe_rules_default_to_pinned_fine_for_board_less_spec():
    """A spec with no ``board`` resolves to the pinned fine probe (≡ the
    generic_2layer defaults), so board-less specs and the genuine bq25622 probe
    exactly as before — the byte-identical guarantee for the fix."""
    _bq._register()
    circuit = pcb_writer.parse_spec(_bq._spec(), strict=True)
    rules = _resolve_probe_rules(circuit)
    assert rules == _ProbeRules(grid_mm=0.05, clearance_mm=0.15, track_mm=0.2)


def test_probe_rules_follow_economy_board_design_rules():
    """A board that ships economy rules (track 0.3 / clearance 0.25) must probe
    at *those* rules, not the old fixed-fine 0.15/0.2 — else the loop probes a
    geometry the board will never fab at and silently no-ops. The grid stays
    pinned (routing resolution, not a fab rule)."""
    spec = json.loads(_ECONOMY_SPEC.read_text())
    circuit = pcb_writer.parse_spec(spec, strict=True)
    rules = _resolve_probe_rules(circuit)
    assert rules == _ProbeRules(grid_mm=0.05, clearance_mm=0.25, track_mm=0.3)


@pytest.mark.krt
def test_loop_engages_on_economy_rules_where_fine_probe_no_ops(tmp_path):
    """The regression the fix closes. A coarse-rule MCU board is congestion-bound
    at its own rules (IO0-3 placement-bound) but reads CLEAN at the old pinned
    0.15/0.2 — so the rule-blind loop saw a clean board and did nothing. With the
    probe now tracking the board's design rules, the loop diagnoses on the real
    geometry: it probes at 0.3/0.3 and surfaces the IO nets the fine probe
    missed. Control: the same emitted board at fixed-fine reads 0 placement-bound,
    proving the rule-awareness — not the placement — is what surfaces them.

    The clearance is 0.3, not the fixture's 0.25 (#908): KRT 0.25.0 really routes
    IO0-3 at 0.25 (KiCad's DRC of its board agrees), so nothing was boxed there to
    see. At 0.3 all four are boxed on both 0.22.1 and 0.25.0."""
    require_krt()
    spec = json.loads(_ECONOMY_SPEC.read_text())
    spec["board"]["design_rules"]["default_clearance_mm"] = 0.3
    res = build_project(spec, tmp_path / "p", project_name="mcu",
                        place_board=True, schematic=False,
                        layout_recipes=["mcu_decoupling_congestion"])
    pcb = Path(res["files"]["pcb"])
    assert "(zone" in pcb.read_text()                 # real poured route
    circ = pcb_writer.parse_spec(spec, strict=True)

    rf = refine_pcb_by_routability(pcb, circ, max_iters=1)
    assert rf.available
    # the loop now probes at the board's own rules, not the pinned fine ones
    assert rf.probe_rules == {"grid_mm": 0.05, "clearance_mm": 0.3,
                              "track_mm": 0.3}
    # and SEES the congestion the fine probe was blind to
    assert set(rf.placement_bound_before) >= {"IO0", "IO1", "IO2", "IO3"}, \
        rf.placement_bound_before

    # control: the OLD fixed-fine probe on the identical board reads clean — the
    # rule-blind loop's no-op was the bug, not a correct verdict.
    fine = diagnose_routability(pcb, route_nets=["*", "!GND", "!PGND"],
                                grid_step=0.05, clearance=0.15, track_width=0.2)
    assert int(fine.get("summary", {}).get("placement_bound_nets", 0)) == 0


@pytest.mark.krt
def test_loop_is_deterministic(_bq_pcb):
    """KRT's probe is deterministic, so two runs land the same moves + keys —
    the property that makes the accept gate and this suite reproducible."""
    require_krt()
    circuit = pcb_writer.parse_spec(_bq._spec(), strict=True)
    a = refine_pcb_by_routability(_bq_pcb, circuit, max_iters=16)
    b = refine_pcb_by_routability(_bq_pcb, circuit, max_iters=16)
    assert a.after == b.after
    assert a.placement_bound_after == b.placement_bound_after
    assert [m["ref"] for m in a.moves] == [m["ref"] for m in b.moves]


# --- SR-1044: the loop is BOUNDED and says which bound bit --------------------

@pytest.mark.krt
def test_stop_verdict_is_converged_when_nothing_is_placement_bound(_movable,
                                                                   monkeypatch):
    """A board the probe reads as fully routable never enters the hill-climb:
    zero rounds, and the verdict is ``converged`` — not the default
    ``local_optimum``, which would read as "I tried and failed"."""
    require_krt()
    import kicad_mcp.authoring.pcb.route_feedback as rf
    pcb, circuit = _movable
    real = rf._probe_text

    def clean(text, wd, tag, route_nets, backend, rules):
        probe, path = real(text, wd, tag, route_nets, backend, rules)
        probe.n_placement_bound = 0
        probe.placement_bound = []
        return probe, path
    monkeypatch.setattr(rf, "_probe_text", clean)
    res = rf.refine_pcb_by_routability(pcb, circuit, max_iters=16)
    assert res.stopped_because == "converged"
    assert res.rounds == 0 and res.iterations == 0 and not res.accepted


@pytest.mark.krt
def test_round_cap_is_reported_as_a_truncation_not_a_local_optimum(_movable):
    """``max_rounds=0`` truncates before the first round. The verdict must be
    ``round_cap`` — an agent that reads ``local_optimum`` here would conclude the
    board is unimprovable when the search never ran (SR-1044 slice 2)."""
    require_krt()
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16, max_rounds=0)
    assert res.available
    assert res.placement_bound_before                  # there WAS work to do
    assert res.stopped_because == "round_cap"
    assert res.rounds == 0 and res.moves == [] and not res.accepted


@pytest.mark.krt
def test_time_budget_truncates_and_reports_time_cap(_movable):
    """A zero wall-clock budget stops before the first probe of the first round
    and reports ``time_cap`` — the bound an unbounded board (SR-1034's class)
    needs so a caller sees a timeout instead of a hang."""
    require_krt()
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16,
                                    time_budget_s=0.0)
    assert res.available
    assert res.stopped_because == "time_cap"
    assert res.moves == [] and not res.accepted


@pytest.mark.krt
def test_unbounded_defaults_are_byte_identical_to_the_historical_loop(_movable):
    """The new bounds default to OFF: with neither passed, the loop takes the
    same moves and reaches the same board as before SR-1044, and reports the
    honest post-hoc verdict for that run."""
    require_krt()
    pcb, circuit = _movable
    res = refine_pcb_by_routability(pcb, circuit, max_iters=16)
    assert res.accepted and res.moves
    # At most one move is accepted per round, and a final fruitless round (the
    # one that proves the local optimum) costs a round with no move.
    assert len(res.moves) <= res.rounds <= len(res.moves) + 1
    # No BOUND may be the reason a default call stopped — only the search itself.
    assert res.stopped_because in {"converged", "local_optimum", "iter_cap"}
    assert res.stopped_because not in {"round_cap", "time_cap"}


@pytest.mark.krt
def test_mcp_tool_returns_the_routability_delta(_movable_spec_and_pcb):
    """The MCP surface (SR-1044 slice 1): one call, board + spec in, the structured
    before/after routability delta out — the same contract every mutation tool
    follows. This is the loop's ONLY agent-reachable entry point; before SR-1044
    ``grep route_feedback kicad_mcp/tools/`` matched nothing."""
    require_krt()
    from kicad_mcp.tools.placement import route_feedback as tool
    pcb, spec = _movable_spec_and_pcb
    out = tool(str(pcb), spec, max_rounds=4, max_probes=16, time_budget_s=90.0)
    assert out["available"]
    assert {"accepted", "rounds", "iterations", "stopped_because", "before",
            "after", "placement_bound_before", "placement_bound_after", "moves",
            "drc_rejected", "probe_rules", "out_pcb"} <= set(out)
    assert out["stopped_because"] in {
        "converged", "local_optimum", "round_cap", "iter_cap", "time_cap"}
    if out["accepted"]:
        assert Path(out["out_pcb"]).exists()
        assert len(out["placement_bound_after"]) < len(out["placement_bound_before"])


@pytest.fixture
def _movable_spec_and_pcb(tmp_path):
    """``(pcb_path, spec_dict)`` — the MCP tool takes the raw spec dict, not a
    parsed CircuitSpec, so the fixture hands back what an agent would have."""
    spec = _movable_spec()
    res = build_project(spec, tmp_path / "mvt", project_name="mvt",
                        place_board=False, schematic=False)
    return Path(res["files"]["pcb"]), spec
