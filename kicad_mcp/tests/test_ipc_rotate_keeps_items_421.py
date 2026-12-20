"""#421: an IPC rotation / layer change keeps every footprint child.

kipy 0.9.3's ``FootprintInstance.orientation`` setter rebuilds the footprint's
items from the kinds it rotates and drops the rest, the 3D model included.
``ipc.rotate_footprint`` now rotates through
``footprint_items.set_orientation_keeping_items`` and reads the part back after
every rotation / layer change, failing the result when an item went missing.

No KiCad here: a fake board stores what ``update_items`` is given, the way
KiCad takes a footprint's children from the update.
"""
from __future__ import annotations

import copy

import pytest

pytest.importorskip("kipy")

from kipy.board_types import (
    Barcode,
    BoardLayer,
    BoardSegment,
    BoardText,
    BoardTextBox,
    Footprint3DModel,
    FootprintInstance,
    Pad,
)
from kipy.geometry import Angle, Vector2
from silkroute.core import footprint_items

from kicad_mcp import ipc

MODEL = "${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0402_1005Metric.step"


def _footprint(ref: str = "R7", *, barcode: bool = False) -> FootprintInstance:
    fp = FootprintInstance()
    fp.reference_field.text.value = ref
    fp.position = Vector2.from_xy_mm(50.0, 40.0)
    fp.layer = BoardLayer.BL_F_Cu
    for dx in (-0.48, 0.48):
        pad = Pad()
        pad.position = Vector2.from_xy_mm(50.0 + dx, 40.0)
        fp.definition.add_item(pad)
    seg = BoardSegment()
    seg.start = Vector2.from_xy_mm(49.0, 39.5)
    seg.end = Vector2.from_xy_mm(51.0, 39.5)
    fp.definition.add_item(seg)
    text = BoardText()
    text.position = Vector2.from_xy_mm(50.0, 41.0)
    fp.definition.add_item(text)
    box = BoardTextBox()
    box.top_left = Vector2.from_xy_mm(49.0, 42.0)
    box.bottom_right = Vector2.from_xy_mm(51.0, 43.0)
    fp.definition.add_item(box)
    model = Footprint3DModel()
    model.filename = MODEL
    fp.definition.add_item(model)
    if barcode:
        code = Barcode()
        code.position = Vector2.from_xy_mm(52.0, 40.0)
        fp.definition.add_item(code)
    return fp


class _Board:
    """Holds footprint protos; ``update_items`` stores what it is sent."""

    def __init__(self, *fps, drop_on_update: str | None = None):
        self._protos = {fp.reference_field.text.value: copy.deepcopy(fp.proto)
                        for fp in fps}
        self._drop = drop_on_update

    def get_footprints(self):
        return [FootprintInstance(p) for p in self._protos.values()]

    def update_items(self, fp):
        sent = FootprintInstance(fp.proto)
        if self._drop:  # a regression: KiCad (or a setter) loses one kind
            sent.definition.items = [i for i in sent.definition.items
                                     if type(i).__name__ != self._drop]
        self._protos[sent.reference_field.text.value] = copy.deepcopy(sent.proto)
        return [sent]

    def begin_commit(self):
        return object()

    def push_commit(self, commit, label):
        pass

    def drop_commit(self, commit):
        pass

    def footprint(self, ref):
        return FootprintInstance(self._protos[ref])


@pytest.fixture
def board(monkeypatch):
    def install(b):
        monkeypatch.setattr(ipc, "_get_board_for_mutation", lambda batched: (b, None))
        monkeypatch.setattr(ipc, "KiCadCli", lambda: None)
        return b
    return install


def _pads_mm(fp):
    return sorted((round(p.position.x / 1e6, 6), round(p.position.y / 1e6, 6))
                  for p in fp.definition.pads)


def test_kipy_093_setter_drops_the_model():
    """The bug itself, on the pinned kipy: if this starts failing, kipy keeps
    items on its own and ``set_orientation_keeping_items`` can go."""
    fp = _footprint()
    fp.orientation = Angle.from_degrees(90)
    assert footprint_items.item_census(fp).get("Footprint3DModel", 0) == 0


def test_rotate_keeps_the_model_and_text_box(board):
    b = board(_Board(_footprint()))
    before = footprint_items.item_census(b.footprint("R7"))
    res = ipc.rotate_footprint("R7", 90.0, run_drc=False)
    assert res["ok"], res.get("reason")
    after = b.footprint("R7")
    assert footprint_items.item_census(after) == before
    assert footprint_items.model_files(after) == [MODEL]
    assert res["footprint_items"]["ok"] is True
    assert res["footprint_items"]["lost"] == {}
    assert res["footprint_items"]["models_after"] == [MODEL]
    assert "unrotated_items" not in res
    assert abs(res["after"]["rotation_deg"] - 90.0) < 1e-9
    # the pads turned about the footprint origin
    assert _pads_mm(after) == [(50.0, 39.52), (50.0, 40.48)]
    # so did the text box (kipy main's rotation, which 0.9.3 does not have)
    box = next(i for i in after.definition.items if isinstance(i, BoardTextBox))
    assert (round(box.top_left.x / 1e6, 6), round(box.top_left.y / 1e6, 6)) == (52.0, 41.0)


def test_rotate_round_trip_returns_the_part(board):
    b = board(_Board(_footprint()))
    pads0 = _pads_mm(b.footprint("R7"))
    for turn in (90.0, -90.0):
        res = ipc.rotate_footprint("R7", turn, run_drc=False)
        assert res["ok"], res.get("reason")
    fp = b.footprint("R7")
    assert _pads_mm(fp) == pads0
    assert footprint_items.model_files(fp) == [MODEL]
    assert abs(float(fp.orientation.degrees)) < 1e-9


def test_helper_matches_kipy_for_the_kinds_kipy_rotates():
    """Pads, shapes and texts end where kipy 0.9.3's own setter puts them."""
    ours, theirs = _footprint(), _footprint()
    footprint_items.set_orientation_keeping_items(ours, Angle.from_degrees(37.0))
    theirs.orientation = Angle.from_degrees(37.0)
    kinds = ("Pad", "BoardSegment", "BoardShape", "BoardText")

    def known(fp):
        return [i.proto.SerializeToString(deterministic=True)
                for i in fp.definition.items if type(i).__name__ in kinds]

    assert known(ours) == known(theirs)
    assert ours.proto.orientation == theirs.proto.orientation
    assert ours.reference_field.proto == theirs.reference_field.proto


def test_an_unrotatable_child_is_kept_and_named(board):
    board(_Board(_footprint(barcode=True)))
    res = ipc.rotate_footprint("R7", 90.0, run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["unrotated_items"] == ["Barcode"]
    assert any("Barcode" in w for w in res["warnings"])
    assert res["footprint_items"]["after"]["Barcode"] == 1


def test_rotate_fails_loudly_when_the_model_comes_back_missing(board):
    board(_Board(_footprint(), drop_on_update="Footprint3DModel"))
    res = ipc.rotate_footprint("R7", 90.0, run_drc=False)
    assert res["ok"] is False
    assert res["footprint_items"]["lost"] == {
        "Footprint3DModel": {"before": 1, "after": 0}}
    assert res["footprint_items"]["models_missing"] == [MODEL]
    assert "committed" in res["reason"]


def test_set_layer_reads_back(board):
    board(_Board(_footprint()))
    res = ipc.set_footprint_layer("R7", "B.Cu", run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["footprint_items"]["ok"] is True
    assert res["footprint_items"]["models_after"] == [MODEL]


def test_flip_fails_loudly_when_an_item_comes_back_missing(board):
    board(_Board(_footprint(), drop_on_update="BoardTextBox"))
    res = ipc.flip_footprint("R7", run_drc=False)
    assert res["ok"] is False
    assert res["footprint_items"]["lost"] == {
        "BoardTextBox": {"before": 1, "after": 0}}
