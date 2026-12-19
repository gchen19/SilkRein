"""#279 — a new via is built from its arguments, and a track says where its width came from.

Real kipy protobuf objects on the fake board of ``test_ipc_add_via_size_247``;
only the connection, the commit and the DRC are faked. The live check is
``test_solar_charger.py::test_ipc_add_via_on_a_board_with_no_vias``.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

pytest.importorskip("kipy")

from kipy.board_types import BoardLayer, Track
from kipy.proto.board import board_types_pb2 as bt
from silkroute.core import ipc

from tests.test_ipc_add_via_size_247 import (  # noqa: F401
    FakeBoard,
    _net,
    _netclass,
    _via,
    run_add_via,
)


def _filled_microvia():
    v = _via(_net("VBAT"), 250_000, 100_000)
    v.type = bt.VT_MICRO
    ps = v.padstack.proto
    ps.layers.extend([BoardLayer.BL_F_Cu, BoardLayer.BL_In1_Cu])
    ps.drill.end_layer = BoardLayer.BL_In1_Cu
    ps.drill.filled, ps.drill.capped = bt.VDFM_FILLED, bt.VDCM_CAPPED
    ps.zone_settings.zone_connection = bt.ZCS_NONE
    ps.unconnected_layer_removal = bt.ULR_REMOVE
    for side in (ps.front_outer_layers, ps.back_outer_layers):
        side.solder_mask_mode = bt.SMM_MASKED
        side.plugging_mode = bt.VPM_PLUGGED
        side.covering_mode = bt.VCM_COVERED
    return v


def test_a_filled_microvia_on_the_board_changes_nothing(run_add_via):  # noqa: F811
    nc = _netclass(600_000, 300_000)
    seeded, bare = FakeBoard([_filled_microvia()], netclass=nc), FakeBoard([], netclass=nc)
    res = run_add_via(seeded)
    run_add_via(bare)
    assert seeded.sent[0].proto == bare.sent[0].proto     # field by field, the whole via
    sent = seeded.sent[0].padstack.proto
    assert sent.drill.filled == bt.VDFM_FROM_DESIGN_RULES
    assert sent.drill.capped == bt.VDCM_FROM_DESIGN_RULES
    assert sent.front_outer_layers.solder_mask_mode == bt.SMM_FROM_DESIGN_RULES
    assert sent.zone_settings.zone_connection == bt.ZCS_INHERITED
    assert seeded.sent[0].type == bt.VT_THROUGH
    got = res["created"][0]
    flags = ("filled", "capped", "tented_front", "tented_back")
    assert {got[k] for k in flags} == {"board_default"}


@pytest.mark.parametrize(("span", "layers", "via_type"), [
    (("F.Cu", "B.Cu"), ["F_Cu", "In1_Cu", "In2_Cu", "B_Cu"], bt.VT_THROUGH),
    (("B.Cu", "F.Cu"), ["F_Cu", "In1_Cu", "In2_Cu", "B_Cu"], bt.VT_THROUGH),
    (("F.Cu", "In1.Cu"), ["F_Cu", "In1_Cu"], bt.VT_BLIND_BURIED),
    (("In1.Cu", "In2.Cu"), ["In1_Cu", "In2_Cu"], bt.VT_BLIND_BURIED),
    (("B.Cu", "In1.Cu"), ["In1_Cu", "In2_Cu", "B_Cu"], bt.VT_BLIND_BURIED),
])
def test_padstack_layers_are_the_span(run_add_via, span, layers, via_type):  # noqa: F811
    through = _via(_net("VBAT"), 600_000, 300_000)
    through.padstack.layers = [BoardLayer.BL_F_Cu, BoardLayer.BL_B_Cu]
    board = FakeBoard([through], netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, layer_from=span[0], layer_to=span[1])
    assert res["ok"], res
    ps = board.sent[0].padstack
    want = [getattr(BoardLayer, f"BL_{n}") for n in layers]
    assert list(ps.layers) == want
    assert (ps.drill.start_layer, ps.drill.end_layer) == (want[0], want[-1])
    assert board.sent[0].type == via_type
    assert res["created"][0]["padstack_layers"] == [f"BL_{n}" for n in layers]


@pytest.mark.parametrize(("span", "why"), [
    (("F.Cu", "In3.Cu"), "BL_In3_Cu is not a copper layer of this board"),
    (("F.Cu", "F.Mask"), "BL_F_Mask is not a copper layer of this board"),
    (("F.Cu", "F.Cu"), "two different copper layers"),
])
def test_a_span_the_board_does_not_have_is_refused(run_add_via, span, why):  # noqa: F811
    board = FakeBoard([], netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, layer_from=span[0], layer_to=span[1])
    assert res["ok"] is False and why in res["reason"]
    assert board.sent == []


def test_explicit_build_options_reach_the_via(run_add_via):  # noqa: F811
    board = FakeBoard([], netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, tented=True, filled=True, capped=False)
    ps = board.sent[0].padstack.proto
    assert (ps.drill.filled, ps.drill.capped) == (bt.VDFM_FILLED, bt.VDCM_UNCAPPED)
    assert ps.front_outer_layers.solder_mask_mode == bt.SMM_MASKED
    assert ps.back_outer_layers.solder_mask_mode == bt.SMM_MASKED
    got = res["created"][0]
    assert (got["filled"], got["capped"], got["tented_front"]) == (True, False, True)
    assert "warnings" not in res


def test_an_option_kicad_did_not_keep_is_a_warning():
    got = {"filled": "board_default", "capped": False, "tented_front": True, "tented_back": False}
    assert ipc._option_mismatches(got, {"filled": True, "capped": False, "tented": True}) == [
        "created via has filled='board_default', requested True",
        "created via has tented_back=False, requested True"]
    assert ipc._option_mismatches(got, {"filled": None, "capped": None, "tented": None}) == []


# --- track widths ---


class TrackBoard(FakeBoard):
    """Two pads on VBAT for ``reroute_net``; ``made_width`` is what KiCad commits."""

    def __init__(self, width_nm=None, made_width=None, **kw):
        nc = _netclass(None, None)
        if width_nm:
            nc.proto.board.track_width.value_nm = width_nm
        super().__init__([], netclass=nc, **kw)
        self.made_width = made_width

    def get_items_by_net(self, _net):
        class Pad(SimpleNamespace):
            pass
        return [Pad(position=SimpleNamespace(x=x, y=0)) for x in (0, 5_000_000)]

    def create_items(self, items):
        made = [Track(proto=t.proto) for t in items]
        for t in made:
            t.proto.id.value = str(uuid.uuid4())
            if self.made_width:
                t.width = self.made_width
        return made


def _track(board, op, **kw):
    if op == "reroute_net":
        return ipc.reroute_net("VBAT", run_drc=False)
    return ipc.add_track("VBAT", "F.Cu", [[0, 0], [5, 0], [5, 5]], run_drc=False, **kw)


@pytest.fixture
def connect(monkeypatch):
    def _use(board):
        monkeypatch.setattr(ipc, "_get_board_for_mutation", lambda _b: (board, None))
        monkeypatch.setattr(ipc, "KiCadCli", lambda: None)

        def fake(_b, _cli, _label, apply_fn, _run_drc, batched=False):
            apply_fn(None)
            return {"ok": True}
        monkeypatch.setattr(ipc, "_run_with_drc", fake)
        return board
    return _use


@pytest.mark.parametrize("op", ["add_track", "reroute_net"])
def test_track_width_source(connect, op):
    res = _track(connect(TrackBoard(width_nm=350_000)), op)
    assert (res["width_nm"], res["width_source"]) == (350_000, "netclass")
    assert "warnings" not in res
    for board in (TrackBoard(), TrackBoard(width_nm=350_000, netclass_raises=True)):
        res = _track(connect(board), op)
        assert (res["width_nm"], res["width_source"]) == (200_000, "default")
        assert "used the built-in 0.2 mm" in res["warnings"][0]


@pytest.mark.parametrize("op", ["add_track", "reroute_net"])
def test_track_width_is_what_kicad_created(connect, op):
    res = _track(connect(TrackBoard(width_nm=350_000, made_width=400_000)), op)
    assert (res["width_nm"], res["requested_width_nm"]) == (400_000, 350_000)
    assert res["warnings"] == ["created track widths are [400000] nm, requested 350000 nm"]


def test_explicit_track_width(connect):
    res = _track(connect(TrackBoard(width_nm=350_000)), "add_track", width_mm=0.57)
    assert (res["width_nm"], res["width_source"]) == (570_000, "explicit")
