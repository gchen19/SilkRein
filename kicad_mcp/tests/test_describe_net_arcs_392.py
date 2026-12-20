"""#392 — ``describe_net`` lists a net's arc tracks and counts unknown items.

It sorted a net's items by type name and knew ``Pad``, ``Track``, ``Via`` and
``Zone``: an ``ArcTrack`` fell through every branch, so a net with rounded
corners read short and nothing said so. The board is a stand-in holding real
kipy items, so the item API is the one KiCad serves.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("kipy")

from kipy.board_types import ArcTrack, BoardLayer, Net, Track, Via
from kipy.geometry import Vector2
from silkroute.core import ipc, queries


def _v(x, y) -> Vector2:
    return Vector2.from_xy(round(x * 1e6), round(y * 1e6))


def _net(name="SIG") -> Net:
    net = Net()
    net.name = name
    return net


def _track(a, b):
    t = Track()
    t.start, t.end, t.width = _v(*a), _v(*b), 200_000
    t.layer, t.net = BoardLayer.BL_F_Cu, _net()
    return t


def _arc(a, mid, b):
    t = ArcTrack()
    t.start, t.mid, t.end, t.width = _v(*a), _v(*mid), _v(*b), 200_000
    t.layer, t.net = BoardLayer.BL_F_Cu, _net()
    return t


class Mystery:
    """An item type ``describe_net`` has no branch for."""


@pytest.fixture()
def net_items(monkeypatch):
    def run(items) -> dict:
        board = SimpleNamespace(
            get_nets=lambda: [_net()], get_footprints=list,
            get_items_by_net=lambda net: list(items))
        monkeypatch.setattr(ipc, "_connect_board", lambda: (board, None))
        res = queries.describe_net("SIG")
        assert res["ok"]
        return res
    return run


def test_a_segment_and_an_arc_are_both_listed(net_items):
    res = net_items([_track((0, 0), (10, 0)), _arc((10, 0), (12, 1), (13, 3))])
    assert res["counts"]["tracks"] == 2
    assert res["counts"]["arcs"] == 1
    seg, arc = res["tracks"]
    assert seg["kind"] == "segment" and "mid_mm" not in seg
    assert arc["kind"] == "arc"
    assert arc["start_mm"] == [10, 0] and arc["end_mm"] == [13, 3]
    assert arc["mid_mm"] == [12, 1]
    assert arc["net"] == "SIG" and arc["width_mm"] == 0.2


def test_an_unknown_item_type_is_counted_by_name(net_items):
    via = Via()
    via.position, via.net = _v(5, 5), _net()
    res = net_items([_track((0, 0), (1, 0)), Mystery(), Mystery(), via])
    assert res["other"] == {"Mystery": 2}
    assert res["counts"]["other"] == 2
    assert res["counts"]["tracks"] == 1 and res["counts"]["vias"] == 1


def test_a_net_of_known_items_has_no_other(net_items):
    res = net_items([_track((0, 0), (1, 0))])
    assert res["other"] == {} and res["counts"]["other"] == 0
