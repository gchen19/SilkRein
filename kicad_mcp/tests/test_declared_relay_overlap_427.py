"""#427 — a declared-motif re-lay fans the caps out and checks the sheet before it ships.

* the check (``pin_label_strip``): a foreign part body, Reference / Value text or net name
  drawn in an IC's pin-label strip is found; wires through the strip, the IC's own text
  and a name on the IC's own net are not;
* the re-lay (``declared_motif_steer.honour_declared``) judges every combo that applies
  the declaration, rejects the ones with an intrusion, picks the best of the rest by the
  lex, fans the caps out when none is clear, and says so when even that fails;
* the fan-out (``decoupler_snap._fan_out_edges``) lays an edge's caps in one row per net,
  out past the name column;
* ``regulator_with_fb_and_indicator`` with C3/C4 declared ships with nothing drawn in
  U1's pin-label strip (slow: it builds the whole re-lay).

A spec with no declared motif never reaches any of this; the corpus goldens of the gate
train hold that, and ``test_declared_motif_steer_406`` holds the three fixtures where the
holder already draws the declared decoupler.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch.obstacle_pool import (
    Kind,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_label_obstacle,
    make_pin_stub_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from silkroute.schematic.authoring.sch_gd import declared_motif_steer as steer
from silkroute.schematic.authoring.sch_gd.pin_label_strip import strip_intrusions

from kicad_mcp.authoring.sch_gd.verification import golden

# --- the check -------------------------------------------------------------------------

#: U1: a six-pin column whose pins point LEFT, tips at x = 100, y = 100 .. 112.7.
_TIP_X = 100.0
_PIN_Y = [100.0 + 2.54 * i for i in range(6)]


def _label(uuid, text, at):
    """A left-reading net label anchored at ``at`` (text runs left of the anchor)."""
    x, y = at
    box = (x - 1.0 - 1.1 * len(text), y - 0.9, x, y + 0.9)
    return make_label_obstacle(uuid, text, at, 180, {180: box})


def _text(uuid, kind, text, box):
    return Obstacle(uuid=uuid, kind=Kind.FREE_TEXT, name=f"[{kind}] {text}",
                    anchor=((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), bbox=box)


def _u1_pool() -> ObstaclePool:
    """U1 with net labels on pins 1, 3, 5 and 6, a GND glyph on a 7.62 mm stub off pin
    2, and pin 4 wired away to the left along a 30 mm run that ends on R9's pin."""
    pool = ObstaclePool()
    pool.add(make_body_obstacle("u1", "Conn", (102.54, 98.0, 105.08, 114.0)))
    pool.add(_text("u1/prop/reference", "Reference", "U1", (106.0, 105.0, 108.5, 106.5)))
    for i, y in enumerate(_PIN_Y, start=1):
        pool.add(make_pin_stub_obstacle(f"u1/pinstub/{i}", "U1", str(i), (_TIP_X, y),
                                        (102.54, y)))
        pool.add(make_pin_tip_obstacle(f"u1/pintip/{i}", "U1", str(i), (_TIP_X, y)))
    for i, net in ((1, "VIN"), (3, "VIN"), (5, "PG"), (6, "VOUT")):
        pool.add(_label(f"lab{i}", net, (_TIP_X, _PIN_Y[i - 1])))
    pool.add(make_wire_obstacle("w2", "", (_TIP_X, _PIN_Y[1]), (_TIP_X - 7.62, _PIN_Y[1])))
    gx, gy = _TIP_X - 7.62, _PIN_Y[1]
    pool.add(make_power_symbol_obstacle("gnd2", "GND", (gx, gy), 90,
                                        {90: (gx - 2.6, gy - 1.3, gx, gy + 1.3)}))
    pool.add(make_wire_obstacle("w4", "", (_TIP_X, _PIN_Y[3]), (_TIP_X - 30.0, _PIN_Y[3])))
    pool.add(make_pin_tip_obstacle("r9/pintip/1", "R9", "1", (_TIP_X - 30.0, _PIN_Y[3])))
    return pool


def test_a_clear_sheet_has_no_intrusion():
    assert strip_intrusions(_u1_pool()) == []


def test_the_strip_spans_the_names_and_the_glyph_on_the_stub():
    pool = _u1_pool()
    # a cap body standing 6 mm off the tips, beside pin 4 (which has no name of its own)
    pool.add(make_body_obstacle("c2", "Device:C", (92.0, 106.8, 96.0, 108.4)))
    pool.add(_text("c2/prop/reference", "Reference", "C2", (96.9, 106.8, 99.4, 108.4)))
    hits = strip_intrusions(pool)
    assert {(h["kind"], h["of"]) for h in hits} == {("body", "C2"), ("free_text", "C2")}
    assert {h["ic"] for h in hits} == {"U1"} and {h["side"] for h in hits} == {"left"}


def test_a_foreign_label_against_the_column_is_label_over_label():
    pool = _u1_pool()
    # Rpg's PGIND label ends 1.0 mm short of U1's PG label: it reads "PGIND PG"
    x = _TIP_X - 1.0 - 1.1 * 2 - 1.0
    pool.add(_label("pgind", "PGIND", (x, _PIN_Y[4])))
    (hit,) = strip_intrusions(pool)
    assert (hit["kind"], hit["item"], hit["of"]) == ("label", "PGIND", None)


def test_wires_the_ics_own_text_and_its_own_net_are_not_intruders():
    pool = _u1_pool()
    # a wire across the whole strip
    pool.add(make_wire_obstacle("wx", "", (80.0, 99.0), (101.0, 99.0)))
    # a label standing on pin 4's own wire run (its net, written along it), in the strip
    pool.add(_label("on_run", "FB", (_TIP_X - 2.54, _PIN_Y[3])))
    assert strip_intrusions(pool) == []


def test_a_part_clear_of_the_strip_is_not_an_intrusion():
    pool = _u1_pool()
    pool.add(make_body_obstacle("c2", "Device:C", (80.0, 106.8, 84.0, 108.4)))
    pool.add(_text("c2/prop/reference", "Reference", "C2", (84.9, 106.8, 87.4, 108.4)))
    assert strip_intrusions(pool) == []


# --- the re-lay ------------------------------------------------------------------------

_UNMET = [{"cluster": "reg", "motif": "decoupler", "status": "foreign", "parts": ["C3"],
           "foreign": {"C3": ["lane_arbiter:U1"]}}]
_MET = [{"cluster": "reg", "motif": "decoupler", "status": "applied", "parts": ["C3"]}]
_HIT = {"ic": "U1", "side": "left", "kind": "body", "item": "Device:C", "of": "C2",
        "overlap_mm2": 6.2, "at": (1.0, 2.0)}


def _res(rows, **sel):
    return SimpleNamespace(layer2={"declared_motifs": rows}, lever_selection=dict(sel))


def _relay(verdicts, base=None):
    """Run ``honour_declared`` over fake builds; ``verdicts[(frozen combo, fan_out)] =
    (hits, key)``, a missing entry is a build that does not apply the motif."""
    built = []

    def rebuild(cand, *, fan_out=False):
        built.append((dict(cand), fan_out))
        out = _res(_MET if (frozenset(cand), fan_out) in verdicts else _UNMET)
        out.verdict = verdicts.get((frozenset(cand), fan_out))
        return out

    base = base or {"decap_anchor": True, "pin_anchor": True, "lane_arbiter": True}
    res = steer.honour_declared({}, _res(_UNMET, combo=base), rebuild, combo=base,
                                explicit=False, judge=lambda r: r.verdict)
    return res, built


DA, PA = "decap_anchor", "pin_anchor"


def test_relay_combos_add_the_one_lever_drops_of_the_first_fallback():
    combo = {DA: True, PA: True, "lane_arbiter": True}
    assert steer._relay_combos(combo, _UNMET) == [
        {DA: True, PA: True}, {}, {PA: True}, {DA: True}]


def test_the_relay_picks_the_best_clean_candidate_not_the_first():
    lex = (0, 0, 0, 5)
    verdicts = {(frozenset({DA, PA}), False): ([], ((0, 0, 0, 9), 60.0)),
                (frozenset(), False): ([], ((0, 0, 0, 7), 61.0)),
                (frozenset({PA}), False): ([_HIT], (lex, 50.0)),
                (frozenset({DA}), False): ([], ((0, 0, 0, 7), 55.0))}
    res, built = _relay(verdicts)
    assert res.lever_selection["combo"] == {DA: True}
    over = res.lever_selection["declared_motif_override"]
    assert over["clean"] and not over["fan_out"] and over["overlaps"] == []
    assert over["dropped"] == ["lane_arbiter", PA]
    assert [c["overlaps"] for c in over["candidates"]] == [0, 0, 1, 0]
    assert all(not fan for _c, fan in built)       # a clean plain build: no fan-out


def test_the_relay_fans_out_when_no_plain_candidate_is_clear():
    verdicts = {(frozenset(c), False): ([_HIT], ((0, 0, 0, 1), 1.0))
                for c in ({DA, PA}, set(), {PA}, {DA})}
    verdicts[(frozenset(), True)] = ([], ((0, 0, 1, 8), 55.6))
    verdicts[(frozenset({DA}), True)] = ([], ((0, 0, 1, 8), 55.6))
    res, built = _relay(verdicts)
    assert res.lever_selection["combo"] == {"_decap_fan_out": True}
    over = res.lever_selection["declared_motif_override"]
    assert (over["fan_out"], over["clean"], over["to"]) == (True, True, {})
    assert "warning" not in over and steer.relay_warnings(res.lever_selection) == []
    assert [fan for _c, fan in built] == [False] * 4 + [True] * 4


def test_no_clean_candidate_ships_the_fewest_overlaps_and_says_so():
    two = [_HIT, {**_HIT, "of": "Rpg"}]
    verdicts = {(frozenset({DA, PA}), False): (two, ((0, 0, 0, 1), 1.0)),
                (frozenset(), False): ([_HIT], ((0, 0, 0, 9), 9.0)),
                (frozenset({DA, PA}), True): (two, ((0, 0, 0, 1), 1.0))}
    res, _built = _relay(verdicts)
    over = res.lever_selection["declared_motif_override"]
    assert res.lever_selection["combo"] == {}
    assert over["clean"] is False and over["overlaps"] == [_HIT]
    (warning,) = steer.relay_warnings(res.lever_selection)
    assert "no candidate sheet is clear" in warning and "C2 in U1's left pin labels" in warning


def test_nothing_that_applies_the_motif_still_refuses_without_fanning_out():
    from silkroute.core.sch_build_error import SchematicBuildError
    with pytest.raises(SchematicBuildError) as err:
        _relay({})
    assert err.value.detail["precondition"] == "survives_levers"


# --- the fan-out -----------------------------------------------------------------------

def test_fan_out_lays_each_nets_caps_in_a_row_past_the_name_column():
    from silkroute.schematic.authoring.sch.placement import decoupler_snap as ds
    left = (-1.0, 0.0)
    seated = {"C1": ("U1", ((100.0, 100.0), left), "VIN"),
              "C2": ("U1", ((100.0, 105.08), left), "VIN"),
              "C3": ("U1", ((100.0, 112.7), left), "VOUT"),
              "C4": ("U1", ((100.0, 112.7), left), "VOUT")}
    parts = {r: SimpleNamespace(value=v) for r, v in
             (("C1", "10uF"), ("C2", "100nF"), ("C3", "22uF"), ("C4", "100nF"))}
    pos = {r: [0.0, 0.0] for r in seated}
    ds._fan_out_edges(seated, pos, dict.fromkeys(seated, (2.0, 1.0)), parts)
    first = 100.0 - (ds.DECOUPLER_PROXIMITY_MM + ds.FAN_OUT_LANE_MM + 2.0)
    # bypass caps nearest the chip, bulk ones one pitch farther out
    assert pos["C2"][0] == pytest.approx(first) and pos["C4"][0] == pytest.approx(first)
    assert pos["C1"][0] == pytest.approx(first - ds.FAN_OUT_PITCH_MM)
    assert pos["C3"][0] == pytest.approx(first - ds.FAN_OUT_PITCH_MM)
    # one row per net, the rows far enough apart for a cap standing across each
    assert pos["C1"][1] == pos["C2"][1] and pos["C3"][1] == pos["C4"][1]
    assert pos["C3"][1] - pos["C1"][1] >= ds.FAN_OUT_ROW_GAP_MM - 1e-9


# --- the fixture -----------------------------------------------------------------------

@pytest.mark.slow     # the auto-selected build, then eight re-lay builds, ~90 s
def test_declared_regulator_ships_nothing_in_u1s_pin_label_strip():
    from silkroute.schematic.authoring.sch_gd.glue import run_on_spec
    from silkroute.schematic.authoring.sch_gd.pin_label_strip import sheet_intrusions
    spec = copy.deepcopy(golden.load_spec("regulator_with_fb_and_indicator"))
    spec["clusters"] = [{"name": "reg", "parts": ["C3", "C4"], "motif": "decoupler"}]
    res = run_on_spec(spec)
    (row,) = res.layer2["declared_motifs"]
    assert row["status"] == "applied", row
    over = res.lever_selection["declared_motif_override"]
    assert "lane_arbiter" in over["dropped"]
    assert over["clean"] is True and over["overlaps"] == [], over
    assert sheet_intrusions(res) == []
    # every plain candidate drew a cap, caption or label in U1's strip: that is why
    # the caps were fanned out
    plain = [c for c in over["candidates"] if "_decap_fan_out" not in c["combo"]]
    assert plain and all(c["overlaps"] for c in plain), over["candidates"]
    assert over["fan_out"] is True
