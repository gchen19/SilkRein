"""SR-984 — the ``detect_text_eclipse`` surface: label↔label stacks, area-aware
text tiers, and the conditional structural demotion.

The ecc83 heater-unit case: THREE mutually-overlapping different-net labels on
a body whose pins sit inside the outline scored lex (0, 0) — the label×label
pairs only had SOFT ``inter_net_label_overlap``, and the label×body pairs
vanished into cosmetic ``structural_pin_label``. These tests lock the three
SR-984 fixes behind their opt-in flag AND lock the flag-off path byte-identical
(the emission-path lex, selection, and levers must not move).

Synthetic pools only (the ``test_boundary_score`` idiom) — the original ecc83
repro can no longer even be built through sch_gd (SR-968's multi-unit refusal
gate), which is exactly why the scorer needs to price the geometry directly.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import (
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_text_obstacle,
    make_pin_tip_obstacle,
)


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _label(
    uuid: str, name: str, bbox: tuple[float, float, float, float],
    *, anchor: tuple[float, float] | None = None,
) -> Obstacle:
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(
        uuid=uuid, kind=Kind.LABEL, name=name,
        anchor=anchor, bbox=bbox,
        mutability=Mutability.ANCHOR_LOCKED,
    )


def _pin_text(uuid: str, name: str, bbox) -> Obstacle:
    anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return make_pin_text_obstacle(uuid=uuid, name=name, bbox=bbox, anchor=anchor)


# --- 1. label × label ------------------------------------------------------


def test_flag_off_different_net_labels_stay_soft():
    """Byte-identity of the default path: without the flag, a different-net
    label overlap is exactly the SOFT kind it always was."""
    a = _label("l-a", "NET_A", (10.0, 10.0, 20.0, 12.0))
    b = _label("l-b", "NET_B", (10.0, 10.5, 20.0, 12.5))
    score = score_pool(_pool(a, b))
    assert [v.kind for v in score.soft] == [ViolationKind.INTER_NET_LABEL_OVERLAP]
    assert score.hard == [] and score.lethal == []


def test_full_eclipse_different_nets_is_lethal():
    """≥60 % of the smaller text obscured + different nets ⇒ LETHAL — the
    reader can attribute the wire to the WRONG net."""
    a = _label("l-a", "NET_A", (10.0, 10.0, 20.0, 12.0))
    b = _label("l-b", "NET_B", (10.0, 10.0, 20.0, 12.0))   # coincident
    score = score_pool(_pool(a, b), detect_text_eclipse=True)
    assert [v.kind for v in score.lethal] == [ViolationKind.LABEL_OVER_LABEL]
    assert "100%" in score.lethal[0].description


def test_partial_eclipse_different_nets_is_hard():
    """Above the cosmetic threshold but under 60 % of the TEXT ⇒ HARD, not
    LETHAL. SR-1571 measures the text zone (the half of the bbox past the anchor),
    so the fixture overlaps the two zones by ~50 %."""
    a = _label("l-a", "NET_A", (10.0, 10.0, 20.0, 12.0))    # zone (15..20)
    b = _label("l-b", "NET_B", (12.5, 10.0, 22.5, 12.0))    # zone (17.5..22.5)
    score = score_pool(_pool(a, b), detect_text_eclipse=True)
    assert [v.kind for v in score.hard] == [ViolationKind.LABEL_OVER_LABEL]
    assert score.lethal == []
    assert "of text" in score.hard[0].description


def test_pad_strip_only_overlap_is_not_an_eclipse():
    """SR-1571 (measured under SR-1559, landed here as a lever re-record) — the
    artifact the calibration caught: a plain label carries a 2.54 mm
    connection-pad strip behind its anchor with NO glyph in it, so two labels
    reading "VIN3   FB3" with a clear gap between the words still overlap as
    BOXES. Pricing the boxes minted HARDs a reader cannot see (ltm4644
    FB3×VIN3, tps65263 FB1×VOUT2 — the judge called both "separated by a gap")."""
    a = _label("l-a", "VIN3", (10.0, 10.0, 20.0, 12.0))     # text zone 15..20
    b = _label("l-b", "FB3", (18.0, 10.0, 28.0, 12.0))      # text zone 23..28
    score = score_pool(_pool(a, b), detect_text_eclipse=True)
    assert score.lethal == [] and score.hard == []
    assert [v.kind for v in score.cosmetic] == [ViolationKind.SUB_THRESHOLD_GRAZE]


def test_same_net_labels_stay_cosmetic_with_flag():
    """Two same-net labels stacked are redundancy, not misreading — the
    cosmetic kind survives the flag."""
    a = _label("l-a", "NET_A", (10.0, 10.0, 20.0, 12.0))
    b = _label("l-b", "NET_A", (10.0, 10.0, 20.0, 12.0))
    score = score_pool(_pool(a, b), detect_text_eclipse=True)
    assert score.lethal == [] and score.hard == []
    assert [v.kind for v in score.cosmetic] == [ViolationKind.SAME_NET_LABEL_OVERLAP]


def test_ecc83_shaped_triple_stack_scores_every_pair():
    """The motivating case: three vertical labels pairwise on top of each
    other (two nets). Every different-net pair prices as label_over_label;
    the same-net pair stays cosmetic."""
    a = _label("l-1", "Net-(P4-PM)", (10.0, 10.0, 12.0, 25.0))
    b = _label("l-2", "Net-(P4-P1)", (10.5, 10.0, 12.5, 25.0))
    c = _label("l-3", "Net-(P4-PM)", (11.0, 10.0, 13.0, 25.0))
    score = score_pool(_pool(a, b, c), detect_text_eclipse=True)
    lol = [v for v in list(score.lethal) + list(score.hard)
           if v.kind is ViolationKind.LABEL_OVER_LABEL]
    assert len(lol) == 2, [v.description for v in score.all()]
    assert any(v.kind is ViolationKind.SAME_NET_LABEL_OVERLAP
               for v in score.cosmetic)
    # The stack is no longer invisible to the tier tuple.
    assert score.lex_tuple()[:2] != (0, 0)


# --- 2. area-aware text tiers ---------------------------------------------


def test_label_eclipsing_pin_text_promotes_to_hard():
    """The 7.76 mm² full-glyph eclipse from the issue: the entire pin name
    gone under a label is one tier above a corner graze."""
    pt = _pin_text("pt-F1", "F1", (10.0, 10.0, 13.0, 12.0))
    lab = _label("l-a", "NET_A", (9.0, 9.5, 14.0, 12.5))    # swallows pt
    score = score_pool(_pool(pt, lab), detect_text_eclipse=True)
    assert [v.kind for v in score.hard] == [ViolationKind.LABEL_OVER_PIN_TEXT]
    assert score.soft == []


def test_label_grazing_pin_text_stays_soft_with_flag():
    pt = _pin_text("pt-F1", "F1", (10.0, 10.0, 16.0, 12.0))   # 12 mm²
    lab = _label("l-a", "NET_A", (15.0, 10.0, 25.0, 12.0))    # 2 mm² overlap
    score = score_pool(_pool(pt, lab), detect_text_eclipse=True)
    assert [v.kind for v in score.soft] == [ViolationKind.LABEL_OVER_PIN_TEXT]
    assert score.hard == []



def test_eclipse_tiers_read_the_bbox_not_the_label_text_zone():
    """SR-1559 measured the text-zone (ink) variant of THIS branch and rejected it
    on merit: on label×pin-text the fraction divides by the smaller box, so
    trimming the label's pad strip RAISES it and promotes more, not less (8
    corpus pairs the vision judge calls none/soft; ltm4644 2 → 9 HARD). The
    label×label branch takes the zone since SR-1571 (its own lever re-record);
    this one keeps the bbox, and the description says so ("mm²," not "of text")."""
    pt = _pin_text("pt-IN1", "IN1", (10.0, 10.0, 13.0, 12.0))     # 6 mm²
    lab = _label("l-a", "IN1", (11.0, 10.0, 21.0, 12.0))          # 4 mm² overlap
    score = score_pool(_pool(pt, lab), detect_text_eclipse=True)
    assert [v.kind for v in score.hard] == [ViolationKind.LABEL_OVER_PIN_TEXT]
    assert "mm²," in score.hard[0].description        # bbox area, not "of text"


def test_flag_off_label_over_pin_text_never_promotes():
    pt = _pin_text("pt-F1", "F1", (10.0, 10.0, 13.0, 12.0))
    lab = _label("l-a", "NET_A", (9.0, 9.5, 14.0, 12.5))
    score = score_pool(_pool(pt, lab))
    assert [v.kind for v in score.soft] == [ViolationKind.LABEL_OVER_PIN_TEXT]
    assert score.hard == []


def test_pin_text_pile_stays_soft_under_eclipse_flag():
    """DELIBERATE scoping: the pile class has live corpus carriers
    (debug_header_bdm26's 63 % PA1/DSCLK pile), so its re-tier is a separate
    policy decision — the SR-984 flag must not flip currently-green (0,0)
    gates on defects it didn't introduce."""
    a = _pin_text("pt-a", "GPIO_LONG_NAME_1", (10.0, 10.0, 16.0, 12.0))
    b = _pin_text("pt-b", "GPIO_LONG_NAME_2", (10.0, 10.2, 16.0, 12.2))
    score = score_pool(_pool(a, b), detect_pin_text_pile=True,
                       detect_text_eclipse=True)
    assert [v.kind for v in score.soft] == [ViolationKind.PIN_TEXT_OVER_PIN_TEXT]
    assert score.hard == []


# --- 3. conditional structural demotion -----------------------------------


def _valve_body_with_structural_label():
    """A pins-inside-the-outline body (the J6 idiom from
    test_boundary_score) + a label on its pin axis at the pin tip, which the
    scorer demotes to cosmetic STRUCTURAL_PIN_LABEL when the label is alone."""
    body = make_body_obstacle(
        uuid="body-J6", ref="J6", bbox=(275.59, 62.18, 278.13, 124.46))
    pin = make_pin_tip_obstacle(
        uuid="pin-J6.1", ref="J6", pin_number="1", tip=(271.78, 121.92))
    lab = _label("l-pm", "Net-(P4-PM)",
                 bbox=(275.0, 121.0, 279.0, 123.0),
                 anchor=(276.86, 121.92))
    return body, pin, lab


def test_lone_structural_label_stays_cosmetic_with_flag():
    """The exemption is RIGHT for a lone label — the flag must not revoke it."""
    body, pin, lab = _valve_body_with_structural_label()
    score = score_pool(_pool(body, pin, lab), detect_text_eclipse=True)
    assert any(v.kind is ViolationKind.STRUCTURAL_PIN_LABEL
               for v in score.cosmetic)
    assert score.hard == [] and score.lethal == []


def test_structural_demotion_revoked_when_label_also_stacked():
    """The SR-984 hole: the SAME structural label additionally eclipsed by a
    different-net label must lose the exemption — the label×body record
    re-promotes to HARD LABEL_INSIDE_BODY alongside the label×label defect."""
    body, pin, lab = _valve_body_with_structural_label()
    other = _label("l-p1", "Net-(P4-P1)",
                   bbox=(275.0, 121.0, 279.0, 123.0),   # coincident with lab
                   anchor=(277.0, 122.0))
    score = score_pool(_pool(body, pin, lab, other), detect_text_eclipse=True)
    assert not any(v.kind is ViolationKind.STRUCTURAL_PIN_LABEL
                   and "l-pm" in v.items for v in score.cosmetic)
    assert any(v.kind is ViolationKind.LABEL_INSIDE_BODY
               and "revoked" in v.description for v in score.hard)
    assert any(v.kind is ViolationKind.LABEL_OVER_LABEL
               for v in list(score.lethal) + list(score.hard))


def test_flag_off_stacked_structural_label_unchanged():
    """Without the flag the old (blind) behaviour is byte-identical: the
    structural demotion holds (no revocation), and the label×label pair is
    only the SOFT it always was. (The off-axis second label's own body pair
    is HARD label_inside_body with or without the flag — not under test.)"""
    body, pin, lab = _valve_body_with_structural_label()
    other = _label("l-p1", "Net-(P4-P1)",
                   bbox=(275.0, 121.0, 279.0, 123.0),
                   anchor=(277.0, 122.0))
    score = score_pool(_pool(body, pin, lab, other))
    assert any(v.kind is ViolationKind.STRUCTURAL_PIN_LABEL
               for v in score.cosmetic)
    assert not any("revoked" in v.description for v in score.all())
    assert [v.kind for v in score.soft] == [ViolationKind.INTER_NET_LABEL_OVERLAP]
    assert score.lethal == []


# --- floor enrollment ------------------------------------------------------


def test_label_over_label_enrolled_in_floor_and_rescue():
    """SR-984 landed the kind rescue-visible only (the SR-325 pattern — the
    corpus then shipped uncounted carriers, and floor enrollment would have
    turned the ruler change into false regressions). SR-985's
    label_eclipse_slides lever cleared both remaining carriers, so the kind
    is now floor-enrolled too and the floor ratchets it at zero — this test
    locks the POST-SR-985 contract."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        KIND_TIER,
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
        tier_lex,
    )
    assert "label_over_label" in RESCUE_KINDS
    assert "label_over_label" in LEGIBILITY_KINDS
    assert KIND_TIER["label_over_label"] == "hard"
    assert tier_lex({"label_over_label": 3}) == (0, 3, 0)


# --- 4. the SR-1559 production default ---------------------------------------


def test_score_schematic_defaults_the_eclipse_on_and_score_pool_leaves_it_off():
    """SR-1559: the rule is right and only the READER lenses could see it, so
    ``score_schematic`` (floors, MCP score/refine, diagnose) prices it by default
    while ``score_pool`` — the in-memory frame the placer and every refine pass
    run on — stays blind, keeping emission byte-identical."""
    import inspect

    from kicad_mcp.authoring.sch.boundary_score import score_pool, score_schematic
    assert inspect.signature(score_schematic).parameters[
        "detect_text_eclipse"].default is True
    assert inspect.signature(score_pool).parameters[
        "detect_text_eclipse"].default is False


#: The ONE class of selector-reachable ``score_schematic`` call that is
#: deliberately NOT pinned to the selection frame, named by ``(file, function)``.
#:
#: SR-1596 — the ship-frame LETHAL floor's ORACLE. It asks the corpus lethal/HARD
#: floor's question (bare ``score_schematic`` defaults, i.e.
#: ``invariants.shipped_lex``'s ruler), not the selector's, because the whole
#: class it exists to catch (``power_glyph_on_label``) is INVISIBLE under the
#: pinned frame — pinning it would make the floor silently measure zero. It only
#: READS: it deep-copies, serialises to a temp file and scores that. What it
#: decides is which combo ships, which is the point; it never re-runs emission
#: under a different ruler. ``tests/test_selection_lethal_floor_1596.py`` pins
#: the other side — that its effective flags are all ON and that it never routes
#: through ``selection_lens_kwargs()``.
#:
#: SR-2209 item 1 — the ship step's frame-split guard reads the SHIPPED sheet with
#: the same oracle ruler, for the same reason: what it exists to catch is a
#: LETHAL the pinned frame cannot see (the three canaries in
#: ``tests/test_ship_lethal_guard_2209.py``). It only reads, too — deep copy,
#: temp file, score — and decides which already-built sheet ships.
_ORACLE_CALLS = frozenset({("registry_frames.py", "_final_frame_lethal_kinds"),  # SR-1820 split
                           ("ship_lethal_guard.py", "shipped_lethal_kinds")})


def _score_schematic_call_sites(path):
    """``(enclosing function, pinned?)`` for every ``score_schematic(...)`` call
    in ``path``. A call counts as PINNED when it passes ``detect_text_eclipse=``
    itself or splats ``selection_lens_kwargs(...)`` (SR-1548's one switch, default
    OFF — pinned by tests/test_selector_ink_ruler_1548.py)."""
    import ast

    tree = ast.parse(path.read_text())
    owner = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(fn):
                owner.setdefault(id(node), fn.name)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name != "score_schematic":
            continue
        def _is_pin(kw):
            if kw.arg == "detect_text_eclipse":
                return True
            if kw.arg is None and isinstance(kw.value, ast.Call):
                fn = kw.value.func
                return (getattr(fn, "id", None)
                        or getattr(fn, "attr", None)) == "selection_lens_kwargs"
            return False

        pinned = any(_is_pin(kw) for kw in node.keywords)
        out.append((owner.get(id(node), "<module>"), pinned, node.lineno))
    return out


def test_every_selector_reachable_call_pins_the_eclipse_off():
    """The flip must not reach SELECTION (SR-1548's lane). Every scorer call the
    emit path can reach pins the flag explicitly — the same sites SR-1546 pinned
    ``detect_ink_overlaps`` on — except the named oracle in ``_ORACLE_CALLS``.

    SR-1596 replaced a per-file regex COUNT with a per-CALL check. The count was
    satisfiable by pins anywhere in the file, so two pins on one call covered an
    unpinned second call; and it had no way to say "this one call is
    deliberately the production ruler" short of being loosened. Now each call is
    judged on its own keywords and the single exemption is named, so a NEW
    unpinned call is still a red."""
    from pathlib import Path

    from tests.util.product_tree import product_files

    # Through product_tree, so a file moved into packages/ is read where its
    # code is, not at the alias left behind (SR-3087).
    src = product_files()
    sch_gd = product_files("authoring/sch_gd", recursive=False)
    emit_reachable = [
        src["authoring/sch_gd/scoring.py"],
        # registry.py AND its split siblings (SR-1820 moved the code into registry_*.py; a scan
        # of the façade alone would find no call at all)
        *(p for rel, p in sch_gd.items() if Path(rel).match("registry*.py")),
        # glue.py AND its split siblings (SR-604/SR-1669 moved _run_once's code into glue_*.py; a
        # scan of glue.py alone would pass vacuously on every moved call site)
        *(p for rel, p in sch_gd.items() if Path(rel).match("glue*.py")),
        src["authoring/sch_gd/layer1_geometry/wire_hygiene.py"],
        src["authoring/sch/cluster_autoplacer.py"],
        src["authoring/sch_gd/ship_lethal_guard.py"],   # SR-2209
    ]
    seen_oracles = set()
    for path in emit_reachable:
        for func, pinned, lineno in _score_schematic_call_sites(path):
            if pinned:
                continue
            key = (path.name, func)
            assert key in _ORACLE_CALLS, (
                f"{path.name}:{lineno} score_schematic in {func}() does not pin "
                f"detect_text_eclipse and is not a declared oracle — an unpinned "
                f"selector-reachable call moves emission (SR-1559, SR-1548). Route it "
                f"through scoring.selection_lens_kwargs(), or add it to "
                f"_ORACLE_CALLS with the reason it must read the production ruler.")
            seen_oracles.add(key)

    assert seen_oracles == set(_ORACLE_CALLS), (
        f"_ORACLE_CALLS is stale: declared {sorted(_ORACLE_CALLS)} but found "
        f"{sorted(seen_oracles)} — drop the entries that no longer exist or are "
        f"now pinned, so the exemption list cannot outlive its reason")
