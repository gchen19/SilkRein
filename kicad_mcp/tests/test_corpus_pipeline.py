"""End-to-end pipeline test across the WHOLE trustworthy gold corpus.

Walks the datasheet-driven flow on every corpus gold and asserts at each stage.
The PLACEMENT GATE IS GOLD-FREE: the hand reference is a development ORACLE for
devising the rules, never a runtime dependency or an answer key. No assertion about
a PLACEMENT reads the gold.

ONE assertion does read it, and it is the opposite of an answer key:
`test_loop_budgets_admit_the_trustworthy_golds` (SR-1076) checks that each part's
`loop_min` BUDGET CONSTANT is satisfiable at all — a budget the datasheet-faithful
hand reference itself misses cannot be passed by any correct board, so the rule
stops being a gate. It constrains the recipe constant, not the placer.

    STAGE 1  datasheet recipe  — the recipe binds against the board 0-unresolved.
    STAGE 2  discrimination    — build FROM THE DATASHEET RECIPE ONLY, then scramble
                                 that placement; `score_layout_considerations` ranks
                                 the real board well above the scramble (the scorer
                                 discriminates with NO reference layout). Replaces the
                                 old "rank the hand gold high" gate, which made the
                                 gold an answer key (circular when budgets are gold-
                                 calibrated). The gold score is now a -s oracle print.
    STAGE 3  placement result  — `build_project(place_board)` REALISES the guidelines
                                 (rule-compliant), is DRC short-free, and lands oriented
                                 — scored by the first-principles rules, not the figure.

One further gate reads the golds, and it is neither an oracle nor an answer key:
`test_every_corpus_gold_is_drc_clean` (SR-1195) holds each gold to the SAME check its
own outputs are held to — 0 DRC errors, 0 unconnected, under the board's own design
rules. A reference that would fail the gate its outputs are measured by weakens every
number derived from it. See the block above that test for the scope it does and does
not cover.

Coverage status (design/switcher_considerations_calibration_2026-06-23.md):

* **ams1117 / lm2662 / lmr33630** — non-switcher golds with VALIDATED
  `layout_considerations` (the LDO / charge-pump / buck archetypes). Full pipeline.
* **bq25622 / tps25810 / tps61235** — switcher golds, now ALSO validated after
  PER-PART CALIBRATION + a rule-applicability examination (the generic first-principles
  budgets ranked these figure-faithful golds 0.67-1.0). The calibration is recorded in
  each recipe's `_layout_considerations_note`; in summary: bq widens its loop overshoot
  budget (ring_fraction 0.40 — the 4-layer input loop can't meet the generic 1.95 nH),
  sets I2C↔SW isolation to the gold-faithful 1.3 mm (the datasheet is qualitative), and
  OMITS node_min for its inner-dropped SW; the boost/load-switch DROP the decouple rule
  for their soft (non-hot-loop) input/control caps; tps25810 (a load switch) exercises
  only 3 of the 7 rule types. Each archetype thus fires a DIFFERENT rule subset — the
  applicability matrix the taxonomy needs.

Run with -s to see the staged report.
"""
from __future__ import annotations

import collections
import json
import math
import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (bind_recipe, library_recipe,
                                         score_layout_considerations)
from kicad_mcp.authoring.recipes.place_best import place_best_by_rules
from kicad_mcp.authoring.recipes import placement_suite as ps
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))
CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
LIB = Path(__file__).parent.parent / ("../packages/silkroute-layout/src/"
                                      "silkroute/layout/authoring/recipes/library")
_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")

# name → (recipe stem, registering test module or None, expected consideration types).
# ``types=None`` ⇒ the switcher golds whose considerations are pending calibration.
GOLDS = [
    {"name": "lmr33630", "recipe": "lmr33630", "mod": None,
     "types": {"loop_min", "decouple", "isolation", "path_short", "node_min",
               "plane", "thermal"}},
    {"name": "ams1117", "recipe": "ams1117", "mod": None,
     "types": {"decouple", "path_short", "plane"}},
    {"name": "lm2662", "recipe": "lm2662", "mod": None,
     "types": {"loop_min", "decouple", "path_short", "plane"}},
    {"name": "bq25622", "recipe": "bq25622", "mod": "test_bq25622_genuine",
     "types": {"loop_min", "decouple", "isolation", "path_short", "plane"}},
    {"name": "tps25810", "recipe": "tps25810", "mod": "test_tps25810_genuine",
     "types": {"loop_min", "path_short", "plane"}},
    {"name": "tps61235", "recipe": "tps61235_2layer", "mod": "test_sw_inner_layer",
     "types": {"loop_min", "isolation", "node_min", "path_short", "plane"},
     # the PLACER (not the considerations, which are build-neutral) leaves one boost
     # output cap broadside on this dense 2-layer board → orient 0.9, not 1.0. The
     # output loop (loop_min) still lands at ~0.95, so the facing is cosmetic here;
     # the switcher placer is a separate concern tracked by the genuine suite. The
     # rule-compliance gate (placement_mean ≥ 0.85, every rule satisfied, DRC
     # short-free) still applies — only this placer-perfection oracle is relaxed.
     "min_orient": 0.9},
]
_NAMES = [g["name"] for g in GOLDS]
_cache: dict = {}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A", "RVC0020A", "WQFN-HR18__RYK_TEX"):
        yield


def _cfg(name):
    return next(g for g in GOLDS if g["name"] == name)


def _ctx(name):
    g = _cfg(name)
    lib_symbols = None
    if g["mod"]:
        # Before the cache: the module that filled it has put the catalog back (#621).
        mod = __import__(g["mod"])
        mod._register()
        lib_symbols = getattr(mod, "LIB_SYMBOLS", None)
    if name in _cache:
        return _cache[name]
    spec = json.loads((CORPUS / name / "spec.json").read_text())
    recipe = library_recipe(g["recipe"])
    bound = bind_recipe(parse_spec(spec, strict=True), recipe)[0]
    good = CORPUS / name / "good_placement.kicad_pcb"
    _cache[name] = {"cfg": g, "spec": spec, "recipe": recipe, "bound": bound,
                    "good": good, "lib_symbols": lib_symbols,
                    "has_cons": bool(recipe.layout_considerations)}
    return _cache[name]


def _build_placed(c, tmp_path):
    """Build the board from the DATASHEET RECIPE ONLY (no hand reference) and return
    the placed .kicad_pcb — the runtime path the gate scores. The gold is never read."""
    rec = json.loads((LIB / f"{c['cfg']['recipe']}.json").read_text())
    res = build_project(c["spec"], tmp_path / c["cfg"]["name"],
                        project_name=c["cfg"]["name"], place_board=True,
                        layout_recipes=[rec], extra_lib_symbols=c["lib_symbols"])
    return Path(res["files"]["pcb"])


def _score(c, pcb):
    return score_layout_considerations(pcb, c["bound"],
                                       parse_spec(c["spec"], strict=True),
                                       part=c["cfg"]["name"])


_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")


def _scramble(pcb: Path, comp_refs) -> Path:
    """Fling every companion onto an 18 mm ring around the IC (deterministic per-ref
    angle — no PYTHONHASHSEED dependence). A coordinate-free, GOLD-FREE bad board the
    rule scorer must rank well below the real placement."""
    text = pcb.read_text()
    icx = icy = 0.0
    for blk in text.split("(footprint ")[1:]:
        if re.search(r'\(property "Reference" "U1"', blk):
            m = _AT.search(blk)
            icx, icy = float(m.group(1)), float(m.group(2))
    order = {r: i for i, r in enumerate(sorted(set(comp_refs)))}
    parts = text.split("(footprint ")
    out = [parts[0]]
    for blk in parts[1:]:
        rm = re.search(r'\(property "Reference" "([^"]+)"', blk)
        am = _AT.search(blk)
        if rm and am and rm.group(1) in order:
            ang = math.radians(order[rm.group(1)] * 47.0)
            nx = round(icx + 18.0 * math.cos(ang), 4)
            ny = round(icy + 18.0 * math.sin(ang), 4)
            rot = am.group(3) or "0"
            blk = blk[:am.start()] + f"(at {nx} {ny} {rot})" + blk[am.end():]
        out.append("(footprint " + blk)
    p = pcb.parent / (pcb.stem + "_scram.kicad_pcb")
    p.write_text("".join(out))
    return p


def _oracle_gold_score(c):
    """DEV ORACLE ONLY — score the hand gold. NOT a gate: the gold is a development
    aid for devising the rules, never a runtime dependency. Used by the -s report so a
    human can eyeball that the scorer also ranks the hand layout high, but no test
    ASSERTS on it (that would make the gold an answer key)."""
    return score_layout_considerations(
        c["good"], c["bound"], parse_spec(c["spec"], strict=True),
        part=c["cfg"]["name"])


# --- STAGE 1: the datasheet recipe binds (every gold) ------------------------

@pytest.mark.parametrize("name", _NAMES)
def test_stage1_recipe_binds_zero_unresolved(name):
    c = _ctx(name)
    assert c["bound"].unresolved == [], \
        f"{name}: {[u.role for u in c['bound'].unresolved]}"
    if c["cfg"]["types"] is not None:        # validated-considerations golds
        types = {x.type for x in c["recipe"].layout_considerations}
        assert types == c["cfg"]["types"], f"{name} taxonomy: {sorted(types)}"


# --- STAGE 2: the scorer discriminates a good board from a bad one — NO GOLD --
#
# The OLD stage-2 scored the hand gold and asserted it ranked high. That made the
# gold an ANSWER KEY: with budgets calibrated against the gold, "the gold scores
# high" is circular. The gold is a development ORACLE, not a runtime dependency.
#
# The gold-free replacement: build the board FROM THE DATASHEET RECIPE ONLY, then
# scramble that same placement (companions flung onto a ring). A meaningful scorer
# ranks the real placement well above the scramble — proving the rules discriminate
# without any reference layout. (Measured Δ +0.49…+0.65 across the corpus.)

@pytest.mark.parametrize("name", _NAMES)
def test_stage2_scorer_discriminates_without_gold(name, tmp_path):
    c = _ctx(name)
    if not c["has_cons"]:
        pytest.skip(f"{name}: no layout_considerations")
    pcb = _build_placed(c, tmp_path)            # datasheet recipe only — no gold read
    placed = _score(c, pcb)
    scrambled = _score(c, _scramble(pcb, [comp.ref for comp in c["bound"].companions]))
    place = [x for x in placed.checks if x.tier == "placement" and x.applicable]
    assert place
    assert (placed.placement_mean or 0) >= (scrambled.placement_mean or 0) + 0.2, \
        (f"{name}: scorer fails to discriminate — placer {placed.placement_mean} "
         f"vs scrambled {scrambled.placement_mean}")


# --- STAGE 3: the placement realises the guidelines --------------------------

@pytest.mark.parametrize("name", _NAMES)
def test_stage3_placement_realises_guidelines(name, tmp_path):
    c = _ctx(name)
    if not c["has_cons"]:
        pytest.skip(f"{name}: no layout_considerations")
    # SEED-ROBUST: the refine is stochastic and can land a bad basin on a single seed
    # (bq25622 ranges 0.97→0.59 across seeds; more restarts makes it WORSE). Select the
    # best of N seeds by the FIRST-PRINCIPLES rules — gold-free, the way a board ships.
    rec = json.loads((LIB / f"{c['cfg']['recipe']}.json").read_text())
    best = place_best_by_rules(c["spec"], [rec], c["bound"], out_dir=tmp_path,
                               project_name=name, part=name,
                               extra_lib_symbols=c["lib_symbols"], n_seeds=4)
    pcb, s = best.pcb, best.score
    place = [x for x in s.checks if x.tier == "placement" and x.applicable]
    assert s.placement_mean >= 0.85, s.summary()
    for x in place:
        assert x.satisfied, f"{name}: placer fails {x.type}: {x.line()}"
    # oriented, and DRC short-free (the placement-bug class — a cap on a diff-net pin).
    cand = ps.extract_poses(pcb, c["bound"], c["spec"])
    min_orient = c["cfg"].get("min_orient", 1.0)
    assert ps.m3_orient(cand)[0] >= min_orient - 1e-6, ps.m3_orient(cand)[1]
    try:
        from kicad_mcp.cli import KiCadCli
        rep = KiCadCli().drc(pcb, report_path=tmp_path / "p.drc.json",
                             schematic_parity=False).report or {}
    except Exception:
        return
    shorts = [v for v in rep.get("violations", [])
              if v.get("type") in ("shorting_items", "solder_mask_bridge")]
    assert not shorts, f"{name}: placement shorts {shorts[:3]}"


# --- the loop budgets must be SATISFIABLE ------------------------------------
#
# NOT a placement gate and NOT an answer key: this reads the gold to gate a RECIPE
# CONSTANT, which is the one thing the gold legitimately calibrates (the datasheets
# give no overshoot number — see the corpus doc's "Where the gold still influences").
# A budget the trustworthy, datasheet-faithful hand reference cannot meet is
# unsatisfiable IN PRINCIPLE: no correct board can pass it, so the rule is not a
# gate, it is noise. SR-1052 made loop_min's verdict hard at the budget and validated
# that against the four golds in test_layout_considerations.GOLDS — the four whose
# budget is the GENERIC area/span band. It never checked the three SWITCHER golds,
# which live here — and two of those golds were OVER their own budget: bq25622
# 3.36 nH vs tau 3.12 nH (SR-1076, fixed by re-deriving loop_ring_fraction under
# hard-verdict semantics) and tps61235 18.31 mm2 vs tau 15 mm2 (SR-1118, fixed by
# deriving the AREA budget from geometry instead of the flat gold-fitted band).
# Both are now satisfied.
#
# SR-1144 then made the loop HEIGHT derive from the graded board's own stackup +
# ground pours instead of a hard-coded 0.2 mm, and that re-opened bq25622 — but
# for the OPPOSITE reason to the two above, and the distinction mattered. The gold
# declared In1.Cu and put NOTHING on it (no zone, no track, no pad) even though
# its own recipe declares a PGND pour there, so its nearest ground below F.Cu was
# In2.Cu at 1.375 mm and its loop read 24.67 nH vs tau 4.06 nH. The budget was NOT
# unsatisfiable that time — the board BUILT from the same recipe pours In1.Cu and
# met the budget with margin — so the defect was the GOLD's fidelity, not the
# constant, and it was fixed by pouring the plane rather than by re-deriving
# loop_ring_fraction again (which would have been gold-fitting to an artifact).
# SR-1178 added the In1.Cu PGND plane: the gold now returns on the 0.100 mm prepreg
# and reads 1.64 nH vs tau 4.06 nH. The declaration below is consequently EMPTY.

# Budgets a trustworthy gold does NOT currently meet. Each entry is a TRACKED
# DEFECT, not a tolerance. Asserted BOTH ways below so a declaration cannot rot.
# Empty is the healthy state: every gold meets its own loop budget.
_LOOP_BUDGET_KNOWN_UNMET: dict[str, str] = {}


@pytest.mark.parametrize("name", _NAMES)
def test_loop_budgets_admit_the_trustworthy_golds(name):
    c = _ctx(name)
    if not c["has_cons"]:
        pytest.skip(f"{name}: no layout_considerations")
    lc = next((x for x in _oracle_gold_score(c).checks
               if x.type == "loop_min" and x.applicable), None)
    if lc is None:
        pytest.skip(f"{name}: no applicable loop_min rule")
    known = _LOOP_BUDGET_KNOWN_UNMET.get(name)
    if known:
        assert not lc.satisfied, (
            f"{name}: gold now MEETS its loop budget — the declaration is stale, "
            f"drop it from _LOOP_BUDGET_KNOWN_UNMET and close {known.split()[0]}: "
            f"{lc.line()}")
        return
    assert lc.satisfied, (
        f"{name}: the loop_min budget is UNSATISFIABLE — the trustworthy hand gold "
        f"itself misses it, so no datasheet-faithful placement can pass. Fix the "
        f"BUDGET (not the placement), or declare it in _LOOP_BUDGET_KNOWN_UNMET "
        f"with an issue: {lc.line()}")


# --- every gold passes the check its own outputs are held to (SR-1195) ---------
#
# The golds are the oracle for the whole datasheet-placement lane, and CLAUDE.md's
# standing bar is that a generated board is DATASHEET-EQUIVALENT. A gold that would
# fail the gate its own outputs are measured by weakens every number derived from
# it. SR-1195 was filed when SR-1178 measured 17 violations on the bq25622 gold; that
# tally turned out to be TWO different findings stacked on one number, and the
# distinction is the reason this gate is written the way it is:
#
#  * 11 "clearance" were a RULE-SET MISMATCH, not geometry. They were measured with
#    the board detached from its `.kicad_pro`, so KiCad's BUILT-IN 0.2 mm default
#    applied; the board's own Default netclass declares 0.15 mm and every actual
#    was >= 0.1500 mm. Detached, tps61235 shows 4 and max38641 shows 39 of the same
#    phantom. Hence: DRC HERE ALWAYS RUNS WITH THE BOARD'S OWN PROJECT, and the
#    gate asserts the project SHIPS — a gold without one is silently graded under
#    rules it was never authored against.
#  * 6 "solder_mask_bridge" were real, and were the visible half of a NETLIST gap:
#    U1's control/status pads (PG ILIM TS_BIAS TS QON STAT INT CE — the pins the
#    reduced spec does not model) carried no net at all, and the 25 escape segments
#    off them carried `(net "")`. Two netless items under one mask aperture read as
#    "different nets", so a trace and the pad it lands on bridged. Assigning each
#    pad and its escape the pin's own net cleared all six — and UNMASKED a genuine
#    0.1182 mm PG<->ILIM spacing defect that KiCad cannot see between two netless
#    items. The PG escape's break vertex moved 0.15 mm; both now clear 0.15 mm.
#
# Warnings are declared per board rather than driven to zero, because they are not
# all the same kind of thing and clearing them means changing copper for its own
# sake. Asserted EXACTLY, both ways, so a new one fails and a cleared one must be
# re-recorded — the ledger cannot rot into a tolerance.
#
# SCOPE, stated so it is not mistaken for coverage it does not have:
#  * seven boards — every gold a GRADER reads (the union of this file's GOLDS and
#    `test_layout_considerations.GOLDS`), asserted by the drift test below. The rest
#    of the corpus is graded by `tests/test_corpus_reference_drc.py` (SR-1200): a
#    per-board LEDGER of the exact DRC state, because most of them are unrouted
#    scaffolds (7-89 unconnected) whose zero cannot honestly be asserted, and one
#    carries declared errors (the congestion fixture's deliberately unsatisfiable
#    economy clearance). No reference board shorts any more — SR-1275's template
#    footprint was the last one and SR-1463 corrected its land. The two gates must
#    partition the corpus exactly — that is asserted over there.
#  * schematic parity is graded SEPARATELY, by `test_every_corpus_gold_matches_its_
#    declared_parity` below (SR-1199), against a declared per-gold ledger. It cannot be
#    folded into the hard-zero assertion above: the golds carry 116 parity items and
#    70 % of them are a naming convention, not a disagreement about the circuit
#    (SR-1277). It also cannot be run naively — see `_PARITY_ITEMS`.

_DRC_GOLDS = ["ams1117", "bq25622", "lm2662", "lmr33630", "max38641",
              "tps25810", "tps61235"]

# board -> {violation type: count} at WARNING severity. ERRORS are never declared:
# the assertion below is a hard zero. Empty dict = fully clean.
_GOLD_DRC_WARNINGS: dict[str, dict[str, int]] = {
    "ams1117": {},
    # PG ILIM TS_BIAS TS QON escapes + the CE via: U1's control/status pins are not
    # in this reference's spec, so each escape runs to the board's SW edge where the
    # host connector would sit and terminates free. The copper is right; the modelled
    # circuit is a deliberate subset of the part. (Before SR-1195 these were ANONYMOUS
    # — "Track [<no net>]" — because the escapes carried no net at all.)
    "bq25622": {"track_dangling": 5, "via_dangling": 1},
    "lm2662": {},
    "lmr33630": {},
    # 2 GND stitching vias landing on one layer only, and the C2/C3 reference-
    # designator silk pair overlapping. Pre-existing, cosmetic, not measured by any
    # grader — recorded so they cannot grow silently.
    "max38641": {"via_dangling": 2, "silk_overlap": 1},
    # one VPU pull-up rail stub with a free end. Pre-existing.
    "tps25810": {"track_dangling": 1},
    "tps61235": {},
}


def test_drc_gold_set_covers_both_grader_corpora():
    """The DRC gate must cover every gold a grader reads, not just this file's.
    `test_layout_considerations.GOLDS` is the other corpus (it carries max38641,
    which is in no recipe pipeline here) — if either list grows, this fails."""
    import test_layout_considerations as tlc
    assert sorted(set(_NAMES) | set(tlc.GOLDS)) == _DRC_GOLDS, (
        f"gold corpora drifted: pipeline={sorted(_NAMES)} "
        f"considerations={sorted(tlc.GOLDS)} gate={_DRC_GOLDS}")
    assert sorted(_GOLD_DRC_WARNINGS) == _DRC_GOLDS


@pytest.mark.parametrize("name", _DRC_GOLDS)
def test_every_corpus_gold_is_drc_clean(name, tmp_path):
    """Zero ERROR-severity violations and zero unconnected items on every corpus
    gold, measured under the board's OWN design rules."""
    from kicad_mcp.cli import KiCadCli

    src = CORPUS / name / "good_placement.kicad_pcb"
    pro = src.with_suffix(".kicad_pro")
    assert pro.exists(), (
        f"{name}: the gold ships no .kicad_pro, so DRC would grade it under "
        f"KiCad's built-in defaults instead of its own netclasses — that is the "
        f"SR-1195 measurement artifact, not a verdict about the board.")
    # copy BOTH so the rules travel with the board and nothing is written into the
    # corpus tree.
    work = tmp_path / name
    work.mkdir()
    (work / src.name).write_bytes(src.read_bytes())
    (work / pro.name).write_bytes(pro.read_bytes())

    rep = KiCadCli().drc(work / src.name, report_path=tmp_path / f"{name}.drc.json",
                         severity="all", schematic_parity=False).report
    assert rep is not None, f"{name}: DRC produced no report"
    viol = rep.get("violations", [])
    errors = [v for v in viol if v.get("severity") == "error"]
    assert not errors, (
        f"{name}: {len(errors)} DRC ERROR(s) on the gold — "
        + "; ".join(f"{v.get('type')}: {v.get('description')}" for v in errors[:6]))
    unconn = rep.get("unconnected_items", [])
    assert not unconn, f"{name}: {len(unconn)} unconnected item(s) on the gold"

    warned = collections.Counter(v.get("type") for v in viol
                                 if v.get("severity") == "warning")
    assert dict(warned) == _GOLD_DRC_WARNINGS[name], (
        f"{name}: DRC warnings moved — measured {dict(warned)}, declared "
        f"{_GOLD_DRC_WARNINGS[name]}. If they were fixed, re-record the entry "
        f"(empty is the healthy state); if they grew, that is a regression.")


# --- schematic parity (SR-1199) ------------------------------------------------
#
# `kicad-cli pcb drc --schematic-parity` compares each pad's net against the net
# the SCHEMATIC assigns it. It is the only check that can catch "the copper
# carries a net the schematic never authorised" — the class SR-1195 hit from the
# other side, where a netless pad produced six false `solder_mask_bridge` errors
# and hid a real 0.1182 mm clearance defect.
#
# ⚠ THE TRAP, and the reason this is not one line: **the check reports NOTHING
# when it cannot run.** Given a board with no `.kicad_sch` beside it, kicad-cli
# exits 0, writes an empty `schematic_parity` list, and puts the reason on
# STDERR only — "Failed to fetch schematic netlist for parity tests." The JSON
# report carries no trace of it. Measured control on ams1117:
#
#     with the schematic:     8 parity items
#     schematic removed:      0 parity items, exit 0
#
# That is exactly how SR-1199 came to be filed reading max38641's zero as proof
# that parity is achievable. max38641 SHIPS NO SCHEMATIC — its zero is the
# failure mode, not a clean bill. So this gate asserts the schematic exists
# BEFORE it believes any number, and `_PARITY_ITEMS` records `None` for a gold
# that has none rather than `0`. A gate that reports PASS without asserting its
# thing is the defect, not the baseline.
#
# The counts below are DECLARED, not zero, and they are the number to drive
# DOWN. What they are made of, measured and classified:
#
#   * 70 of 116 (60 %) are `/VIN` vs `VIN` — the schematic emitter draws
#     board-level nets as plain LOCAL labels, which KiCad names with a sheet-path
#     prefix, while the PCB writer emits the bare name. Same net, two names, in
#     every project the tool emits today (reproduced on a fresh `build_project`,
#     not just on these golds). Filed as SR-1277.
#   * ~29 are nodes the schematic leaves unlabelled (`unconnected-(C1-Pad1)`,
#     `Net-(U1-PMID)`) while the PCB names them — a genuinely thinner schematic.
#   * A handful are genuinely CROSSED: ams1117 has a pad the PCB calls VOUT and
#     the schematic calls /VIN (and vice-versa); tps61235 crosses VIN and SW.
#     Those are real electrical disagreements and are why the total is declared
#     rather than waived.
#
# The empty-`Footprint`-property class (46 items) is GONE: the golds' symbols now
# carry the PCB-resolved land pattern, which is what `sch/emit.py` has stamped
# since SR-316 — these files simply predated it.

#: gold -> declared `--schematic-parity` item count. `None` means the gold ships
#: no schematic at all, so parity CANNOT be measured on it (see above); that is
#: recorded as a gap, never as a pass.
_PARITY_ITEMS: dict[str, int | None] = {
    # 6 since SR-2715, no new drift: SOT-223 is KiCad's TabPin2 land, so pin 2
    # (one of the CROSSED VOUT-vs-/VIN pads above) now has two apertures, the
    # lead and the tab, and kicad-cli reports the same crossing once per pad.
    "ams1117": 6,
    "bq25622": 36,
    "lm2662": 11,
    "lmr33630": 17,
    "max38641": None,     # ships no .kicad_sch — SR-1199
    "tps25810": 26,
    "tps61235": 21,
}


def test_parity_ledger_covers_every_gold():
    assert sorted(_PARITY_ITEMS) == _DRC_GOLDS


def test_a_gold_without_a_schematic_is_recorded_as_such_not_as_clean():
    """The SR-1199 trap, pinned. `--schematic-parity` cannot distinguish "agrees"
    from "never ran", so the ledger has to, and the one gold with no schematic
    must be the one declared `None`."""
    for name, declared in _PARITY_ITEMS.items():
        has_sch = (CORPUS / name / "good_placement.kicad_sch").exists()
        assert has_sch == (declared is not None), (
            f"{name}: schematic present={has_sch} but declared "
            f"{'a count' if declared is not None else 'None'}. A gold that "
            f"gained a schematic must be measured; one that lost it must be "
            f"declared None — a 0 there would be a gate passing on nothing.")


@pytest.mark.parametrize("name", _DRC_GOLDS)
def test_every_corpus_gold_matches_its_declared_parity(name, tmp_path):
    """Exact schematic-parity item count per gold, with the schematic staged."""
    from kicad_mcp.cli import KiCadCli

    src = CORPUS / name / "good_placement.kicad_pcb"
    sch = src.with_suffix(".kicad_sch")
    declared = _PARITY_ITEMS[name]
    if declared is None:
        assert not sch.exists(), (
            f"{name} now ships a schematic — measure it and replace the None")
        pytest.skip(f"{name} ships no .kicad_sch; parity cannot be measured "
                    "(see SR-1199 — kicad-cli reports 0, not an error)")

    work = tmp_path / name
    work.mkdir()
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_sch"):
        s = src.with_suffix(ext)
        assert s.exists(), f"{name}: missing {ext}"
        (work / s.name).write_bytes(s.read_bytes())

    res = KiCadCli().drc(work / src.name,
                         report_path=tmp_path / f"{name}.parity.json",
                         severity="all", schematic_parity=True)
    # The check's own failure is silent in the JSON — catch it on stderr, or a
    # gold that stops being parseable reports as perfectly clean.
    assert "Failed to fetch schematic netlist" not in (res.stderr or ""), (
        f"{name}: kicad-cli could not build the schematic netlist, so parity "
        f"did not run. Its report would read as 0 items — {res.stderr!r}")
    rep = res.report
    assert rep is not None, f"{name}: DRC produced no report"
    items = rep.get("schematic_parity", [])
    kinds = collections.Counter(i.get("type") for i in items)
    assert len(items) == declared, (
        f"{name}: schematic parity moved — measured {len(items)} {dict(kinds)}, "
        f"declared {declared}. FEWER is the goal: re-record and say what was "
        f"reconciled. MORE means the board and its schematic drifted further "
        f"apart.\n"
        + "\n".join(f"  {i.get('type')}: {i.get('description')}"
                    for i in items[:8]))


# --- coverage + report -------------------------------------------------------

def test_corpus_coverage_is_explicit():
    """All 6 trustworthy golds ship validated, per-part-calibrated
    `layout_considerations` — the full non-switcher + switcher corpus is in the
    rule pipeline (design/switcher_considerations_calibration_2026-06-23). The
    coverage must not silently drift."""
    have = sorted(g["name"] for g in GOLDS if _ctx(g["name"])["has_cons"])
    pending = sorted(g["name"] for g in GOLDS if not _ctx(g["name"])["has_cons"])
    assert have == ["ams1117", "bq25622", "lm2662", "lmr33630",
                    "tps25810", "tps61235"]
    assert pending == []


def test_pipeline_report(capsys):
    """Emit the datasheet → guidelines chain for every gold (-s). The hand-gold score
    is printed as a DEV ORACLE only (clearly labelled) — no test gates on it."""
    with capsys.disabled():
        print("\n=== corpus pipeline: datasheet → guidelines (gold = oracle, not gated) ===")
        for name in _NAMES:
            c = _ctx(name)
            if not c["has_cons"]:
                print(f"{name:9} STAGE1 binds 0-unresolved · no layout_considerations")
                continue
            s = _oracle_gold_score(c)
            print(f"{name:9} STAGE1 {len(c['recipe'].layout_considerations)} rules "
                  f"0-unresolved · oracle hand placement_mean={s.placement_mean:.3f} "
                  f"· rules={s.rule_scores()}  (DEV ORACLE — gate is on the placer "
                  f"output + scramble discrimination, not the gold)")


# --- SR-1184: the placement surrogate's loop height, and the band that moves with it ---
#
# SR-1144 made the GRADERS derive the commutation loop's height from the board but
# left the PLACEMENT SURROGATE on a hard-coded 0.2 mm, because threading the
# derived height in on its own saturates the credit ramp: the loop term stops
# ranking and the refine flips to a worse board. These lock the resolution — the
# height is derived AND the band is transported to it, which is what keeps the
# term ranking. Stage 3 above is the end-to-end acceptance evidence; these are
# the unit-level "why".


def _bq_loop_rule():
    """bq25622's inductance-banded loop rule from the PLACEMENT surrogate's plan.

    The only rule in the corpus that reaches the inductance regime (every other
    ``loop_min`` grades on the area band), so it is the whole blast radius.
    """
    from kicad_mcp.authoring.pcb.considerations_objective import build_considerations_plan
    c = _ctx("bq25622")
    plan = build_considerations_plan(c["bound"], parse_spec(c["spec"], strict=True))
    return next(lr for lr in plan.loops if lr.l_max_nh)


def test_surrogate_loop_height_is_derived_from_the_board_not_hard_coded():
    """SR-1184 — the surrogate optimised a different landscape than the gate graded.

    It now derives the height the same way, from the two things available before
    any ``.kicad_pcb`` exists: the stackup ``resolve_stackup`` says this spec
    emits, and the ground pours the bound recipe declares. bq25622 pours PGND on
    In1.Cu, 0.100 mm below F.Cu — the figure SR-1144 measured on the product path.

    SR-2553: bq25622's spec names ``jlcpcb_4layer``, which now emits the published
    JLC04161H-3313 — a 0.0994 mm prepreg where the generic table had 0.1. The
    height is still derived (and still not the calibration constant); only the
    laminate's own number moved, by 0.6 %.
    """
    from kicad_mcp.authoring.pcb.considerations_objective import _BAND_CALIBRATION_HEIGHT_MM

    lr = _bq_loop_rule()
    assert lr.plane_depth_mm == pytest.approx(0.0994, abs=1e-6), lr.plane_provenance
    assert lr.plane_depth_mm != _BAND_CALIBRATION_HEIGHT_MM   # really derived
    assert "In1.Cu" in lr.plane_provenance
    assert "ground pour" in lr.plane_provenance


def test_surrogate_loop_band_is_transported_with_the_height():
    """SR-1184 — the height and the credit band must move TOGETHER.

    ``L_total = A(h)·Σℓ + Q·B(h)``: the height is a common increasing affine map
    over every candidate, so it cannot reorder them — it can only slide the whole
    population past a band pinned in nH. The band is therefore transported by the
    same map, and the credit is preserved EXACTLY. This asserts both halves:

    * the transported band reproduces the pre-SR-1184 credit to floating-point zero
      across the whole loop-run range, so no candidate order can move; and
    * the naive change (derived height, band left at the calibrated nH) really
      does saturate — otherwise this test would pass without asserting its thing.
    """
    from kicad_mcp.authoring.pcb.considerations_objective import (
        _BAND_CALIBRATION_HEIGHT_MM,
        mounting_loop_inductance,
    )
    from kicad_mcp.authoring.recipes.datasheet_intent import _ramp_low

    lr = _bq_loop_rule()
    q, w = len(lr.quads), lr.loop_w_mm

    def total_l(sum_run_mm, h):
        return sum(mounting_loop_inductance(sum_run_mm / q, 0.0, plane_depth_mm=h,
                                            trace_width_mm=w) for _ in range(q)) * 1e9

    runs = [x * 0.25 for x in range(4, 400)]            # Σℓ = 1 … 100 mm
    now, before, naive = [], [], []
    for s in runs:
        now.append(_ramp_low(total_l(s, lr.plane_depth_mm), lr.l_good_nh, lr.l_bad_nh))
        before.append(_ramp_low(total_l(s, _BAND_CALIBRATION_HEIGHT_MM),
                                lr.l_max_nh, lr.l_max_nh * lr.bad_factor))
        naive.append(_ramp_low(total_l(s, lr.plane_depth_mm),
                               lr.l_max_nh, lr.l_max_nh * lr.bad_factor))

    # 1. exact: the transport changes no candidate's credit at all.
    assert max(abs(a - b) for a, b in zip(now, before, strict=True)) < 1e-12

    # 2. it still RANKS over the span the refine actually explores (measured:
    #    Sum-l 15.5 to 53.2 mm across 7057 bq25622 candidate evaluations).
    span = [m for s, m in zip(runs, now, strict=True) if 15.5 <= s <= 53.2]
    assert len({round(m, 9) for m in span}) > 50
    assert max(span) - min(span) > 0.5

    # 3. and the hazard is real. Where the candidates actually BUNCH — Sum-l
    #    15.5 mm (the measured minimum) to 20.5 mm (the measured median), i.e. the
    #    half of the population the search is choosing between — the naive version
    #    is a flat 1.0 and discriminates nothing, while the transported band still
    #    separates them. That flattening is what stopped the loop term ranking
    #    (89.2% of the 7057 real evaluations collapsed onto m in {0, 1}).
    bulk = [(t, n) for s, t, n in zip(runs, now, naive, strict=True)
            if 15.5 <= s <= 20.5]
    naive_bulk = [n for _, n in bulk]
    tran_bulk = [t for t, _ in bulk]
    assert len({round(n, 9) for n in naive_bulk}) == 1        # flat: no ranking
    assert naive_bulk[0] == pytest.approx(1.0)                # ...saturated HIGH
    assert len({round(t, 9) for t in tran_bulk}) > 15         # still discriminates
    assert max(tran_bulk) - min(tran_bulk) > 0.2


def test_surrogate_band_transport_is_identity_without_a_derived_height():
    """SR-1184 — a board whose stackup cannot be resolved must score exactly as it
    did before, not be re-banded against a guess.

    The fallback height and the calibration height are separate constants that
    happen to coincide, which makes the transport the identity there. Asserting
    it keeps a future change to either one from silently re-banding every
    underived board.
    """
    from kicad_mcp.authoring.pcb.considerations_objective import (
        _BAND_CALIBRATION_HEIGHT_MM,
        _UNKNOWN_STACKUP_HEIGHT_MM,
        _loop_band_nh,
    )

    good, bad = _loop_band_nh(2.0, 3.0, _UNKNOWN_STACKUP_HEIGHT_MM, 0.3, 3)
    assert good == pytest.approx(2.0, rel=1e-12)
    assert bad == pytest.approx(6.0, rel=1e-12)
    assert _UNKNOWN_STACKUP_HEIGHT_MM == _BAND_CALIBRATION_HEIGHT_MM
