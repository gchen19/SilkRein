"""SR-2849 — the SR-2522 label pair reached only a straight pin-to-pin wire. A net with a
corner, a tee or a third pin whose NEW flag has no place clear of other nets' wires
kept the flag across them (solar_charger_full sheet_p1: the ``Net-(J8-Pad5)`` flag
standing across the wires of J8 pins 6, 7 and 8). The same redraw now takes any
shape: every wire of the net out, a label on each pin tip reading the way its pin
points, the global flag on one of them — when that is free."""
from __future__ import annotations

import re
from pathlib import Path

from kicad_mcp.authoring.sch import bus_label_pair as blp
from kicad_mcp.authoring.sch import one_global_label as ogl
from kicad_mcp.authoring.sch.emit import emit_junction, emit_wire_segment

# Four feeders into a connector's pin rows, each one corner: down from its resistor,
# along its row. Feeder i leaves x = XS[i] at Y_TOP and lands on (X_PIN, YS[i]).
X_PIN, Y_TOP, PITCH = 60.96, 10.16, 2.54
XS = [20.32 + i * PITCH for i in range(4)]
YS = [30.48 - i * PITCH for i in range(4)]
FEED = [[((x, Y_TOP), (x, y)), ((x, y), (X_PIN, y))] for x, y in zip(XS, YS, strict=True)]
OWN = FEED[1]
TIPS = [(XS[1], Y_TOP, 0.0, 1.0), (X_PIN, YS[1], -1.0, 0.0)]   # R pin points down, J pin left


def _text(segs, dots=()) -> str:
    body = "".join(emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}") + "\n"
                   for i, (a, b) in enumerate(segs, 1))
    body += "".join(emit_junction(p, f"00000000-0000-4000-8000-9{i:011d}") + "\n"
                    for i, p in enumerate(dots))
    return "(kicad_sch\n" + body + ")\n"


ALL = [s for f in FEED for s in f]


def _labels(v: str, name: str = "N"):
    g = [(float(m.group(1)), float(m.group(2)), int(m.group(3)), m.group(4))
         for m in re.finditer(rf'\(global_label "{name}"\n\t\t\(shape \w+\)\n'
                              r"\t\t\(at ([\d.]+) ([\d.]+) (\d+)\)\n[^\n]*\n"
                              r"\t\t\(effects \(font \(size 1\.27 1\.27\)\) \(justify (\w+)\)", v)]
    p = [(float(m.group(2)), float(m.group(3)), int(m.group(4)), m.group(5))
         for m in ogl._LABEL.finditer(v) if m.group(1) == name]
    return g, p


def test_a_one_corner_net_comes_back_as_a_label_on_each_tip_reading_as_its_pin_points():
    got = blp.tip_label_variants(_text(ALL), "N", "bidirectional", OWN, TIPS, ogl._insert_at)
    assert len(got) == 2
    down, left = (270, "right"), (180, "right")
    for v, flag_first in zip(got, (True, False), strict=True):
        assert len(ogl._WIRE.findall(v)) == len(ALL) - 2      # only this net's wires go
        g, p = _labels(v)
        assert len(g) == 1 and len(p) == 1
        r_tip, j_tip = (XS[1], Y_TOP, *down), (X_PIN, YS[1], *left)
        assert (g[0], p[0]) == ((r_tip, j_tip) if flag_first else (j_tip, r_tip))


def test_a_tee_with_three_pins_loses_its_own_dot_and_keeps_a_dot_another_wire_stands_on():
    tee = (XS[1], 20.32)
    branch = (tee, (5.08, 20.32))
    own = [((XS[1], Y_TOP), tee), (tee, (XS[1], YS[1])), ((XS[1], YS[1]), (X_PIN, YS[1])), branch]
    tips = [*TIPS, (5.08, 20.32, 1.0, 0.0)]
    foreign_dot = (XS[3], YS[3])                              # a corner of feeder 3
    segs = [s for f in (FEED[0], FEED[2], FEED[3]) for s in f] + own
    got = blp.tip_label_variants(_text(segs, dots=(tee, foreign_dot)), "N", "bidirectional",
                                 own, tips, ogl._insert_at)
    assert len(got) == 3                                      # the flag on each tip in turn
    for v in got:
        g, p = _labels(v)
        assert len(g) == 1 and len(p) == 2
        dots = [(float(m.group(1)), float(m.group(2))) for m in ogl._JUNCTION.finditer(v)]
        assert dots == [foreign_dot]
        assert len(ogl._WIRE.findall(v)) == 6


def test_no_redraw_when_a_pin_is_off_the_wires_or_two_tips_are_close_or_the_knob_is_off(
        monkeypatch):
    text = _text(ALL)
    args = ("N", "bidirectional", OWN)
    assert blp.tip_label_variants(text, *args, [TIPS[0], (X_PIN + 2.54, YS[1], -1.0, 0.0)],
                                  ogl._insert_at) == []       # a pin the wires do not reach
    assert blp.tip_label_variants(text, *args, [TIPS[0]], ogl._insert_at) == []
    assert blp.tip_label_variants(text, "N", "bidirectional", [], TIPS, ogl._insert_at) == []
    near = [((XS[1], Y_TOP), (XS[1], 15.24)), ((XS[1], 15.24), (25.4, 15.24))]
    near_tips = [TIPS[0], (25.4, 15.24, -1.0, 0.0)]           # 2.54 + 5.08 apart
    assert blp.tip_label_variants(_text(near), "N", "bidirectional", near, near_tips,
                                  ogl._insert_at) == []
    # wires that are not in the sheet as given: nothing is cut
    ghost = [((1.0, 1.0), (1.0, 20.0)), ((1.0, 20.0), (30.0, 20.0))]
    ghost_tips = [(1.0, 1.0, 0.0, 1.0), (30.0, 20.0, -1.0, 0.0)]
    assert blp.tip_label_variants(text, "N", "bidirectional", ghost, ghost_tips,
                                  ogl._insert_at) == []
    monkeypatch.setattr(blp, "TIP_LABELS_ANY_SHAPE", False)
    assert blp.tip_label_variants(text, *args, TIPS, ogl._insert_at) == []


class _Net:
    name = "N"
    nodes = (("R2", "2"), ("J1", "2"))


def _fake_pins(monkeypatch):
    from kicad_mcp.authoring.sch import geometry
    tips = {("R2", "2"): TIPS[0][:2], ("J1", "2"): TIPS[1][:2]}
    outs = {("R2", "2"): TIPS[0][2:], ("J1", "2"): TIPS[1][2:]}
    monkeypatch.setattr(geometry, "pin_world_position", lambda part, pad, cat: tips[(part, pad)])
    monkeypatch.setattr(geometry, "pin_outward_unit", lambda part, pad, cat: outs[(part, pad)])
    return {"R2": "R2", "J1": "J1"}


def _score_kw():
    from kicad_mcp.schematic_inspect import _lens_kwargs
    return tuple({**_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False),
                  **ogl.REPORT_ONLY_KWARGS} for ln in ("eyeball", "production"))


def _offer(tmp_path, monkeypatch, lex=None):
    """The pass's own steps for net N on the four-feeder sheet, the flag's best place
    handed in as costly and ACROSS feeder 2's wire (a flag standing off N's row)."""
    parts = _fake_pins(monkeypatch)
    text = _text(ALL, dots=[q for s in ALL for q in s])       # a dot per end stands for a pin
    scratch, kw = Path(tmp_path) / "s.kicad_sch", _score_kw()
    cur = ogl._lex(text, scratch, kw)
    across = ogl._additions(text, "N", "bidirectional", [(40.64, YS[1], *ogl._UP)])[0]
    scratch.write_text(across)
    assert ogl._across_wires(scratch, {"N"}), "the premise: this flag lies across a wire"
    best = ((cur[0], cur[1], cur[2] + 1, cur[3]), across)
    if lex is not None:
        monkeypatch.setattr(ogl, "_lex", lex(cur, ogl._lex))
    report = {"candidates": [], "label_pairs": []}
    got = ogl._label_pair_if_cheaper(best, text, "N", "bidirectional", _Net(), parts, None,
                                     (0.0, 0.0), scratch, kw, cur, report)
    return cur, best, got, report


def test_a_cornered_net_whose_flag_is_across_a_wire_takes_tip_labels_when_free(
        tmp_path, monkeypatch):
    cur, best, got, report = _offer(tmp_path, monkeypatch)
    assert got[0] <= cur < best[0] and report["label_pairs"] == ["N"]
    g, p = _labels(got[1])
    assert len(g) == 1 and len(p) == 1
    assert len(ogl._WIRE.findall(got[1])) == len(ALL) - 2


def test_tip_labels_that_cost_are_not_taken(tmp_path, monkeypatch):
    def lex(cur, real):
        return lambda v, s, kw: ((cur[0], cur[1], cur[2], cur[3] + 1) if '(label "N"' in v
                                 else real(v, s, kw))
    _cur, best, got, report = _offer(tmp_path, monkeypatch, lex)
    assert got is best and report["label_pairs"] == []


def test_the_knob_off_keeps_the_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(blp, "TIP_LABELS_ANY_SHAPE", False)
    _cur, best, got, report = _offer(tmp_path, monkeypatch)
    assert got is best and report["label_pairs"] == []


def test_what_ships():
    assert blp.TIP_LABELS_ANY_SHAPE is True
