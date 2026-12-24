"""#143 — a pad under copper that its own footprint draws to another net's pad.

Two bench boards had connections no router closed without an error: the footprint joins its
two pads with a copper line and declares no net tie. ``explain_route`` said ``unknown``.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from silkrein.core.covered_pads import covered_pads
from silkrein.route import explain as ex

PAD = '(pad "{n}" smd rect (at 0 {y}) (size 0.6 0.55) (layers "F.Cu") (net {i} "{net}"))'


def _board(tmp_path, *, drawn='(fp_line (start 0 0) (end 0 0.8) (stroke (width {w}) (type solid)) '
           '(layer "F.Cu"))', w=0.55, tie="", second=("B", 2), rot=0, layer="F.Cu"):
    text = f"""(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (net 0 "") (net 1 "A") (net 2 "B")
 (footprint "x:TIE" (layer "F.Cu") (at 10 10 {rot}) (property "Reference" "NT1") {tie}
  {drawn.format(w=w).replace("F.Cu", layer)}
  {PAD.format(n=1, y=0, i=1, net="A")} {PAD.format(n=2, y=0.85, i=second[1], net=second[0])}))
"""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(text)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({"net_settings": {"classes": [
        {"name": "Default", "clearance": 0.127, "track_width": 0.127}]}}))
    return pcb


@pytest.mark.parametrize("rot", [0, 90, 35])
def test_a_line_over_both_pads_covers_them(tmp_path, rot):
    got = {p["pad"]: p for p in covered_pads(_board(tmp_path, rot=rot), 0.127)}
    assert set(got) == {"Pad 1 [A] of NT1", "Pad 2 [B] of NT1"}
    one = got["Pad 1 [A] of NT1"]
    assert (one["net"], one["joined_to"], one["layer"]) == ("A", ["B"], "F.Cu")
    # the pad's far corner is 0.3 aside and 0.275 beyond the line's end, the line 0.275 round
    assert one["free_mm"] == pytest.approx((0.3 ** 2 + 0.275 ** 2) ** 0.5 - 0.275, abs=2e-3)


@pytest.mark.parametrize("change", [
    {"tie": '(net_tie_pad_groups "1, 2")'},                 # the joint is declared
    {"second": ("A", 1)},                                   # both pads have the net
    {"layer": "B.Cu"},                                      # the line is not where the pads are
    {"drawn": '(fp_line (start 0 -1) (end 0 0) (stroke (width {w}) (type solid)) (layer "F.Cu"))'},
    # it touches both pads only at their edges, and the middle stays clear
    {"drawn": '(fp_line (start 0.3 0) (end 0.3 0.8) (stroke (width {w}) (type solid)) '
              '(layer "F.Cu"))', "w": 0.1},
])
def test_what_is_not_covered(tmp_path, change):
    assert covered_pads(_board(tmp_path, **change), 0.127) == []


def test_lines_that_meet_are_one_drawing(tmp_path):
    two = ("(fp_line (start 0 0) (end 0 0.4) (stroke (width {w}) (type solid)) (layer \"F.Cu\")) "
           "(fp_line (start 0 0.4) (end 0 0.8) (stroke (width {w}) (type solid)) (layer \"F.Cu\"))")
    assert len(covered_pads(_board(tmp_path, drawn=two, w=0.2), 0.127)) == 2


def _open(net, *descs):
    return {"type": "unconnected_items", "severity": "error", "description": "Missing connection",
            "items": [{"description": d, "pos": {"x": 10 + i, "y": 10}, "uuid": f"{net}{i}"}
                      for i, d in enumerate(descs)]}


def test_explain_route_names_the_pad_and_probes_only_the_rest(tmp_path, monkeypatch):
    before = _board(tmp_path)
    routed = tmp_path / "r.kicad_pcb"
    routed.write_text(before.read_text())
    opens = [_open("A", "Pad 1 [A] of NT1 on F.Cu", "Zone [A] on F.Cu, priority 0"),
             _open("B", "Pad 2 [B] of R1 on F.Cu", "Pad 2 [B] of NT1 on F.Cu"),
             _open("B", "Pad 22 [B] of U1 on F.Cu", "Pad 3 [B] of U2 on F.Cu")]
    cli = SimpleNamespace(drc=lambda pcb, **_: SimpleNamespace(report={
        "violations": [], "unconnected_items": opens if pcb.name == "r.kicad_pcb" else []}))
    asked = []

    def probe(pcb, nets, **_kw):
        asked.append(nets)
        return {"ok": True, "failed": {}, "opened": [], "closed": set(nets), "seconds": 1.0}
    monkeypatch.setattr(ex, "_probe", probe)
    out = ex.explain_route(str(routed), str(before), cli=cli)
    assert out["causes"] == {"covered_pad": 2, "unfinished": 1} and asked == [["B"]]
    row = next(r for r in out["rows"] if r["cause"] == "covered_pad" and r["nets"] == ["A"])
    assert "Pad 1 [A] of NT1 to B" in row["evidence"] and "net tie" in row["evidence"]
    says = next(t for t in out["treatments"] if t["cause"] == "covered_pad")
    assert says["patch"] is None and says["dials"] == [] and "footprint" in says["patch_note"]


HEAD = ('(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        '(net 0 "") (net 1 "A") (net 2 "B")\n')


def _line(x0, x1, w=0.2):
    return f'(fp_line (start {x0} 0) (end {x1} 0) (stroke (width {w}) (type solid)) (layer "F.Cu"))'


def _pad(n, x, net, uuid="", layer="F.Cu", shape="rect", size=0.6, extra=""):
    i = {"A": 1, "B": 2}[net]
    return (f'(pad "{n}" smd {shape} (at {x} 0) (size {size} {size}) (layers "{layer}") '
            f'(net {i} "{net}") {extra} {uuid and f"""(uuid "{uuid}")"""})')


def _file(tmp_path, *footprints):
    pcb = tmp_path / "f.kicad_pcb"
    pcb.write_text(HEAD + "\n".join(
        f'(footprint "x:F" (layer "F.Cu") (at {10 * k + 10} 10) '
        f'(property "Reference" "NT1") {" ".join(parts)})' for k, parts in enumerate(footprints))
        + ")\n")
    return pcb


def _found(pcb):
    return [(p["pad"], p["uuid"]) for p in covered_pads(pcb, 0.127)]


def test_two_drawings_that_do_not_meet_join_nothing(tmp_path):
    pads = _pad(1, 0, "A"), _pad(2, 4, "B")
    assert covered_pads(_file(tmp_path, [*pads, _line(-0.1, 0.1), _line(3.9, 4.1)]), 0.127) == []
    assert len(covered_pads(_file(tmp_path, [*pads, _line(0, 4)]), 0.127)) == 2


def test_each_footprint_stands_for_itself(tmp_path):
    """The same reference twice, and a tie that only one of them declares."""
    joined = [_line(0, 2)]
    tied = [_pad(1, 0, "A", "t1"), _pad(2, 2, "B", "t2"), '(net_tie_pad_groups "1, 2")', *joined]
    bare = [_pad(1, 0, "A", "b1"), _pad(2, 2, "B", "b2"), *joined]
    apart = [_pad(1, 0, "A", "c1"), _line(0, 1)]
    assert [u for _, u in _found(_file(tmp_path, tied, bare, apart))] == ["b1", "b2"]


def test_the_place_that_counts_is_the_pads_position(tmp_path):
    """A custom pad's position is where a router ends its track, not the middle of its outline."""
    body = ('(options (clearance outline) (anchor circle)) (primitives (gr_poly (pts '
            '(xy -0.25 -0.25) (xy 4 -0.25) (xy 4 0.25) (xy -0.25 0.25)) (width 0) (fill yes)))')
    custom = _pad(1, 0, "A", "u1", shape="custom", size=0.5, extra=body)
    across = ('(fp_line (start {x} 0) (end {x} 3) (stroke (width 0.3) (type solid)) '
              '(layer "F.Cu"))')
    other = _pad(2, 0, "B", "u2").replace("(at 0 0)", "(at {x} 3)")
    for x, names in ((1.5, ["u2"]), (0, ["u1", "u2"])):
        pcb = _file(tmp_path, [custom, other.format(x=x), across.format(x=x)])
        assert [u for _, u in _found(pcb)] == names


def test_a_drawn_arc_is_quick(tmp_path):
    arc = ('(fp_arc (start 0 0) (mid 5 4) (end 10 0) (stroke (width 0.5) (type solid)) '
           '(layer "F.Cu"))')
    pcb = _file(tmp_path, [_pad(1, 0, "A", size=1), _pad(2, 10, "B", size=8), arc])
    begun = time.process_time()
    assert len(covered_pads(pcb, 0.127)) == 2
    assert time.process_time() - begun < 3         # 15 s when every point was asked by itself


def test_an_open_is_matched_by_the_pads_own_uuid():
    pads = [{"pad": "Pad 1 [Sheet{slash}A] of NT1", "uuid": "u1"},
            {"pad": "Pad  [A] of NT2", "uuid": ""}]

    def at(desc, uuid):
        got = ex._covered_at({"items": [{"description": desc, "uuid": uuid}]}, pads)
        return got and got["pad"]
    assert at("Pad 1 [Sheet/A] of NT1 on F.Cu", "u1") == pads[0]["pad"]
    assert at("Pad 1 [Sheet/A] of NT1 on B.Cu", "u9") is None      # a clear pad of that number
    assert at("Pad [A] of NT2 on Top", "random") == pads[1]["pad"]
    assert at("Pad [A] of NT22 on Top", "random") is None
