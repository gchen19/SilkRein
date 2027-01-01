"""Rule-primary placement gate — ``score_layout_considerations`` (the datasheet's
WRITTEN layout considerations made first-principles-scorable).

design/datasheet_considerations_scoring_scope_2026-06-23.md flips the gold from
*target* to *sanity check*: a correct rule scorer must rank the hand layout high.
This file is that sanity gate plus the anti-Goodhart discrimination (a board that
spreads its companions must score strictly lower than the hand) and the schema
contract.

The trustworthy non-switcher golds carry a transcribed ``layout_considerations``
block (lmr33630 buck / ams1117 LDO / lm2662 charge-pump). The taxonomy is
validated across archetypes: the LDO has no ``loop_min``/``node_min`` (no
switching), the charge-pump's ``loop_min`` grades the flying-cap BRIDGE span (no
ground leg). plane/thermal are copper/fab tier — reported, but the gate is the
PLACEMENT tier (these are placement golds; the thermal via field is a fab follow-up).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.recipes import score_layout_considerations
from kicad_mcp.authoring.recipes.datasheet_intent import IntentThresholds
from kicad_mcp.authoring.recipes.schema import (
    LayoutConsideration, RecipeSchemaError, load_recipe)

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
LIB = Path(__file__).parent.parent / ("../packages/silkrein-layout/src/"
                                      "silkrein/layout/authoring/recipes/library")
# the golds that ship a transcribed layout_considerations block + are gated on
# RULE-COMPLIANCE (not gold-resemblance / the switcher intent-realizer). max38641
# is a buck but ships no intent_ref — its user gold is a compact, rule-sensible
# arrangement, so it rides the rule-compliance gate like the non-switcher golds.
GOLDS = ["lmr33630", "ams1117", "lm2662", "max38641"]
_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")
_ctx_cache: dict = {}


def _ctx(name: str) -> dict:
    if name in _ctx_cache:
        return _ctx_cache[name]
    cdir = CORPUS / name
    spec = json.loads((cdir / "spec.json").read_text())
    recipe = library_recipe(name)
    bound = bind_recipe(parse_spec(spec, strict=True), recipe)[0]
    good = cdir / "good_placement.kicad_pcb"
    seg = good.read_text().split('(property "Reference" "U1"')[0]
    m = list(_AT.finditer(seg))[-1]
    ctx = {"spec": spec, "recipe": recipe, "bound": bound, "good": good,
           "ic": (float(m.group(1)), float(m.group(2)))}
    _ctx_cache[name] = ctx
    return ctx


def _score(name: str, pcb: Path):
    c = _ctx(name)
    return score_layout_considerations(
        pcb, c["bound"], parse_spec(c["spec"], strict=True), part=name)


# --- Phase A: schema ---------------------------------------------------------

def test_default_recipe_has_no_considerations():
    """A recipe without the block defaults to empty (byte-identical contract)."""
    rec = load_recipe({"part_match": {"value_regex": "X"}})
    assert rec.layout_considerations == []


def test_consideration_parses_and_references_roles():
    rec = load_recipe({"part_match": {"value_regex": "X"}, "layout_considerations": [
        {"rule": 1, "type": "loop_min", "nets": ["VIN", "PGND"], "cite": "p1"},
        {"rule": 4, "type": "isolation", "sensitive": "FB", "noisy": "SW",
         "min_clearance_mm": 2.0},
        {"rule": 9, "type": "node_min", "net": "SW"},
    ]})
    types = [c.type for c in rec.layout_considerations]
    assert types == ["loop_min", "isolation", "node_min"]
    # the roles a consideration names flow into roles_referenced (binder resolves them)
    assert {"VIN", "PGND", "FB", "SW"} <= rec.roles_referenced()


def test_bad_consideration_type_rejected():
    with pytest.raises(RecipeSchemaError):
        LayoutConsideration.from_dict({"type": "not_a_type"})


def test_consideration_missing_type_rejected():
    with pytest.raises(RecipeSchemaError):
        LayoutConsideration.from_dict({"rule": 1})


# --- Phase C: the gold sanity gate -------------------------------------------

@pytest.mark.parametrize("name", GOLDS)
def test_gold_ships_considerations(name):
    """Each trustworthy non-switcher gold carries a transcribed block."""
    assert _ctx(name)["recipe"].layout_considerations, \
        f"{name}: no layout_considerations transcribed"


@pytest.mark.parametrize("name", GOLDS)
def test_gold_binds_considerations_zero_unresolved(name):
    assert _ctx(name)["bound"].unresolved == []


@pytest.mark.parametrize("name", GOLDS)
def test_gold_scores_high_on_every_placement_rule(name):
    """The sanity gate: the HAND layout scores high on every PLACEMENT-tier rule
    (a rule that ranks the gold low is a wrong metric/budget, not a bad gold). The
    copper tier (plane/thermal) is reported but not gated — these are placement
    golds, and the thermal via field is a fab follow-up."""
    s = _score(name, _ctx(name)["good"])
    place = [c for c in s.checks if c.tier == "placement" and c.applicable]
    assert place, f"{name}: no placement-tier rules graded"
    assert s.placement_mean >= 0.95, \
        f"{name}: placement_mean {s.placement_mean:.3f} < 0.95 — {s.summary()}"
    for c in place:
        assert c.margin >= 0.85, \
            f"{name}: rule {c.rule} ({c.type}) margin {c.margin:.3f} < 0.85 — {c.line()}"


@pytest.mark.parametrize("name", GOLDS)
def test_placer_output_is_rule_compliant(name, tmp_path):
    """Phase D — the PRIMARY placement gate. The PLACER's ``build_project`` board
    (not only the hand gold) must realise the datasheet rules: every placement-tier
    rule satisfied, ``placement_mean`` high. This is the bar the placer is held to
    after the gate swap — it REPLACES gold-resemblance (M1 pose / M4 arrangement,
    demoted to a wide drift guard in test_placement_suite). The point: a placement
    that lands on the *other* valid arrangement (so M1 reads a few mm of "drift" off
    the hand FIGURE) still PASSES, because it complies with the datasheet RULES —
    the exact case the scoring-lenses render shows (the algo board scores 0.99-1.0
    rule-compliance at M1≈2.4-2.9 mm)."""
    c = _ctx(name)
    rec = json.loads((LIB / f"{name}.json").read_text())
    res = build_project(c["spec"], tmp_path / name, project_name=name,
                        place_board=True, layout_recipes=[rec])
    s = score_layout_considerations(
        Path(res["files"]["pcb"]), c["bound"],
        parse_spec(c["spec"], strict=True), part=name)
    place = [x for x in s.checks if x.tier == "placement" and x.applicable]
    assert place, f"{name}: no placement-tier rules graded on the placer board"
    assert s.placement_mean >= 0.85, \
        f"{name}: placer placement_mean {s.placement_mean:.3f} < 0.85 — {s.summary()}"
    for x in place:
        assert x.satisfied, \
            f"{name}: placer board fails rule {x.rule} ({x.type}) — {x.line()}"


def test_lmr33630_taxonomy_is_the_buck_nine():
    """The buck pins the taxonomy: loop_min + decouple×3 + isolation + path_short +
    node_min on the placement tier; plane + thermal on the copper tier."""
    c = _ctx("lmr33630")
    types = sorted(lc.type for lc in c["recipe"].layout_considerations)
    assert types == sorted(["loop_min", "decouple", "decouple", "decouple",
                            "isolation", "plane", "thermal", "path_short",
                            "node_min"])
    s = _score("lmr33630", c["good"])
    # plane present on the 4-layer gold (copper tier, applicable)
    plane = next(x for x in s.checks if x.type == "plane")
    assert plane.applicable and plane.margin == pytest.approx(1.0)


def test_ldo_has_no_switching_rules():
    """The LDO archetype: no loop_min / node_min (no switching node or loop)."""
    types = {lc.type for lc in _ctx("ams1117")["recipe"].layout_considerations}
    assert "loop_min" not in types and "node_min" not in types
    assert "decouple" in types and "path_short" in types


def _move_ref(text: str, ic: tuple, ref: str, dmm: float) -> str:
    """Shift one footprint ``dmm`` along the IC→ref radial (pull it outward)."""
    out = [text[: text.index("(footprint ")]]
    for seg in text.split("(footprint ")[1:]:
        seg = "(footprint " + seg
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        a = _AT.search(seg)
        if m and m.group(1) == ref and a:
            x, y = float(a.group(1)), float(a.group(2))
            rot = a.group(3) or "0"
            d = math.hypot(x - ic[0], y - ic[1]) or 1.0
            nx, ny = x + (x - ic[0]) / d * dmm, y + (y - ic[1]) / d * dmm
            seg = seg[:a.start()] + f"(at {nx:.4f} {ny:.4f} {rot})" + seg[a.end():]
        out.append(seg)
    return "".join(out)


def test_decouple_scores_the_gnd_leg_on_plane_less_board(tmp_path):
    """Regression guard for the GND-pin Goodhart hole. On a board with NO inner
    ground plane (ams1117, 2-layer) the decoupling loop closes through the DEVICE's
    own GND pin, so the GND leg (cap GND pad → device GND pin) is scored — the power
    leg alone can't see a cap whose GND pad flies far from the device GND pin. Guard:
    (1) the check is layer-gated and reads a GND leg here; (2) the hand gold keeps it
    tight (margin 1.0); (3) pulling C1 outward — lengthening that leg — drops it."""
    c = _ctx("ams1117")
    sg = _score("ams1117", c["good"])
    vin = lambda s: next(x for x in s.checks if x.type == "decouple" and x.rule == 1)
    assert "GND leg" in vin(sg).detail, vin(sg).detail   # layer-gated: scores the leg
    assert vin(sg).margin == pytest.approx(1.0, abs=1e-3)

    far = tmp_path / "ams_far.kicad_pcb"
    far.write_text(_move_ref(c["good"].read_text(), c["ic"], "C1", 4.0))
    sf = _score("ams1117", far)
    assert vin(sf).margin < vin(sg).margin - 1e-3, (
        f"decouple blind to a far GND pad: far={vin(sf).line()} gold={vin(sg).line()}")


def test_decouple_is_power_leg_only_with_an_inner_plane():
    """The layer gate: WITH an inner ground plane (lmr33630, 4-layer) the decoupling
    return is the via-to-plane, so decouple scores the power leg only — it must NOT
    fault the (legitimately longer) device-GND-pin leg the plane absorbs."""
    c = _ctx("lmr33630")
    s = _score("lmr33630", c["good"])
    for x in s.checks:
        if x.type == "decouple":
            assert "inner plane" in x.detail, x.detail


def test_placer_fixes_ams1117_c1_gnd_leg(tmp_path):
    """The placer FIX (converging-bridge separation): on ams1117 both the VIN (C1)
    and VOUT (C2) decouplers bridge to the single GND pin. The old placer rejected
    C1's bridge on collision → C1 fell to a single-pin tuck with an 8.5 mm GND leg;
    now both bridge and separate along the pin axis, so C1's loop closes through the
    device GND pin and the decouple rule scores full marks — matching the hand."""
    c = _ctx("ams1117")
    rec = json.loads((LIB / "ams1117.json").read_text())
    res = build_project(c["spec"], tmp_path / "ams1117", project_name="ams1117",
                        place_board=True, layout_recipes=[rec])
    sa = score_layout_considerations(
        Path(res["files"]["pcb"]), c["bound"],
        parse_spec(c["spec"], strict=True), part="ams1117")
    vin = next(x for x in sa.checks if x.type == "decouple" and x.rule == 1)
    assert vin.margin >= 0.95, f"placer C1 GND leg still loose: {vin.line()}"


def test_charge_pump_loop_grades_flying_cap_bridge():
    """The charge-pump archetype: loop_min has no ground leg, so it grades the
    flying-cap C1 BRIDGE span (CAP+↔CAP-) — and the hand gold satisfies it."""
    c = _ctx("lm2662")
    s = _score("lm2662", c["good"])
    loop = next(x for x in s.checks if x.type == "loop_min")
    assert loop.applicable and loop.satisfied
    assert "bridge span" in loop.detail


# --- anti-Goodhart: a spread board must rank below the hand -------------------

def _spread(good_text: str, ic: tuple, f: float = 1.9) -> str:
    """Scale every companion's offset from the IC outward (loosen the layout)."""
    out = [good_text[: good_text.index("(footprint ")]]
    for seg in good_text.split("(footprint ")[1:]:
        seg = "(footprint " + seg
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        ref = m.group(1) if m else None
        a = _AT.search(seg)
        if ref and ref != "U1" and a:
            x, y = float(a.group(1)), float(a.group(2))
            rot = a.group(3) or "0"
            nx, ny = ic[0] + f * (x - ic[0]), ic[1] + f * (y - ic[1])
            seg = seg[:a.start()] + f"(at {nx:.4f} {ny:.4f} {rot})" + seg[a.end():]
        out.append(seg)
    return "".join(out)


@pytest.mark.parametrize("name", GOLDS)
def test_spread_board_scores_below_gold(name, tmp_path):
    """The metric is not trivially saturated: spreading the companions away from
    the IC strictly lowers the placement score (proximity / path / node / loop all
    worsen). The hand layout must rank above the spread one."""
    c = _ctx(name)
    bad = tmp_path / f"{name}_spread.kicad_pcb"
    bad.write_text(_spread(c["good"].read_text(), c["ic"]))
    sg, sb = _score(name, c["good"]), _score(name, bad)
    assert sb.placement_mean < sg.placement_mean - 1e-3, \
        f"{name}: spread {sb.placement_mean:.3f} not below gold {sg.placement_mean:.3f}"


def _cin_ref(c):
    """The main input capacitor: C1 on both boards. On lmr33630 it is the ``bulk`` one since
    #1261, and the 220 nF beside it the ``decouple`` one."""
    return min(x.ref for x in c["bound"].companions
               if x.role in ("decouple", "bulk") and x.net_role == "VIN")


def test_loop_min_verdict_is_hard_at_the_budget(tmp_path):
    """SR-1052 — the loop budget is first-principles, so ``satisfied`` flips at
    the budget, not at the intent check's soft band (3× the budget). Pull
    lmr33630's input cap 6 mm off the hand pose: the loop lands INSIDE the soft
    band (margin > 0.85) but OVER the budget — and must read as violated."""
    c = _ctx("lmr33630")
    bad = tmp_path / "lmr33630_cin_far.kicad_pcb"
    bad.write_text(_move_ref(c["good"].read_text(), c["ic"], _cin_ref(c), 6.0))
    lc = next(x for x in _score("lmr33630", bad).checks if x.type == "loop_min")
    assert lc.applicable and lc.measured > lc.threshold, lc.line()
    assert lc.margin > 0.85, f"displacement no longer lands in the soft band: {lc.line()}"
    assert not lc.satisfied, f"over-budget loop read as satisfied: {lc.line()}"
    # and the gold itself is still satisfied at the hard budget
    gold = next(x for x in _score("lmr33630", c["good"]).checks if x.type == "loop_min")
    assert gold.satisfied and gold.measured <= gold.threshold


@pytest.mark.parametrize("name", ["lmr33630", "max38641"])
def test_loop_area_geometric_floor_never_lowers_the_budget(name, tmp_path):
    """SR-1118 — the geometric achievability floor may only RAISE the area band.

    The floor answers "what would this cap set enclose at its irreducible distance",
    which is a RELATIVE measure — and a very tight board can still sit above its own
    escape floor (measured: max38641's placer board encloses 0.54 mm², 4× tighter
    than its own hand gold, at 1.46× the floor). Letting the floor *replace* the flat
    band therefore fails boards for being tight, so it may only lift a budget the
    package cannot meet. On these two golds the flat band is the higher of the pair,
    so it must still stand — unchanged from before SR-1118, gold and displaced alike."""
    c = _ctx(name)
    flat = IntentThresholds().loop_area_good_mm2
    gold = next(x for x in _score(name, c["good"]).checks if x.type == "loop_min")
    assert gold.unit.startswith("mm²") and gold.threshold == pytest.approx(flat), (
        f"{name}: the geometric floor moved a budget the package can already meet: "
        f"{gold.line()}")
    assert gold.satisfied, gold.line()
    bad = tmp_path / f"{name}_cin_far.kicad_pcb"
    bad.write_text(_move_ref(c["good"].read_text(), c["ic"], _cin_ref(c), 6.0))
    far = next(x for x in _score(name, bad).checks if x.type == "loop_min")
    assert far.threshold == pytest.approx(flat), (
        f"{name}: the budget FOLLOWED the displaced measurement {gold.threshold:.2f}"
        f"→{far.threshold:.2f} — a budget that tracks the board is not a gate: "
        f"{far.line()}")


# --- SR-1014: derived considerations (the 21 zero-rule recipes) ----------------
#
# Exposing the rule path (SR-1010) buys nothing on a recipe with no rules, and 21
# of 29 library recipes carried none. These gates cover the mechanical lift: it
# reproduces what the hand transcriptions agree on, it is tagged as derived, and
# it does NOT move a placement.

_DERIVE_SCRIPT = Path(__file__).parent.parent / "scripts" / "derive_layout_considerations.py"


def _lib_recipes() -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(LIB.glob("*.json"))}


def test_every_library_recipe_carries_layout_considerations():
    """SR-1014's headline: the rule gate is no longer inert on 21 of 29 recipes.
    Every library recipe declares the key, and none of them is empty — the
    derivation reaches every part in the corpus."""
    missing = [n for n, d in _lib_recipes().items()
               if not isinstance(d.get("layout_considerations"), list)]
    assert missing == [], f"no layout_considerations: {missing}"
    empty = [n for n, d in _lib_recipes().items()
             if not d["layout_considerations"]]
    assert empty == [], f"empty layout_considerations: {empty}"


def test_every_consideration_is_cited_or_tagged_derived():
    """Provenance is mandatory and exclusive: a rule either quotes a datasheet §
    (``cite``) or declares the recipe field it was lifted from (``derived``).
    An untagged, uncited rule is the ``tps61235`` SW-inner over-reach class —
    a claim with nothing behind it."""
    bad = []
    for name, d in _lib_recipes().items():
        for c in d["layout_considerations"]:
            cited, derived = bool(c.get("cite")), bool(c.get("derived"))
            if cited == derived:        # neither, or (nonsensically) both
                bad.append((name, c.get("type"), cited, derived))
    assert bad == [], f"rules without exactly one provenance: {bad}"


def test_derived_rules_name_a_field_the_recipe_actually_declares():
    """``derived`` is not decoration — it must name a key the recipe carries, so
    a reader can go check the derivation at its source."""
    bad = []
    for name, d in _lib_recipes().items():
        for c in d["layout_considerations"]:
            src = c.get("derived")
            if src and src not in d:
                bad.append((name, c.get("type"), src))
    assert bad == [], f"derived from a field the recipe lacks: {bad}"


def test_derivation_is_committed_and_idempotent():
    """The checked-in JSON matches what the deriver produces — re-running the
    script is a no-op. Without this, the library and the deriver silently drift
    and the ``derived`` tags stop meaning anything."""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, str(_DERIVE_SCRIPT), "--check"],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize("name", GOLDS)
def test_the_hand_golds_gained_no_derived_rules(name):
    """The four rule-compliance golds transcribe their datasheets fully enough
    that the deriver finds nothing to add. That is the reproduction check with
    teeth: if the mechanical lift had invented rules the datasheets don't
    support, it would show up here first — and the gold scores below would move."""
    d = _lib_recipes()[name]
    derived = [c for c in d["layout_considerations"] if c.get("derived")]
    assert derived == [], f"{name} gained derived rules: {derived}"


def test_deriver_reproduces_the_hand_transcriptions():
    """Measured against the eight hand-transcribed recipes, the deriver recovers
    91% of the rules a human read out of the datasheets (41/45), and reproduces
    ``lmr33630`` (the 9-rule buck) and ``max38641`` EXACTLY. The four it misses
    are all ``path_short`` ROLE-SET differences — the rule type is derived in
    every case, it just names a different set of power nets than the datasheet
    prose did. This asserts the floor, so a regression in the mapping is caught."""
    from kicad_mcp.authoring.recipes.considerations_derive import derive_layout_considerations

    def ident(c):
        t = c["type"]
        if t in ("loop_min", "path_short"):
            return (t, tuple(sorted(c.get("nets", []))))
        if t == "decouple":
            return (t, c.get("net_role"), c.get("role"))
        if t == "isolation":
            return (t, c.get("sensitive"), c.get("noisy"))
        if t in ("node_min", "plane"):
            return (t, c.get("net"))
        return (t, c.get("pad"))

    hand_total = hit_total = 0
    per_recipe = {}
    for name, d in _lib_recipes().items():
        hand = {ident(c) for c in d["layout_considerations"] if not c.get("derived")}
        if not hand:
            continue
        got = {ident(c) for c in derive_layout_considerations(d)}
        per_recipe[name] = (len(hand), len(hand & got))
        hand_total += len(hand)
        hit_total += len(hand & got)
    # SR-1296, then SR-1339: re-recorded whenever a recipe brings hand
    # transcriptions with it (SR-1232's tps62130, then SR-1312's tlv757p +
    # tlv1117). `hand_total` is bookkeeping; `hit_total` is the CLAIM, so it is
    # re-recorded to the measured value rather than loosened: today's number
    # becomes tomorrow's floor.
    #
    # ⚠ Recall keeps drifting DOWN as the corpus grows — 41/45 = 91.1% ->
    # 49/55 = 89.1% (SR-1296) -> 56/65 = 86.2% (SR-1339) — because each new carrier
    # is weaker than the average, NOT because the deriver regressed. tps62130
    # derives 8 of 10; tlv757p 4 of 6 and tlv1117 3 of 4, both terse-datasheet
    # LDOs whose thermal / path_short rules are transcribed from prose the
    # deriver has no companion metadata to reconstruct from. Bumping the totals
    # while leaving a stale "91% recall" note beside them would be a false claim
    # about the deriver, so the note states what is actually measured.
    assert hand_total == 65, per_recipe          # the transcribed corpus size
    assert hit_total >= 56, per_recipe           # 86.2% recall, measured
    assert per_recipe["lmr33630"] == (9, 9), per_recipe   # exact on the buck
    assert per_recipe["max38641"] == (7, 7), per_recipe


def test_a_derived_rule_is_not_evidence_of_a_validated_layout():
    """The byte-identity guard. ``compiler`` reads ``layout_considerations`` as
    proof a recipe has a validated hand-layout reference and suppresses the
    no-gold ``tuck_bare`` companion path. A DERIVED rule is the recipe restating
    its own companions/keepout/pours — no such proof. If the compiler counted
    derived rules, SR-1014 would silently re-place every one of the 21 recipes it
    touched, which the lane is explicitly required not to do."""
    from kicad_mcp.authoring.recipes.schema import load_recipe
    base = {"part_match": {"value_regex": "X"}}
    derived_only = load_recipe({**base, "layout_considerations": [
        {"type": "plane", "net": "GND", "derived": "pours"}]})
    transcribed = load_recipe({**base, "layout_considerations": [
        {"type": "plane", "net": "GND", "cite": "§10.1 pt5"}]})

    def cited(rec):
        return [c for c in rec.layout_considerations if not c.derived]
    assert cited(derived_only) == []        # ⇒ compiler still sees "no gold"
    assert len(cited(transcribed)) == 1     # ⇒ a real reference flips it
    assert derived_only.layout_considerations[0].is_derived
    assert not transcribed.layout_considerations[0].is_derived


def test_a_grade_says_whether_its_rules_were_transcribed_or_derived():
    """SR-1014 + SR-1011 — the provenance must survive the GRADING boundary.

    After SR-1014, 21 of 29 recipes are graded entirely on rules derived from the
    recipe's own metadata. A grade that presents those identically to
    datasheet-transcribed rules tells an agent "this board complies with the
    datasheet" when the honest claim is "this board complies with what the
    recipe already said about itself" — the exact defect class SR-1011/PR SR-1036
    fixed for the datasheet placement tools, and derivation would re-introduce
    it at corpus scale.

    So: every check carries ``derived``, and the agent-facing dict reports the
    split. `tps59124` is an all-derived recipe; `lmr33630` is all-transcribed.
    """
    from kicad_mcp.mcp_app import _considerations_score_dict

    derived_recipe = _score("tps59124", _ctx("tps59124")["good"])
    d = _considerations_score_dict(derived_recipe)
    assert d["n_rules"] > 0
    assert d["n_derived"] == d["n_rules"], d
    assert d["n_transcribed"] == 0
    assert "no datasheet text backs this score" in d["provenance"]
    assert all(c["derived"] for c in d["checks"])

    hand = _considerations_score_dict(_score("lmr33630", _ctx("lmr33630")["good"]))
    assert hand["n_rules"] > 0
    assert hand["n_derived"] == 0, hand
    assert hand["n_transcribed"] == hand["n_rules"]
    assert "provenance" not in hand          # nothing to warn about
    assert all(not c["derived"] for c in hand["checks"])
