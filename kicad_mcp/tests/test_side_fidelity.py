"""Phase 17 session 11 (B0) — side-of-IC placement fidelity metric + ratchet.

EXP-D found a real, previously-ungraded gap: the datasheet figure assigns each
functional group a **side of the IC** (BQ Fig 11-2: PMID caps N, VBUS NW, REGN
W, SYS caps + inductor E, BAT S, boot cap backside-under) and our boards meet
*distance* budgets while landing groups on the *wrong side*. The k·90° sweep
shows k=0 best on all three parts — not an IC-rotation error; the edge-ring
packer lets groups slide around courtyard corners off their pin's natural edge.

``grade_side_fidelity`` is the promoted metric (octant of companion centre
about the IC vs a golden side map; adjacent octant = half credit). The golden
maps here are the hand-read transcriptions of the TI layout figures
(cross-checked against the V1 VLM extractions in
``design/vlm_evaluator_protocols_2026-06-09.json`` — the two sources agree).

The **ratchet tests** pin the measured floors so any packer change that
regresses side fidelity fails loudly. Pre-B2 (nearest-edge packer) the three
parts measured 56 % / 43 % / 90 %; the B2 ``side_hint`` packer (hinted-edge
grouping + corner clamp + pin-biased row relax) raised them to **93.75 % /
92.86 % / 100 %**, which is what the floors now pin. The no-hint path was
proven byte-identical against a pre-B2 board snapshot when B2 landed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, grade_placement_fidelity, grade_side_fidelity,
    library_recipe, load_recipe,
)
from kicad_mcp.authoring.recipes.grader import SIDE_OCTANTS, _side_octant
from kicad_mcp.authoring.recipes.schema import RecipeSchemaError
from tests.conftest import require_krt, seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
import test_bq25622_genuine as bq             # noqa: E402
import test_sw_inner_layer as tps61235        # noqa: E402
import test_tps25810_genuine as tps25810      # noqa: E402

# Hand-read golden side maps from the TI layout figures (EXP-D), keyed by the
# genuine-part fixtures' refs. C8 is the BTST boot cap — backside-under in the
# figure, so octants don't apply.
GOLDEN_BQ = {"C1": "N", "C2": "N", "C3": "NW", "C6": "W", "C4": "E", "C5": "E",
             "L1": "E", "C7": "S", "C8": "under"}
GOLDEN_T6 = {"C1": "W", "C2": "E", "C3": "E", "C4": "E", "L1": "N",
             "C5": "S", "R1": "S"}
GOLDEN_T25 = {"C1": "W", "C2": "W", "C3": "E", "R1": "S", "R2": "N"}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A", "RVC0020A", "WQFN-HR18__RYK_TEX"):
        yield


def _build(mod, recipe, out_dir, placer=None):
    mod._register()
    kwargs = dict(place_board=True, layout_recipes=[recipe],
                  extra_lib_symbols=mod.LIB_SYMBOLS)
    if placer is not None:
        kwargs["placer"] = placer
    res = build_project(mod._spec(), out_dir, project_name="t", **kwargs)
    circ = parse_spec(mod._spec(), strict=True)
    bound = bind_recipe(circ, library_recipe(recipe))[0]
    return Path(res["files"]["pcb"]), bound


@pytest.fixture(scope="module")
def bq_board(tmp_path_factory):
    # The baseline/capstone build: golden-zones recipe + backside boot cap.
    return _build(bq, "bq25622_golden", tmp_path_factory.mktemp("bq"),
                  placer=BoardPlacerConfig(backside_opposite=True))


@pytest.fixture(scope="module")
def t6_board(tmp_path_factory):
    return _build(tps61235, "tps61235", tmp_path_factory.mktemp("t6"))


@pytest.fixture(scope="module")
def t25_board(tmp_path_factory):
    return _build(tps25810, "tps25810", tmp_path_factory.mktemp("t25"))


# --- the metric itself -------------------------------------------------------


def test_octant_is_y_down():
    """KiCad's board frame grows y DOWNWARD: a companion at negative dy is
    NORTH of the IC. The classic y-up mistake would flip N/S."""
    assert _side_octant(0.0, -1.0) == "N"
    assert _side_octant(0.0, 1.0) == "S"
    assert _side_octant(1.0, 0.0) == "E"
    assert _side_octant(-1.0, 0.0) == "W"
    assert _side_octant(1.0, -1.0) == "NE"
    assert _side_octant(-1.0, 1.0) == "SW"


def test_octant_boundaries():
    """22.5°-wide half-sectors: just inside each boundary classifies stably."""
    import math
    for i, name in enumerate(SIDE_OCTANTS):
        ang = math.radians(90 - 45 * i)          # octant centre (0=N, cw)
        assert _side_octant(math.cos(ang), -math.sin(ang)) == name


def test_grade_side_fidelity_credit_and_skips(t25_board, tmp_path):
    """Exact octant = 1.0, adjacent = 0.5, opposite = 0.0; 'under' and absent
    refs are skipped (not failed); a typo'd side raises."""
    pcb, bound = t25_board
    sf = grade_side_fidelity(pcb, bound, side_map={"C1": "W"})
    assert sf.max_score == 1.0 and sf.score == 1.0        # C1 really lands W
    sf = grade_side_fidelity(pcb, bound, side_map={"C1": "NW"})
    assert sf.score == 0.5                                # adjacent octant
    sf = grade_side_fidelity(pcb, bound, side_map={"C1": "E"})
    assert sf.score == 0.0                                # opposite side
    sf = grade_side_fidelity(
        pcb, bound, side_map={"C1": "under", "NOPE99": "N"})
    assert sf.max_score == 0.0 and sf.agreement is None
    assert sorted(sf.skipped) == ["C1", "NOPE99"]
    with pytest.raises(ValueError):
        grade_side_fidelity(pcb, bound, side_map={"C1": "NORTH"})


def test_rotation_sweep_k0_is_best(bq_board):
    """The EXP-D diagnostic: the misalignment is NOT a global IC rotation —
    the unrotated golden map must score at least as well as any k·90°."""
    pcb, bound = bq_board
    scores = [grade_side_fidelity(pcb, bound, side_map=GOLDEN_BQ, rot_k=k).score
              for k in range(4)]
    assert scores[0] == max(scores), scores


# --- B2: the bounded row pack ------------------------------------------------


def test_pack_row_bounded_no_overlap_is_identity():
    from kicad_mcp.authoring.pcb.board_placer import _pack_row_bounded
    import math
    inf = math.inf
    t = _pack_row_bounded([0.0, 5.0], [-inf, -inf], [inf, inf], [2.0])
    assert t == [0.0, 5.0]                       # already separated: untouched


def test_pack_row_bounded_separates_and_clamps():
    from kicad_mcp.authoring.pcb.board_placer import _pack_row_bounded
    import math
    inf = math.inf
    # two caps on one target, second clamped to [-1, 1]: order-preserving
    # separation by 2.0 with the box respected exactly.
    t = _pack_row_bounded([0.0, 0.0], [-inf, -1.0], [inf, 1.0], [2.0])
    assert t[1] - t[0] >= 2.0 - 1e-9
    assert -1.0 - 1e-9 <= t[1] <= 1.0 + 1e-9


def test_pack_row_bounded_free_caps_overflow_first():
    from kicad_mcp.authoring.pcb.board_placer import _pack_row_bounded
    import math
    inf = math.inf
    # [free, hinted, hinted] — the hinted pair fills its box, the free cap
    # is pushed past the corner (below the box), never a hinted one.
    t = _pack_row_bounded([0.0, 0.0, 0.0],
                          [-inf, -2.0, -2.0], [inf, 2.0, 2.0],
                          [2.0, 2.0])
    assert t[1] >= -2.0 - 1e-9 and t[2] <= 2.0 + 1e-9
    assert t[0] <= t[1] - 2.0 + 1e-9             # free cap took the overflow


def test_pack_row_bounded_wedged_is_infeasible():
    from kicad_mcp.authoring.pcb.board_placer import _pack_row_bounded
    import math
    inf = math.inf
    # hinted, free, hinted with boxes too tight to host the wedged free cap's
    # separations: must report infeasible (the caller falls back + warns),
    # never silently relocate a hinted cap.
    assert _pack_row_bounded([0.0, 0.0, 0.0],
                             [-1.0, -inf, -1.0], [1.0, inf, 1.0],
                             [2.0, 2.0]) is None


# --- B1: side_hint threads recipe → binder → compiler -------------------------


def _bound(mod, recipe):
    mod._register()
    circ = parse_spec(mod._spec(), strict=True)
    return circ, bind_recipe(circ, library_recipe(recipe))[0]


@pytest.mark.parametrize("mod,recipe,golden", [
    (bq, "bq25622_golden", GOLDEN_BQ),
    (bq, "bq25622", GOLDEN_BQ),
    (tps61235, "tps61235", GOLDEN_T6),
    (tps25810, "tps25810", GOLDEN_T25),
])
def test_recipe_side_hints_match_golden_maps(mod, recipe, golden):
    """The hints transcribed into the library recipes resolve, per bound ref,
    to exactly the hand-read golden side maps (C8 'under' has no hint — the
    boot cap is backside, octants don't apply)."""
    _, bound = _bound(mod, recipe)
    hints = {}
    for bc in bound.companions:
        if bc.side_hint and bc.ref not in hints:
            hints[bc.ref] = bc.side_hint
    want = {r: s for r, s in golden.items() if s != "under"}
    # the golden maps only cover recipe-anchored refs that carry a hint
    assert {r: hints.get(r) for r in want} == want
    assert not [w for w in bound.warnings if "side_hint" in w]


def test_grader_reads_hints_from_bound_recipe(t25_board):
    """With no explicit side_map the grader scores against the recipe's own
    hints — same verdict as the hand-read dict."""
    pcb, bound = t25_board
    from_recipe = grade_side_fidelity(pcb, bound)
    from_dict = grade_side_fidelity(pcb, bound, side_map=GOLDEN_T25)
    assert from_recipe.score == from_dict.score
    assert from_recipe.max_score == from_dict.max_score


def test_impossible_side_hint_downgraded_to_warning():
    """IN1 lives on the LEFT (W) package edge — a hint of E opposes the pin's
    own edge and is dropped with a warning (the hint picks among reachable
    edges; it cannot teleport a pin). A diagonal toward the edge (NW) is kept."""
    import json
    from pathlib import Path as P
    src = P(__file__).parents[1] / ("../packages/silkrein-layout/src/"
                                    "silkrein/layout/authoring/recipes/library/"
                                    "tps25810.json")
    tps25810._register()
    circ = parse_spec(tps25810._spec(), strict=True)

    d = json.loads(src.read_text())
    assert d["companions"][0]["net_role"] == "IN1"
    d["companions"][0]["side_hint"] = "E"
    bound = bind_recipe(circ, load_recipe(d))[0]
    assert any("side_hint 'E'" in w for w in bound.warnings)
    assert all(bc.side_hint is None for bc in bound.companions
               if bc.role == "bulk")

    d["companions"][0]["side_hint"] = "NW"
    bound = bind_recipe(circ, load_recipe(d))[0]
    assert not [w for w in bound.warnings if "side_hint" in w]
    assert any(bc.side_hint == "NW" for bc in bound.companions
               if bc.role == "bulk")


def test_schema_rejects_bad_side_hint():
    with pytest.raises(RecipeSchemaError):
        load_recipe({"part_match": {"value_regex": "X"},
                     "companions": [{"net_role": "VIN", "side_hint": "NORTH"}]})


def test_side_hint_lands_on_compiled_constraint():
    """compile_recipes carries the hint onto the placement Constraint — the
    seam the packer (B2) reads via ``_RelAnchor``."""
    tps25810._register()
    circ = parse_spec(tps25810._spec(), strict=True)
    comp = compile_recipes(circ, ["tps25810"])
    assert comp.constraints.fixed["C1"].side_hint == "W"
    assert comp.constraints.fixed["C3"].side_hint == "E"
    assert comp.constraints.fixed["R2"].side_hint == "N"


# --- the ratchet: the B2 floors (pre-B2 these measured 56/43/90 %) -----------


def test_bq25622_side_fidelity_floor(bq_board):
    """93.75 % — only L1 (the 1206 inductor at the south end of the E row)
    reads SE: three E-hinted bodies span ~7.4 mm against a 2.8 mm package, so
    the row's far end is geometrically past the octant boundary (the
    adjacent-octant half credit exists for exactly this)."""
    pcb, bound = bq_board
    sf = grade_side_fidelity(pcb, bound, side_map=GOLDEN_BQ)
    assert sf.max_score == 8.0                  # C8 'under' skipped, 8 graded
    assert sf.agreement >= 0.93, sf.summary()


def test_tps61235_side_fidelity_floor(t6_board):
    """92.86 % — only C2 (first of three E-hinted output caps on a 2.5 mm
    package) reads NE; same row-overflow geometry as the BQ inductor."""
    pcb, bound = t6_board
    sf = grade_side_fidelity(pcb, bound, side_map=GOLDEN_T6)
    assert sf.max_score == 7.0
    assert sf.agreement >= 0.92, sf.summary()


def test_tps25810_side_fidelity_floor(t25_board):
    """100 % — every group on its figure side (the 3×3 mm 20-pin package has
    room; pre-B2 R2 slid NW around the corner, the clamp holds it N)."""
    pcb, bound = t25_board
    sf = grade_side_fidelity(pcb, bound, side_map=GOLDEN_T25)
    assert sf.max_score == 5.0
    assert sf.agreement >= 1.0, sf.summary()


# --- Phase 18 P4: placement-fidelity (datasheet tightness) floor -------------


def test_bq25622_placement_fidelity_floor(bq_board):
    """Phase 18 P4 — the route-free datasheet-tightness instrument. Locks the
    BQ golden placement's reducible slack (Σ pin→cap − proximity-floor over the
    companions) as a ratchet: a regression that loosens the cluster (or loses a
    floor-limited cap) trips here. Measured baseline 2026-06-12: 18.8 mm total
    slack, 3/10 floor-limited, loosest = the I2C pull-ups + the SYS row.

    The slack is dominated by the routing-channel margin (≈0.25 mm/cap, the
    routability floor — tightening it past that breaks the route, measured) +
    the SYS E-edge spread; datasheet-tight needs local power pours, not closer
    placement. This floor guards what IS achievable on the routed-trace path."""
    from kicad_mcp.authoring.recipes import grade_placement_fidelity

    pcb, bound = bq_board
    circ = parse_spec(bq._spec(), strict=True)
    pf = grade_placement_fidelity(pcb, bound, circ, side_map=GOLDEN_BQ)
    assert pf.n_with_floor >= 9, pf.summary()        # all caps + R pull-ups
    assert pf.n_floor_limited >= 3, pf.summary()     # the as-tight-as-routable caps
    # ratchet: total slack must not regress past the measured baseline (+5 % slop)
    assert pf.total_slack_mm <= 19.8, pf.summary()
    assert pf.side and pf.side.agreement >= 0.93, pf.summary()


# --- S3: the KRT-backed routability axis (Phase 19) -------------------------


def test_placement_fidelity_routability_opt_in_and_degrades(
        bq_board, tmp_path, monkeypatch):
    """S3 — the routability axis is OPT-IN (default off → pure geometry, no KRT
    dependency) and degrades to ``available=False`` when KRT is absent WITHOUT
    breaking the geometry axes. Hermetic: point KRT discovery at an empty dir."""
    pcb, bound = bq_board
    circ = parse_spec(bq._spec(), strict=True)
    # default: no routability axis; the geometry grade is byte-unchanged
    pf0 = grade_placement_fidelity(pcb, bound, circ, side_map=GOLDEN_BQ)
    assert pf0.routability is None
    # KRT forced absent → axis present but available=False; geometry still grades
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path))
    pf = grade_placement_fidelity(pcb, bound, circ, side_map=GOLDEN_BQ,
                                  routability=True, route_nets=["*", "!GND"])
    assert pf.routability is not None and pf.routability.available is False
    assert pf.n_with_floor >= 9 and pf.side is not None   # geometry intact


@pytest.mark.krt
def test_bq25622_placement_fidelity_routability_floor(bq_board):
    """Phase 19 S3 — lock the KRT routability axis as a corpus floor. At the
    FR-equivalent 0.20 mm probe (the S1 finding — the board's own 0.15 mm makes
    KRT under-block fine-pitch corridors), the BQ golden placement boxes in its
    slot-economy competitors. Ratchet (lower=better): no MORE pads boxed than
    the measured baseline (6 placement_bound / 8 failed). KRT-gated — skips
    cleanly where KiCadRoutingTools is absent, and FAILS under
    KICAD_MCP_KRT_REQUIRED=1 on a lane that claims to have it (SR-1112).

    **PMID de-asserted 2026-08-26 (SR-1143).** This test asserted ``"PMID" in
    r.failed`` — "the package-bound floor-1 residue" — since the original S3
    commit, and it went red on ``main``. The answer is that PMID's membership
    was never a property of the *board*: it is a property of the **KRT version**
    the lane resolves.

    A 3-point bisect of the raw ``diagnose_routability`` census on this board,
    on KRT **v0.18.2** (the pinned submodule):

    ======================  ==========================  ================  ====
    commit                  failed                      placement_bound   pads
    ======================  ==========================  ================  ====
    ``e33a86f5^`` pre-SR-1088  BAT PMID REGN SCL SDA        BAT REGN SCL      8/10
                             SW SYS VBUS  (8)             SDA SW VBUS (6)
    ``e33a86f5``  SR-1088      *identical to pre*          *identical*       8/10
    ``origin/main`` SR-1109    REGN SCL SDA SW SYS          REGN SCL SDA      9/10
                             VBUS  (6)                    SW SYS VBUS (6)
    ======================  ==========================  ================  ====

    The mover is **SR-1109** (PR SR-1121, "every KRT call site reads the RUN's
    summary, not a reconciliation subset"), **not** SR-1088 — byte-identical to
    its parent here. KRT >= 0.17 ends a run with a reconciliation pass over its
    still-incomplete nets, and this call site read that pass's scoped
    ``JSON_SUMMARY`` as the whole run, discarding PMID's and BAT's recoveries.
    On v0.18.2 that is a real gain: ``pads_connected`` 8 -> 9, with
    ``sub_rule_rescued`` empty at all three points under ``KICAD_NET_RESCUE=0``,
    so nothing was laundered below the board's rules (the SR-1074/SR-1088 branch).

    **Re-measured across all three cores 2026-09-12 (SR-1578)**, same board, this
    box, `KICAD_ROUTING_TOOLS_DIR` pointed at each in turn:

    ========  ================================  =================  =======
    KRT       placement_bound                   n_failed           elapsed
    ========  ================================  =================  =======
    0.15.11   REGN BAT VBUS SDA SCL SW (6)      8                  0.85 s
    0.18.2    REGN VBUS SDA SCL SW SYS (6)      6                  1.36 s
    0.22.0    VBUS SW (2)                       2                  5.43 s
    ========  ================================  =================  =======

    Every assertion below holds on all three, so the ceilings stay where SR-1143
    recorded them rather than being ratcheted onto 0.22.0's tighter answer —
    which KRT resolves is still unsettled (SR-1567). What SR-1578 reported as
    "0.22.0 says 0 placement_bound" was never a census: it was a probe that
    died and graded as a flawless board (see the `nets_routed` assertion).

    **But CI resolves KRT v0.15.11, which has no reconciliation pass at all**
    (SR-1111 — the lane does not use the pinned submodule). There the census is
    the pre-SR-1109 one and PMID stays failed. Same commit, two environments,
    opposite answer — so **neither polarity may be asserted**. Everything else
    here is version-stable: on the v0.15.11 lane every assertion below passed
    and only the PMID line differed.

    What replaces the old line still asserts more than it did: the failure set
    may not grow past the baseline, every boxed net must be a failure, the
    slot-economy competitors must stay boxed, and **nothing may be sub-rule
    rescued** — the last is what stops a KRT that ignores
    ``KICAD_NET_RESCUE=0`` from showing up here as an improvement.
    """
    require_krt()
    pcb, bound = bq_board
    circ = parse_spec(bq._spec(), strict=True)
    pf = grade_placement_fidelity(pcb, bound, circ, side_map=GOLDEN_BQ,
                                  routability=True, route_nets=["*", "!GND"])
    r = pf.routability
    assert r is not None and r.available, pf.summary()
    # SR-1578: a probe that never produced a census used to reach the ratchets
    # below as a PERFECT board. It is now `available=False` above, carrying
    # KRT's reason; this asserts the positive half — the totals only a real
    # census can fill — so the ceilings underneath are read off a measurement.
    assert r.nets_routed is not None and r.nets_routed > 0, r.summary()
    assert r.probe_clearance_mm == 0.20                  # FR-equivalent probe
    # ratchet: the placement boxes no more pads than the measured baseline
    assert r.n_placement_bound <= 6, r.summary()
    assert r.n_failed <= 8, r.summary()
    # HONESTY GATE (SR-1143): a net "routed" only by dropping below the board's
    # design rules is not routed. Without this the two ratchets above reward
    # laundering — a lower n_failed reads as a better placement.
    assert r.sub_rule_rescued == [], r.summary()
    # structural S1 invariant: PMID's slot-economy competitor VBUS is boxed,
    # and every boxed net is by construction a failure.
    #
    # SW left this set by decision, not by drift (SR-2723, owner 2026-11-16).
    # SW is pour-served: KRT's main pass leaves it open, and its in-run plane
    # finalize closes it with a single tap via on L1.1, which the KiCad oracle
    # verifies complete. A pour net the finalize closes counts as ROUTED in
    # diagnose_routability's census, so it is neither a failure nor a
    # placement signal. This used to assert {"SW", "VBUS"} <= placement_bound.
    assert "VBUS" in set(r.placement_bound), r.summary()
    assert "SW" not in set(r.failed), r.summary()
    assert set(r.placement_bound) <= set(r.failed), r.summary()
    # PMID's membership of `failed` is deliberately NOT asserted, in EITHER
    # direction — it is a property of the KRT VERSION, not of this board. See
    # the docstring: v0.18.2 routes it, v0.15.11 does not, and SR-1111 is open on
    # the lane resolving whichever it finds. Asserting either polarity makes
    # this gate green on one box and red on the other.
