"""#247 — ``add_via`` commits the size it reports.

Before the fix the new via copied its diameter and drill from the first via on
the board (the padstack seed) while the result reported the netclass size.
These tests drive ``ipc.add_via`` against a fake board built from REAL kipy
objects (``Via``, ``Net``, ``NetClass`` protos), so the kipy setters the fix
relies on are exercised; only the KiCad connection, the commit and DRC are
faked. The live IPC path is covered by ``test_solar_charger.py`` when KiCad's
PCB editor has the board open.
"""
from __future__ import annotations

import uuid

import pytest

pytest.importorskip("kipy")

from kipy.board_types import BoardLayer, Net, Via
from kipy.errors import ApiError
from kipy.geometry import Vector2
from kipy.project_types import NetClass
from kipy.proto.board import board_types_pb2 as bt
from kipy.proto.common.types import project_settings_pb2

from kicad_mcp import ipc

_LOOKUP_FAILED = ApiError("netclass lookup failed")


def _net(name: str) -> Net:
    n = Net()
    n.name = name
    return n


def _via(net: Net, dia_nm: int, drill_nm: int, x_mm: float = 1.0) -> Via:
    v = Via()
    v.position = Vector2.from_xy_mm(x_mm, 1.0)
    v.net = net
    v.diameter = dia_nm
    v.drill_diameter = drill_nm
    v.padstack.copper_layers[0].shape = bt.PSS_CIRCLE
    v.proto.id.value = str(uuid.uuid4())
    return v


def _netclass(dia_nm: int | None, drill_nm: int | None) -> NetClass:
    nc = NetClass(project_settings_pb2.NetClass())
    if dia_nm is not None:
        nc.proto.board.via_stack.copper_layers.add().size.x_nm = dia_nm
    if drill_nm is not None:
        nc.proto.board.via_stack.drill.diameter.x_nm = drill_nm
    return nc


class FakeBoard:
    """Just enough of ``kipy.board.Board`` for ``add_via``."""

    def __init__(self, vias, netclass=None, netclass_raises=False,
                 server_size=None, copper=("F_Cu", "In1_Cu", "In2_Cu", "B_Cu")):
        self.copper = [getattr(BoardLayer, f"BL_{n}") for n in copper]
        self.nets = [_net("GND"), _net("VBAT")]
        self.vias = list(vias)
        self.netclass = netclass
        self.netclass_raises = netclass_raises
        self.server_size = server_size  # (dia, drill) KiCad "changes" it to
        self.sent: list[Via] = []

    def get_nets(self):
        return self.nets

    def get_enabled_layers(self):
        return [*self.copper, BoardLayer.BL_F_Mask, BoardLayer.BL_Edge_Cuts]

    def get_vias(self):
        return list(self.vias)

    def get_netclass_for_nets(self, net):
        if self.netclass_raises:
            raise _LOOKUP_FAILED
        if self.netclass is None:
            return {}
        return {net.name: self.netclass}

    def create_items(self, item):
        self.sent.append(item)
        made = Via(proto=item.proto)  # what the server echoes back
        made.proto.id.value = str(uuid.uuid4())
        if self.server_size is not None:
            made.diameter, made.drill_diameter = self.server_size
        self.vias.append(made)
        return [made]


@pytest.fixture
def run_add_via(monkeypatch):
    """Call ``ipc.add_via`` with the connection, commit and DRC faked."""

    def _run(board, batched=False, **kw):
        monkeypatch.setattr(ipc, "_get_board_for_mutation",
                            lambda b: (board, None))
        monkeypatch.setattr(ipc, "KiCadCli", lambda: None)

        def fake_run_with_drc(b, cli, label, apply_fn, run_drc, batched=False):
            apply_fn(None)
            return {"ok": True}

        monkeypatch.setattr(ipc, "_run_with_drc", fake_run_with_drc)
        args = {"net": "VBAT", "layer_from": "F.Cu", "layer_to": "B.Cu",
                "x_mm": 10.0, "y_mm": 20.0, "run_drc": False, "batched": batched}
        args.update(kw)
        return ipc.add_via(**args)

    return _run


def test_netclass_size_is_committed_not_the_seed_size(run_add_via):
    """The issue's done-when: only via 0.3/0.15, netclass 0.6/0.3 → 0.6/0.3."""
    gnd = _net("GND")
    board = FakeBoard([_via(gnd, 300_000, 150_000)],
                      netclass=_netclass(600_000, 300_000))
    res = run_add_via(board)
    assert res["ok"], res
    sent = board.sent[0]
    assert (sent.diameter, sent.drill_diameter) == (600_000, 300_000)
    assert sent.padstack.type == bt.PST_NORMAL
    assert (res["diameter_nm"], res["drill_nm"]) == (600_000, 300_000)
    assert res["size_source"] == "netclass"
    assert res["size_sources"] == {"diameter": "netclass", "drill": "netclass"}
    assert res["padstack_source"] == "fresh"
    assert res["size_matches_request"] is True
    assert res["created"][0]["diameter_nm"] == 600_000
    # the seed via on the board is untouched
    assert (board.vias[0].diameter, board.vias[0].drill_diameter) == (300_000, 150_000)


def test_reported_size_is_read_back_from_the_created_via(run_add_via):
    """If KiCad commits something other than what was sent, the result says
    what is on the board, flags the mismatch and keeps the request."""
    board = FakeBoard([_via(_net("GND"), 300_000, 150_000)],
                      netclass=_netclass(600_000, 300_000),
                      server_size=(500_000, 250_000))
    res = run_add_via(board)
    assert res["ok"], res
    assert (res["diameter_nm"], res["drill_nm"]) == (500_000, 250_000)
    assert res["size_read_from"] == "board"
    assert (res["requested_diameter_nm"], res["requested_drill_nm"]) == (600_000, 300_000)
    assert res["size_matches_request"] is False
    assert any("requested 600000/300000" in w for w in res["warnings"])


def test_batched_reads_the_create_items_reply(run_add_via):
    board = FakeBoard([_via(_net("GND"), 300_000, 150_000)],
                      netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, batched=True)
    assert res["ok"], res
    assert res["size_read_from"] == "create_items"
    assert (res["diameter_nm"], res["drill_nm"]) == (600_000, 300_000)


@pytest.mark.parametrize("board_kw", [
    {"netclass_raises": True},
    {"netclass": None},
    {"netclass": _netclass(None, None)},
])
def test_failed_netclass_lookup_reports_default(run_add_via, board_kw):
    board = FakeBoard([_via(_net("GND"), 300_000, 150_000)], **board_kw)
    res = run_add_via(board)
    assert res["ok"], res
    assert res["size_source"] == "default"
    assert (res["diameter_nm"], res["drill_nm"]) == (450_000, 300_000)


def test_partial_netclass_marks_the_fallback_number(run_add_via):
    board = FakeBoard([_via(_net("GND"), 300_000, 150_000)],
                      netclass=_netclass(700_000, None))
    res = run_add_via(board)
    assert res["size_sources"] == {"diameter": "netclass", "drill": "default"}
    assert res["size_source"] == "default"
    assert (res["diameter_nm"], res["drill_nm"]) == (700_000, 300_000)


def test_explicit_size_wins(run_add_via):
    board = FakeBoard([_via(_net("GND"), 300_000, 150_000)],
                      netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, diameter_mm=0.8, drill_mm=0.4)
    assert res["ok"], res
    assert res["size_source"] == "explicit"
    assert (board.sent[0].diameter, board.sent[0].drill_diameter) == (800_000, 400_000)
    assert (res["diameter_nm"], res["drill_nm"]) == (800_000, 400_000)

    mixed = run_add_via(FakeBoard([], netclass=_netclass(600_000, 300_000)),
                        drill_mm=0.25)
    assert mixed["size_sources"] == {"diameter": "netclass", "drill": "explicit"}
    assert mixed["size_source"] == "netclass"
    assert (mixed["diameter_nm"], mixed["drill_nm"]) == (600_000, 250_000)


@pytest.mark.parametrize("kw", [
    {"diameter_mm": 0.3, "drill_mm": 0.3},
    {"diameter_mm": 0.3, "drill_mm": 0.4},
    {"diameter_mm": 0.0, "drill_mm": 0.0},
])
def test_unusable_explicit_size_is_refused(run_add_via, kw):
    board = FakeBoard([], netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, **kw)
    assert res["ok"] is False
    assert board.sent == []


def test_board_with_no_vias_builds_a_fresh_padstack(run_add_via):
    board = FakeBoard([], netclass=_netclass(600_000, 300_000))
    res = run_add_via(board)
    assert res["ok"], res
    assert res["padstack_source"] == "fresh"
    sent = board.sent[0]
    assert (sent.diameter, sent.drill_diameter) == (600_000, 300_000)
    assert sent.padstack.copper_layers[0].shape == bt.PSS_CIRCLE
    assert sent.padstack.drill.shape == bt.DS_CIRCLE
    assert sent.padstack.drill.start_layer == BoardLayer.BL_F_Cu
    assert sent.padstack.drill.end_layer == BoardLayer.BL_B_Cu
    assert (res["diameter_nm"], res["drill_nm"]) == (600_000, 300_000)


def test_blind_via_keeps_its_span_and_size(run_add_via):
    board = FakeBoard([_via(_net("VBAT"), 300_000, 150_000)],
                      netclass=_netclass(600_000, 300_000))
    res = run_add_via(board, layer_to="In1.Cu")
    assert res["ok"], res
    sent = board.sent[0]
    assert sent.padstack.drill.end_layer == BoardLayer.BL_In1_Cu
    assert (sent.diameter, sent.drill_diameter) == (600_000, 300_000)
    assert "In1_Cu" in res["layer_to"]
