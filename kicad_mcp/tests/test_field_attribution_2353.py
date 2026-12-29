"""SR-2353 — a Reference / Value that reads as a NEIGHBOUR's field.

On usb_front_end_c with SR-2351, U2's "USBLC6-2SC6" landed 5.8 mm from C2's body
and 7.5 mm from U2's, and a blind judge read it as C2's value. Two halves:

* the MEASURE (``sch.caption_attribution``): a field nearer a foreign part's
  body than its own, or sitting between a neighbour's body and that
  neighbour's own field;
* the placer pass (``sch_gd.field_attribution.reattribute_fields``), ship
  frame only, that moves such a field to the nearest clear slot that reads as
  its own part's.

The census test ratchets the count over the committed emit goldens.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.sch import caption_attribution as CA
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch_gd import field_attribution as FA
from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, list_fixtures

H = 1.35


def _body(pool, uid, box, name="Device:R"):
    pool.add(Obstacle(uuid=uid, kind=Kind.BODY, name=name,
                      anchor=((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), bbox=box))


def _cap(pool, uid, field, text, x, y, w=2.8):
    band = (x, y, x + w, y + H)
    label = "Reference" if field == "reference" else "Value"
    pool.add(Obstacle(uuid=f"{uid}/prop/{field}", kind=Kind.FREE_TEXT,
                      name=f"[{label}] {text}", anchor=(x, y),
                      bbox=(x - 0.3, y - 0.15, x + w + 0.3, y + H + 0.15),
                      glyph_ink_bbox=band))


def _part(pool, uid, ref, value, body, ref_at, value_at, w=2.8):
    _body(pool, uid, body)
    _cap(pool, uid, "reference", ref, *ref_at)
    _cap(pool, uid, "value", value, *value_at, w=w)


def _found(pool):
    return [(m.owner, m.field, m.how, m.foreign) for m in CA.misattributed_fields(pool)]


def test_a_value_nearer_a_neighbour_reads_as_the_neighbours():
    # the SR-2351 shape: U2's value parked under C2, far above U2
    pool = ObstaclePool()
    _part(pool, "c2", "C2", "4.7uF", (20.0, 10.0, 25.0, 12.0), (21.0, 13.0), (21.0, 6.0))
    _part(pool, "u2", "U2", "USBLC6-2SC6", (20.0, 30.0, 25.0, 38.0), (21.0, 40.0),
          (24.0, 17.0), w=11.0)
    assert _found(pool) == [("U2", "value", "nearer", "C2")]


def test_own_stack_beside_its_body_is_clean():
    pool = ObstaclePool()
    _part(pool, "r1", "R1", "4k7", (10.0, 10.0, 11.5, 15.0), (13.0, 11.0), (13.0, 13.54))
    _part(pool, "r2", "R2", "10k", (30.0, 10.0, 31.5, 15.0), (33.0, 11.0), (33.0, 13.54))
    assert _found(pool) == []


def test_strictly_nearer_counts_an_exact_tie_does_not():
    def scene(r2_x0):
        pool = ObstaclePool()
        # R1's value band spans x 13.6..16.2: 2.1 mm from R1's body
        _part(pool, "r1", "R1", "1k", (10.0, 10.0, 11.5, 15.0), (2.0, 11.0),
              (13.6, 13.0), w=2.6)
        _part(pool, "r2", "R2", "1k", (r2_x0, 10.0, r2_x0 + 1.5, 15.0),
              (r2_x0 + 3.0, 11.0), (r2_x0 + 3.0, 13.54))
        return _found(pool)
    assert scene(18.3) == []                                    # 2.1 vs 2.1
    assert ("R1", "value", "nearer", "R2") in scene(18.2)       # 2.1 vs 2.0


def test_power_symbols_are_neither_owner_nor_foreign():
    pool = ObstaclePool()
    _part(pool, "r1", "R1", "4k7", (10.0, 10.0, 11.5, 15.0), (13.0, 11.0), (13.0, 13.54))
    _body(pool, "pwr", (13.0, 15.5, 15.0, 17.0), name="power:GND")
    _cap(pool, "pwr", "reference", "#PWR01", 30.0, 30.0)
    _cap(pool, "pwr", "value", "GND", 13.0, 17.5)
    assert _found(pool) == []


def test_a_field_between_a_neighbour_and_its_own_field():
    pool = ObstaclePool()
    # R2's value sits far right of R2; R1's Reference lands in that gap
    _part(pool, "r2", "R2", "10k", (10.0, 10.0, 11.5, 15.0), (12.5, 8.0), (20.0, 12.0))
    _part(pool, "r1", "R1", "1k", (5.0, 10.0, 6.5, 15.0), (14.5, 12.0), (2.0, 12.0))
    assert ("R1", "reference", "nearer", "R2") in _found(pool)


def test_units_of_one_part_share_an_owner():
    pool = ObstaclePool()
    _body(pool, "u1a", (10.0, 10.0, 15.0, 15.0))
    _cap(pool, "u1a", "reference", "U1", 10.0, 7.0)
    _body(pool, "u1b", (10.0, 30.0, 15.0, 35.0))
    _cap(pool, "u1b", "reference", "U1", 16.0, 31.0)
    _cap(pool, "u1b", "value", "LM358", 16.0, 33.0, w=5.0)
    assert _found(pool) == []


def test_reattribute_is_ship_frame_only():
    """The internal score frames (``escape_rings`` False) must never see a move:
    selection reads them."""
    apass = SimpleNamespace(escape_rings=False)
    FA.reattribute_fields(apass)          # returns before touching anything else


def test_two_fields_on_one_line_need_a_word_space():
    assert not FA._apart((0.0, 0.0, 2.0, 1.0), (2.5, 0.0, 4.0, 1.0))   # "R127R"
    assert FA._apart((0.0, 0.0, 2.0, 1.0), (3.3, 0.0, 5.0, 1.0))
    assert FA._apart((0.0, 0.0, 2.0, 1.0), (0.0, 1.5, 2.0, 2.5))       # stacked


def test_usb_front_end_c_golden_reads_r2_as_r2():
    """main's usb_front_end_c drew "R2" 0.58 mm from R1's body, 2.72 mm from R2's."""
    found = CA.misattributed_fields_in_sch(GOLDEN_DIR / "usb_front_end_c.canon.sch")
    assert [(m.owner, m.field) for m in found] == []


# Census over the 101 routine emit goldens (``nearer`` / ``between``), main @
# b32738ab before this change: 173 / 17 over 57 fixtures; after SR-2353: 67 / 16
# over 36. (A first cut stacked a part's two fields 2.54 mm apart and read
# 63 / 16 over 34, but that stack overlaps a 90°/270° part's vertical fields
# outside the ship frame and re-opened SR-1025's self-stack; the stack pitch is
# PROP_SEPARATION.) Then 97 / 15, on purpose: ``DETACH_SLACK_MM`` leaves a
# field where it is when every attributable slot would pull it away from its
# own other field. A blind judge preferred base on 5 sheets where the pass had
# split a pair to win "nearer" (boot_strap_button's "BOOT" 3.4 -> 9.5 mm from
# "SW1"), and head on all 5 once the split was refused. "nearer" alone is
# therefore not the reader's measure: a field grouped with its own pair reads as
# its part's. Then 98 / 15 after merging main d4d8b350: SR-2125 (SR-2373)
# re-laid dual_ldo_power_tree, where this pass now leaves 3 (main 5, and 2 on
# the pre-SR-2125 sheet), the new one C3's Reference, 0.05 mm nearer U1 than C3.
# Then 99 / 15 after SR-2246 (SR-2334) landed: its own-unit-only obstacle pool
# costs ltm4644 one (main went 4 -> 5 with it; this pass leaves 3, was 2).
# Then 100 / 15 after SR-2034 (SR-2342) re-laid tps546c23: main 5, this pass
# leaves 4 (3 on the pre-SR-2034 sheet).
# Then 102 / 15 after SR-2375: tps546c23's pick dropped port_labels when the
# hygiene passes began vetting a half-grid run at both roundings, and the new
# sheet reads R3's Reference and Value nearer another part (main 5 -> 7). A
# reader-visible cost the blind judge also called (base won tps546c23); SR-2384.
# Then 98 / 15 after SR-2426: a part whose BOTH fields read as a neighbour's is
# re-attributed as a stacked pair (tps546c23 R3, adp5052 R10 — each field's
# move alone split the pair past DETACH_SLACK_MM, so neither could leave).
# Then 103 / 14 after SR-2352 (SR-2360) re-laid the rail-loop sheets: ltm4644 +1
# (U1 Reference), opamp_noninverting +1 (Cvn Value), tps61235 +3 nearer / -1
# between. Each of the three is a sheet the blind judge preferred to main in
# both orders ("a long, needless wire loop" removed), so this is the cost of a
# reader-visible win, not a regression on its own.
# Then 97 / 16 after SR-2142 moved the bypass row start: bq25622 -1 nearer, and
# tps61235, whose registry pick moves to {fb_divider, power_glyph_avoid_pierce},
# 5 nearer / 2 between -> 0 nearer / 4 between (7 misattributed fields -> 4).
# The two new "between" are C1's Reference and R7's Value beside U1; the blind
# judge tied that sheet (one order each way) and preferred head on both bq sheets.
# Then between 16 -> 15 when a bypass row began to start past an inboard
# feedback-divider column's captions (SR-2142): tps61235 C2's Value is no longer
# between C2 and R5 (4 -> 3 on that sheet; measured 95 / 14 on that tree).
# Then 86 / 16 (it stood at 89 / 15) when dual_ldo_power_tree got KiCad's LDO symbols (#366):
# four "nearer" fields on that sheet became one, and C5's Value now stands between C5 and U2.
# Then 88 / 16 with main's own redrawn sheets merged in: tps546c25 (#559) and tps56a37 (#78)
# have one "nearer" more each there too (main alone reads 90 / 15).
# Then 89 / 15: main's new lt8640 (#443) reads both fields of C7 nearer another part, and
# dual_ldo_power_tree, whose VIN_5V stays level now, lost one of each (main alone reads 92 / 15).
# Then 90 / 13: #914 lets a level label read to its free side. tps61235 loses its three
# "between" (C1's two fields and R7's value) and dual_ldo_power_tree's new pick has one of
# each (U1's Reference nearer C3, C5's Value between C5 and U2). This reads the sheet before
# the caption pass.
# A RATCHET: lower it when a change removes more; a rise is a placement
# regression a reader sees.
CENSUS_CEILING = {"nearer": 90, "between": 13}


def test_golden_census_ratchet():
    counts = {"nearer": 0, "between": 0}
    for fx in list_fixtures("routine"):
        for m in CA.misattributed_fields_in_sch(GOLDEN_DIR / f"{fx}.canon.sch"):
            counts[m.how] += 1
    assert counts["nearer"] <= CENSUS_CEILING["nearer"], counts
    assert counts["between"] <= CENSUS_CEILING["between"], counts


def _field_bands(fixture):
    """``{(ref, "reference"|"value"): glyph band}`` from a canonical golden."""
    import itertools
    import re
    import tempfile
    import uuid
    from pathlib import Path

    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    n = itertools.count(1)
    txt = re.sub(r"<UUID>", lambda _m: str(uuid.UUID(int=next(n))),
                 (GOLDEN_DIR / f"{fixture}.canon.sch").read_text())
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sheet.kicad_sch"
        p.write_text(txt)
        pool = build_pool_from_sch(p)
    return {ob.name: CA._band(ob) for ob in pool.iter_kind(Kind.FREE_TEXT)
            if ob.name.startswith("[")}


def test_a_move_may_not_split_a_part_from_its_own_other_field():
    """SR-2357: the first cut moved boot_strap_button's "BOOT" off its "SW1" stack
    (3.4 -> 9.5 mm apart) to win `nearer`, and a blind judge preferred base in
    both orders; with ``DETACH_SLACK_MM`` the pair stays within one ring."""
    bands = _field_bands("boot_strap_button")
    gap = CA._gap(bands["[Reference] SW1"], bands["[Value] BOOT"])
    assert gap < 5.08, gap


def test_detachment_is_the_larger_of_body_gap_and_pair_gap():
    body, pair = (0.0, 0.0, 2.0, 2.0), (10.0, 0.0, 12.0, 1.0)
    assert FA._detachment((3.0, 0.0, 5.0, 1.0), body, pair) == 5.0   # pair gap
    assert FA._detachment((0.0, 6.0, 2.0, 7.0), body, pair) > 8.0   # pair gap > body 4
    assert FA._detachment((9.0, 1.5, 10.0, 2.5), body, pair) == 7.0  # body gap
