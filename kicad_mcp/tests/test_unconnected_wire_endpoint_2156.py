"""SR-2156 — a wire END that touches nothing (KiCad ERC ``unconnected_wire_endpoint``)
is a HARD ``unconnected_wire_endpoint`` in the scorer.

Before SR-2156 no tier priced it, so a move that carried a part off its drawn wires lost
nothing on the lex. The detector runs ERC's own test in-process: a wire end is
connected when a pin tip (a part's or a power glyph's, coincident pins included), a
second wire end, another wire's span, a label anchor, a power symbol anchor, a
junction dot or a no-connect flag is at it — kicad-cli 10 accepts each of those (the
ERC test at the bottom pins the junction / no-connect / label / T cases).
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.emit import (
    emit_junction,
    emit_label,
    emit_no_connect,
    emit_wire_segment,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_label_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.unconnected_wire_endpoint import (
    detect_unconnected_wire_endpoints,
)

_UWE = ViolationKind.UNCONNECTED_WIRE_ENDPOINT


def _pool(*obs) -> ObstaclePool:
    pool = ObstaclePool()
    for ob in obs:
        pool.add(ob)
    return pool


def _wire(n, a, b):
    return make_wire_obstacle(uuid=f"w{n}", net_name="", start=a, end=b)


def _tip(n, at, ref="U1"):
    return make_pin_tip_obstacle(uuid=f"t{n}", ref=ref, pin_number=str(n), tip=at)


def _label(n, at, text="SIG"):
    bb = (at[0], at[1] - 1.0, at[0] + 4.0, at[1])
    return make_label_obstacle(uuid=f"l{n}", text=text, anchor=at, rotation_deg=0,
                               bbox_at_rotation={0: bb})


def _glyph(n, at, net="GND"):
    bb = (at[0] - 1.0, at[1], at[0] + 1.0, at[1] + 2.0)
    return make_power_symbol_obstacle(uuid=f"p{n}", net_name=net, anchor=at,
                                      rotation_deg=0, bbox_at_rotation={0: bb},
                                      lib_id=f"power:{net}")


def _free_ends(pool):
    return sorted((round(v.location[0], 2), round(v.location[1], 2))
                  for v in detect_unconnected_wire_endpoints(pool))


# --- the defect -------------------------------------------------------------

def test_stub_left_by_a_moved_part_is_hard():
    """Pin-to-pin run whose far pin moved away: the end it left is free."""
    pool = _pool(_tip(1, (10.0, 10.0)), _wire(1, (10.0, 10.0), (20.0, 10.0)))
    vs = detect_unconnected_wire_endpoints(pool)
    assert [(v.tier, v.kind) for v in vs] == [(Tier.HARD, _UWE)]
    assert vs[0].location == (20.0, 10.0)
    assert vs[0].items == ("w1",)


def test_wire_touching_nothing_reports_both_ends():
    pool = _pool(_wire(1, (10.0, 10.0), (20.0, 10.0)))
    assert _free_ends(pool) == [(10.0, 10.0), (20.0, 10.0)]


def test_l_run_reports_only_its_free_end():
    pool = _pool(_tip(1, (10.0, 10.0)),
                 _wire(1, (10.0, 10.0), (20.0, 10.0)),
                 _wire(2, (20.0, 10.0), (20.0, 20.0)))
    assert _free_ends(pool) == [(20.0, 20.0)]


def test_collinear_overlap_does_not_hide_the_far_end():
    """compensation_network's shape (SR-2156 census): a short wire lying on a long one
    joins it, but the long one's own far end is still free."""
    pool = _pool(_tip(1, (120.65, 97.79)),
                 _wire(1, (113.03, 97.79), (120.65, 97.79)),
                 _wire(2, (118.11, 97.79), (120.65, 97.79)))
    assert _free_ends(pool) == [(113.03, 97.79)]


# --- what connects a wire end ----------------------------------------------

def test_end_on_pin_tip_is_connected():
    pool = _pool(_tip(1, (10.0, 10.0)), _tip(2, (20.0, 10.0), ref="R1"),
                 _wire(1, (10.0, 10.0), (20.0, 10.0)))
    assert _free_ends(pool) == []


def test_end_on_coincident_pin_tips_is_connected():
    """SR-2130/SR-2133: two pins abutting tip-to-tip are one node; a wire ending there
    lands on a pin either way."""
    pool = _pool(_tip(1, (10.0, 10.0)), _tip(2, (20.0, 10.0), ref="C1"),
                 _tip(3, (20.0, 10.0), ref="U1"),
                 _wire(1, (10.0, 10.0), (20.0, 10.0)))
    assert _free_ends(pool) == []


def test_end_on_another_wire_span_is_connected():
    """A T: the stem's end lands mid-span on the bar. KiCad joins it."""
    pool = _pool(_tip(1, (10.0, 10.0)), _tip(2, (30.0, 10.0)), _tip(3, (20.0, 20.0)),
                 _wire(1, (10.0, 10.0), (30.0, 10.0)),
                 _wire(2, (20.0, 20.0), (20.0, 10.0)))
    assert _free_ends(pool) == []


def test_end_on_label_anchor_is_connected():
    pool = _pool(_tip(1, (10.0, 10.0)), _wire(1, (10.0, 10.0), (20.0, 10.0)),
                 _label(1, (20.0, 10.0)))
    assert _free_ends(pool) == []


def test_end_on_power_glyph_is_connected():
    pool = _pool(_tip(1, (10.0, 10.0)), _wire(1, (10.0, 10.0), (10.0, 20.0)),
                 _glyph(1, (10.0, 20.0)))
    assert _free_ends(pool) == []


def test_float_noise_still_coincides():
    pool = _pool(_tip(1, (153.67000000000002, 10.0)),
                 _tip(2, (153.67, 20.0)),
                 _wire(1, (153.67, 10.0), (153.67, 20.0)))
    assert _free_ends(pool) == []


# --- wiring into the scorer --------------------------------------------------

def test_score_pool_keeps_it_off_by_default():
    """The in-memory refine frames call ``score_pool`` bare and stay byte-identical."""
    pool = _pool(_wire(1, (10.0, 10.0), (20.0, 10.0)))
    assert not [v for v in score_pool(pool).all() if v.kind is _UWE]
    on = score_pool(pool, detect_unconnected_wire_endpoints=True)
    assert [v.kind for v in on.hard if v.kind is _UWE] == [_UWE, _UWE]


def _sheet(tmp_path, *blocks):
    sch = tmp_path / "s.kicad_sch"
    sch.write_text('(kicad_sch\n\t(version 20250114)\n\t(generator "eeschema")\n'
                   '\t(uuid "00000000-0000-4000-8000-0000000000aa")\n\t(paper "A4")\n'
                   + "".join(b + "\n" for b in blocks)
                   + '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n'
                   ')\n')
    return sch


def _u(i):
    return f"00000000-0000-4000-8000-{i:012d}"


# Each probe row: a wire, plus whatever sits on its LEFT end. Its right end always
# carries a label, so only the left end is in question.
_PROBES = {
    "nothing": [],
    "junction": ["junction"],
    "no_connect": ["no_connect"],
    "label": ["label"],
}


def _probe_sheet(tmp_path):
    blocks, uuid_of = [], {}
    for row, (name, extras) in enumerate(_PROBES.items()):
        y = 25.4 + 12.7 * row
        a, b = (25.4, y), (50.8, y)
        uid = _u(row + 1)
        uuid_of[uid] = name
        blocks.append(emit_wire_segment(a, b, uid))
        blocks.append(emit_label(f"N{row}", b, _u(100 + row)))
        for e in extras:
            if e == "junction":
                blocks.append(emit_junction(a, _u(200 + row)))
            elif e == "no_connect":
                blocks.append(emit_no_connect(a, _u(300 + row)))
            elif e == "label":
                blocks.append(emit_label(f"N{row}", a, _u(400 + row)))
    # A T: a stem whose top end touches nothing and whose bottom lands mid-span on
    # the "label" row's wire.
    y_lab = 25.4 + 12.7 * 3
    blocks.append(emit_wire_segment((38.1, y_lab - 7.62), (38.1, y_lab), _u(50)))
    uuid_of[_u(50)] = "t_stem"
    return _sheet(tmp_path, *blocks), uuid_of


def test_score_schematic_prices_it_hard_by_default(tmp_path):
    sch, uuid_of = _probe_sheet(tmp_path)
    score = score_schematic(sch)
    found = sorted(uuid_of[v.items[0].split("/")[0]] for v in score.hard if v.kind is _UWE)
    assert found == ["nothing", "t_stem"]
    off = score_schematic(sch, detect_unconnected_wire_endpoints=False)
    assert not [v for v in off.all() if v.kind is _UWE]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli (the oracle)")
def test_agrees_with_kicad_erc(tmp_path):
    """The in-process detector and ``kicad-cli sch erc`` flag the same wires."""
    sch, uuid_of = _probe_sheet(tmp_path)
    out = tmp_path / "erc.json"
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(out), str(sch)], check=False, capture_output=True,
                   timeout=120)
    erc = json.loads(out.read_text())
    erc_wires = {i["uuid"] for s in erc["sheets"] for v in s["violations"]
                 if v["type"] == "unconnected_wire_endpoint" for i in v["items"]}
    pool = build_pool_from_sch(sch, drop_hidden_pin_names=True)
    ours = {v.items[0].split("/")[0] for v in detect_unconnected_wire_endpoints(pool)}
    assert ours == erc_wires
    assert {uuid_of[u] for u in ours} == {"nothing", "t_stem"}


def test_end_on_junction_or_no_connect_is_connected():
    """ERC accepts a junction dot or a no-connect flag on a wire end."""
    from kicad_mcp.authoring.sch.obstacle_pool import make_no_connect_obstacle
    pool = _pool(_tip(1, (10.0, 10.0)), _wire(1, (10.0, 10.0), (20.0, 10.0)),
                 _tip(2, (10.0, 30.0)), _wire(2, (10.0, 30.0), (20.0, 30.0)),
                 make_no_connect_obstacle(uuid="nc", ref="", pin_number="",
                                          pin_pos=(20.0, 30.0)))
    pool.add_junction((20.0, 10.0))
    assert _free_ends(pool) == []


def test_end_on_zero_length_wire_is_connected():
    """ltm4644's hand reference: a wire end with a point wire on it. KiCad joins
    them; the pool has no ends for a point wire, so its box stands in."""
    pool = _pool(_tip(1, (10.0, 20.0)), _wire(1, (10.0, 10.0), (10.0, 20.0)),
                 _wire(2, (10.0, 10.0), (10.0, 10.0)))
    assert _free_ends(pool) == []


def test_near_axis_wire_still_reaches_its_pin():
    """bus_with_third_consumer's hand ``initial`` sheet: a 4.9 mm run with a
    0.17 mm rise. The bbox mid-line is 0.085 mm off either true end; the end
    region spans the rise, so the pins at both true ends still count."""
    pool = _pool(_tip(1, (82.38, 100.16)), _tip(2, (77.47, 100.33), ref="R1"),
                 _wire(1, (82.38, 100.16), (77.47, 100.33)))
    assert _free_ends(pool) == []


# ---------------------------------------------------------------------------
# SR-2188: the two emit-frame scorers inside ``_run_once`` that SR-2156 missed.
# ---------------------------------------------------------------------------

def _spy_score_schematic(monkeypatch):
    """Wrap the real ``score_schematic`` (both callers import it lazily from
    ``sch.boundary_score``) and record each call's kwargs."""
    import kicad_mcp.authoring.sch.boundary_score as bs
    real, calls = bs.score_schematic, []

    def spy(path, *a, **kw):
        calls.append(kw)
        return real(path, *a, **kw)
    monkeypatch.setattr(bs, "score_schematic", spy)
    return calls


def test_orient_gate_emit_frame_does_not_price_a_stub(tmp_path, monkeypatch):
    """``_serialized_lex(emit_frame=True)`` is the connection_aware_orient gate's
    lex, run INSIDE ``_run_once``: it decides emission, so it must not see SR-2156's
    HARD (a stub in a TRIAL orientation moved tps61088's pick, SR-2188). The
    selection frame (``emit_frame=False``) keeps pricing it."""
    from types import SimpleNamespace

    import kicad_mcp.authoring.sch_gd.serialize as ser
    from kicad_mcp.authoring.sch_gd.scoring import _serialized_lex
    sch, _ = _probe_sheet(tmp_path)
    text = sch.read_text()
    monkeypatch.setattr(ser, "serialize_to_file",
                        lambda g, p, c, out, **kw: out.write_text(text))
    calls = _spy_score_schematic(monkeypatch)
    res = SimpleNamespace(geometry=None, parts=None, catalog=None)
    emit = _serialized_lex(res, None, emit_frame=True)
    sel = _serialized_lex(res, None, emit_frame=False)
    assert calls[0].get("detect_unconnected_wire_endpoints") is False
    assert "detect_unconnected_wire_endpoints" not in calls[1]
    assert sel[1] - emit[1] == 2      # the probe's two free ends, selection frame only


def test_ship_frame_lex_cost_does_not_price_a_stub(tmp_path, monkeypatch):
    """``glue._ship_frame_lex_cost`` (the SR-217 refine guard, inside ``_run_once``)
    is the same emit frame and is pinned the same way (SR-2188)."""
    from types import SimpleNamespace

    import kicad_mcp.authoring.sch_gd.serialize as ser
    from kicad_mcp.authoring.sch_gd.glue import _ship_frame_lex_cost
    sch, _ = _probe_sheet(tmp_path)
    text = sch.read_text()
    monkeypatch.setattr(ser, "serialize", lambda g, p, c, **kw: text)
    calls = _spy_score_schematic(monkeypatch)
    res = SimpleNamespace(geometry=SimpleNamespace(power_symbols=[]),
                          parts=None, catalog=None)
    lex, _cost = _ship_frame_lex_cost(res, spec={"components": [], "nets": []})
    assert calls and calls[0].get("detect_unconnected_wire_endpoints") is False
    assert lex is not None
    full = score_schematic(sch)
    assert full.lex_tuple()[1] - lex[1] == 2


# --- #1164: a wire of a top page ends on the pin of a sheet box ---------------------


def _box(n, x, pin_x):
    """A sheet box, 20 x 20 mm at (``x``, 40), with one pin at (``pin_x``, 50.8)."""
    return (f'(sheet (at {x} 40) (size 20 20) (uuid "00000000-0000-4000-8000-0000000005{n:02}")'
            f' (property "Sheetname" "s{n}" (at {x} 39 0) (effects (font (size 1.27 1.27))))'
            f' (property "Sheetfile" "s{n}.kicad_sch" (at {x} 61 0)'
            ' (effects (font (size 1.27 1.27))))'
            f' (pin "A" bidirectional (at {pin_x} 50.8 0)'
            f' (uuid "00000000-0000-4000-8000-0000000006{n:02}")'
            ' (effects (font (size 1.27 1.27)))))')


@pytest.mark.parametrize(("start", "end", "loose"), [
    (50.0, 80.0, []),
    (51.27, 80.0, [51.27]),          # one grid step beside the pin
    (51.27, 78.73, [51.27, 78.73]),
])
def test_a_wire_may_end_on_the_pin_of_a_sheet_box(tmp_path, start, end, loose):
    sch = tmp_path / "top.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "t") (paper "A4") (lib_symbols)'
                   + _box(1, 30, 50.0) + _box(2, 80, 80.0)
                   + f"(wire (pts (xy {start} 50.8) (xy {end} 50.8)) (stroke (width 0)"
                     ' (type default)) (uuid "00000000-0000-4000-8000-000000000701")))')
    found = [v for v in score_schematic(sch).hard if v.kind is _UWE]
    assert sorted(v.location[0] for v in found) == loose
