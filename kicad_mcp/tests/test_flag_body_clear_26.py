"""#26 — a label turned into a global flag after the flip and re-pose passes ran used to
stay printed into the part it lands in. ``flag_body_clear`` moves such a flag on the
written file, under the #438 keep rule, and asks KiCad that names and nets are unchanged.

The sheet is a real build (led_single_sink with one flag per net); each test poses one
flag back into its part, which is what a promotion of an unflippable label leaves."""
from __future__ import annotations

import re
import shutil
from itertools import pairwise
from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch import flag_body_clear as fbc
from silkroute.schematic.authoring.sch import gd_bridge
from silkroute.schematic.authoring.sch.emit import emit_wire_segment
from silkroute.schematic.authoring.sch.entry import build_sch
from silkroute.schematic.authoring.sch_gd.verification.golden import load_spec

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

_INTO_BODY = fbc._LEFT                   # both flags' pins run right


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """``(text, solve kwargs, result)`` of led_single_sink with every net promoted."""
    spec = load_spec("led_single_sink")
    out = tmp_path_factory.mktemp("flag") / "led.kicad_sch"
    seen = {}
    real = gd_bridge._label_kind_passes

    def spy(res, path, one, hier, circuit):
        seen.update(circuit=circuit, parts=res.parts, catalog=res.catalog)
        return real(res, path, one, hier, circuit)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gd_bridge, "_label_kind_passes", spy)
        result = build_sch(spec, out, engine="sch_gd",
                           one_global_nets={n["name"]: "bidirectional" for n in spec["nets"]})
    return out.read_text(), seen, result


def _flag(text, net):
    return next(f for f in fbc._flags(text).values() if f.net == net)


def _planted(built, tmp_path, net="STAT", extra=""):
    text = built[0]
    flag = _flag(text, net)
    text = fbc._posed(text, flag, flag.at, _INTO_BODY, [])
    if extra:
        cut = text.rstrip().rfind(")")
        text = text[:cut] + extra + text[cut:]
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(text)
    return sch


def _others(text, net):
    """The sheet without ``net``'s flag."""
    return text.replace(_flag(text, net).block, "")


def test_a_sheet_whose_flags_are_clear_is_not_touched_or_reported(built, tmp_path):
    text, solve, result = built
    assert "flag_body_clear" not in result
    sch = tmp_path / "s.kicad_sch"
    sch.write_text(text)
    assert fbc.clear_flags_off_bodies(sch, **solve) is None
    assert sch.read_text() == text


@pytest.mark.parametrize("net", ["STAT", "LED_A"])
def test_a_flag_in_its_part_is_turned_out_and_nothing_else_moves(built, tmp_path, net):
    sch = _planted(built, tmp_path, net)
    before = sch.read_text()
    rep = fbc.clear_flags_off_bodies(sch, **built[1])
    after = sch.read_text()
    assert [m["net"] for m in rep["moved"]] == [net] and rep["left"] == []
    assert all(tuple(a) <= tuple(b) for a, b in
               zip(rep["lex_after"], rep["lex_before"], strict=True))
    assert _others(after, net) == _others(before, net)
    reader = fbc._Reader(sch, tmp_path / "scratch.kicad_sch")
    assert _flag(after, net).uuid not in reader.read(after).in_body
    assert reader.nets(after) == reader.nets(before) is not None      # names and pins
    assert fbc.clear_flags_off_bodies(sch, **built[1]) is None        # idempotent


def test_off_leaves_the_flag_where_the_promotion_put_it(built, tmp_path, monkeypatch):
    sch = _planted(built, tmp_path)
    before = sch.read_text()
    monkeypatch.setattr(fbc, "CLEAR_FLAGS_OFF_BODIES", False)
    assert fbc.clear_flags_off_bodies(sch, **built[1]) is None
    assert sch.read_text() == before


@pytest.mark.parametrize("answer", ["changed", None])
def test_a_netlist_that_moved_or_never_came_keeps_nothing(built, tmp_path, monkeypatch, answer):
    sch = _planted(built, tmp_path)
    before = sch.read_text()
    real = fbc._Reader.nets
    monkeypatch.setattr(fbc._Reader, "nets", lambda self, text: (
        None if answer is None else real(self, text) if text == before else frozenset()))
    rep = fbc.clear_flags_off_bodies(sch, **built[1])
    assert rep["moved"] == [] and rep["left"] == ["STAT"]
    assert sch.read_text() == before


def test_a_flag_with_no_clear_pose_is_left_alone(built, tmp_path):
    """Foreign wires stand 0.6 mm past the tip, above and below it: every pose meets one."""
    x, y = _flag(built[0], "STAT").at
    fence = "".join(
        emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}") + "\n"
        for i, (a, b) in enumerate([((x + 0.6, y - 9), (x + 0.6, y + 9)),
                                    ((x - 1, y - 0.6), (x + 0.5, y - 0.6)),
                                    ((x - 1, y + 0.6), (x + 0.5, y + 0.6))]))
    sch = _planted(built, tmp_path, extra=fence)
    before = sch.read_text()
    rep = fbc.clear_flags_off_bodies(sch, **built[1])
    assert rep["moved"] == [] and rep["left"] == ["STAT"]
    assert rep["lex_after"] == rep["lex_before"]
    assert sch.read_text() == before


def test_a_blocked_tip_gets_a_stub_out_of_the_pin(built, tmp_path, monkeypatch):
    """With the tip itself refused, the flag slides out on a new wire from the pin."""
    sch = _planted(built, tmp_path)
    before = sch.read_text()
    x, y = _flag(before, "STAT").at
    monkeypatch.setattr(fbc, "_anchors", lambda *a, _real=fbc._anchors: _real(*a)[1:])
    rep = fbc.clear_flags_off_bodies(sch, **built[1])
    after = sch.read_text()
    assert rep["moved"] == [{"net": "STAT", "was": [x, y], "at": [x + 1.27, y],
                             "wire": [[x, y], [x + 1.27, y]]}]
    assert len(fbc._wires(after)) == len(fbc._wires(before)) + 1
    assert ((x, y), (x + 1.27, y)) in fbc._wires(after)


def test_a_build_ships_the_moved_flag_and_the_specs_netlist(tmp_path):
    """dual_ic_star_ground, one flag per net: U1.3's ``SIG`` flag ran into the capacitor
    beside it, across its GND wire. It ships below the pin, clear, and KiCad's netlist
    of the sheet is the spec's (``netlist_partition``)."""
    spec = load_spec("dual_ic_star_ground")
    out = tmp_path / "s.kicad_sch"
    res = build_sch(spec, out, engine="sch_gd",
                    one_global_nets={n["name"]: "bidirectional" for n in spec["nets"]})
    rep = res["flag_body_clear"]
    assert [m["net"] for m in rep["moved"]] == ["SIG"] and rep["left"] == [], rep
    assert res["netlist_partition"]["ok"] is True, res["netlist_partition"]
    reader = fbc._Reader(out, tmp_path / "scratch.kicad_sch")
    assert not reader.read(out.read_text()).in_body


# -- the rules, without a build ------------------------------------------------

def _score(in_body=(), findings=None, lex=((0, 1, 0, 0),)):
    return SimpleNamespace(in_body=set(in_body), findings=findings or {}, lex=lex)


def test_the_keep_rule():
    key = (0, "label_over_label", frozenset("ab"))
    old = _score("f", {key: 2})
    assert fbc._kept(_score((), {key: 2}, ((0, 0, 0, 0),)), old, "f")
    assert not fbc._kept(_score("f", {}, ((0, 0, 0, 0),)), old, "f")          # still inside
    assert not fbc._kept(_score((), {key: 1}, ((0, 0, 0, 0),)), old, "f")     # harder
    other = (1, "label_over_label", frozenset("ab"))
    assert not fbc._kept(_score((), {other: 2}, ((0, 0, 0, 0),)), old, "f")   # new in a lens
    assert not fbc._kept(_score((), {}, ((0, 1, 0, 1),)), old, "f")           # lex rose


def _on_wires(*segments):
    return "".join(emit_wire_segment(a, b, f"u{i}") + "\n" for i, (a, b) in enumerate(segments))


def test_a_flag_that_names_a_free_wire_end_keeps_its_anchor():
    text = _on_wires(((0.0, 0.0), (10.16, 0.0)))
    end = SimpleNamespace(at=(10.16, 0.0))
    assert fbc._anchors(text, end, []) == [((10.16, 0.0), [])]
    # ... on a pin tip, or along the run, it may move, nearest first and never off the wire
    for flag, tips in ((end, [(10.16, 0.0, -1.0, 0.0)]), (SimpleNamespace(at=(5.08, 0.0)), [])):
        got = [p for p, wire in fbc._anchors(text, flag, tips) if not wire]
        assert len(got) > 1 and got[0] == flag.at
        assert all(p[1] == 0.0 and 0.0 <= p[0] <= 10.16 for p in got)
        dist = [abs(p[0] - flag.at[0]) for p in got]
        assert dist == sorted(dist)


def test_a_new_wire_leaves_the_pin_and_turns_at_most_once():
    leaders = fbc._leaders((10.0, 20.0, -1.0, 0.0))
    assert leaders[0] == ((8.73, 20.0), [(10.0, 20.0), (8.73, 20.0)])
    lengths = []
    for end, path in leaders:
        assert path[0] == (10.0, 20.0) and path[-1] == end and len(path) in (2, 3)
        legs = [(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(path)]
        assert all(dx <= 0 and (dx == 0) != (dy == 0) for dx, dy in legs)     # never inward
        lengths.append(round(sum(abs(dx) + abs(dy) for dx, dy in legs), 2))
    assert lengths == sorted(lengths) and lengths[-1] == 2 * fbc.SLIDE_MAX_MM
    assert len({end for end, _ in leaders}) == len(leaders)


def test_a_flag_never_reads_back_along_a_wire():
    wires = [((0.0, 0.0), (10.16, 0.0))]
    assert fbc._back_along((5.08, 0.0), (1, 0), wires)
    assert fbc._back_along((5.08, 0.0), (-1, 0), wires)
    assert not fbc._back_along((5.08, 0.0), (0, -1), wires)
    assert not fbc._back_along((10.16, 0.0), (1, 0), wires)


def test_the_pass_is_not_in_the_writer_a_selection_frame_scores():
    """``trunk_destrike`` scores through ``_ship_writer``: a polish must not steer it."""
    import inspect
    src = inspect.getsource(gd_bridge._ship_writer)
    body = src.split('"""')[2]
    assert "promote_one_label_per_net" in body and not re.search("flag_body", body)
