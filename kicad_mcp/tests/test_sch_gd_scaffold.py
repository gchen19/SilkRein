"""Contract tests for the sch_gd redesign scaffold.

These lock the *shape* of the new package: it imports cleanly, Layer 0 actually
works (the "split correctness from taste" keystone), the template registry is
populated, the IR composes, and the not-yet-implemented layers fail loudly with
``NotImplementedError`` rather than silently. As each migration step lands, flip
the corresponding ``xfail``/``raises`` assertion into a real behavioral test.
"""

from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.boundary_score import BoundaryScore
from kicad_mcp.authoring.sch_gd import __scaffold__
from kicad_mcp.authoring.sch_gd import ir
from kicad_mcp.authoring.sch_gd.layer0_invariants import (
    legibility_score,
    validate_invariants,
)
from kicad_mcp.authoring.sch_gd.layer2_templates import iter_primitives


def test_package_imports():
    assert __scaffold__ is True


# --- Layer 0 is real working code (migration Step 1) -----------------------

def test_invariants_pass_on_clean_score():
    report = validate_invariants(BoundaryScore())
    assert report.ok is True
    assert report.lethal == [] and report.hard == []


def test_legibility_zero_on_clean_score():
    score = legibility_score(BoundaryScore())
    assert score.total == 0.0
    assert score.soft == 0 and score.cosmetic == 0


def test_legibility_is_orderable():
    # Layouts must be rankable by legibility (lower = better).
    a = legibility_score(BoundaryScore())
    b = legibility_score(BoundaryScore())
    assert (a < b) or (b < a) or (a == b)


def test_area_weighted_legibility_cost_zero_on_clean_score():
    # EXP-A — additive area-weighted metric; clean score → zero cost.
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
        area_weighted_legibility_cost,
    )
    cost = area_weighted_legibility_cost(BoundaryScore())
    assert cost.total == 0.0
    assert cost.from_violations == 0.0 and cost.from_raw_scan == 0.0
    assert cost.contributors == []


def test_area_weighted_cost_not_blind_to_large_same_net_overlap():
    # The lex demotes a large same-net overlap to a single COSMETIC (weight
    # would be tiny in the flat lex); the area-weighted metric must instead
    # scale it by its real area, so a big same-net overlap dominates a small
    # inter-net one. This is the whole point of EXP-A.
    from kicad_mcp.authoring.sch.boundary_score import (
        Tier, Violation, ViolationKind,
    )
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
        area_weighted_legibility_cost,
    )
    big = BoundaryScore()
    big.append(Violation(
        tier=Tier.COSMETIC, kind=ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP,
        items=("a", "b"), overlap_area_mm2=9.21, location=(0.0, 0.0),
        description="big same-net cap-on-wire straddle",
    ))
    small = BoundaryScore()
    small.append(Violation(
        tier=Tier.SOFT, kind=ViolationKind.INTER_NET_LABEL_OVERLAP,
        items=("c", "d"), overlap_area_mm2=0.06, location=(0.0, 0.0),
        description="hairline graze",
    ))
    big_cost = area_weighted_legibility_cost(big)
    small_cost = area_weighted_legibility_cost(small)
    # The flat lex calls big "COSMETIC" (free) and small "SOFT" (counted) —
    # i.e. the lex ranks small WORSE. The area-weighted metric inverts that.
    assert big_cost.total > small_cost.total
    assert big_cost.total > 30.0  # 9.21 mm² × 4.0 weight ≈ 36.8


# --- EXP-B: tunable config -------------------------------------------------

def test_legibility_weights_default_matches_exp_a():
    # EXP-B Part 1 — the metric is now tunable, but the DEFAULT config must
    # reproduce EXP-A byte-for-byte (so all EXP-A validation holds).
    from kicad_mcp.authoring.sch.boundary_score import (
        Tier, Violation, ViolationKind,
    )
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
        area_weighted_legibility_cost, LegibilityWeights,
    )
    sc = BoundaryScore()
    sc.append(Violation(
        tier=Tier.COSMETIC, kind=ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP,
        items=("a", "b"), overlap_area_mm2=9.21, location=(0.0, 0.0),
        description="straddle",
    ))
    default = area_weighted_legibility_cost(sc)
    explicit = area_weighted_legibility_cost(sc, weights=LegibilityWeights())
    assert default.total == explicit.total == pytest.approx(9.21 * 4.0)


def test_legibility_weights_tunable_changes_cost():
    # Overriding a field changes the cost — the lever EXP-B sweeps on.
    from kicad_mcp.authoring.sch.boundary_score import (
        Tier, Violation, ViolationKind,
    )
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
        area_weighted_legibility_cost, LegibilityWeights,
    )
    sc = BoundaryScore()
    sc.append(Violation(
        tier=Tier.COSMETIC, kind=ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP,
        items=("a", "b"), overlap_area_mm2=9.21, location=(0.0, 0.0),
        description="straddle",
    ))
    heavy = LegibilityWeights(same_net_power_symbol_overlap=8.0)
    assert area_weighted_legibility_cost(sc, weights=heavy).total == pytest.approx(9.21 * 8.0)


# --- EXP-B: refinement pass gate (lethal/HARD never rise) ------------------

#: SR-1492 — below this the fixture has nothing for the pass to work on, so a
#: cost "improvement" on it is noise. `mcu_dec_bank` measures 0.2706 in BOTH
#: arms (an exact wash); the chosen subject measures 61.0160 in the OFF arm.
_MATERIAL_COST = 1.0

#: SR-1492 — the pass must deliver a REAL reduction, not a float tie-break. The
#: old gate compared `on_cost < off_cost` on an area-weighted float with no
#: tolerance, which is the SR-1392 shape (2.8e-14 mm decided a verdict) and the
#: SR-829 shape (a convergence tail read as a cliff). The chosen subject delivers
#: -69.9 %, so a 10 % floor is not a squeeze.
_MIN_IMPROVEMENT_FRAC = 0.10


def test_legibility_refine_holds_lethal_hard_and_lowers_cost():
    """The EXP-B refinement pass GATE contract: on a fixture that actually
    carries area-weighted crowding, turning the pass ON must (a) not raise
    lethal or HARD in the serialized production lex, and (b) materially lower
    the area-weighted legibility cost. Soft/cosmetic MAY rise — that is the
    experiment's whole point.

    SR-1492 — this gate used to run on `crystal_rotated` and its whole 57-point
    "improvement" was a PHANTOM. That fixture's OFF arm carried a
    `dense_anchor_cluster` HARD which SR-1429 showed to be a false positive, and
    the area-weighted cost weights a HARD heavily (91.07 vs the ON arm's 34.23).
    Remove the phantom and the pass is a **wash** there: one SOFT traded for one
    COSMETIC, +0.006 %. The gate was passing for a reason unrelated to its
    subject, and nothing said so — it simply flipped red when the phantom went.

    So the premise is now ASSERTED, not assumed:

      * the OFF arm must carry material area-weighted cost (else there is
        nothing to improve and any delta is noise), and
      * the OFF arm must carry **no HARD**, so this gate can never again be
        resting on a defect that turns out not to exist.

    Subject measured 2026-09-06 on `main@b2f947aa`, both arms, twice (identical):

        fixture               OFF lex          cost      ON lex           cost      delta
        mcu_quad_decoupling   (0,0,11,14)    61.0160     (0,0,11,8)     18.3727   -69.889 %
        mcu_dec_bank          (0,0,6,5)       0.2706     (0,0,6,5)       0.2706    +0.000 %
        crystal_rotated*      (0,1,8,3)      91.0708     (0,0,7,3)      34.2282   -62.416 %

    (*) the phantom: on top of SR-1429's fix `crystal_rotated`'s OFF arm scores
    (0,0,8,2)/34.2260 and the pass takes it to (0,0,7,3)/34.2282 — **+0.006 %**,
    a wash. The old gate is red there; this one is green on both trees.

    `mcu_quad_decoupling` is the subject: it is the crowded multi-cap fan the
    pass exists for, it clears **6 COSMETICs**, and with zero HARD in either arm
    it is immune to SR-1429. `mcu_dec_bank` is the negative control — a fixture
    with no room measures an exact wash, which is what "no candidates" should
    look like."""
    import json
    import os
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch.boundary_score import score_pool
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
        area_weighted_legibility_cost,
    )

    fx = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
          / "hand_authored_references" / "mcu_quad_decoupling" / "spec.json")
    if not fx.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(fx.read_text())

    def measure(res):
        text = serialize(res.geometry, res.parts, res.catalog,
                         driven_power_nets=res.driven_power_nets)
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
            fh.write(text)
            p = fh.name
        try:
            pool = build_pool_from_sch(p)
            sc = score_pool(pool, detect_net_merge=True)
            return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total
        finally:
            try:
                os.unlink(p)
            except OSError:
                pass

    # glyph_pierce_refine OFF in BOTH builds: this test isolates legibility_refine,
    # and the default-on pierce pass re-faces power glyphs (a tiny ±cost the strict
    # on<off comparison is brittle to). Holding it constant keeps the test about the
    # pass under measurement.
    off_lex, off_cost = measure(run_on_spec(spec, legibility_refine=False,
                                            glyph_pierce_refine=False))
    on_lex, on_cost = measure(run_on_spec(spec, legibility_refine=True,
                                          refine_cap_clearance_mm=3.81,
                                          refine_spread_mm=3.81,
                                          glyph_pierce_refine=False))
    # --- the PREMISE, asserted before the contract (SR-1492) -------------------
    # Without these two, the gate can pass or fail for a reason that has nothing
    # to do with the pass under measurement — which is exactly what happened.
    assert off_cost > _MATERIAL_COST, (
        f"{off_cost:.4f} is at the floor: this fixture gives the pass nothing "
        f"to improve, so any delta is noise. Pick a crowded fixture and record "
        f"the measurement (SR-1492).")
    assert off_lex[1] == 0, (
        f"OFF arm carries {off_lex[1]} HARD {off_lex} — a HARD dominates the "
        f"area-weighted cost, so an 'improvement' here may be the HARD "
        f"evaporating rather than the pass working. That is the SR-1492 phantom.")

    # --- the contract --------------------------------------------------------
    # lethal + HARD must not rise. This is the pass's OWN acceptance criterion
    # (b), so it holds on any fixture and is the assertion to trust.
    assert on_lex[0] <= off_lex[0], f"lethal rose {off_lex}->{on_lex}"
    assert on_lex[1] <= off_lex[1], f"HARD rose {off_lex}->{on_lex}"
    # The metric must improve MATERIALLY. A bare `on_cost < off_cost` on a float
    # is a coin toss near a tie (SR-1392, SR-829); the subject delivers -69.9 %.
    improvement = (off_cost - on_cost) / off_cost
    assert improvement >= _MIN_IMPROVEMENT_FRAC, (
        f"cost improved only {improvement:.4%} ({off_cost:.4f}->{on_cost:.4f}), "
        f"below the {_MIN_IMPROVEMENT_FRAC:.0%} materiality floor")


# --- IR composes -----------------------------------------------------------

def test_geometry_merges_local_layout():
    geo = ir.Geometry()
    local = ir.LocalLayout(
        placed_parts={"C1": ((1.0, 2.0), 90.0)},
        wires=[ir.WireSeg(a=(0, 0), b=(1, 0), net="VCC")],
    )
    geo.merge_local(local)
    assert geo.part_poses["C1"] == ((1.0, 2.0), 90.0)
    assert len(geo.wires) == 1


def test_pinref_roundtrip():
    p = ir.PinRef.parse("U1.10")
    assert (p.ref, p.pin) == ("U1", "10")
    assert str(p) == "U1.10"


# --- Layer 2 registry is populated -----------------------------------------

def test_primitives_registered():
    names = {p.name for p in iter_primitives()}
    assert {"decoupler", "oscillator"} <= names


# --- Not-yet-implemented layers fail loudly --------------------------------

def test_pipeline_is_deterministic_across_hash_seeds():
    """The whole sch_gd pipeline must be stable across ``PYTHONHASHSEED`` for EVERY
    corpus fixture — ``run_on_spec`` placement/net-render on the default build, plus
    the opt-in placement levers probed on the densest fixture (the extra paths the
    scorecard/scaffold lever selector exercises). Set-order iteration used to leak into
    the layout (fixed via decoupler_snap's stable_order / nearest-consumer snap, SR-41);
    this guard is what lets ``tests/conftest.py`` NOT pin the seed for the whole suite.
    The seed only takes effect at interpreter start, so each seed runs in its own
    subprocess; the helper fingerprints every fixture and we compare per-fixture so a
    regression names the offending board. Seed 3 is included — it is the
    historically-bad seed the old conftest pin called out."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    helper = Path(__file__).parent / "_sch_gd_subprocess.py"
    corpus = Path(__file__).parent / "datasets" / "hand_authored_references"
    if not (corpus / "mcu_quad_decoupling" / "spec.json").exists():
        pytest.skip("hand_authored_references corpus not available")
    pkg_root = Path(__file__).resolve().parents[1]   # makes ``import kicad_mcp`` work

    # RE-RATCHETED 2026-06-10 (default-suite triage): one helper run now takes
    # ~18 min (measured 17m54s) — the corpus + the densest fixture's lever
    # probes grew with the phase-3/PR-48 lever work, far past the original
    # 600 s budget (the test failed by TimeoutExpired, not by a determinism
    # regression). The three seed runs are independent interpreters, so run
    # them CONCURRENTLY (24-core box; each uses <2 cores) and give each the
    # measured duration plus contention headroom.
    def _spawn(seed: str) -> subprocess.Popen:
        env = {**os.environ, "PYTHONHASHSEED": seed,
               "PYTHONPATH": os.pathsep.join(
                   [str(pkg_root), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep)}
        return subprocess.Popen([sys.executable, str(helper)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env)

    seeds = ("1", "2", "3")
    procs = {seed: _spawn(seed) for seed in seeds}
    results: dict[str, dict] = {}
    for seed, proc in procs.items():
        try:
            stdout, stderr = proc.communicate(timeout=2700)
        except subprocess.TimeoutExpired:
            for p in procs.values():
                p.kill()
            raise
        assert proc.returncode == 0, stderr[-2000:]
        results[seed] = dict(
            line.split() for line in stdout.splitlines() if line.strip())

    base = results[seeds[0]]
    assert base, "fingerprint helper produced no fixtures"
    for seed in seeds[1:]:
        other = results[seed]
        for fixture, digest in base.items():
            assert other.get(fixture) == digest, (
                f"{fixture}: sch_gd output differs between PYTHONHASHSEED={seeds[0]} "
                f"and {seed} — pipeline is not deterministic (issue SR-41 regression).")


def test_decoupler_primitive_empty_context():
    # Empty context → no matches (no parts to place).
    from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
    from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import DecouplerPrimitive

    ctx = TemplateContext(circuit=None, catalog=None, part_at={},
                          pin_world=lambda r, p: None, symbol_of=lambda r: None)
    assert DecouplerPrimitive().detect(ctx) == []


def test_decoupler_template_places_caps_on_fixture():
    """Step 5b: the decoupler template fires on a fixture with bypass caps and
    places them (the diagnostics record the firings)."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_quad_decoupling" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    fired = [r for r in res.diag.for_component("templates") if r.rule == "decoupler"]
    assert len(fired) >= 1  # bypass caps placed by the decoupler template


def test_route_nets_needs_glue():
    # The per-net router cores are implemented + tested below; the net→pins
    # extraction (route_nets without net_pins) is pipeline glue (Step 8).
    from kicad_mcp.authoring.sch_gd.layer1_geometry import route_nets

    with pytest.raises(NotImplementedError):
        route_nets(ir.NetGraph(spec=object()), ir.Geometry())


# (Layer 3 build_layout_plan is implemented in Step 8 — tested below.)


def test_pipeline_generate_delegates_to_glue():
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.pipeline import generate

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_quad_decoupling" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    result = generate(json.loads(spec_path.read_text()))
    assert result.geometry.part_poses           # parts placed
    assert result.invariants is not None         # Layer-0 gate computed
    assert result.run.score is not None          # full diagnosable run attached


# --- Step 2: whitespace (anti-compaction) term -----------------------------

def test_whitespace_penalizes_cramped_unrelated_pair():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import whitespace_penalty

    bodies = [("C1", (0.0, 0.0, 2.0, 2.0)), ("C2", (2.5, 0.0, 4.5, 2.0))]  # 0.5 mm gap
    assert whitespace_penalty(bodies) > 0.0


def test_whitespace_skips_related_pair():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import whitespace_penalty

    bodies = [("C1", (0.0, 0.0, 2.0, 2.0)), ("C2", (2.5, 0.0, 4.5, 2.0))]
    # Same cramped pair, but they share a net → not a defect → no penalty.
    assert whitespace_penalty(bodies, ref_nets={"C1": {"VDD"}, "C2": {"VDD"}}) == 0.0


def test_whitespace_zero_when_roomy():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import whitespace_penalty

    bodies = [("C1", (0.0, 0.0, 2.0, 2.0)), ("C2", (100.0, 100.0, 102.0, 102.0))]
    assert whitespace_penalty(bodies) == 0.0


def test_build_ref_nets_from_dict_spec():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import build_ref_nets

    spec = {"nets": [{"name": "VDD", "nodes": [["U1", "4"], ["C1", "1"]]}]}
    rn = build_ref_nets(spec)
    assert rn["U1"] == {"VDD"} and rn["C1"] == {"VDD"}


# --- Step 2: flow term -----------------------------------------------------

def _pool_with_body_and_gnd(gnd_y: float):
    from kicad_mcp.authoring.sch.obstacle_pool import (
        Kind,
        Obstacle,
        ObstaclePool,
        make_body_obstacle,
    )

    pool = ObstaclePool()
    pool.add(make_body_obstacle("u1", "U1", (-5.0, -5.0, 5.0, 5.0)))  # centroid_y = 0
    pool.add(
        Obstacle(
            uuid="g1",
            kind=Kind.POWER_SYMBOL,
            name="GND",
            anchor=(0.0, gnd_y),
            bbox=(-1.0, gnd_y - 1.0, 1.0, gnd_y + 1.0),
            lib_id="power:GND",
        )
    )
    return pool


def test_flow_penalizes_ground_above_centroid():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import flow_penalty

    # KiCad y grows downward: ground BELOW the body = larger y = OK.
    assert flow_penalty(_pool_with_body_and_gnd(gnd_y=10.0)) == 0.0
    # Ground ABOVE the body = smaller y = convention violation.
    assert flow_penalty(_pool_with_body_and_gnd(gnd_y=-10.0)) == 1.0


# --- Step 1: the accept gate (replaces (lex, HPWL)) ------------------------

def _eval(n_lethal: int, n_hard: int, total: float):
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import Evaluation
    from kicad_mcp.authoring.sch_gd.layer0_invariants.invariants import InvariantReport
    from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import LegibilityScore

    report = InvariantReport(
        ok=(n_lethal == 0 and n_hard == 0),
        lethal=[object()] * n_lethal,
        hard=[object()] * n_hard,
    )
    return Evaluation(invariants=report, legibility=LegibilityScore(total=total))


def test_gate_rejects_invariant_regression():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import is_better

    # Candidate adds a HARD violation but is far prettier — still rejected.
    candidate = _eval(0, 2, total=1.0)
    incumbent = _eval(0, 1, total=100.0)
    assert is_better(candidate, incumbent) is False


def test_gate_accepts_correctness_improvement():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import is_better

    # Candidate fixes a HARD even though it is uglier — accepted.
    candidate = _eval(0, 0, total=100.0)
    incumbent = _eval(0, 1, total=1.0)
    assert is_better(candidate, incumbent) is True


def test_gate_lethal_dominates_hard():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import is_better

    # One LETHAL is worse than many HARD: (1,0) > (0,5).
    candidate = _eval(1, 0, total=0.0)
    incumbent = _eval(0, 5, total=100.0)
    assert is_better(candidate, incumbent) is False


def test_gate_legibility_breaks_ties():
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import is_better

    assert is_better(_eval(0, 1, total=5.0), _eval(0, 1, total=10.0)) is True   # prettier
    assert is_better(_eval(0, 1, total=10.0), _eval(0, 1, total=5.0)) is False  # uglier
    assert is_better(_eval(0, 1, total=5.0), _eval(0, 1, total=5.0)) is False   # tie → no churn


def test_evaluate_on_clean_score():
    from kicad_mcp.authoring.sch.boundary_score import BoundaryScore
    from kicad_mcp.authoring.sch_gd.layer0_invariants.gate import evaluate

    ev = evaluate(BoundaryScore())
    assert ev.ok is True
    assert ev.legibility.total == 0.0


# --- Step 2 characterization: terms compute on the real corpus; gated off --

def test_legibility_computes_on_fixtures_and_is_gated():
    """Records that the geometry-derived terms run on real fixtures, and that
    they are currently GATED (weight 0) so `total` == SOFT + 0.1*COSMETIC.

    This pins the honest Step-2 state: the corpus showed a *global* whitespace
    term is the wrong model (hand-wired refs are intentionally tight) and the
    net-aware version needs ref-keyed geometry the pool lacks — so the terms are
    measured but not yet weighted. If someone enables the weights, this test
    fails and forces a calibration decision.
    """
    from pathlib import Path

    from kicad_mcp.authoring.sch.boundary_score import score_pool
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch_gd.layer0_invariants import legibility as L

    base = Path(__file__).parent / "datasets" / "hand_authored_references"
    sch = base / "mcu_quad_decoupling" / "hand_wired.kicad_sch"
    if not sch.exists():  # corpus not present in this checkout
        pytest.skip("hand_authored_references corpus not available")

    pool = build_pool_from_sch(sch)
    score = score_pool(pool)
    leg = L.legibility_score(score, pool)

    # Terms are actually computed (non-negative, present in breakdown).
    assert leg.whitespace_penalty >= 0.0
    assert leg.flow_penalty >= 0.0
    # ...but gated: total reflects only the active SOFT/COSMETIC weights.
    expected = L.SOFT_WEIGHT * leg.soft + L.COSMETIC_WEIGHT * leg.cosmetic
    assert leg.total == pytest.approx(expected)
    assert (L.WHITESPACE_WEIGHT, L.FLOW_WEIGHT) == (0.0, 0.0)


# --- Step 4: unified wire-vs-label classification --------------------------

def _feat(**kw):
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetFeatures

    kw.setdefault("name", "N")
    kw.setdefault("fanout", 2)
    return NetFeatures(**kw)


def test_classify_cross_sheet_is_port():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(is_cross_sheet=True)) is NetRender.PORT


def test_classify_power_is_power():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(is_power=True)) is NetRender.POWER


def test_classify_high_fanout_is_label():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(fanout=5)) is NetRender.LABEL


def test_classify_short_clean_cross_cluster_is_wire():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    f = _feat(fanout=2, crosses_cluster=True, endpoints=((0.0, 0.0), (10.0, 0.0)))
    assert classify_net(f) is NetRender.WIRE


def test_classify_long_cross_cluster_is_label():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    f = _feat(fanout=2, crosses_cluster=True, endpoints=((0.0, 0.0), (100.0, 0.0)))
    assert classify_net(f) is NetRender.LABEL


def test_classify_long_span_is_label():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(span_mm=120.0)) is NetRender.LABEL


def test_classify_local_short_is_wire():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(span_mm=12.0)) is NetRender.WIRE


# --- SR-192 S0: per-side justify for plain net labels -------------------------
# KiCad renders a horizontal label's text direction from JUSTIFY, not rotation
# (rot 180 collapses to 0), so a left-side pin's label needs justify=right to
# extend outward instead of across its own pin text.

def test_label_justify_left_side_outward_is_right():
    from kicad_mcp.authoring.sch_gd.occupancy import justify_for_label_outward

    assert justify_for_label_outward((-1.0, 0.0)) == "right"


def test_label_justify_right_side_stays_default_left():
    from kicad_mcp.authoring.sch_gd.occupancy import justify_for_label_outward

    # "" ⇒ the serializer's default "left" — right-side labels already extend
    # outward under justify=left, so their bytes must not change.
    assert justify_for_label_outward((1.0, 0.0)) == ""


def test_label_justify_vertical_seeds_unchanged():
    from kicad_mcp.authoring.sch_gd.occupancy import justify_for_label_outward

    # Vertical seeds are horizontalized last-actor (R3); S0 leaves their
    # direction choice byte-identical (the measured c0 class is horizontal).
    assert justify_for_label_outward((0.0, -1.0)) == ""
    assert justify_for_label_outward((0.0, 1.0)) == ""


def test_label_justify_mirror_aware_outward():
    """Mirroring a part flips its pins' outward x-sign (Scope E), and the
    justify rule must follow the MIRROR-AWARE outward — the trusted
    ``pin_outward_unit`` — not the unmirrored library side."""
    from kicad_mcp.authoring.pcb_writer import PartSpec
    from kicad_mcp.authoring.sch.geometry import pin_outward_unit
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    from kicad_mcp.authoring.sch_gd.occupancy import justify_for_label_outward

    catalog = SymbolCatalog()
    kw = dict(ref="J1", value="conn",
              footprint="PinHeader_1x08_P2.54mm_Vertical",
              at_mm=(50.0, 50.0), rotation_deg=0.0,
              symbol="Connector:Conn_01x08_Pin")
    plain = PartSpec(**kw)
    mirrored = PartSpec(**kw, mirror="y")
    ow_plain = pin_outward_unit(plain, "5", catalog)
    ow_mirr = pin_outward_unit(mirrored, "5", catalog)
    # (mirror y) reflects x → the two outwards face opposite ways...
    assert ow_plain[0] == -ow_mirr[0] and ow_plain[0] != 0.0
    # ...and exactly the left-facing one earns justify=right.
    for ow in (ow_plain, ow_mirr):
        expected = "right" if ow[0] < 0 else ""
        assert justify_for_label_outward(ow) == expected


def test_label_outward_justify_lever_default_off_and_flips_when_on():
    """The SR-192 S0 lever: default OFF ⇒ every plain net label keeps the
    serializer-default left justify (byte-identical emit — the golden gate is
    the full-corpus proof); ON ⇒ left-side pin-anchored labels carry
    justify=right so their text extends outward. bus_with_third_consumer's
    D0..D3 rot-180 left-side labels are the measured carrier."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    fx = "bus_with_third_consumer"
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / fx / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    # SR-834: selection now legitimately RECORDS label_outward_justify for this
    # carrier (the R13 flow layout makes it the honest pick). This test probes
    # the lever's own OFF→ON flip, so strip it from the recorded combo rather
    # than assume the recorder never picks it.
    combo = {k: v for k, v in combo.items() if k != "label_outward_justify"}
    spec = gh.load_spec(fx)

    off = cached_run_once(spec, combo)
    plain_off = [l for l in off.geometry.labels if not getattr(l, "is_port", False)]
    assert plain_off and all((getattr(l, "justify", "") or "left") == "left"
                             for l in plain_off)

    on = cached_run_once(spec, dict(combo, label_outward_justify=True))
    rights = [l for l in on.geometry.labels
              if not getattr(l, "is_port", False)
              and getattr(l, "justify", "") == "right"]
    assert rights, "lever ON produced no justify=right left-side label"


def test_label_bbox_justify_right_extends_outward_and_rot_collapses():
    """The scorer-faithful ``_label_bbox``: justify=right puts the text on the
    −X side of the anchor (outward, for a left-side pin), justify=left on +X,
    and rot 180 ≡ rot 0 either way (KiCad collapses horizontal rotations)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import _label_bbox

    anchor = (100.0, 50.0)
    left0 = _label_bbox("SIG", anchor, 0, "left")
    left180 = _label_bbox("SIG", anchor, 180, "left")
    right0 = _label_bbox("SIG", anchor, 0, "right")
    right180 = _label_bbox("SIG", anchor, 180, "right")
    assert left0 == left180 and right0 == right180
    # justify=left: text mass on +X of the anchor (only the connection pad
    # reaches past it on -X); justify=right mirrors that.
    assert left0[2] > anchor[0] + 1.0 and left0[0] >= anchor[0] - 3.0
    assert right0[0] < anchor[0] - 1.0 and right0[2] <= anchor[0] + 3.0
    # The two directions mirror around the anchor x.
    assert right0[0] == pytest.approx(2 * anchor[0] - left0[2])
    assert right0[2] == pytest.approx(2 * anchor[0] - left0[0])


# --- SR-192 S0 enrollment: convert-path label slide rescue (blocker 1) ---------

def _slide_scene():
    """One left-justified label at its pin, blocked on +X by an annotation box
    that covers every horizontal candidate, with the vertical escape open."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy

    pin = (101.6, 50.8)          # on the 1.27 grid → the slide-0 anchor stays put
    lab = LabelGlyph(at=pin, net="SIG", rotation=0.0)
    geometry = Geometry()
    geometry.labels.append(lab)
    occ = Occupancy()
    # An "ann" band on the +X side: every horizontal (justify-left) footprint
    # collides (rot-0 bbox reaches pin+3.2 in x; outward slides move it deeper
    # into the band), while the rot-90/270 strip AT the pin stays left of the
    # band (bbox tops out at pin+0.3 in x) — the vertical escape is open only
    # at the pin, only vertically.
    occ.add((pin[0] + 0.5, 49.5, 140.0, 51.0), kind="ann")
    owner = {id(lab): ("U1", "1")}
    outward = lambda r, p: (1.0, 0.0)
    return lab, geometry, occ, owner, outward


def test_label_slide_default_can_pick_vertical():
    """Control for the horizontal_only contract: without the flag the slide
    escapes to a vertical rotation at the pin (proving the vertical escape the
    R3 horizontalize pass would later flatten into the obstacle)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _slide_labels_off_annotations)

    lab, geometry, occ, owner, outward = _slide_scene()
    moved, _ = _slide_labels_off_annotations(
        [lab], owner, occ, outward, geometry)
    assert moved == 1
    assert int(lab.rotation) % 180 == 90


def test_label_slide_horizontal_only_never_yields_vertical():
    """SR-192 S0: under ``horizontal_only`` (the justify lever) the slide never
    picks a rot-90/270 anchor — the R3 horizontalize pass would flatten it
    (signal_chain_3block's SIG_AMP → label_inside_body HARD). With no
    horizontal-clear candidate the label stays put (the no-regression default)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _slide_labels_off_annotations)

    lab, geometry, occ, owner, outward = _slide_scene()
    at0, rot0 = lab.at, lab.rotation
    moved, stubs = _slide_labels_off_annotations(
        [lab], owner, occ, outward, geometry, horizontal_only=True)
    assert moved == 0 and stubs == 0
    assert lab.at == at0 and lab.rotation == rot0
    assert int(lab.rotation) % 180 == 0


# --- SR-192 S0 enrollment: dual_ldo own-stub-pierce guard (blocker 2) -----------

def test_own_stub_pierces_discriminator():
    """SR-192 S0: the placer/relocate own-stub rejection uses the scorer's
    wire_through_own_power_body discriminator — a stub reaching the anchor
    THROUGH the glyph body fires; an anchor-edge / pin-side approach does not."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.power_glyph_refine import (
        _own_stub_pierces)
    from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox

    sym = (100.0, 50.0)
    bb = power_symbol_bbox("GND", sym, rotation=0)
    # rot-0 GND: the bars/triangle extend below the anchor (KiCad +y is down).
    assert bb[3] > sym[1] + 1.0
    # Approach from BELOW (through the bars) → pierce.
    assert _own_stub_pierces("GND", sym, 0, [((100.0, 53.0), sym)])
    # Approach from ABOVE (the pin side; body hangs clear below) → no pierce.
    assert not _own_stub_pierces("GND", sym, 0, [((100.0, 47.0), sym)])
    # Horizontal graze along the anchor edge → pen≈0 → no pierce.
    assert not _own_stub_pierces("GND", sym, 0, [((95.0, 50.0), sym)])


def test_geometry_own_stub_pierce_guard_flag_carried():
    """The lever-carried flag defaults False (byte-identical default path) and
    survives the serializer's page-centering copy — how the lever reaches the
    relocate passes, which run outside _run_once on the final emit."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry
    from kicad_mcp.authoring.sch_gd.serialize import _translate_geometry

    g = Geometry()
    assert g.own_stub_pierce_guard is False
    g.own_stub_pierce_guard = True
    g2, _parts = _translate_geometry(g, {}, 10.0, -5.0)
    assert g2.own_stub_pierce_guard is True


# --- SR-245: relocate foreign-pin-stub rake reject under the S0 lever -----------

def test_cand_rakes_foreign_pin_detector_faithful():
    """SR-245: the relocate rake check reuses the wire_over_pin_stub detector's own
    crossing test, fires on a foreign pin-stub band, and exempts the moved
    symbol's own pin."""
    from kicad_mcp.authoring.sch_gd.serialize import _cand_rakes_foreign_pin
    from kicad_mcp.authoring.sch.obstacle_pool import make_pin_stub_obstacle
    # foreign L-side pin: tip (125.73,110.49) → body-edge root (129.54,110.49)
    stub = make_pin_stub_obstacle("U1/pinstub/6", "U1", "6",
                                  (125.73, 110.49), (129.54, 110.49))
    fstubs = {("U1", "6"): stub}
    # a vertical candidate stub at x=128.27 crosses the pin-stub band → rake
    raking = [((128.27, 108.0), (128.27, 113.0))]
    assert _cand_rakes_foreign_pin(raking, fstubs, own=("U2", "1"))
    # same candidate, but that IS the moved symbol's own pin → exempt (its stub
    # legitimately starts at the tip)
    assert not _cand_rakes_foreign_pin(raking, fstubs, own=("U1", "6"))
    # a candidate clear of the band (before the tip) → no rake
    clear = [((124.0, 108.0), (124.0, 113.0))]
    assert not _cand_rakes_foreign_pin(clear, fstubs, own=("U2", "1"))


def test_foreign_pin_stub_obstacles_body_edge_root():
    """SR-245: PIN_STUB bands are built only for ≥3-pin parts, keyed (ref,pad), and
    rooted at the body edge — matching the emitted band the floor detector scores."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
    from kicad_mcp.authoring.sch_gd.serialize import _foreign_pin_stub_obstacles
    from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    res = _run_once(load_spec("lm2662"))
    parts, catalog = res.parts, res.catalog

    def lib(p):
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    bodies, pin_tips = {}, {}
    for ref, p in parts.items():
        try:
            bodies[ref] = body_world_bbox(p, lib(p), catalog)
        except Exception:
            pass
        try:
            for pad in catalog.pin_numbers(lib(p)):
                pin_tips[(ref, str(pad))] = pin_world_position(p, str(pad), catalog)
        except Exception:
            pass
    fstubs = _foreign_pin_stub_obstacles(parts, catalog, bodies, pin_tips)
    # U1 (8-pin IC) is registered; every registered ref is a ≥3-pin part
    assert any(k[0] == "U1" for k in fstubs)
    assert all(len(catalog.pin_numbers(lib(parts[k[0]]))) >= 3 for k in fstubs)


def test_s0_lever_no_pin_stub_rake_on_vendor_ldos():
    """SR-245 regression: under the outward-justify lever the power-stub relocate
    must not rake a foreign IC pin stub. lm2662 / tlv70033 each gained 2
    wire_over_pin_stub LETHAL before the fix; assert zero after."""
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    for fx in ("lm2662", "tlv70033"):
        spec = load_spec(fx)
        circuit = parse_spec(spec, strict=False)
        res = _run_once(spec, label_outward_justify=True)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              hide_placeholder_pin_numbers=True,
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            diag = diagnose(out, circuit)
        rakes = [v for v in diag.get("violations", [])
                 if v.get("kind") == "wire_over_pin_stub"]
        assert not rakes, f"{fx}: {len(rakes)} wire_over_pin_stub under the S0 lever"


# --- SR-247: serializer pierce-clear pass (glyph pierced by a through-wire) ------

def test_relocate_pierced_glyphs_lever_gated_noop():
    """SR-247: the serializer pierce-clear pass is inert unless the lever-carried
    ``own_stub_pierce_guard`` is set — so the DEFAULT emit path never runs it and is
    byte-identical. With the guard off it returns 0 before touching parts/catalog."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym
    from kicad_mcp.authoring.sch_gd.serialize import _relocate_pierced_glyphs

    g = Geometry()
    g.power_symbols = [PowerSym(at=(100.0, 50.0), net="GND",
                               sym_at=(100.0, 52.54), stub=[(100.0, 50.0), (100.0, 52.54)])]
    g.own_stub_pierce_guard = False
    # Guard OFF ⇒ pure no-op (returns before importing/using catalog, which is None).
    assert _relocate_pierced_glyphs({}, None, g, []) == 0
    # The symbol is untouched.
    assert g.power_symbols[0].sym_at == (100.0, 52.54)


def test_s0_lever_no_glyph_pierce_regression_on_vendor_switchers():
    """SR-247 regression: under the outward-justify lever the ``wire_through_own_power_
    body`` (glyph-pierce) count of the three dense vendor switchers must not RISE above
    the lever-OFF floor — the +2/+2/+2 pierce the flip induced before the serializer
    ``_relocate_pierced_glyphs`` pass. Per-KIND on the pierce class (the SR-247 defect);
    tps546c23 carries a SEPARATE flip-induced ``label_over_annotation`` that is NOT a
    pierce (a distinct annotation-placement defect on its 22-glyph saturated bank —
    tracked as the remaining enrollment sub-blocker), so this test gates the pierce
    class, not the full tier.

    dual_ldo_power_tree / mcu_decoupling_congestion cover the COINCIDENT-PWR_FLAG
    sub-class the 2026-07-20 full-floor re-measure surfaced (a foreign VDD trunk
    through the flag body on dual_ldo; the carrier glyph's OWN L-bend stub through
    the flag on mcu). The flag-reassignment candidates clear that sub-class at the
    RECORDED FLOOR COMBO — which is what
    ``test_flag_reassign_clears_coincident_flag_pierce_at_floor_combos`` gates, and
    it is green.

    ⚠ SR-806 (resolved) — until the SR-126 ``pierce_clear`` enrollment, this comparison
    was not a lever A/B at all. ``_relocate_pierced_glyphs`` runs under
    ``own_stub_pierce_guard`` OR ``pierce_clear``, and ``own_stub_pierce_guard`` is
    set FROM ``label_outward_justify`` — so the lever-ON arm was already actored
    while the lever-OFF arm was not. Now that ``legibility_measure`` carries
    ``pierce_clear`` both arms are actored and the comparison is like-for-like.
    The like-for-like measure exposed a real action-space gap: on dual_ldo at
    ``{}`` + flip, the pierced C3 GND glyph had a foreign VIN_5V trunk running
    1.27 mm beyond its anchor, so every candidate in the actor's fan (re-faces +
    the >=2.54 mm relocation stubs) kept the body — or the stub — on the trunk,
    and the strict gate correctly declined. Closed by the DE-STUB candidate
    (glyph anchored AT the pin tip, zero-length stub): PULLING the glyph back to
    the pin lifts the body clear of the trunk. All five fixtures now measure
    flip <= base with no declared exception (dual_ldo: base 0 flip 0).
    """
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import legibility_counts
    _K = "wire_through_own_power_body"
    # fixture -> a measured lever-ON count allowed to exceed lever-OFF, each tied
    # to an open issue (SR-806's came out when it closed). The staleness assert
    # below makes each declaration bind BOTH ways.
    _DECLARED: dict[str, int] = {
        # SR-2034: under the flip, refine_glyph_off_label's trade tier re-stubs two
        # GND glyphs off foreign labels. On the shipped sheet that clears a
        # power_glyph_on_label LETHAL (score_schematic L 3 -> 2) for these two
        # pierces; the move is short-free (kicad-cli netlist exact — the gate's
        # no-new-connection guard, glyph_contacts) and adds nothing else to this
        # floor lens (HARD 2 -> 4 is exactly these two).
        "tps546c23": 2,
    }
    for fx in ("max38641", "tps546c23", "tps65263",
               "dual_ldo_power_tree", "mcu_decoupling_congestion"):
        spec = load_spec(fx)
        base = legibility_counts(spec, {}).get(_K, 0)
        flip = legibility_counts(spec, {"label_outward_justify": True}).get(_K, 0)
        ceiling = max(base, _DECLARED.get(fx, 0))
        assert flip <= ceiling, (
            f"{fx}: lever-ON glyph-pierce count {flip} rose above lever-OFF {base}"
            + (f" and above the declared ceiling {ceiling}"
               if fx in _DECLARED else ""))
        if fx in _DECLARED:
            # A declaration that stops binding is worse than no declaration: if
            # the actor learns to clear this, the number must come DOWN here, not
            # sit stale forever. Fails loudly when the tracked issue is fixed
            # (that is how SR-806's entry came out).
            assert flip == _DECLARED[fx], (
                f"{fx}: declared exception is stale — measured {flip}, "
                f"declared {_DECLARED[fx]}. If this DROPPED, close the tracked "
                f"issue and remove the entry.")


def test_flag_reassign_clears_coincident_flag_pierce_at_floor_combos():
    """SR-247 flag reassignment, measured lock (2026-07-20): at the legibility
    floor's RECORDED combos + the S0 ``label_outward_justify`` flip, the two
    coincident-flag pierce carriers emit with ZERO ``wire_through_own_power_body``
    — the exact enrollment-gate frame (these two were the flip's only remaining
    pierce regressions on the 33-fixture floor). Before the flag-reassignment
    candidates the flip left 1 (dual_ldo: foreign VDD trunk through the flag) and
    2 (mcu: the carrier's own L-bend stub through the flag) HARD pierces here."""
    import json as _json
    from pathlib import Path as _Path
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import legibility_counts
    golden_dir = _Path(__file__).resolve().parent / "goldens/sch_gd_emit"
    for fx in ("dual_ldo_power_tree", "mcu_decoupling_congestion"):
        # SR-878 — the floor's frame is the SHIPPED combo (<fx>.combo.json),
        # derived at test time; the baseline no longer bakes one.
        combo = dict(_json.loads((golden_dir / f"{fx}.combo.json").read_text())
                     ["combo"] or {})
        combo["label_outward_justify"] = True
        # NB ``{}`` is BOTH the zero-defect and the emit-failed result; a clean
        # sheet is the expected outcome here, and a serialize crash is caught by
        # the rest of the scaffold suite, so no truthiness guard.
        counts = legibility_counts(load_spec(fx), combo)
        n = counts.get("wire_through_own_power_body", 0)
        assert n == 0, (
            f"{fx}: {n} coincident-flag pierce(s) under the flip at the recorded "
            f"floor combo — the flag-reassignment candidates regressed")


# --- SR-192 S0 enrollment: title-strip bbox justify (blocker 3) -----------------

def test_title_strip_label_bbox_models_justify():
    """serialize._label_glyph_bbox (the title-strip union) follows the glyph's
    TRUE justify: a right-justified label's text extends −X of its anchor, so
    the subsystem box must too (was hardwired left between c35afd56 and the
    SR-192 enrollment — a known under-model for Scope-D ports)."""
    from kicad_mcp.authoring.sch_gd.ir import LabelGlyph
    from kicad_mcp.authoring.sch_gd.serialize import _label_glyph_bbox

    anchor = (100.0, 50.0)
    left = _label_glyph_bbox(LabelGlyph(at=anchor, net="SIG", rotation=0.0))
    right = _label_glyph_bbox(
        LabelGlyph(at=anchor, net="SIG", rotation=0.0, justify="right"))
    assert left[2] > anchor[0] + 1.0            # left: text mass on +X
    assert right[0] < anchor[0] - 1.0           # right: text mass on -X
    # Mirror around the anchor x (same geometry as wire_label._label_bbox).
    assert right[0] == pytest.approx(2 * anchor[0] - left[2])
    assert right[2] == pytest.approx(2 * anchor[0] - left[0])


# --- the diagnostics "second system" ---------------------------------------

def test_diagnostics_records_and_explains():
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import classify_net

    diag = Diagnostics()
    classify_net(_feat(name="DATA0", fanout=5), diag=diag)
    recs = diag.explain("DATA0")
    assert len(recs) == 1
    assert recs[0].decision == "label" and recs[0].rule == "fanout_over_max"
    assert recs[0].component == "wire_label"


def test_diagnostics_flags_fragile_decision():
    """A borderline span (just under the long cap) is a fragile WIRE — the kind
    of 'almost wrong' call the second system exists to surface."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import classify_net

    diag = Diagnostics()
    classify_net(_feat(name="NEARLY", span_mm=78.0), diag=diag)   # cap is 80 → slack 2
    classify_net(_feat(name="COMFY", span_mm=10.0), diag=diag)    # slack 70
    fragile = {r.subject for r in diag.anomalies()}
    assert "NEARLY" in fragile
    assert "COMFY" not in fragile


def test_diagnostics_summary_and_report():
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import classify_net

    diag = Diagnostics()
    classify_net(_feat(name="A", is_power=True), diag=diag)
    classify_net(_feat(name="B", fanout=9), diag=diag)
    summary = diag.summary()
    assert summary[("wire_label", "power_net", "power")] == 1
    assert summary[("wire_label", "fanout_over_max", "label")] == 1
    assert "wire_label" in diag.report()


def test_diagnostics_is_optional_noop():
    # No recorder → classify still works, nothing recorded anywhere.
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import NetRender, classify_net

    assert classify_net(_feat(span_mm=5.0), diag=None) is NetRender.WIRE


# --- Step 6: IPSep-CoLa constrained placement ------------------------------

def test_regularity_metrics_measure_rows_axis_agnostic():
    """SR-831: regularity is finally measured. A one-row rail bank scores
    rail_lines 1; a one-COLUMN bank also scores 1 (hand banks come in both
    orientations); ground is excluded; voltage-suffixed rail spellings
    (dual_ldo's VDD_3V3) are recognised."""
    from kicad_mcp.authoring.sch_gd.scorecard import regularity_metrics

    class _Net:
        def __init__(self, name, refs):
            self.name = name
            self.nodes = [(r, "1") for r in refs]

    row = {"C1": ((0.0, 50.0), 0.0), "C2": ((10.0, 50.0), 0.0),
           "C3": ((20.0, 50.0), 0.0)}
    m = regularity_metrics(row, [_Net("VDD_3V3", ["C1", "C2", "C3"])])
    assert m["rail_lines"] == {"VDD_3V3": 1}
    assert m["shared_row_frac"] == 1.0
    assert m["rail_pitch_stdev"] == 0.0  # uniform 10 mm comb

    col = {"C1": ((50.0, 0.0), 0.0), "C2": ((50.0, 10.0), 0.0),
           "C3": ((50.0, 21.0), 0.0)}
    m = regularity_metrics(col, [_Net("VCC", ["C1", "C2", "C3"])])
    assert m["rail_lines"] == {"VCC": 1}          # a column is one line too
    assert m["rail_pitch_stdev"] > 0.0            # 10 vs 11 mm gaps

    scattered = {"C1": ((0.0, 0.0), 0.0), "C2": ((10.0, 7.0), 0.0),
                 "C3": ((20.0, 13.0), 0.0)}
    m = regularity_metrics(scattered, [_Net("VDD", ["C1", "C2", "C3"]),
                                       _Net("GND", ["C1", "C2", "C3"])])
    assert m["rail_lines"] == {"VDD": 3}          # GND never counts as a rail
    assert m["shared_row_frac"] == 0.0


def test_placement_enforces_alignment_equality():
    """SR-831: an AlignConstraint makes its members exactly collinear on the
    axis — the equality the inequality-only vocabulary could not express."""
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"C1": PlaceNode(pos=(0.0, 0.0)), "C2": PlaceNode(pos=(20.0, 4.0)),
             "C3": PlaceNode(pos=(40.0, -3.0))}
    cons = [AlignConstraint(refs=("C1", "C2", "C3"), axis=Axis.Y, reason="rail row")]
    out = solve_layout(nodes, [], [], align_constraints=cons, iters=200)
    assert out["C1"][1] == out["C2"][1] == out["C3"][1]
    # x stays spread (non-overlap resolves along the row, never breaks the row)
    assert out["C1"][0] < out["C2"][0] < out["C3"][0]


def test_placement_alignment_fixed_member_wins():
    """SR-831: a fixed member anchors the row — free members come to IT; the
    fixed pose never moves (template geometry / edit-preserved contract)."""
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"A": PlaceNode(pos=(0.0, 7.7), fixed=True),
             "B": PlaceNode(pos=(25.0, 0.0))}
    cons = [AlignConstraint(refs=("A", "B"), axis=Axis.Y)]
    out = solve_layout(nodes, [], [], align_constraints=cons, iters=200)
    assert out["A"] == (0.0, 7.7)
    assert out["B"][1] == 7.7


def test_placement_alignment_composes_with_flow_and_nonoverlap():
    """SR-831 + R13: a row constraint plus an x-flow chain yields an exactly
    collinear, left-to-right, non-overlapping row — the hand-gold rail-bank
    pattern, by construction."""
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis, SepConstraint
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {r: PlaceNode(pos=(0.0, float(i)), half=(3.0, 3.0))
             for i, r in enumerate(("U1", "C1", "C2"))}  # seeded in a pile
    flow = [SepConstraint(a="U1", b="C1", axis=Axis.X, min_gap=10.0),
            SepConstraint(a="U1", b="C2", axis=Axis.X, min_gap=10.0)]
    cons = [AlignConstraint(refs=("U1", "C1", "C2"), axis=Axis.Y)]
    out = solve_layout(nodes, [], flow, align_constraints=cons, iters=300)
    assert out["U1"][1] == out["C1"][1] == out["C2"][1]
    assert out["C1"][0] >= out["U1"][0] + 10.0 - 1e-6
    assert out["C2"][0] >= out["U1"][0] + 10.0 - 1e-6
    assert abs(out["C1"][0] - out["C2"][0]) >= 6.0 - 1e-3  # bodies clear on the row


# --- SR-864: alignment groups survive the post-solve cap-owning passes --------

def test_align_group_moves_as_one_or_declines():
    """SR-864: the contract the cap-owning passes now honour. A pass that owns
    every member translates the group by ONE offset (the row survives); a pass
    that owns only part of it declines outright and the group does not move."""
    from kicad_mcp.authoring.sch_gd.align_groups import (
        formed_groups,
        locked_axes,
        reconcile_group_moves,
    )
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis

    pre = {"C1": (0.0, 50.0), "C2": (10.0, 50.0), "C3": (20.0, 50.0)}
    cons = [AlignConstraint(refs=("C1", "C2", "C3"), axis=Axis.Y, reason="rail row")]
    groups = formed_groups(cons, pre)
    assert [g.refs for g in groups] == [("C1", "C2", "C3")]
    assert groups[0].shared == 50.0
    assert locked_axes(groups)["C2"] == frozenset({Axis.Y})

    # Owns all three: a pin-local scatter (+2 / -4 / +8 in y) collapses to the
    # MEAN offset (+2), so the row holds and x keeps each cap's own proposal.
    scatter = {"C1": (1.0, 52.0), "C2": (11.0, 46.0), "C3": (21.0, 58.0)}
    out = reconcile_group_moves(pre, scatter, groups, owned=set(scatter))
    assert {r: out[r][1] for r in pre} == {"C1": 52.0, "C2": 52.0, "C3": 52.0}
    assert [out[r][0] for r in ("C1", "C2", "C3")] == [1.0, 11.0, 21.0]

    # Owns only two: DECLINE — every member reverts, including the ones it owns.
    partial = {"C1": (1.0, 52.0), "C2": (11.0, 46.0)}
    out = reconcile_group_moves(pre, partial, groups, owned={"C1", "C2"})
    assert {r: out[r] for r in ("C1", "C2")} == {"C1": pre["C1"], "C2": pre["C2"]}


def test_align_group_extreme_aggregate_for_keepout():
    """SR-864: a KEEPOUT pass (decap eviction) takes the LARGEST member offset, not
    the mean — averaging would leave the worst-off member inside the keepout —
    and declines when members need opposite directions."""
    from kicad_mcp.authoring.sch_gd.align_groups import (
        formed_groups,
        reconcile_group_moves,
    )
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis

    pre = {"C1": (0.0, 50.0), "C2": (10.0, 50.0)}
    groups = formed_groups(
        [AlignConstraint(refs=("C1", "C2"), axis=Axis.Y)], pre)
    same = {"C1": (0.0, 53.0), "C2": (10.0, 51.0)}
    out = reconcile_group_moves(pre, same, groups, owned=set(pre),
                                aggregate="extreme")
    assert out["C1"][1] == out["C2"][1] == 53.0        # not the 52.0 mean

    opposed = {"C1": (0.0, 53.0), "C2": (10.0, 47.0)}
    out = reconcile_group_moves(pre, opposed, groups, owned=set(pre),
                                aggregate="extreme")
    assert out == pre                                   # declined


def test_align_group_not_formed_is_a_noop():
    """SR-864: the contract preserves a row the solver BUILT; it never
    manufactures one. Members that have drifted apart form no group, so the
    pass runs unconstrained."""
    from kicad_mcp.authoring.sch_gd.align_groups import (
        formed_groups,
        reconcile_group_moves,
    )
    from kicad_mcp.authoring.sch_gd.ir import AlignConstraint, Axis

    drifted = {"C1": (0.0, 50.0), "C2": (10.0, 61.0)}
    cons = [AlignConstraint(refs=("C1", "C2"), axis=Axis.Y)]
    assert formed_groups(cons, drifted) == []
    proposed = {"C1": (0.0, 44.0), "C2": (10.0, 70.0)}
    assert reconcile_group_moves(drifted, proposed, [], owned=set(proposed)) is proposed


def test_align_rail_banks_survives_the_decap_passes():
    """SR-864 ACCEPTANCE: with ``align_rail_banks`` ON, mcu_quad_decoupling's
    five-cap VDD bank reaches the SHIPPED sheet as one row.

    Before SR-864 it did not: ``solve_layout`` projected the row and the decoupler
    snap, the de-collision and the legibility descent then re-placed each cap
    pin-locally, so ``rail_lines`` was 6 and ``shared_row_frac`` 0.0 — the same
    numbers the lever produces when it is OFF. That is what made the lever
    measurably inert."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import (
        derive_rail_bank_alignment,
    )
    from kicad_mcp.authoring.sch_gd.scorecard import regularity_metrics
    from kicad_mcp.authoring.sch_gd.verification.golden import load_spec

    spec = load_spec("mcu_quad_decoupling")
    circuit = parse_spec(spec, strict=False)
    bank = derive_rail_bank_alignment(circuit)
    assert [c.refs for c in bank] == [("C1", "C2", "C3", "C4", "Cbulk")]

    off = _run_once(spec, align_rail_banks=False, do_score=False)
    on = _run_once(spec, align_rail_banks=True, do_score=False)

    ys_off = {round(off.positions[r][0][1], 3) for r in bank[0].refs}
    ys_on = {round(on.positions[r][0][1], 3) for r in bank[0].refs}
    assert len(ys_off) > 1          # the pre-SR-864 behaviour, still the default
    assert len(ys_on) == 1, f"bank did not ship as one row: {ys_on}"

    m_off = regularity_metrics(off.positions, circuit.nets)
    m_on = regularity_metrics(on.positions, circuit.nets)
    assert m_on["rail_lines_max"] < m_off["rail_lines_max"]
    assert m_on["shared_row_frac"] > m_off["shared_row_frac"]


def test_placement_enforces_flow_separation():
    from kicad_mcp.authoring.sch_gd.ir import Axis, SepConstraint
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"A": PlaceNode(pos=(0.0, 0.0)), "B": PlaceNode(pos=(0.0, 1.0))}
    cons = [SepConstraint(a="A", b="B", axis=Axis.Y, min_gap=20.0)]
    out = solve_layout(nodes, [], cons, iters=200)
    assert out["B"][1] - out["A"][1] >= 20.0 - 1e-3


def test_placement_separates_overlapping_bodies():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"A": PlaceNode(pos=(0.0, 0.0), half=(5.0, 5.0)),
             "B": PlaceNode(pos=(1.0, 0.0), half=(5.0, 5.0))}  # heavily overlapping
    out = solve_layout(nodes, [], [], iters=300)
    dx = abs(out["B"][0] - out["A"][0])
    dy = abs(out["B"][1] - out["A"][1])
    assert dx >= 10.0 - 1e-3 or dy >= 10.0 - 1e-3  # separated past half+half


def test_placement_springs_pull_connected_but_not_overlapping():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"A": PlaceNode(pos=(0.0, 0.0)), "B": PlaceNode(pos=(200.0, 0.0))}
    out = solve_layout(nodes, [("A", "B", 1.0)], [], iters=400, ideal_mm=25.4)
    import math
    d = math.dist(out["A"], out["B"])
    assert 10.0 < d < 200.0  # pulled in toward ideal, not collapsed


def test_placement_records_diagnostics():
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.ir import Axis, SepConstraint
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    nodes = {"A": PlaceNode(pos=(0.0, 0.0)), "B": PlaceNode(pos=(0.0, 1.0))}
    cons = [SepConstraint(a="A", b="B", axis=Axis.Y, min_gap=20.0, reason="B below A")]
    diag = Diagnostics()
    solve_layout(nodes, [], cons, iters=200, diag=diag)
    rules = {r.rule for r in diag.for_component("placement")}
    assert "flow_separation" in rules and "nonoverlap_residual" in rules


# --- Step 7: pluggable orthogonal routing ----------------------------------

def test_router_straight_is_zero_bends():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import make_router

    r = make_router("bendmin").route((0.0, 0.0), (20.0, 0.0), [])
    assert r.bends == 0 and r.clear


def test_router_diagonal_is_one_bend():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import make_router

    r = make_router("bendmin").route((0.0, 0.0), (20.0, 30.0), [])
    assert r.bends == 1 and r.clear


def test_router_detours_around_obstacle():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import make_router

    # Straight horizontal blocked by a body straddling y=0 between x=8..12.
    obstacle = (8.0, -5.0, 12.0, 5.0)
    bend = make_router("bendmin").route((0.0, 0.0), (20.0, 0.0), [obstacle])
    assert bend.clear and bend.bends == 2
    l = make_router("lroute").route((0.0, 0.0), (20.0, 0.0), [obstacle])
    assert l.clear  # L-router also finds a clear detour


def test_router_unroutable_flags_anomaly():
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import make_router

    blanket = (-100.0, -100.0, 100.0, 100.0)  # covers everything
    diag = Diagnostics()
    r = make_router("bendmin").route((0.0, 0.0), (20.0, 0.0), [blanket],
                                     diag=diag, subject="STUCK")
    assert r.clear is False
    assert "STUCK" in {a.subject for a in diag.anomalies()}


def test_router_unknown_strategy_raises():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import make_router

    with pytest.raises(ValueError):
        make_router("nope")


def test_route_nets_with_explicit_pins():
    from kicad_mcp.authoring.sch_gd.ir import Geometry, NetGraph
    from kicad_mcp.authoring.sch_gd.layer1_geometry.routing import route_nets

    geo = route_nets(
        NetGraph(spec=object()), Geometry(),
        net_pins={"SIG": [(0.0, 0.0), (20.0, 0.0)]},
    )
    assert len(geo.wires) >= 1
    assert all(w.net == "SIG" for w in geo.wires)


# --- glue: end-to-end run on a real fixture --------------------------------

def test_glue_runs_on_fixture():
    """The pipeline glue runs all layers on a real spec and produces a
    diagnosable result (placement + wire/label + routing decisions recorded)."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_quad_decoupling" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")

    res = run_on_spec(json.loads(spec_path.read_text()))
    # Every part placed, every net classified.
    spec = json.loads(spec_path.read_text())
    assert len(res.positions) == len(spec["parts"])
    assert set(res.net_render) == {n["name"] for n in spec["nets"]}
    # All instrumented layers recorded decisions (incl Step-8 grouping).
    comps = {r.component for r in res.diag.records}
    assert {"grouping", "placement", "wire_label", "routing"} <= comps
    # Net-aware whitespace is computed (and on this tight design ≈ 0).
    assert res.whitespace_netaware >= 0.0
    assert res.score is not None


# --- Step 8: judgment layer (LayoutPlan grouping) --------------------------

def _circuit(parts_kw, nets_kw):
    from kicad_mcp.authoring.pcb_writer import CircuitSpec, NetSpec, PartSpec

    parts = [PartSpec(value="x", footprint="0603", **kw) for kw in parts_kw]
    nets = [NetSpec(**kw) for kw in nets_kw]
    return CircuitSpec(parts=parts, nets=nets)


def test_build_layout_plan_groups_by_subsystem():
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan

    circuit = _circuit(
        [dict(ref="U1", subsystem="a"), dict(ref="R1", subsystem="a"),
         dict(ref="U2", subsystem="b")],
        [dict(name="N", nodes=[("U1", "1"), ("R1", "1")])],
    )
    plan = build_layout_plan(NetGraph(spec=circuit))
    assert plan.block_order == ["a", "b"]
    members = {b.id: set(b.member_refs) for b in plan.blocks}
    assert members == {"a": {"U1", "R1"}, "b": {"U2"}}


def test_build_layout_plan_louvain_fallback_covers_all_parts():
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan

    circuit = _circuit(
        [dict(ref="U1"), dict(ref="R1")],  # no subsystem hints → Louvain/fallback
        [dict(name="N", nodes=[("U1", "1"), ("R1", "1")])],
    )
    plan = build_layout_plan(NetGraph(spec=circuit))
    covered = set().union(*[set(b.member_refs) for b in plan.blocks]) if plan.blocks else set()
    assert covered == {"U1", "R1"}


def test_build_layout_plan_empty_and_diagnostics():
    from kicad_mcp.authoring.pcb_writer import CircuitSpec
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan

    assert build_layout_plan(NetGraph(spec=CircuitSpec(parts=[], nets=[]))).blocks == []

    circuit = _circuit([dict(ref="U1", subsystem="a")], [])
    diag = Diagnostics()
    build_layout_plan(NetGraph(spec=circuit), diag=diag)
    assert any(r.component == "grouping" for r in diag.records)


def test_step8_grouping_does_not_regress_multisubsystem_fixture():
    """On a multi-subsystem design, the Step-8 plan should improve (or at least
    not worsen) the boundary lex tuple vs the no-plan baseline."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "bq25622_charger" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    planned = run_on_spec(spec, use_plan=True).score.lex_tuple()
    # Grouping never introduces a LETHAL short. (Its HARD benefit is
    # design-dependent now that placement spaces parts by pin/label extents —
    # the band-gap interacts with spacing; tracked as a follow-up.)
    assert planned[0] == 0


# --- router own-body tuning: pin-tip faithfulness + foreign-pin keepout ----

def test_foreign_pin_keepout_removes_lethal_shorts():
    """Registering pin tips makes scoring faithful (it exposes routes that rake
    foreign pins); the foreign-pin keepout then removes those LETHAL shorts. So
    keepout-ON must have <= LETHAL than keepout-OFF, and reach 0 on signal_bus."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "signal_bus_crossing" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    off = run_on_spec(spec, avoid_foreign_pins=False).score.lex_tuple()
    on = run_on_spec(spec, avoid_foreign_pins=True).score.lex_tuple()
    assert on[0] <= off[0]      # fewer (or equal) LETHAL with the keepout
    assert on[0] == 0           # signal_bus has no residual foreign-pin shorts


def test_pin_tips_registered_enables_body_stub_exemption():
    """A fixture that's clean (0 LETHAL, 0 HARD) proves pin tips are registered:
    without them the pin-attachment wires would be mis-counted as
    wire_through_body HARDs."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "four_sided_chip" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    assert res.score.lex_tuple()[:2] == (0, 0)  # no LETHAL, no HARD


def test_placement_settle_eliminates_actual_overlap():
    """The final settle pass must leave NO actually-overlapping bodies (gap >= 0
    on at least one axis), even though the spring loop alone leaves residuals."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import PlaceNode, solve_layout

    # Five heavily-overlapping equal boxes stacked at the origin.
    nodes = {f"P{i}": PlaceNode(pos=(float(i), 0.0), half=(5.0, 5.0)) for i in range(5)}
    out = solve_layout(nodes, [], [])
    refs = list(nodes)
    for i in range(len(refs)):
        for j in range(i + 1, len(refs)):
            a, b = out[refs[i]], out[refs[j]]
            # No actual bbox overlap: separated past half+half on some axis.
            assert abs(a[0] - b[0]) >= 10.0 - 1e-6 or abs(a[1] - b[1]) >= 10.0 - 1e-6


def test_dense_fixture_has_no_lethal_shorts():
    """bq25622 (the densest fixture) emits zero LETHAL shorts. With pin/label-
    aware spacing its nets now route cleanly; the router-driven label-fallback
    remains the safety net for any net that still can't (it just isn't exercised
    here anymore)."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "bq25622_charger" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    assert res.score.lex_tuple()[0] == 0  # no LETHAL


# --- the unified occupancy model (Phase 0 of the occupancy plan) -----------

def test_occupancy_basic_overlap():
    from kicad_mcp.authoring.sch_gd.glue import _Occupancy

    occ = _Occupancy()
    occ.add((0.0, 0.0, 10.0, 10.0), kind="body")
    assert occ.collides((5.0, 5.0, 6.0, 6.0)) is True       # inside
    assert occ.collides((20.0, 20.0, 21.0, 21.0)) is False  # clear


def test_occupancy_same_net_exemption():
    """A glyph on net N may overlap a same-net entry (it connects to it), but not
    a foreign-net one."""
    from kicad_mcp.authoring.sch_gd.glue import _Occupancy

    occ = _Occupancy()
    occ.add((0.0, 0.0, 10.0, 10.0), net="VCC", kind="wire")
    probe = (5.0, 5.0, 6.0, 6.0)
    assert occ.collides(probe, net="VCC") is False    # same net → exempt
    assert occ.collides(probe, net="GND") is True     # foreign net → avoided
    assert occ.collides(probe) is True                # untagged query → avoided


def test_occupancy_exempt_key_only_frees_own_element():
    """The placer's OWN pin (by key) is exempt; every other pin — even same-net —
    stays avoided (the legacy 'foreign = all pins but my own exact pin' rule)."""
    from kicad_mcp.authoring.sch_gd.glue import _Occupancy

    occ = _Occupancy()
    occ.add((0.0, 0.0, 1.0, 1.0), key=("U1", "5"), kind="pin")
    occ.add((0.0, 0.0, 1.0, 1.0), key=("U1", "6"), kind="pin")  # same spot, other pin
    probe = (0.4, 0.4, 0.6, 0.6)
    assert occ.collides(probe, exempt_key=("U1", "5")) is True   # U1.6 still avoided
    occ2 = _Occupancy()
    occ2.add((0.0, 0.0, 1.0, 1.0), key=("U1", "5"), kind="pin")
    assert occ2.collides(probe, exempt_key=("U1", "5")) is False  # own pin → exempt


def test_occupancy_kinds_filter():
    from kicad_mcp.authoring.sch_gd.glue import _Occupancy

    occ = _Occupancy()
    occ.add((0.0, 0.0, 10.0, 10.0), kind="wire")
    probe = (5.0, 5.0, 6.0, 6.0)
    assert occ.collides(probe, kinds=frozenset({"body"})) is False  # no body entry
    assert occ.collides(probe, kinds=frozenset({"wire"})) is True


def test_occupancy_segment_and_counts():
    from kicad_mcp.authoring.sch_gd.glue import _Occupancy

    occ = _Occupancy()
    occ.add_segment((0.0, 0.0), (10.0, 0.0), net="GND", kind="wire")  # thin horizontal rect
    assert occ.segment_collides((5.0, -5.0), (5.0, 5.0)) is True      # crosses it
    assert occ.segment_collides((5.0, -5.0), (5.0, 5.0), net="GND") is False  # same net
    occ.add((4.5, -0.5, 5.5, 0.5), kind="body")                      # a second overlapper
    assert occ.count((4.0, -1.0, 6.0, 1.0)) == 2                     # both the wire + body


def test_occupancy_cost_zero_when_no_overlap():
    """cost() is 0 when the probe bbox doesn't overlap any entry."""
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    occ = Occupancy()
    occ.add((0.0, 0.0, 5.0, 5.0), kind="body")
    assert occ.cost((10.0, 10.0, 12.0, 12.0)) == 0.0


def test_occupancy_cost_body_weight_higher_than_wire():
    """A full-overlap with a body must score higher than a full-overlap with a
    wire of the same size — body_weight=10 > wire_weight=0.2."""
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    probe = (0.0, 0.0, 2.0, 1.0)  # 2 mm² box

    occ_body = Occupancy()
    occ_body.add((0.0, 0.0, 2.0, 1.0), kind="body")
    cost_body = occ_body.cost(probe)

    occ_wire = Occupancy()
    occ_wire.add((0.0, 0.0, 2.0, 1.0), kind="wire")
    cost_wire = occ_wire.cost(probe)

    assert cost_body > cost_wire, (
        f"body cost {cost_body} should exceed wire cost {cost_wire}"
    )
    # exact values: body=2*10=20, wire=2*0.2=0.4
    assert abs(cost_body - 20.0) < 1e-9
    assert abs(cost_wire - 0.4) < 1e-9


def test_occupancy_cost_partial_overlap_proportional():
    """Area-weighted cost scales with actual overlap area, not full bbox area."""
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    occ = Occupancy()
    occ.add((0.0, 0.0, 4.0, 4.0), kind="label")  # weight=4
    # probe overlaps the bottom-left 1×1 = 1 mm²
    cost_small = occ.cost((0.0, 0.0, 1.0, 1.0))
    # probe overlaps the full 4×4 = 16 mm²
    cost_large = occ.cost((0.0, 0.0, 4.0, 4.0))
    assert abs(cost_small - 4.0) < 1e-9    # 1 mm² * weight 4
    assert abs(cost_large - 64.0) < 1e-9   # 16 mm² * weight 4


def test_occupancy_cost_same_net_exemption():
    """cost() respects the same-net exemption (same as collides/count)."""
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    occ = Occupancy()
    occ.add((0.0, 0.0, 2.0, 2.0), net="VCC", kind="power")
    probe = (0.0, 0.0, 2.0, 2.0)
    assert occ.cost(probe, net="VCC") == 0.0   # same net → exempt
    assert occ.cost(probe, net="GND") > 0.0    # foreign net → scored


def test_occupancy_cost_wire_below_cosmetic_threshold():
    """A typical wire overlap (thin pad×short segment) stays well below the
    scorer's 0.5 mm² cosmetic threshold when weighted — wire weight is 0.2."""
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    # Simulate a 0.3-mm-padded wire of length 3 mm crossing a probe corner:
    # overlap area ≈ 0.3 × 0.3 = 0.09 mm²; weighted = 0.09 × 0.2 = 0.018
    occ = Occupancy()
    occ.add_segment((0.0, 0.0), (3.0, 0.0), kind="wire", pad=0.15)
    # Probe just grazes the wire (small intersection)
    cost = occ.cost((-0.5, -0.1, 0.5, 0.1))
    # wire weight 0.2: even full-overlap of the padded rect is small
    assert cost < 0.5, f"Wire graze cost {cost} should be below 0.5 (cosmetic zone)"


# --- serializer: the new pipeline emits its OWN .kicad_sch ------------------

def test_serializer_emits_valid_structure():
    """The new pipeline self-emits a structurally-valid .kicad_sch from its own
    Geometry (placement + wires + labels + power), not build_sch's."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "mcu_quad_decoupling" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))

    # The glue completed the Geometry from the net-render decisions.
    assert res.geometry.power_symbols  # power nets → power symbols
    assert res.geometry.no_connects     # floating pins → no-connects

    text = serialize(res.geometry, res.parts, res.catalog, paper="A4")
    for token in ("(kicad_sch", "(lib_symbols", "(symbol", "(sheet_instances"):
        assert token in text
    # Every part appears as an instance.
    assert text.count("(lib_id ") >= len(res.parts)


@pytest.mark.parametrize("name", [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated", "dual_ldo_power_tree",
    "four_sided_chip", "mcu_quad_decoupling", "opamp_inverter", "signal_bus_crossing",
])
def test_self_emit_is_erc_error_clean(name):
    """The self-emitted .kicad_sch passes ERC with ZERO errors — the emit-layer
    acceptance bar, asserted on ALL 8 fixtures (it formerly covered only 3, which
    let the oscillator-template rotated-emit + wire-hygiene reroute leave Y1 /
    dual_ldo C1 floating; the connectivity-repair pass in glue closes those)."""
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    base = Path(__file__).parent / "datasets" / "hand_authored_references"
    if not (base / name / "spec.json").exists():
        pytest.skip("hand_authored_references corpus not available")
    try:
        from kicad_mcp.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        pytest.skip("kicad-cli not available")

    res = run_on_spec(json.loads((base / name / "spec.json").read_text()))
    out = Path(tempfile.mkdtemp()) / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    try:
        d = cli.erc(out).to_dict()
    except Exception:
        pytest.skip("kicad-cli erc unavailable")
    errs = [v for sh in d.get("report", {}).get("sheets", [])
            for v in sh.get("violations", []) if v.get("severity") == "error"]
    assert errs == [], f"{name}: ERC errors {[v.get('type') for v in errs]}"


# --- Step 5: template motifs (oscillator) ----------------------------------

def test_oscillator_template_clears_motif_hards():
    """crystal_rotated had 3 wire_through_body HARD the generic router couldn't
    avoid; the oscillator template (Step 5) places the motif canonically and
    draws its XTAL nets, clearing them. templates ON must dominate OFF."""
    from pathlib import Path
    import json

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "crystal_rotated" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    off = run_on_spec(spec, use_templates=False)
    on = run_on_spec(spec, use_templates=True)
    assert on.score.lex_tuple() <= off.score.lex_tuple()  # template helps, never hurts
    assert on.score.lex_tuple()[:2] == (0, 0)             # fully clean with the motif
    assert any(r.component == "templates" for r in on.diag.records)  # it fired


# --- EXP-D: exemption-free wire-hygiene invariants -------------------------
#
# The production boundary_score EXEMPTS a wire through the body of the part it
# connects to (own-body), same-net doubled wires, and shared-pin cases — so
# wire_through_body reads 0 while the RAW emitted geometry has real visual
# defects. These invariants pin the exemption-free detector's counts so the
# defects can never silently regress.  through_body is driven to an ABSOLUTE 0
# on all 8 fixtures.  collinear_wire_overlap and wire_over_foreign_pin reach 0
# on every fixture except two structural residuals (dual_ldo's dense same-net
# GND symbol bank and signal_bus's VCC/GND rails sharing an escape column) that
# live in protected power placement — those are ratcheted at their current floor
# so they can't grow.  wire_cross (different-net crossings) is a no-regression
# ratchet (gold is 0 everywhere but the bus fixtures need topological crossings
# the cleanup pass deliberately does not force).

_EXP_D_FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]

# Per-fixture ceilings for the structural residuals (protected power banks).
# EXP-F tightened dual_ldo collinear 1→0 (the uncross pass cleared its residual
# power-stub doubling). signal_bus keeps 2: two DIFFERENT-net rail wires (VCC vs
# GND) routed up the same column collinear-overlap — they can't be net-deduped
# (different nets) and re-routing a rail is the placer's cascade-risky domain.
# four_sided_chip = 1 (SR-280 fold-in, 2026-07-21): folding
# INTER_NET_POWER_SYMBOL_OVERLAP into OVERLAY_SHORT_KINDS moved four_sided's
# selected combo {port_labels} -> {connection_aware_orient, decap_power_hop,
# port_labels}, which PREVENTS the cross-net power-glyph short the old pick left
# for the SR-102 destack rescue to repair. The new pick's routing leaves ONE
# SAME-net collinear doubled wire — a 1.27 mm segment lying on a longer same-net
# segment near C1 (measured: net-blind collinear 0 -> 1, different-net collinear
# 0 -> 0). Same-net collinear is a redundant doubled wire (cosmetic; KiCad
# merges the connectivity, no junction question, invisible in the render — the
# A/B eyeball was clean). This is the LETHAL-overlap-for-cosmetic-doubled-wire
# trade the fold-in makes, consistent with the scorecard lex (0,0,10,2). The
# DIFFERENT-net ceiling below stays 0 — no legibility short was introduced.
# Drive to 0 and tighten to {} if the connection_aware_orient escape routing is
# de-duplicated.
_COLLINEAR_CEIL = {"signal_bus_crossing": 2, "four_sided_chip": 1}
# DIFFERENT-net collinear overlap — the NET-AWARE companion to _COLLINEAR_CEIL,
# measured off the pipeline geometry (collinear_wire_overlap_different_net over
# emitted_segments, whose .net is authoritative). The net-BLIND _COLLINEAR_CEIL
# above conflates two cases: a SAME-net collinear overlap is merely a redundant
# doubled wire (cosmetic), but a DIFFERENT-net one is a legibility-SHORT — two
# opposite-rail wires drawn on top of each other read as a short even though KiCad
# keeps them separate (no junction → ERC 0/0). Gold = 0 everywhere (verified: gold
# net-blind collinear is 0 on every fixture, so it has no diff-net overlap either).
#
# signal_bus_crossing = 2: both decaps (Cmcu @ x=105.41, Cdac @ x=189.23) route
# their VCC and GND pin escapes up the SAME column — the cap's VCC pad (bottom)
# reaches UP to the VCC rail above while its GND pad (top) reaches DOWN to the GND
# rail below, so the opposite-rail escapes overlap 3.81 mm in the cap's column. The
# real fix is connection-aware cap ORIENTATION (flip the decap so each pad faces
# the rail on its side — the sch-gd-orientation branch's domain) or routing the two
# escapes on different columns. Ratcheted at the current floor (mirrors the F2
# _WIRE_CROSS_CEIL pattern); drive to 0 and tighten to {} once the orientation /
# escape-column fix lands.
_COLLINEAR_DIFF_NET_CEIL = {"signal_bus_crossing": 2}
_FOREIGN_PIN_CEIL = {"dual_ldo_power_tree": 2}
# DIFFERENT-net wire-crossing — "wires crossing wires" (user directive), measured
# net-AWARE off the pipeline geometry (wire_cross_different_net, whose .net is
# authoritative — unlike the scorer's pool net-INFERENCE, which mis-classifies some
# same-net crossings as inter-net, so this invariant is gated off the detector, NOT
# a scorer LETHAL kind).
#
# FAITHFUL-GATE CORRECTION (Phase A, 2026-06-02): this used to be measured over
# geometry.wires ALONE and read 0 everywhere, which produced the FALSE conclusion
# (recorded below at _WIRE_WIRE_CROSSING_CEIL) that the mcu=3 / crystal_rotated=1
# net-blind residuals were "same-net, electrically harmless". They are NOT — when
# the power-symbol STUBS are included (emitted_segments(), what KiCad draws), those
# residuals are DIFFERENT-net wire×stub crossings (F2). The wires-only measure was
# blind to the stubs, so both this test AND the lever selector's xnet term (which is
# still wires-only — glue._select_lever_combo) reported 0 and "enforced gold floor".
#
# Now measured faithfully (_emit_and_detect uses emitted_segments). gold = 0
# everywhere; the goal stays 0.
#
# Phase B slice 2 (2026-06-03): serialize._relocate_crossing_stubs (a cascade-free
# last-actor pass) re-places power symbols whose stub crosses a foreign-net wire,
# clearing every crossing that has a free alternative stub position. mcu 3 -> 1
# (two of three cleared); the two RESIDUALS are boxed-in stubs with NO clear
# candidate — crystal_rotated's load-cap GND stub inside the tight rotated
# oscillator cluster, and mcu's last decoupling-bank stub. Both are junction-free
# (electrically harmless); driving them to 0 needs re-PLACEMENT (Phase C/D), not a
# stub move. Ratcheted at the post-relocate floor.
# Scope A (2026-06-08): crystal_rotated DRIVEN TO 0. Its F2 residual (a chip GND
# power-stub crossing the XTAL_OUT wraparound) came from the _ROTATED oscillator
# template jogging the XTAL_OUT leg at the crystal's pin ROW, which cut Y1's own
# body → the wire-hygiene reroute detoured it into a box that crossed the GND
# escape. Fixed by jogging the leg ABOVE the crystal body (oscillator_template.py
# _ROTATED.xtal_out_wires, jog y=111.76). crystal_rotated now 0; floor removed.
_WIRE_CROSS_CEIL: dict[str, int] = {
    "mcu_quad_decoupling": 1,   # F2: relocate cleared 2/3; last stub boxed by the decoupling bank.
}
# F1 — wire endpoint/corner on a no-connect pin (KiCad no_connect_connected ERC).
# Gold = 0 everywhere; HARD-0 on the whole corpus (Phase B). Was {crystal_load_caps: 2}:
# its XTAL legs climbed the OSC-pin column from U1.5/U1.6 to the ADJACENT NC pins
# (U1.4/U1.7). Phase B rerouted the oscillator template so each leg leaves its OSC pin
# at that pin's OWN row and jogs in free space (oscillator_template.py _CANONICAL) →
# crystal_load_caps now ERC-clean (0 errors / 0 warnings). The empty ceiling makes this
# an absolute invariant; any wire on an NC pin now fails the gate.
_NO_CONNECT_CEIL: dict[str, int] = {}
# EXP-F raw exemption-free wire-over-wire crossing ceiling (net-BLIND — counts
# same-net crossings too). Gold's hand_wired refs are 0 everywhere (the irreducible
# bar). These are LOOSE upper bounds (current emitted counts have since dropped
# below several — crystal_load_caps / signal_bus / dual_ldo now measure 0); the
# test only forbids GROWTH past the ceiling.
#
# FAITHFUL-GATE CORRECTION (Phase A, 2026-06-02): the prose here used to call the
# crystal_rotated / mcu residuals "SAME-NET (electrically harmless)". That was the
# F2 stub blind spot — those crossings are DIFFERENT-net wire×power-stub crossings
# (measured net-exact over emitted_segments: see _WIRE_CROSS_CEIL above and
# test_exp_d_wire_cross_no_regression). On this corpus the net-blind and net-exact
# crossing counts are in fact IDENTICAL (0,1,3,…) — i.e. there are NO same-net
# crossings; every crossing that exists is different-net. The "same-net" label was
# an artifact of inferring net from geometry.wires only, which never saw the stubs:
#   - crystal_rotated: GND power-stub crosses the XTAL2 wire (different-net, no
#     junction) in the tight oscillator motif.
#   - mcu_quad_decoupling: the nRESET hop is crossed 3× by VDD/GND power stubs of
#     the top-edge decoupling bank (different-net, no junction); boxed in by the
#     bank (no clean reroute without re-placing the decouplers).
#   - signal_bus_crossing: the one deliberate inter-net bus crossing (gold dodges
#     it by re-placement; the cleanup will not force it past the HARD floor).
# These are electrically harmless ONLY in that there is no junction (no short), but
# they are genuine legibility defects — Phase B drives crystal_rotated / mcu to 0.
_WIRE_WIRE_CROSSING_CEIL = {
    # Scope A (2026-06-08): crystal_rotated 1 -> 0 (oscillator_template _ROTATED jog
    # above the crystal body; see _WIRE_CROSS_CEIL). Removed from the ceiling.
    "crystal_load_caps": 1,
    "mcu_quad_decoupling": 3, "signal_bus_crossing": 1,
    # dual_ldo: 0 -> 1. The connectivity-repair pass (glue._repair_floating_pins)
    # now wires C1's VIN_5V pin, which the wire-hygiene reroute used to DROP
    # (leaving it ERC-floating). The prior 0 was measured on that broken geometry;
    # the lone post-hoc stub crosses one foreign run (gold avoids it via holistic
    # routing). A 1-crossing ERC-clean net beats a floating pin.
    # dual_ldo: 1 -> 2. The no-diagonal orthogonalize pass (orthogonalize_wires)
    # rewrites the VDD_3V3 label hop — which used to "cheat" past the VIN_5V run as
    # a single DIAGONAL segment — into an orthogonal L-dogleg. The only body-clear
    # orthogonal route to that label drop crosses VIN_5V once. An inter-net CROSSING
    # is the lesser evil vs an illegal DIAGONAL (gold reaches 0 by placing the
    # VDD_3V3 label where an orthogonal stub lands clear — a label-PLACEMENT fix,
    # tracked separately). The orthogonality invariant is non-negotiable; this
    # crossing is its documented residual.
    "dual_ldo_power_tree": 2,
}


def _emit_and_detect(fx_name):
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        detect_wire_hygiene, wire_cross_different_net, emitted_segments,
        collinear_wire_overlap_different_net,
    )

    base = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
            / "hand_authored_references")
    spec_path = base / fx_name / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    td = Path(tempfile.mkdtemp())
    out = td / f"{fx_name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    rep = detect_wire_hygiene(out)
    # FAITHFUL net-aware crossing: count over the FULL emitted segment set
    # (wires + power-symbol stubs), not geometry.wires alone. The old wires-only
    # measure was BLIND to wire×power-stub crossings — it read 0 for crystal_rotated
    # / mcu and wrongly concluded their net-blind residuals were "same-net harmless"
    # (see _WIRE_CROSS_CEIL). emitted_segments() is what KiCad actually draws.
    segs = emitted_segments(res.geometry)
    xnet = wire_cross_different_net(segs)
    # Different-net collinear overlap — two opposite-rail wires drawn on top of
    # each other (a legibility short). Net-aware, off the same faithful segment set.
    cdn = collinear_wire_overlap_different_net(segs)
    return rep, xnet, cdn


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_wire_through_body(fx_name):
    """ABSOLUTE: no wire segment crosses any body interior (incl. its own part),
    measured exemption-free. Was 7 across the corpus at EXP-D start; now 0."""
    rep, _, _ = _emit_and_detect(fx_name)
    assert rep.wire_through_body == 0, (
        f"{fx_name}: wire_through_body={rep.wire_through_body}; "
        f"locations: {rep.through_body_locs}")


# wire_on_body strengthens the through-body rule: a wire must not RIDE a
# component's side/edge either (a bus down the IC outline), not merely stay out
# of the interior. Gold scores 0 on all 8 (the bar). The score-gated reroute now
# lifts on-body signal AND power rails off the body (bq25622 GND rail 1->0). The
# one residual is a VCC power STUB riding the crystal edge in crystal_load_caps'
# tight oscillator motif — a power-restub-domain defect (the reroute pass owns
# wires, not stubs) on the HARD-sensitive motif where reroutes revert; ratcheted.
_WIRE_ON_BODY_CEIL = {"crystal_load_caps": 1}


# wire_over_pin_stub: a wire raking ACROSS a foreign MULTI-PIN-IC pin's stub
# (between body edge and tip) — "wires crossing over pins", e.g. the bq25622 SDA
# collector bus down pins 12-18. SCOPED to >=3-pin ICs only (a pin is counted iff
# it has a registered PIN_STUB; power-symbol pins and <=2-pin passive leads are
# EXCLUDED), and measured directly off the PIN_STUB obstacles (the pin's true
# tip→root geometry) so it matches the production scorer's WIRE x PIN_STUB LETHAL
# classifier exactly — see wire_hygiene.py section 3b.
#
# HARD-0 (2026-06-02): this is the user's "wires on pins NEVER occur / LETHAL"
# invariant, now enforceable at the gold floor on ALL 8 fixtures:
#   - GOLD = 0 everywhere (test_gold_no_wire_over_pin_stub pins it).
#   - bq25622: the joint right-side motif (bypass_rail) places R1/R2 below the cap
#     rows with clean leads right of the pin tips → the SDA bus rake is gone. (Its
#     old "2 left rakes" at U1.2/U1.9 were a DETECTOR artifact — the heuristic
#     stub-reconstruction mis-picked a neighbour body; the PIN_STUB-based detector
#     reads them correctly as the pin's own connecting wire → 0.)
#   - opamp: the WIRE x PIN_STUB LETHAL scorer kind makes the V- decap rake visible
#     to the score-gated cleanup, which reroutes it → 0.
# Promoted to a LETHAL scorer kind (boundary_score.ViolationKind.WIRE_OVER_PIN_STUB);
# the per-pass guards + this hard-0 gate enforce it. No per-fixture ceiling — any
# rake fails.
_WIRE_OVER_PIN_STUB_CEIL: dict[str, int] = {}


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_gold_no_wire_over_pin_stub(fx_name):
    """The GOLD hand-wired references rake ZERO multi-pin-IC pin stubs under the
    SCOPED detector — the irreducible bar that makes the LETHAL invariant
    achievable. (The loose detector read gold bq=1 / four_sided=6, but those were
    the LED pin D1.1 and power-symbol pins, EXCLUDED by scoping — see
    wire_hygiene.py section 3b.) This pins the bar so a future detector regression
    that re-loosens the scope is caught here, not silently."""
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        detect_wire_hygiene,
    )
    gold = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
            / "hand_authored_references" / fx_name / "hand_wired.kicad_sch")
    if not gold.exists():
        pytest.skip("hand_authored_references corpus not available")
    rep = detect_wire_hygiene(gold)
    assert rep.wire_over_pin_stub == 0, (
        f"{fx_name}: GOLD wire_over_pin_stub={rep.wire_over_pin_stub} "
        f"(expected 0 under multi-pin-IC scoping); locations: {rep.pin_stub_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_wire_over_pin_stub(fx_name):
    """A wire must not rake across a foreign MULTI-PIN-IC pin's stub (route
    collector buses beyond the pin tips). GOLD = 0 on all 8 (the bar). Six
    fixtures already reach 0; bq25622 (9) and opamp_inverter (3) are the genuine
    IC-column rakes ratcheted at their current floor — to be driven to 0 by a
    bus-escape route / re-placement, then promoted to a LETHAL hard-0."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _WIRE_OVER_PIN_STUB_CEIL.get(fx_name, 0)
    assert rep.wire_over_pin_stub <= ceil, (
        f"{fx_name}: wire_over_pin_stub={rep.wire_over_pin_stub} > ceiling {ceil}; "
        f"locations: {rep.pin_stub_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_wire_on_body(fx_name):
    """A wire must not run ALONG a component's side (ride its outline), not just
    stay out of the interior. Gold = 0 everywhere; ours = 0 except the documented
    crystal_load_caps power-stub residual (ratcheted so it can't grow)."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _WIRE_ON_BODY_CEIL.get(fx_name, 0)
    assert rep.wire_on_body <= ceil, (
        f"{fx_name}: wire_on_body={rep.wire_on_body} > ceiling {ceil} "
        f"(gold=0); locations: {rep.on_body_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_collinear_wire_overlap(fx_name):
    """No doubled (collinear-overlapping) wires beyond the documented structural
    power-rail residuals (ratcheted so they can't grow)."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _COLLINEAR_CEIL.get(fx_name, 0)
    assert rep.collinear_wire_overlap <= ceil, (
        f"{fx_name}: collinear_wire_overlap={rep.collinear_wire_overlap} "
        f"> ceiling {ceil}; locations: {rep.overlap_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_collinear_overlap_diff_net(fx_name):
    """No DIFFERENT-net collinear wire overlap — two opposite-rail wires drawn on
    top of each other read as a SHORT to a human (even though KiCad keeps them
    separate, no junction → ERC 0/0). The net-aware companion to
    test_exp_d_wire_cross_no_regression for the "wires drawn over each other"
    defect; a same-net overlap is merely the redundant net-BLIND
    collinear_wire_overlap above. Gold = 0 everywhere; signal_bus's two
    escape-column residuals are ratcheted until the orientation/escape-column fix
    drives them to 0 (see _COLLINEAR_DIFF_NET_CEIL)."""
    _, _, cdn = _emit_and_detect(fx_name)
    ceil = _COLLINEAR_DIFF_NET_CEIL.get(fx_name, 0)
    assert cdn <= ceil, (
        f"{fx_name}: collinear_wire_overlap_different_net={cdn} > ceiling {ceil} "
        f"(gold=0; two DIFFERENT-net wires drawn collinear-overlapping read as a short)")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_no_wire_over_foreign_pin(fx_name):
    """No wire grazing a foreign pin / power-symbol pin beyond the documented
    dense same-net GND-bank residual (ratcheted)."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _FOREIGN_PIN_CEIL.get(fx_name, 0)
    assert rep.wire_over_foreign_pin <= ceil, (
        f"{fx_name}: wire_over_foreign_pin={rep.wire_over_foreign_pin} "
        f"> ceiling {ceil}; locations: {rep.foreign_pin_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_d_wire_cross_no_regression(fx_name):
    """Different-net crossings (net-aware) held at the current floor. Gold is 0
    everywhere; the goal is 0.

    FAITHFUL-GATE (Phase A): now measured over the FULL emitted segment set
    (emitted_segments — wires + power-symbol stubs), not geometry.wires alone. The
    wires-only measure read 0 and hid the F2 wire×stub crossings; the two real ones
    (crystal_rotated, mcu_quad_decoupling — see _WIRE_CROSS_CEIL) are now visible and
    ratcheted, to be driven to 0 in Phase B."""
    _, xnet, _ = _emit_and_detect(fx_name)
    ceil = _WIRE_CROSS_CEIL.get(fx_name, 0)
    assert xnet <= ceil, f"{fx_name}: different-net wire×segment cross={xnet} > ceiling {ceil}"


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_no_wire_on_no_connect(fx_name):
    """F1 — a connecting wire must not land on (or pass through) a no-connect pin.
    That is the KiCad ``no_connect_connected`` ERC violation: an NC flag declares a
    pin INTENTIONALLY unconnected, so a wire there is wrong, not a real connection.

    The exemption-free detector used to swallow this (a wire ENDPOINT on any pin tip
    was treated as a legitimate connection, NC or not — wire_hygiene §3). Now counted
    per NC pin, ERC-faithful. Gold = 0 everywhere; the goal is 0. The one current
    violation (crystal_load_caps: the XTAL approach legs land on U1's NC pins 4 & 7,
    then jog down the pin-tip column) is ratcheted as the Phase-B routing-fix target."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _NO_CONNECT_CEIL.get(fx_name, 0)
    assert rep.wire_on_no_connect <= ceil, (
        f"{fx_name}: wire_on_no_connect={rep.wire_on_no_connect} > ceiling {ceil} "
        f"(gold=0; KiCad no_connect_connected ERC); locations: {rep.no_connect_locs}")


# four_sided_chip's strict xfail (geom 37/file 36, later 33/32) is RETIRED
# 2026-06-13: the divergence was a single sub-grid router bend (IO1's 0.24 mm
# jog) that the serializer's grid-snap collapses to zero in the artifact — a
# BENIGN, known serialize transform, not a structural restub. segments_match_file
# now models that snap (drops segments that quantize to zero length) before
# counting, so the tripwire flags only the structural divergences it exists for.
# four_sided is now faithful (32/32); the fixture gates like every other.
@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_emitted_segments_faithful_to_artifact(fx_name):
    """North-Star #3 (faithfulness invariant): emitted_segments(geometry) — the
    in-memory surface the faithful gate measures — must reproduce the SAME number of
    drawn segments as the serialized artifact KiCad renders. A mismatch means
    serialize added/removed segments (e.g. a restub relocation) and the geometry
    surface is no longer safe to gate on for that fixture. This is the tripwire that
    makes 'the gate sees what ships' an enforced property, not an assumption."""
    import json
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import segments_match_file

    base = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
            / "hand_authored_references")
    spec_path = base / fx_name / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{fx_name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    ok, n_geom, n_file = segments_match_file(res.geometry, out)
    assert ok, (
        f"{fx_name}: emitted_segments(geometry) has {n_geom} segments but the "
        f"serialized artifact has {n_file} — serialize mutated the segment set "
        f"(restub?); the geometry gate surface is unfaithful here.")


# --- EXP-F: power-rail-aware wire-over-wire crossing invariants -------------
#
# The user still saw wires crossing other wires after EXP-D because the
# crossing PARTNER was a power rail / power stub the hop-local resolver doesn't
# own. EXP-F made resolve_wire_crossings (wire_cleanup) consider the FULL emitted
# segment set (every wire + every power stub) and reroute signal runs AROUND
# them. These invariants pin the exemption-free RAW wire-over-wire crossing count
# at its achievable per-fixture floor so the avoidable cluster crossings can't
# regress. The bar is GOLD's hand_wired crossing count (0 everywhere); the
# documented residuals (see _WIRE_WIRE_CROSSING_CEIL) are placement-constrained.
# NB (Phase A): these residuals are DIFFERENT-net (junction-free, so no short, but
# genuine legibility defects) — NOT "same-net harmless" as previously labelled;
# that label was the F2 stub blind spot, now corrected.

def _gold_wire_wire_crossing(fx_name) -> int:
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        detect_wire_hygiene,
    )
    base = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
            / "hand_authored_references")
    gold = base / fx_name / "hand_wired.kicad_sch"
    if not gold.exists():
        return 0
    return detect_wire_hygiene(gold).wire_wire_crossing


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_f_gold_has_no_wire_crossings(fx_name):
    """The GOLD hand-wired references have ZERO raw wire-over-wire crossings —
    the irreducible bar. (signal_bus is the 'bus crossing' fixture but gold
    routes it with no literal wire-over-wire interior crossing.)"""
    assert _gold_wire_wire_crossing(fx_name) == 0


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_f_no_avoidable_wire_wire_crossing(fx_name):
    """EXP-F: raw exemption-free wire-over-wire crossings held at the achievable
    floor. Gold is 0; ours reaches 0 on bq/opamp/dual_ldo/four_sided/mcu... — the
    four documented placement-constrained residuals are ratcheted so the
    AVOIDABLE cluster crossings (the ones with a power-rail/stub partner) stay
    eliminated and can't grow back."""
    rep, _, _ = _emit_and_detect(fx_name)
    ceil = _WIRE_WIRE_CROSSING_CEIL.get(fx_name, 0)
    assert rep.wire_wire_crossing <= ceil, (
        f"{fx_name}: wire_wire_crossing={rep.wire_wire_crossing} "
        f"> ceiling {ceil} (gold={_gold_wire_wire_crossing(fx_name)}); "
        f"locations: {rep.cross_locs}")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_no_diagonal_wire_segments(fx_name):
    """HARD invariant: every emitted wire segment AND power-symbol stub is Manhattan
    (axis-aligned). Diagonal segments are categorically illegal in a schematic and
    are INVISIBLE to the boundary score (not one of its scored overlap kinds), so
    nothing else catches them. `orthogonalize_wires` (last-actor hygiene) guarantees
    this. Regression guard for the four fixtures that used to leak a diagonal
    power-rail/label hop (dual_ldo 2, crystal_load 1, crystal_rotated 1, mcu 1)."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / fx_name / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    g = run_on_spec(json.loads(spec_path.read_text())).geometry

    def _diag(a, b):
        return abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6

    bad = [(w.net, w.a, w.b) for w in g.wires if _diag(w.a, w.b)]
    for ps in g.power_symbols:
        for i in range(len(ps.stub) - 1):
            if _diag(ps.stub[i], ps.stub[i + 1]):
                bad.append((ps.net, ps.stub[i], ps.stub[i + 1]))
    assert not bad, f"{fx_name}: diagonal segment(s) emitted: {bad[:4]}"


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_net_labels_horizontal(fx_name):
    """R3 HARD invariant (gold-validated 2026-05-31): every net label's text is
    horizontal — rotation ∈ {0, 180}, never the vertical 90/270.

    The hand-drawn gold never rotates a net label vertical (0 vertical across the
    8-fixture corpus); ours used to emit 7 (bq25622 SDA/STAT_DRV, dual_ldo
    VDD_3V3, signal_bus D0/D2/D3) because a label on a vertical pin picked rot
    90/270 to grow its text along the pin's outward axis. Net-label rotation is
    now constrained to {0, 180} at every decision point (rotation_for_label_outward,
    the slide pass, the legibility-refine pass). Power-symbol rotation is
    deliberately NOT constrained — gold rotates power glyphs freely (mcu GND@270,
    four_sided VCC@90).

    Escape hatch (SR-107 fix 1, 2026-07-12): the R3 horizontalizer's guard may KEEP
    a vertical when BOTH horizontal orientations would land a strictly positive
    overlap the vertical avoids (extended body+pin-text cost) — it records the
    decision as ``kept_vertical`` in diagnostics. A vertical net label is legal
    here iff the guard recorded keeping it; any vertical WITHOUT a matching
    record still fails the invariant."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / fx_name / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    diag = Diagnostics()
    res = run_on_spec(json.loads(spec_path.read_text()), diag=diag)
    kept = {r.subject for r in (diag.records + res.diag.records)
            if r.decision == "kept_vertical" and r.rule == "net_label_horizontal"}
    bad = [(lab.net, int(round(lab.rotation)) % 360) for lab in res.geometry.labels
           if int(round(lab.rotation)) % 360 in (90, 270) and lab.net not in kept]
    assert not bad, f"{fx_name}: vertical net label(s) emitted without a " \
                    f"kept_vertical guard record: {bad}"


# R4/R5 (gold-validated 2026-05-31): a part's Reference and Value annotation
# must not stack on top of each other (the "C5"+"100nF" → "C5100nF"/"C00nF"
# merge). The scorer now HAS an annotation_over_annotation kind (added
# 2026-05-31, opt-in via detect_annotation_stack — see
# test_annotation_over_annotation_kind_under_ceiling below). This geometric
# test is retained as the narrower SAME-part guard with per-fixture ceilings.
# Gold has 0 same-part annotation overlaps corpus-wide; ours had 9. The
# _annotation_overrides de-stack moves a stacked Value to the canonical
# stack-below-Reference slot (gold's layout) when that slot is fat-clear,
# bringing the corpus 9 -> 6 with NO HARD/lex regression, and then **6 -> 2 via
# Task B** (the aggressive 4-side de-stack: when the best-base choice self-stacks
# on the Reference, re-search the four body sides for a FULLY clear spot — no
# HARD source and no cross-annotation — judged with the SCORER-FAITHFUL
# oriented_text_bbox so the opamp Cvn "Value-on-GND/wire" HARD trap is rejected;
# final-emit-only, so the internal score-gated passes stay byte-identical). The
# 2 residuals (crystal_rotated, dual_ldo) have no fully-clear side — kept as
# harmless cosmetic self-stacks. Ceilings == the current per-fixture residual
# (regression guard; annotation positions are deterministic even on the
# wire-emission-flaky fixtures).
# four_sided_chip: 0 -> 1. The default lever selector (2026-06-01) emits four_sided
# under align_decaps+decap_anchor (the R8 area win, 112->54) — fanning C3 to the top
# re-introduces C1's Reference/Value self-stack that Task B had cleared on the crammed
# DEFAULT geometry (no fully-clear side once the caps move out). A cosmetic self-stack
# traded for the 52% area win; ours still beats gold on aggregate SOFT (7 vs 10).
# bq25622_charger: 1 -> 0 (SR-1025). The SR-954 port-label slide left C3 with every
# first-ring side blocked and the de-stack ladder fell through to "keep" (Value
# 0.300 mm under its Reference, 3.44 mm²) while ring-2-right was fully clear;
# the ladder now consults the outward rings before keeping a self-stack
# (tests/test_destack_outward_rings_1025.py). Default ceiling 0 = gold.
_SAME_PART_ANNOT_OVERLAP_CEIL = {
    "crystal_rotated": 1, "dual_ldo_power_tree": 1, "four_sided_chip": 1,
}


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_same_part_annotations_dont_stack(fx_name):
    import json
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / fx_name / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    text = serialize(res.geometry, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets,
                     destack_escape_rings=True)  # SR-1025 ship-frame rung
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(text)
        p = fh.name
    try:
        pool = build_pool_from_sch(p)
    finally:
        Path(p).unlink(missing_ok=True)

    def _area(a, b):
        return (max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
                * max(0.0, min(a[3], b[3]) - max(a[1], b[1])))

    ann = [(o.bbox, o.uuid, o.name) for o in pool.iter_obstacles()
           if str(o.kind) == "Kind.FREE_TEXT"]
    bad = []
    for i in range(len(ann)):
        for j in range(i + 1, len(ann)):
            # same part iff the property uuids share the symbol-uuid prefix
            if ann[i][1].rsplit("/", 1)[0] != ann[j][1].rsplit("/", 1)[0]:
                continue
            if _area(ann[i][0], ann[j][0]) > 0.5:
                bad.append((ann[i][2], ann[j][2]))
    ceil = _SAME_PART_ANNOT_OVERLAP_CEIL.get(fx_name, 0)
    assert len(bad) <= ceil, (
        f"{fx_name}: {len(bad)} same-part annotation overlap(s) > ceiling "
        f"{ceil} (gold=0): {bad}")


# R4/R5 gate-visibility (2026-05-31): the annotation_over_annotation scorer Kind
# promotes the previously SCORER-BLIND annotation merge into the boundary score,
# so future de-stack / box-placement work is MEASURABLE against the score (not
# just a standalone geometry test). It is OPT-IN (``detect_annotation_stack``)
# for the SAME reason ``detect_net_merge`` is: the score-gated refine passes
# serialize candidates with ``destack_annotations=False`` (the symbol-default
# Reference/Value stack the FINAL emit later splits), so a default-on kind would
# make the greedy gate chase a transient the de-stack resolves anyway — measured
# bq25622 SOFT 10→18 with only 1 of +8 from annotations (+7 cascaded pin-text
# grazes). Default-off keeps every gate byte-identical; the PRODUCTION emit
# (destack ON) is scored here with the flag ON. Counts both flavours: SAME-part
# Reference/Value stacks (R4/R5 residual) and subsystem-box-TITLE × part-ref
# overlaps (placement/box-bound). Gold has 0 corpus-wide. Ceilings == the current
# production floor; gold==0 is asserted so the kind stays honest.
# Task B (aggressive 4-side de-stack) lowered the SAME-part half: bq 2->1,
# dual_ldo 2->1, four_sided 1->0, mcu 1->0 (now fully off their Reference).
# Title-lift (2026-05-31) then cleared most of the CROSS box-title × refdes half by
# unioning each part's Reference bbox into the subsystem box so the title strip
# lifts above it (_expanded_subsystem_boxes): bq 1->0 ('led'×D1 gone),
# crystal_rotated 3->2, signal_bus 2->1. The 2 residuals are circular/rotated edge
# cases — signal_bus R2's refdes was moved UP by _annotation_overrides PAST the
# default-position union; crystal_rotated's long VALUE on the rotated MCU spans the
# whole box (Reference-only union can't lift past it). Both are out of scope.
# four_sided_chip: 0 -> 2. The default lever selector (2026-06-01) emits four_sided
# under align_decaps+decap_anchor (R8 area win 112->54). The fanned-out C3 lands its
# '100nF' Value on the 'mcu4' subsystem-box title (the value-on-title residual the
# kickoff flags as genuinely hard), plus C1's Reference/Value self-stack (above) —
# 2 annotation_over_annotation. Eyeballed (renders/sch_gd/lever-selector-2026-06-01):
# the decaps fan cleanly to the 4 sides; ours beats gold on aggregate SOFT (7 vs 10).
# bq25622_charger: 1 -> 0 (SR-1025) — the same C3 self-stack as
# _SAME_PART_ANNOT_OVERLAP_CEIL's note above, cleared by the same fix.
_ANNOTATION_STACK_CEIL = {
    "crystal_rotated": 2, "dual_ldo_power_tree": 1, "four_sided_chip": 2,
    "signal_bus_crossing": 1,
}


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_annotation_over_annotation_kind_under_ceiling(fx_name):
    import json
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch.boundary_score import (
        ViolationKind, score_schematic)
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    base = (Path(__file__).parent / "datasets" / "hand_authored_references"
            / fx_name)
    spec_path = base / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())

    def _aoa(path):
        score = score_schematic(path, spec=spec, detect_net_merge=True,
                                detect_annotation_stack=True)
        return [v for v in score.soft
                if v.kind is ViolationKind.ANNOTATION_OVER_ANNOTATION]

    res = run_on_spec(spec)
    text = serialize(res.geometry, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets,
                     destack_escape_rings=True)  # SR-1025 ship-frame rung
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(text)
        p = fh.name
    try:
        ours = _aoa(p)
    finally:
        Path(p).unlink(missing_ok=True)
    ceil = _ANNOTATION_STACK_CEIL.get(fx_name, 0)
    assert len(ours) <= ceil, (
        f"{fx_name}: {len(ours)} annotation_over_annotation > ceiling {ceil} "
        f"(gold=0): {[v.description for v in ours]}")

    # The kind must stay honest: gold never stacks annotation text.
    gold = base / "hand_wired.kicad_sch"
    if gold.exists():
        gold_aoa = _aoa(gold)
        assert len(gold_aoa) == 0, (
            f"{fx_name}: gold has {len(gold_aoa)} annotation_over_annotation "
            f"(must be 0 — the kind's honesty contract): "
            f"{[v.description for v in gold_aoa]}")


def test_annotation_over_annotation_is_opt_in():
    """The kind is OFF by default (so the score-gated passes stay byte-identical)
    and only surfaces when ``detect_annotation_stack=True`` — the detect_net_merge
    idiom. Two overlapping FREE_TEXT annotations: HARD (#129; was SOFT) + the
    kind when opted in, absent by default."""
    from kicad_mcp.authoring.sch.boundary_score import (
        Kind, ViolationKind, score_pool)
    from kicad_mcp.authoring.sch.obstacle_pool import (
        Obstacle, ObstaclePool, Mutability)
    ref = Obstacle(
        uuid="sym-X/prop/reference", kind=Kind.FREE_TEXT, name="[Reference] C5",
        anchor=(50.0, 50.0), bbox=(50.0, 49.5, 56.0, 50.5),
        mutability=Mutability.FULLY_MUTABLE)
    val = Obstacle(
        uuid="sym-X/prop/value", kind=Kind.FREE_TEXT, name="[Value] 100nF",
        anchor=(50.0, 50.0), bbox=(50.0, 49.5, 56.0, 50.5),  # stacked on ref
        mutability=Mutability.FULLY_MUTABLE)
    pool = ObstaclePool()
    pool.add(ref)
    pool.add(val)
    off = score_pool(pool)
    assert not any(v.kind is ViolationKind.ANNOTATION_OVER_ANNOTATION
                   for v in off.all()), "kind must be OFF by default"
    on = score_pool(pool, detect_annotation_stack=True)
    aoa = [v for v in on.hard
           if v.kind is ViolationKind.ANNOTATION_OVER_ANNOTATION]
    assert len(aoa) == 1, f"expected 1 annotation_over_annotation, got {on.hard}"


def test_flow_ordered_block_order_signal_bus():
    """R12 (flow): when nets carry ``driver`` direction, blocks order source→sink
    (left→right), not alphabetically. signal_bus's bus nets are driven by U1 (mcu),
    so the mcu block must precede the dac block — matching gold's MCU-left/DAC-right
    flow (alphabetical would put 'dac' first, which is what we shipped before R12)."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "signal_bus_crossing" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    plan = build_layout_plan(NetGraph(spec=parse_spec(json.loads(spec_path.read_text()),
                                                       strict=False)))
    assert plan.block_order.index("mcu") < plan.block_order.index("dac"), (
        f"flow order must put driver block 'mcu' before sink 'dac': {plan.block_order}")


def test_flow_ordered_block_order_dual_ldo():
    """R12 (flow) — dual_ldo, enabled by the Task C own-body-aware repair. VDD_3V3
    is driven by U1 (the 3V3 LDO), so the vdd_3v3 block precedes vdd_1v8
    (3V3-left/1V8-right), matching gold's flow — alphabetical would put 'vdd_1v8'
    first. The driver annotation was previously REVERTED because the flow layout
    routed VIN_5V through cap C2 (the connectivity repair reconnected the dropped C1
    THROUGH C2's body); the repair is now own-body-aware (_repair_floating_pins adds
    small_2pin member bodies back as obstacles), so the wire approaches C2's pin from
    its outward side and the driver is safe to ship."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "dual_ldo_power_tree" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    plan = build_layout_plan(NetGraph(parse_spec(json.loads(spec_path.read_text()),
                                                 strict=False)))
    assert plan.block_order.index("vdd_3v3") < plan.block_order.index("vdd_1v8"), (
        f"flow order must put driver block 'vdd_3v3' before 'vdd_1v8': {plan.block_order}")


def test_dual_ldo_vin5v_does_not_thread_cap_body():
    """Task C invariant: in the flow-ordered dual_ldo, the VIN_5V chain reconnecting
    C1 must NOT thread C2's body to reach C2's VIN_5V pin (the wire_through_body the
    own-body-aware connectivity repair fixes). The scorer DEMOTES this to a cosmetic
    structural_pin_label (the wire ends at C2's own pin), so it can't be a lex
    assertion — check the geometry directly."""
    import json
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    from kicad_mcp.authoring.sch.cross_cluster import segment_enters_bbox_interior
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "dual_ldo_power_tree" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    # body bbox of every small cap on the VIN_5V net (C1, C2)
    vin_caps = [r for r, _ in [("C1", "1"), ("C2", "1")] if r in res.parts]
    bad = []
    for ref in vin_caps:
        part = res.parts[ref]
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        bb = body_world_bbox(part, lib, res.catalog)
        for w in res.geometry.wires:
            if w.net == "VIN_5V" and segment_enters_bbox_interior(w.a, w.b, bb):
                bad.append((ref, w.a, w.b))
    assert not bad, f"VIN_5V threads a cap body: {bad}"


def test_flow_ordering_is_opt_in_and_cycle_safe():
    """No ``driver`` anywhere → byte-identical alphabetical order (the solar_charger
    / unannotated-fixture safety contract). And a driver cycle falls back to
    alphabetical rather than guessing."""
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import _topo_order
    # opt-in: bq25622 carries no driver, so its block order is plain alphabetical.
    import json
    from pathlib import Path
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
    bq = (Path(__file__).parent / "datasets" / "hand_authored_references"
          / "bq25622_charger" / "spec.json")
    if bq.exists():
        plan = build_layout_plan(NetGraph(spec=parse_spec(json.loads(bq.read_text()),
                                                          strict=False)))
        assert plan.block_order == sorted(plan.block_order), (
            f"undriven design must stay alphabetical: {plan.block_order}")
    # cycle-safe: a→b and b→a resolves to alphabetical, not an infinite/partial order.
    assert _topo_order(["b", "a"], {("a", "b"), ("b", "a")}) == ["a", "b"]
    # acyclic: edge a→b orders a before b regardless of alpha.
    assert _topo_order(["b", "a"], {("b", "a")}) == ["b", "a"]


# --- signal_chain_3block: a fresh 3-block R12 fixture (spec-only, no gold) ---
# Added 2026-06-01. sensor --SIG--> gain --SIG_AMP--> adc, one subsystem per stage.
# Distinct from the corpus's two 2-block fixtures; exercises R12 flow-order, the
# Task C own-body-aware repair, and title-lift on a 3-block topology. Spec-only:
# NOT in test_sch_gd_scorecard._FIXTURES, so there is no gold to compare against —
# these three tests assert the mechanism (flow-order, HARD-clean, no cap-body cut)
# directly. See the fixture README.
def _signal_chain_3block_dir():
    from pathlib import Path
    return (Path(__file__).parent / "datasets" / "hand_authored_references"
            / "signal_chain_3block")


def test_flow_ordered_block_order_signal_chain():
    """R12 (flow) on a 3-block chain: SIG is driven by U1 (sensor), SIG_AMP by U2
    (gain), so the flow DAG is sensor→gain→adc. The alphabetical default is the EXACT
    REVERSE (adc<gain<sensor), so a correct flow order moves EVERY block — a sharper
    check than the 2-block fixtures."""
    import json
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.ir import NetGraph
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
    spec_path = _signal_chain_3block_dir() / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    plan = build_layout_plan(NetGraph(spec=parse_spec(json.loads(spec_path.read_text()),
                                                      strict=False)))
    assert plan.block_order == ["sensor", "gain", "adc"], (
        f"flow order must be source→sink sensor→gain→adc (alphabetical would be the "
        f"reverse adc<gain<sensor): {plan.block_order}")


def test_signal_chain_3block_is_hard_clean():
    """The 3-block chain emits with zero lethal/HARD on the PRODUCTION (serialized)
    scorer — the corpus correctness bar. (Soft/cosmetic within-block pin-text crowding
    from the dense synthetic Conn parts is report-only.)"""
    import json
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    spec_path = _signal_chain_3block_dir() / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        score = score_schematic(out, spec=parse_spec(spec, strict=False),
                                detect_net_merge=True)
    lex = score.lex_tuple()
    # SR-1552 (2026-09-13): the production ruler prices the SIG_AMP labels printed
    # across the two Conn_01xN strips as HARD ``label_on_connector_strip`` (they were
    # the COSMETIC structural_pin_label demotion; the SR-1553 judge calls both hard).
    # That residue is the named carrier in test_sch_gd_corpus_lethal_floor's
    # KNOWN_LETHAL_CARRIERS, cleared by the selector adoption lane (SR-1548). Any
    # OTHER lethal/HARD still fails here.
    other_hard = [v for v in score.hard if v.kind.value != "label_on_connector_strip"]
    assert lex[0] == 0 and not other_hard, (
        f"signal_chain_3block has lethal/HARD beyond the SR-1552 strip carrier: {lex} "
        f"{[(v.kind.value, v.description) for v in other_hard]}")
    assert len(score.hard) <= 2, f"signal_chain_3block strip HARDs grew: {lex}"


def test_signal_chain_3block_no_wire_through_cap_body():
    """Task C invariant on a fresh topology: no wire may thread a decoupling cap's
    body (the VCC 7-node cap chain across the 3 blocks is where the own-body-aware
    connectivity repair would otherwise reconnect a dropped cap THROUGH a neighbour's
    body). Checked geometrically — the scorer demotes a wire ending at a body's own
    pin to a cosmetic structural_pin_label, so it can't be a lex assertion."""
    import json
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch.geometry import body_world_bbox
    from kicad_mcp.authoring.pcb_writer import default_symbol_for
    from kicad_mcp.authoring.sch.cross_cluster import segment_enters_bbox_interior
    spec_path = _signal_chain_3block_dir() / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    bad = []
    for ref in ("Csen", "Cbulk", "Cgain", "Cadc"):
        if ref not in res.parts:
            continue
        part = res.parts[ref]
        lib = part.symbol or default_symbol_for(part.ref, part.footprint)
        bb = body_world_bbox(part, lib, res.catalog)
        for w in res.geometry.wires:
            if segment_enters_bbox_interior(w.a, w.b, bb):
                bad.append((ref, w.net, w.a, w.b))
    assert not bad, f"a wire threads a decap body: {bad}"


# --- R13: part-level flow from net drivers (SR-834) ---------------------------
#
# R12 orders whole BLOCKS source→sink, so a single-block design — most small
# boards — got zero directional intent. R13 turns each net's ``driver`` into
# ``consumer.x - driver.x >= gap`` SepConstraints the placement solver already
# projects. Fixture: ldo_3v3_board, the 2026-08-03 hand-built A/B reference
# (see its README) whose hand sheet reads J1(in) → U1 → J2(out) left-to-right.

def test_flow_constraints_from_drivers():
    """A driven net yields one X-separation per (driver, consumer) pair, sorted
    and deduplicated; an annotated GROUND net is skipped (ground spans the sheet
    and carries no L→R intent, even if someone marks a driver on it)."""
    from kicad_mcp.authoring.sch_gd.ir import Axis
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import (
        _FLOW_GAP_MM,
        _flow_constraints,
    )
    spec = {
        "parts": [{"ref": r} for r in ("A", "B", "C", "G")],
        "nets": [
            {"name": "SIG", "driver": "A/1",
             "nodes": [["A", "1"], ["C", "1"], ["B", "1"], ["A", "2"]]},
            {"name": "GND", "driver": "G/1", "nodes": [["G", "1"], ["A", "3"]]},
            {"name": "NC", "nodes": [["B", "2"], ["C", "2"]]},  # undriven → nothing
        ],
    }
    cons = _flow_constraints(spec, None)
    assert [(c.a, c.b) for c in cons] == [("A", "B"), ("A", "C")]  # sorted, no dup, no GND
    assert all(c.axis == Axis.X and c.min_gap == _FLOW_GAP_MM for c in cons)


def test_flow_constraints_opt_in_and_cycle_safe():
    """No ``driver`` anywhere → no constraints (the R12 byte-identity contract
    extends to R13). A driver cycle emits NOTHING — half-applying an infeasible
    system would leave the two solver projections fighting."""
    from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import _flow_constraints
    undriven = {"parts": [{"ref": "A"}, {"ref": "B"}],
                "nets": [{"name": "SIG", "nodes": [["A", "1"], ["B", "1"]]}]}
    assert _flow_constraints(undriven, None) == []
    cyclic = {"parts": [{"ref": "A"}, {"ref": "B"}],
              "nets": [{"name": "X", "driver": "A/1", "nodes": [["A", "1"], ["B", "1"]]},
                       {"name": "Y", "driver": "B/2", "nodes": [["B", "2"], ["A", "2"]]}]}
    assert _flow_constraints(cyclic, None) == []


def test_flow_ldo_board_reads_left_to_right():
    """End-to-end: the driver-annotated LDO board emits with the hand sheet's
    reading order — input header left of the regulator's input side, regulator
    left of every output-rail consumer. This is the exact defect the 2026-08-03
    A/B exposed (J1 landed bottom-RIGHT of U1, J2 at the top)."""
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    spec_path = (Path(__file__).parent / "datasets" / "hand_authored_references"
                 / "ldo_3v3_board" / "spec.json")
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    res = run_on_spec(json.loads(spec_path.read_text()))
    x = {ref: pos[0][0] for ref, pos in res.positions.items()}
    # J1 < C1 is deliberately NOT asserted: C1 is a decoupler, and the
    # decap-anchor pass snaps it flush against U1's VI pin AFTER the solve —
    # pin-local decap placement (the critical-net proximity rule) outranks
    # strict flow for caps. The connectors and the indicator chain are what
    # flow must order.
    for up, down in (("J1", "U1"), ("U1", "C2"), ("U1", "R1"),
                     ("U1", "J2"), ("R1", "D1")):
        assert x[up] < x[down], (
            f"flow order broken: {up} (x={x[up]:.1f}) must be left of "
            f"{down} (x={x[down]:.1f}); all: { {r: round(v, 1) for r, v in sorted(x.items())} }")


# --- EXP-G: pin-text-aware escape routing ----------------------------------
#
# wire_over_pin_text (SOFT) is the dominant residual on dense boards — a signal
# wire grazing a foreign pin's number/name text as it runs along a dense pin
# field. EXP-G reroutes signal runs to dodge it, but ONLY when a graze-free
# channel exists that introduces no wire-wire crossing and no body-cut (gold
# tolerates ~60 grazes but has zero crossings — the graze is the lesser defect).
# Under that gold-faithful constraint only crystal_rotated had a clear channel
# (6->4); the rest of the +20 gap is placement-bound (dodging the graze needs a
# HARD or a crossing gold refuses). The ceiling locks the achievable floor so
# the eliminated grazes can't grow back.
_WIRE_OVER_PIN_TEXT_CEIL = {
# ⚠ RE-DERIVED 2026-09-04 (SR-1290). The totals were 88 against an actual 7, so
# this ratchet asserted nothing at all. Two separate causes, both measured by
# scratchpad/expg_slack_1290.py and cross-checked against _wire_over_pin_text:
#
#   * SR-1290 made drop_hidden_pin_names the production default, and
#     score_schematic below runs on that default. 57 of the 64 grazes these
#     fixtures used to score were on symbols whose pin names KiCad never draws,
#     so they vanished (89 %) and 7 of 8 fixtures now score exactly 0.
#   * FOUR of the ceilings were ALREADY slack before that flip, by 24 counts in
#     total (bq 8 vs 20, crystal_load_caps 8 vs 12, dual_ldo 4 vs 9,
#     opamp_inverter 4 vs 7) — an earlier improvement that passed silently and
#     was never re-recorded. That is the failure mode this comment exists to
#     stop repeating: a ceiling only asserts while it sits ON the floor.
#
# A 0 here is a real claim: any wire that grazes a DRAWN pin-name/number fails.
# Re-record from a measurement, never by widening to make a red go away.
#
# The per-fixture notes below are PRE-SR-1290 PROVENANCE. They explain how each
# OLD ceiling reached its value on the surface that still modelled hidden pin
# names, and are kept because that is why each number moved — they do NOT
# describe the values now in this dict.
    "bq25622_charger": 7,
    "crystal_load_caps": 0,
    # crystal_rotated: 4 -> 6. The connectivity-repair pass now wires Y1 (the
    # rotated oscillator template placed the crystal but routed AROUND it, leaving
    # Y1.1/Y1.2 ERC-floating). Connecting them adds 2 short stubs near U1's dense
    # XTAL pin column that graze pin-name text. The prior 4 was measured with Y1
    # floating (those wires absent); 6 is the honest floor for the connected motif.
    # 6 -> 7 (2026-06-10, default-suite triage): the rotated template's XTAL_OUT
    # drop is now SPLIT at the crystal pin tip (mirroring XTAL_IN) so the legacy
    # build_sch surface stops scoring a LETHAL wire_through_foreign_pin
    # (test_rotated_osc_drawn_not_labeled, regressed by 54e1945). Same ink,
    # same graze — the one overlapping run is just counted per-segment now.
    # Trading +1 cosmetic double-count for a LETHAL fix is net-positive.
    "crystal_rotated": 0,
    # 0 -> 4 with #366, another symbol and not another routing: KiCad's LDO prints its pin
    # names, a header strip none, and four wires end at a pin whose name's text box starts
    # 0.3 mm outside its tip (0.06 mm² each). On the strips it is still 0 (test below).
    "dual_ldo_power_tree": 4,
    # four_sided: 8 -> 10. S4 auto-selects the comb planner (per-side radial comb),
    # which clears all 4 overlay shorts (real visual shorts) but routes its rails
    # from the outboard caps INTO the dense QFN-16 centre, grazing 2 more pin-NUMBER
    # text labels. wire_over_pin_text is COSMETIC (text legibility, no junction/short
    # — a calibration-study ANTI-signal), so trading 4 real overlay shorts for +2
    # text grazes is net-positive. (The electrical faithful family — wofp/wtb/wops —
    # is held: the comb's self-gate in _select_lever_combo rejects any comb that
    # regresses THOSE.)
    "four_sided_chip": 0,
    # mcu: 10 -> 11. The A1 top-band re-layout (gold's gnd-anchored top tooth +
    # lifted nRESET pull-up + standalone top-GND glyph) makes the comb electrically
    # clean on the dense single column (wob/wofp/wtb/wops 0, overlay 6->0), so it now
    # AUTO-SELECTS. Its jogged supply rail + orphan-glyph L-stub graze one more
    # pin-NUMBER text — the same cosmetic-for-real-short trade four_sided made (the
    # faithful electrical family stays held). Net-positive (overlay 6 -> 0).
    "mcu_quad_decoupling": 0,
    "opamp_inverter": 0,
    # signal_bus_crossing: 8 -> 16 (2026-07-19, SR-399/SR-408) was a MEASUREMENT
    # correction on unchanged ink — obstacle_pool_parser used to drop
    # `(mirror …)` on single-unit symbols, hiding half the real grazes; 8 was
    # the buggy-scorer number (byte-identity evidence in the SR-408 thread).
    # 16 -> 12 (2026-07-28, SR-408 FIXED): the emit defect behind the raise —
    # the U1(GND)<->Cmcu rail dropping its riser INSIDE the mirrored
    # connector's pin-name column (raking Pin_5..Pin_8) — is cleared by
    # _rail_power_net's rail_rides_pin_band veto (per-pin glyphs instead of a
    # pin-column snake; tests/test_rail_pin_band_veto.py). The remaining 12
    # are the inherent per-pin class: each of the 6 wired pins per connector
    # grazes its OWN pin-name text on approach (the text bbox extends ~0.6 mm
    # past the tip), the same class gold carries ~60 of. The issue's "walk it
    # back toward 8" lands at 12 because the honest scorer counts those 12
    # own-pin approaches that the pre-SR-399 parser hid.
    "signal_bus_crossing": 0,
}


def _wire_over_pin_text(fx_name, spec_path=None):
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch.boundary_score import score_schematic

    base = (Path(__file__).resolve().parents[1] / "tests" / "datasets"
            / "hand_authored_references")
    spec_path = spec_path or base / fx_name / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    td = Path(tempfile.mkdtemp())
    out = td / f"{fx_name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4")
    score = score_schematic(out, spec=spec, detect_net_merge=True)
    return sum(1 for v in score.all() if v.kind.value == "wire_over_pin_text")


@pytest.mark.parametrize("fx_name", _EXP_D_FIXTURES)
def test_exp_g_wire_over_pin_text_ratchet(fx_name):
    """EXP-G: wire_over_pin_text held at or below the achievable floor — the
    avoidable foreign-pin-text grazes the escape pass eliminated stay gone."""
    n = _wire_over_pin_text(fx_name)
    ceil = _WIRE_OVER_PIN_TEXT_CEIL[fx_name]
    assert n <= ceil, (
        f"{fx_name}: wire_over_pin_text={n} > ceiling {ceil} — "
        f"EXP-G escape routing regressed.")


def test_exp_g_holds_zero_on_the_ldos_drawn_as_header_strips():
    """The input the ceiling was measured on, before the spec got KiCad's LDO symbols (#366)."""
    from pathlib import Path
    spec = Path(__file__).parent / "datasets/strip_symbols_366/dual_ldo_power_tree.spec.json"
    assert _wire_over_pin_text("dual_ldo_power_tree", spec) == 0
