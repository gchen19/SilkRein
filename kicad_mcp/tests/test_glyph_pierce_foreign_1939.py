"""SR-1939 — the net-aware power-glyph detectors must not change their verdict
just because the net acquired a NAME.

The issue looked at the nameless half (``wire_over_power_glyph`` skips a wire no
label colours — SR-1536's "unknown is not different"), which SR-1626's
``unnamed_glyph_short`` reporter now covers in the eyeball lens. Measuring the
property the issue actually asks for — *the same findings with and without the
label* — found the failure on the OTHER side, and only in the lens that pins
``detect_glyph_pierce`` ON (``corpus_render.diagnose`` / the EYEBALL lens; the
production/selector lens leaves it OFF):

``_wire_x_power_symbol`` returned the HARD ``wire_through_own_power_body`` pierce
verdict BEFORE it ever asked ``_foreign_wire_over_glyph``. So a wire the sheet
PROVES is on a foreign net, run through a rail glyph's body, was reported one
tier down AND under a kind whose name says it is the glyph's own connection.
Measured on the rp2040_min arm-E opus sheet (8 QSPI wires across the +3V3 / GND
glyph row):

| frame | nameless | labelled |
|---|---|---|
| production lens | 1 LETHAL ``wire_over_power_glyph`` | 8 LETHAL ``wire_over_power_glyph`` |
| eyeball lens, before | 7 LETHAL ``unnamed_…`` + 8 HARD own-body | **0 LETHAL** + 8 HARD own-body |
| eyeball lens, after | 1 + 7 LETHAL, same 8 pairs | 8 LETHAL, same 8 pairs |

``_foreign_wire_over_glyph`` keeps SR-1536's rule, so an UNCOLOURED piercing wire
still falls through to the HARD own-body verdict: the kind, its tier, its
``LEGIBILITY_KINDS`` enrollment and the pierce-clear actors that count it are
untouched for every pair that is not proven foreign.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)

HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

# A +3V3 rail glyph whose body grows UP from its anchor (the parser's shape), and
# a wire that runs the full height of that body — a real pierce, run and pen both
# well past ``_GLYPH_PIERCE_MIN_MM``.
GLYPH_ANCHOR = (150.0, 100.0)
PIERCE_Y = 98.5          # 1.5 mm above the anchor: inside the body
PIN_NETS = {"U1.1": "QSPI_SS", "R1.1": "QSPI_SS"}


def _glyph(name: str = "+3V3") -> Obstacle:
    ax, ay = GLYPH_ANCHOR
    return Obstacle(uuid="pwr", kind=Kind.POWER_SYMBOL, name=name, anchor=GLYPH_ANCHOR,
                    bbox=(ax - 1.27, ay - 2.54, ax + 1.27, ay),
                    mutability=Mutability.ANCHOR_LOCKED, lib_id="power:+3V3")


def _label(name: str, at) -> Obstacle:
    x, y = at
    return Obstacle(uuid="lab", kind=Kind.LABEL, name=name, anchor=(x, y),
                    bbox=(x - 5.0, y - 1.0, x, y + 1.0),
                    mutability=Mutability.ANCHOR_LOCKED)


def _pool(*extra, glyph_name: str = "+3V3") -> ObstaclePool:
    """A horizontal run from R1.1 to U1.1 straight through the glyph's body."""
    p = ObstaclePool()
    for ob in (
        _glyph(glyph_name),
        # the glyph's OWN connection, terminating at its anchor from below
        make_wire_obstacle("w-own", "", GLYPH_ANCHOR, (150.0, 104.0)),
        make_wire_obstacle("w-run", "", (140.0, PIERCE_Y), (160.0, PIERCE_Y)),
        make_pin_tip_obstacle(uuid="t-r1.1", ref="R1", pin_number="1",
                              tip=(140.0, PIERCE_Y)),
        make_pin_tip_obstacle(uuid="t-u1.1", ref="U1", pin_number="1",
                              tip=(160.0, PIERCE_Y)),
        *extra,
    ):
        p.add(ob)
    return p


def _kinds(sc) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for tier in ("lethal", "hard", "soft", "cosmetic"):
        for v in getattr(sc, tier):
            k = (tier, v.kind.value)
            out[k] = out.get(k, 0) + 1
    return out


def _pierce_frame(pool: ObstaclePool):
    """The EYEBALL lens's three load-bearing flags for this pair rule.

    ``detect_ink_overlaps`` is one of them: the hand-off to the LETHAL rule is
    reporter-only and fires only in the ink frame, so that the selector and the
    pierce-clear actors — which score with ink OFF — keep ranking exactly as
    they did (see :func:`test_the_ranking_frame_is_left_alone`)."""
    return score_pool(pool, detect_net_merge=True, detect_glyph_pierce=True,
                      detect_overlay_short=True, detect_ink_overlaps=True)


def _glyph_pairs(sc) -> set:
    """(item uuids, location) of every LETHAL glyph-short finding — kind-agnostic,
    so the two kinds that may legitimately own the pair compare equal."""
    fam = {ViolationKind.WIRE_OVER_POWER_GLYPH,
           ViolationKind.UNNAMED_WIRE_OVER_POWER_GLYPH}
    return {(tuple(sorted(v.items)),
             tuple(round(c, 2) for c in v.location) if v.location else None)
            for v in sc.lethal if v.kind in fam}


# --------------------------------------------------------------------------
# the regression: a PROVEN-FOREIGN piercing wire is the LETHAL short
# --------------------------------------------------------------------------

def test_foreign_coloured_pierce_is_the_lethal_short():
    """A label proves the run is QSPI_SS; the glyph is +3V3. LETHAL, not HARD."""
    sc = _pierce_frame(_pool(_label("QSPI_SS", (140.0, PIERCE_Y))))
    k = _kinds(sc)
    assert k.get(("lethal", "wire_over_power_glyph")) == 1, k
    assert ("hard", "wire_through_own_power_body") not in k, k


def test_uncoloured_pierce_stays_the_hard_own_body_defect():
    """SR-1536's rule survives: a wire no label colours is UNKNOWN, not foreign, so
    the pierce keeps the kind, the tier and its LEGIBILITY_KINDS enrollment."""
    k = _kinds(_pierce_frame(_pool()))
    assert k.get(("hard", "wire_through_own_power_body")) == 1, k
    assert ("lethal", "wire_over_power_glyph") not in k, k


def test_same_net_pierce_stays_the_hard_own_body_defect():
    """The kind's real meaning — the glyph's OWN wire cutting its own body."""
    k = _kinds(_pierce_frame(_pool(_label("+3V3", (140.0, PIERCE_Y)))))
    assert k.get(("hard", "wire_through_own_power_body")) == 1, k
    assert ("lethal", "wire_over_power_glyph") not in k, k


def test_the_ranking_frame_is_left_alone():
    """SR-1939 round 2 — the fix must REPORT, never re-rank.

    The registry fold and the pierce-clear actors score with
    ``detect_ink_overlaps=False``. A kind reassignment is a TIER move there
    ((0,1,0,3) -> (1,0,0,3)) and a lethal is lexicographically dominant, so the
    greedy walk takes a different path: the first cut of this fix moved the
    recorded pick on ams1117 and tlv70033. In that frame the pierce verdict
    stands, and the selector still sees the short from the ``detect_overlay_short``
    call beside it."""
    pool = _pool(_label("QSPI_SS", (140.0, PIERCE_Y)))
    k = _kinds(score_pool(pool, detect_net_merge=True, detect_glyph_pierce=True,
                          detect_overlay_short=True, detect_ink_overlaps=False))
    assert k.get(("hard", "wire_through_own_power_body")) == 1, k
    assert ("lethal", "wire_over_power_glyph") not in k, k


def test_pierce_off_is_the_production_lens_and_is_unchanged():
    """The production/selector lens leaves ``detect_glyph_pierce`` OFF, so it
    priced the labelled run LETHAL all along — that disagreement between the two
    lenses over one geometry is what SR-1939 reported."""
    pool = _pool(_label("QSPI_SS", (140.0, PIERCE_Y)))
    k = _kinds(score_pool(pool, detect_net_merge=True, detect_overlay_short=True))
    assert k.get(("lethal", "wire_over_power_glyph")) == 1, k


# --------------------------------------------------------------------------
# the property SR-1939 asks for: the same findings with and without the label
# --------------------------------------------------------------------------

def test_the_glyph_short_family_is_label_insensitive():
    """Ask 2. The SAME (glyph, wire) pair is flagged LETHAL whether or not the
    net carries a name — only the kind that owns it changes hands
    (``unnamed_wire_over_power_glyph`` ⇄ ``wire_over_power_glyph``).

    The SR-1626 reporter is a file-level pass (``score_schematic`` runs it after
    ``score_pool``), so it is folded in here the way that entry point folds it
    in — the pool frame alone cannot reach it.
    """
    from kicad_mcp.authoring.sch import unnamed_glyph_short as UGS
    bare = _pool()
    named = _pool(_label("QSPI_SS", (140.0, PIERCE_Y)))

    bare_sc = _pierce_frame(bare)
    bare_sc.lethal.extend(UGS.detect_unnamed_wire_glyph_shorts(bare, PIN_NETS))
    named_sc = _pierce_frame(named)
    named_sc.lethal.extend(UGS.detect_unnamed_wire_glyph_shorts(named, PIN_NETS))

    assert _glyph_pairs(bare_sc) == _glyph_pairs(named_sc) != set()


@pytest.mark.parametrize("sheet", [
    # the six heaviest hand-reference carriers of the disagreement, 2026-10-05:
    # 68 pairs over 27 of the 97 checked-in sheets were LETHAL in one lens and
    # HARD-own-body in the other.
    "mcu_quad_decoupling/initial.kicad_sch",
    "four_sided_chip/initial.kicad_sch",
    "ltm4644/good_placement.kicad_sch",
    "tps59124/good_placement.kicad_sch",
    "tps546c25/good_placement.kicad_sch",
    "dual_ldo_power_tree/initial.kicad_sch",
])
def test_the_two_lenses_agree_about_a_wire_over_a_glyph(sheet):
    """SR-1939's other half — "the two lenses also disagree about it".

    Every (wire, glyph) pair the PRODUCTION lens prices LETHAL must still be
    LETHAL once ``detect_glyph_pierce`` joins the frame. Before the fix the
    pierce verdict swallowed 68 such pairs over 27 of the 97 hand references,
    and every one of them was already a production-lens LETHAL — the eyeball
    lens was not finding anything new, it was LOSING what the other lens had.
    """
    prod = score_schematic(HAND / sheet, detect_net_merge=True,
                           detect_overlay_short=True)
    pierce = score_schematic(HAND / sheet, detect_net_merge=True,
                             detect_overlay_short=True, detect_glyph_pierce=True)

    def lethal_pairs(sc) -> set:
        return {tuple(sorted(v.items)) for v in sc.lethal
                if v.kind is ViolationKind.WIRE_OVER_POWER_GLYPH}

    missing = lethal_pairs(prod) - lethal_pairs(pierce)
    assert not missing, (
        f"{sheet}: {len(missing)} LETHAL wire_over_power_glyph pair(s) vanish "
        f"when the pierce detector joins the frame: {sorted(missing)[:3]}")
    assert lethal_pairs(prod), f"{sheet} is no longer a carrier — re-pick the set"
