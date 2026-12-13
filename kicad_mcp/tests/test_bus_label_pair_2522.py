"""SR-2522 — a straight wire inside a parallel bus has no clear place for the flag
``one_global_label`` must add (daq_node E_sonnet shipped 20 flags across wires when the
issue was filed, 10 on main 8045288d). A straight pin-to-pin wire whose cheapest flag
lies across another net's wire is redrawn as per-pin labels: the wire out, the flag on
one pin tip and a plain label on the other, when that is free."""
from __future__ import annotations

import re
from pathlib import Path

from kicad_mcp.authoring.sch import bus_label_pair as blp
from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_junction, emit_wire_segment

X0, X1, PITCH = 10.16, 40.64, 2.54
YS = [20.32 + i * PITCH for i in range(5)]
BUS = [((X0, y), (X1, y)) for y in YS]
MID = BUS[2]
TIPS = [(X0, YS[2], 1.0, 0.0), (X1, YS[2], -1.0, 0.0)]      # each pin points down the run


def _text(segs) -> str:
    return "(kicad_sch\n" + "".join(
        emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}") + "\n"
        for i, (a, b) in enumerate(segs, 1)) + ")\n"


def test_a_straight_run_is_tip_to_tip_axis_aligned_with_both_pins_pointing_down_it():
    assert blp.straight_run([MID], TIPS) == ((X0, YS[2]), (X1, YS[2]))
    # in two collinear pieces: still one run
    half = (25.4, YS[2])
    assert blp.straight_run([(MID[0], half), (half, MID[1])], TIPS) is not None
    # a corner, a stub short of the far tip, a third pin, a pin pointing away: not one
    assert blp.straight_run([(MID[0], half), (half, (25.4, 30.0))], TIPS) is None
    assert blp.straight_run([(MID[0], half)], TIPS) is None
    assert blp.straight_run([MID], [*TIPS, (25.4, YS[2], 0.0, 1.0)]) is None
    assert blp.straight_run([MID], [TIPS[0], (X1, YS[2], 1.0, 0.0)]) is None
    assert blp.straight_run([], TIPS) is None
    # two labels a few millimetres apart say less than the wire did
    near = [(X0, YS[2], 1.0, 0.0), (X0 + 7.62, YS[2], -1.0, 0.0)]
    assert blp.straight_run([((X0, YS[2]), (X0 + 7.62, YS[2]))], near) is None


def test_pair_variants_take_the_wire_out_and_label_both_tips_both_ways_round():
    text = _text(BUS)
    got = blp.pair_variants(text, "D2", "bidirectional", [MID], TIPS, ogl._insert_at)
    assert len(got) == 2
    for v, (flag_x, plain_x) in zip(got, ((X0, X1), (X1, X0)), strict=True):
        assert len(ogl._WIRE.findall(v)) == 4
        g = re.search(r'\(global_label "D2"\n\t\t\(shape bidirectional\)\n'
                      r"\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)\n[^\n]*\n"
                      r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)", v)
        lab = [m for m in ogl._LABEL.finditer(v) if m.group(1) == "D2"]
        assert g and len(lab) == 1
        assert (float(g.group(1)), float(g.group(2))) == (flag_x, YS[2])
        assert (float(lab[0].group(2)), float(lab[0].group(3))) == (plain_x, YS[2])
        # each reads away from its own pin, towards the other
        left, right = (0, "left"), (180, "right")
        assert (int(g.group(3)), g.group(4)) == (left if flag_x == X0 else right)
        assert (int(lab[0].group(4)), lab[0].group(5)) == (left if plain_x == X0 else right)


def test_no_pair_for_a_net_that_is_not_one_straight_run():
    text = _text([*BUS, ((25.4, YS[2]), (25.4, 5.08))])            # a tee off the run
    own = [MID, ((25.4, YS[2]), (25.4, 5.08))]
    assert blp.pair_variants(text, "D2", "bidirectional", own, TIPS, ogl._insert_at) == []


class _Net:
    name = "D2"
    nodes = (("U1", "3"), ("J1", "3"))


def _fake_pins(monkeypatch):
    from kicad_mcp.authoring.sch import geometry
    tips = {("U1", "3"): TIPS[0][:2], ("J1", "3"): TIPS[1][:2]}
    outs = {("U1", "3"): TIPS[0][2:], ("J1", "3"): TIPS[1][2:]}
    monkeypatch.setattr(geometry, "pin_world_position", lambda part, pad, cat: tips[(part, pad)])
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outs[(part, pad)])
    return {"U1": "U1", "J1": "J1"}


def _score_kw():
    from kicad_mcp.schematic_inspect import _lens_kwargs
    return tuple({**_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False),
                  **ogl.REPORT_ONLY_KWARGS} for ln in ("eyeball", "production"))


def _pinned(segs) -> str:
    """The bus with a junction dot on every wire end, standing in for the pin there (a
    bare end is an ``unconnected_wire_endpoint`` HARD that any label on it would cure)."""
    dots = "".join(emit_junction(p, f"00000000-0000-4000-8000-9{i:011d}") + "\n"
                   for i, p in enumerate(q for s in segs for q in s))
    return _text(segs)[:-2] + dots + ")\n"


def _offer(tmp_path, monkeypatch, segs=BUS):
    parts = _fake_pins(monkeypatch)
    text = _pinned(segs)
    scratch, kw = Path(tmp_path) / "s.kicad_sch", _score_kw()
    cur = ogl._lex(text, scratch, kw)
    report = {"candidates": [], "label_pairs": []}
    flags = ogl._new_flag_variants(text, "D2", "bidirectional", _Net(), parts, None,
                                   (0.0, 0.0), scratch, report)
    best = ogl._cheapest(flags, cur, scratch, kw)
    got = ogl._label_pair_if_cheaper(best, text, "D2", "bidirectional", _Net(), parts,
                                     None, (0.0, 0.0), scratch, kw, cur, report)
    return cur, best, got, report


def test_on_a_bus_every_place_on_the_wire_costs_and_the_pair_is_free(tmp_path, monkeypatch):
    cur, best, got, report = _offer(tmp_path, monkeypatch)
    assert best[0] > cur, "the premise: no clear place for a flag on a bus wire"
    assert got[0] <= cur < best[0]
    assert report["label_pairs"] == ["D2"]
    assert len(ogl._WIRE.findall(got[1])) == 4 and got[1].count('(global_label "D2"') == 1


def test_a_pair_that_costs_is_not_taken_even_when_the_flag_costs_more(tmp_path, monkeypatch):
    """Free only: measured on rp2040_min E_opus, pairs that were merely cheaper than
    their flag left the pass 8 HARDs worse (see ``bus_label_pair``)."""
    cur, best, _got, _report = _offer(tmp_path, monkeypatch)
    real = ogl._lex
    monkeypatch.setattr(ogl, "_lex", lambda v, s, kw: (
        (cur[0], cur[1], cur[2], cur[3] + 1) if '(label "D2"' in v else real(v, s, kw)))
    assert (cur[0], cur[1], cur[2], cur[3] + 1) < best[0]
    parts = _fake_pins(monkeypatch)
    report = {"candidates": [], "label_pairs": []}
    got = ogl._label_pair_if_cheaper(best, _pinned(BUS), "D2", "bidirectional", _Net(), parts,
                                     None, (0.0, 0.0), Path(tmp_path) / "s.kicad_sch",
                                     _score_kw(), cur, report)
    assert got is best and report["label_pairs"] == []


def test_a_costly_flag_that_crosses_no_wire_keeps_its_wire(tmp_path, monkeypatch):
    """The trigger is a flag ACROSS another net's wire, not cost alone: here the best
    place is handed in as costly but the wire stands alone, so nothing is crossed."""
    parts = _fake_pins(monkeypatch)
    text = _pinned([MID])
    scratch, kw = Path(tmp_path) / "s.kicad_sch", _score_kw()
    cur = ogl._lex(text, scratch, kw)
    report = {"candidates": [], "label_pairs": []}
    flags = ogl._new_flag_variants(text, "D2", "bidirectional", _Net(), parts, None,
                                   (0.0, 0.0), scratch, report)
    costly = ((cur[0], cur[1] + 1, cur[2], cur[3]), flags[-1])
    got = ogl._label_pair_if_cheaper(costly, text, "D2", "bidirectional", _Net(), parts,
                                     None, (0.0, 0.0), scratch, kw, cur, report)
    assert got is costly and report["label_pairs"] == []


def test_the_knob_off_keeps_the_flag_on_the_wire(tmp_path, monkeypatch):
    monkeypatch.setattr(blp, "BUS_LABEL_PAIR", False)
    _cur, best, got, report = _offer(tmp_path, monkeypatch)
    assert got is best and report["label_pairs"] == []


def test_what_ships():
    assert blp.BUS_LABEL_PAIR is True and blp.MIN_RUN_MM == 10.16
