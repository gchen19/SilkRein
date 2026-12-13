"""SR-3446 — lever selection never prefers a sheet that splits a spec net.

Selection's ship-frame comparisons (``lever_wire_first.shipped_not_worse``, the
SR-997 whole-pick floor ``_pick_raises_shorts``, the SR-997 rescue tie-break
``_ship_shorts_cleaner``) counted shorts — ``net_merge`` and the visual short
family — but not OPENS: a spec net drawn as two or more disconnected pieces.
SR-3391 shipped one (NE555 DIS, R1.2 alone on its label). The candidate frame's
SR-770 netlist floor (``Lever.accept``) sees opens, but only on the candidate
build, which runs with the ship-only actors off; a split made by the frame that
ships went through.

Now the final build's split count (``registry_frames._final_frame_splits``:
the in-process union-find, read with ``netlist_partition.compare_partition``'s
``split`` rule) is held like a merge: an alternative may not split more nets
than the sheet it replaces, and a pick may not split more than ``{}``. The ship
step's kicad-cli check (``ship_lethal_guard``) counts kicad-cli's ``split`` as
the pseudo-kind ``spec_net_split`` beside ``spec_net_merge``.

The planted test below drops one pin's wires from the builds that SHIP under
the tlv70033 pick (``connector_ic_compact`` on), leaving the candidate frame
untouched — the shape of a ship-only actor opening a net — and shows selection
ships the planted split with the split count blinded, and refuses it with it.
"""
from __future__ import annotations

import copy
import math

import pytest
from silkroute.schematic.authoring.sch_gd import glue
from silkroute.schematic.authoring.sch_gd import lever_wire_first as lw
from silkroute.schematic.authoring.sch_gd import registry_frames as rf
from silkroute.schematic.authoring.sch_gd import ship_guard as sg
from silkroute.schematic.authoring.sch_gd import ship_lethal_guard as slg
from silkroute.schematic.authoring.sch_gd.verification import golden

S = slg.SPEC_NET_SPLIT
M = slg.SPEC_NET_MERGE
PLANT_ON = "connector_ic_compact"   # a lever of tlv70033's pick


def _spec(tag: str) -> dict:
    """tlv70033 under a spec key no other test has warmed (every memo is keyed by
    the spec's content, so a planted build must not be served from — or left in —
    a cache another test reads)."""
    spec = copy.deepcopy(golden.load_spec("tlv70033"))
    spec["_comment"] = f"{spec.get('_comment', '')} SR-3446 {tag}"
    return spec


def _drop_pin(res, spec) -> tuple[str, str]:
    """Open R1.1, the EN pull-up's end of VIN ``{U1.1, C1.1, R1.1}``: delete
    every wire with an end on its tip, and any label or power glyph anchored
    there."""
    from silkroute.schematic.authoring.sch.geometry import pin_world_position
    ref, pad = "R1", "1"
    tip = pin_world_position(res.parts[ref], str(pad), res.catalog)

    def at(p):
        return math.hypot(p[0] - tip[0], p[1] - tip[1]) < 0.05
    g = res.geometry
    g.wires = [w for w in g.wires if not (at(w.a) or at(w.b))]
    g.labels = [lb for lb in g.labels if not at(lb.at)]
    g.power_symbols = [ps for ps in g.power_symbols if not at(ps.at)]
    return ref, str(pad)


def _plant(monkeypatch, spec):
    """Every SHIP-frame build of ``spec`` with ``PLANT_ON`` set opens one pin.
    The candidate frame (``selection._build_candidate`` turns
    ``glyph_pierce_refine`` off) is left alone, so the SR-770 floor cannot see it."""
    orig = glue._run_once
    planted = []

    def run(sp, **kw):
        res = orig(sp, **kw)
        if (sp.get("_comment") == spec["_comment"] and kw.get(PLANT_ON)
                and kw.get("glyph_pierce_refine", True)):
            planted.append(_drop_pin(res, sp))
        return res
    monkeypatch.setattr(glue, "_run_once", run)
    return planted


# --- the measurement -------------------------------------------------------

def test_the_final_frame_counts_a_planted_open(monkeypatch):
    spec = _spec("count")
    combo = {"connection_aware_orient": True, "port_labels": True, PLANT_ON: True}
    assert rf._final_frame_splits(spec, combo) == 0
    spec = _spec("count-planted")
    planted = _plant(monkeypatch, spec)
    assert rf._final_frame_splits(spec, combo) >= 1      # VIN at least
    assert set(planted) == {("R1", "1")}
    assert rf._final_frame_splits(spec, {}) == 0         # the plant is per-combo


def test_an_unmeasurable_split_count_never_vetoes(monkeypatch):
    """SR-770's posture: a harness error must not flip a pick."""
    assert rf._final_frame_splits(object(), {}) is None
    monkeypatch.setattr(rf, "_final_frame_splits",
                        lambda spec, combo: None if combo.get("x") else 0)
    assert not rf._splits_more({}, {"x": True}, {})
    assert not rf._splits_more({}, {}, {"x": True})


# --- the selector's ship-frame comparisons ----------------------------------

def _splits(monkeypatch, table):
    monkeypatch.setattr(rf, "_final_frame_splits",
                        lambda spec, combo: table["+".join(sorted(combo)) or "{}"])


def test_the_whole_pick_floor_falls_back_on_an_open(monkeypatch):
    monkeypatch.setattr(rf, "_final_frame_shorts", lambda spec, combo: (0, 0, 0, 0))
    _splits(monkeypatch, {"x": 1, "{}": 0})
    assert rf._pick_raises_shorts({}, {"x": True})
    _splits(monkeypatch, {"x": 1, "{}": 1})             # {} opens the same net
    assert not rf._pick_raises_shorts({}, {"x": True})


def test_the_rescue_tie_break_does_not_buy_a_short_with_an_open(monkeypatch):
    shorts = {"a": (0, 0, 0, 0), "b": (0, 1, 0, 0)}
    monkeypatch.setattr(rf, "_final_frame_shorts", lambda spec, combo: shorts["+".join(combo)])
    _splits(monkeypatch, {"a": 0, "b": 0})
    assert rf._ship_shorts_cleaner({}, {"a": True}, {"b": True})
    _splits(monkeypatch, {"a": 1, "b": 0})
    assert not rf._ship_shorts_cleaner({}, {"a": True}, {"b": True})


def test_shipped_not_worse_refuses_an_alternative_that_opens_a_net(monkeypatch):
    for name in ("shipped_diag_lex", "shipped_ink_lex", "shipped_prod_lex"):
        monkeypatch.setattr(sg, name, lambda spec, combo, res=None: (
            (0, 0, 0, 1) if combo.get("alt") else (0, 0, 1, 1)))
    monkeypatch.setattr(rf, "_final_frame_shorts", lambda spec, combo: (0, 0, 0, 0))
    _splits(monkeypatch, {"alt": 0, "pick": 0})
    assert lw.shipped_not_worse({}, {"alt": True}, {"pick": True}, strictly=True)
    _splits(monkeypatch, {"alt": 1, "pick": 0})
    assert not lw.shipped_not_worse({}, {"alt": True}, {"pick": True})


# --- the ship step's kicad-cli check ---------------------------------------

def _scripted(monkeypatch, lethal_of):
    monkeypatch.setattr(slg, "shipped_lethal_kinds",
                        lambda spec, res, circuit=None: lethal_of[res])
    monkeypatch.setattr("silkroute.parts.authoring.pcb.spec_parse.parse_spec",
                        lambda spec, strict=False: None)

    def ship(c):
        return "+".join(sorted(c)) or "{}"
    return ship


def test_the_ship_guard_takes_a_whole_incumbent_over_an_open_pick(monkeypatch):
    ship = _scripted(monkeypatch, {"x": {S: 1}, "y": {"power_glyph_on_label": 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True},),
                          ship=ship) == ({"y": True}, "y")


def test_the_ship_guard_does_not_trade_an_open_for_a_short_or_another_open(monkeypatch):
    ship = _scripted(monkeypatch, {"x": {S: 1}, "y": {M: 1}, "{}": {S: 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True}, {}),
                          ship=ship)[0] == {"x": True}
    ship = _scripted(monkeypatch, {"x": {M: 1}, "y": {S: 1}})
    assert slg.guard_ship({}, {"x": True}, "x", incumbents=({"y": True},),
                          ship=ship)[0] == {"x": True}


def test_shipped_partition_counts_reads_kicad_clis_split(monkeypatch, tmp_path):
    import silkroute.core.authoring.netlist_partition as np_
    monkeypatch.setattr(np_, "check_netlist_partition", lambda p, nets: {
        "checked": True, "merged": [], "split": [{"spec_net": "A"}, {"spec_net": "B"}]})
    assert slg.shipped_partition_counts({"nets": []}, tmp_path / "s") == (0, 2)
    assert slg.shipped_net_merges({"nets": []}, tmp_path / "s") == 0
    monkeypatch.setattr(np_, "check_netlist_partition",
                        lambda p, nets: {"checked": False, "reason": "no cli"})
    assert slg.shipped_partition_counts({"nets": []}, tmp_path / "s") == (0, 0)


# --- the planted split, end to end -----------------------------------------

@pytest.mark.parametrize("blind", [True, False], ids=["split-count-blinded", "guarded"])
def test_selection_does_not_ship_a_planted_open(monkeypatch, blind):
    """With the split count blinded (what selection had before SR-3446) the pick
    is the planted combo; with it, the pick's open is seen against ``{}`` and the
    whole-pick floor falls back. The control proves the plant reaches the pick."""
    from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
    from silkroute.schematic.authoring.sch_gd.registry_select import select_lever_combo_registry
    # SR-3535: both arms on the vertex count. The plant leaves two dangling wire
    # ends (HARD). With crossings counted on the drawn line tlv70033's ``{}``
    # ships (0,0,0,3) instead of (0,2,0,3), so the lex alone refuses the planted
    # sheet and the blinded arm would no longer show what the split count adds.
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", False)
    spec = _spec(f"select-{blind}")
    planted = _plant(monkeypatch, spec)
    if blind:
        monkeypatch.setattr(rf, "_final_frame_splits", lambda spec, combo: 0)
    combo = select_lever_combo_registry(spec)
    assert planted, "no ship-frame build carried the planted lever"
    if blind:
        assert combo.get(PLANT_ON), combo
    else:
        assert not combo.get(PLANT_ON), combo
        assert rf._final_frame_splits(spec, combo) == 0
