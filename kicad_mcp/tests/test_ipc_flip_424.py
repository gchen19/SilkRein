"""#424: ``flip_footprint`` / ``set_footprint_layer`` flip the whole part, or refuse.

The old code set the footprint's ``layer`` field and pushed it with
``update_items``. KiCad 10.0.0 stores that as given: the footprint says B.Cu,
its pads stay on F.Cu/F.Mask/F.Paste, its art on F.SilkS/F.CrtYd/F.Fab, and
the result said ``ok: true``. Now the flip is KiCad's own (``Board.flip_items``,
KiCad 10.0.6+), an older KiCad is refused before anything is committed, and the
part is read back side by side.

No KiCad here: a fake board does what KiCad's ``FlipItems`` handler does
(mirror left-right about the footprint position, swap every side layer), or,
for the regression, only what the old layer-field write did.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

pytest.importorskip("kipy")

from kipy.board_types import (
    BoardLayer,
    BoardSegment,
    BoardShape,
    Footprint3DModel,
    FootprintInstance,
    Pad,
    PadType,
    to_concrete_board_shape,
)
from kipy.errors import ApiError
from kipy.geometry import Vector2
from kipy.proto.common import ApiStatusCode
from silkroute.core import footprint_flip, footprint_items

from kicad_mcp import ipc

MODEL = "${KICAD10_3DMODEL_DIR}/Capacitor_SMD.3dshapes/C_0603_1608Metric.step"
L = BoardLayer


def _footprint(ref: str = "C19", *, tht: bool = False) -> FootprintInstance:
    """A 0603 like solar_charger's C19, on the front."""
    fp = FootprintInstance()
    fp.proto.id.value = f"fp-{ref}"
    fp.reference_field.text.value = ref
    fp.reference_field.layer = L.BL_F_SilkS
    fp.value_field.layer = L.BL_F_Fab
    fp.datasheet_field.layer = L.BL_F_Fab
    fp.description_field.layer = L.BL_F_Fab
    fp.position = Vector2.from_xy_mm(50.0, 40.0)
    fp.layer = L.BL_F_Cu
    for n, dx in (("1", -0.775), ("2", 0.775)):
        pad = Pad()
        pad.proto.id.value = f"pad-{ref}-{n}"
        pad.number = n
        pad.position = Vector2.from_xy_mm(50.0 + dx, 40.1)
        if tht:
            pad.pad_type = PadType.PT_PTH
            pad.padstack.layers = [L.BL_F_Cu, L.BL_B_Cu, L.BL_F_Mask, L.BL_B_Mask]
        else:
            pad.pad_type = PadType.PT_SMD
            pad.padstack.layers = [L.BL_F_Cu, L.BL_F_Mask, L.BL_F_Paste]
        fp.definition.add_item(pad)
    for layer, y in ((L.BL_F_SilkS, 39.3), (L.BL_F_CrtYd, 39.0), (L.BL_F_Fab, 39.6)):
        seg = BoardSegment()
        seg.layer = layer
        seg.start = Vector2.from_xy_mm(49.0, y)
        seg.end = Vector2.from_xy_mm(51.5, y)
        fp.definition.add_item(seg)
    model = Footprint3DModel()
    model.filename = MODEL
    fp.definition.add_item(model)
    return fp


_FRONT = {name: value for name, value in L.items() if name.startswith("BL_F_")}
_SWAP = {**{v: L.Value("BL_B_" + n[5:]) for n, v in _FRONT.items()},
         **{L.Value("BL_B_" + n[5:]): v for n, v in _FRONT.items()}}


def _swap(layer: int) -> int:
    return _SWAP.get(int(layer), int(layer))


def _mirror(v: Vector2, cx: int) -> Vector2:
    return Vector2.from_xy(2 * cx - v.x, v.y)


def _kicad_flip(fp: FootprintInstance) -> None:
    """What KiCad's ``FlipItems`` does to a footprint (BFD_LEFT_RIGHT)."""
    cx = fp.position.x
    fp.layer = _swap(fp.layer)
    for field in (fp.reference_field, fp.value_field, fp.datasheet_field,
                  fp.description_field):
        field.layer = _swap(field.layer)
    items = []
    for item in fp.definition.items:
        if isinstance(item, Pad):
            item.position = _mirror(item.position, cx)
            item.padstack.layers = [_swap(x) for x in item.padstack.layers]
        elif isinstance(item, BoardShape):
            shape = to_concrete_board_shape(item)
            shape.layer = _swap(shape.layer)
            if isinstance(shape, BoardSegment):
                shape.start, shape.end = _mirror(shape.start, cx), _mirror(shape.end, cx)
            items.append(shape)
            continue
        items.append(item)
    fp.definition.items = items


class _Board:
    """Holds footprint protos and records every call that would commit."""

    def __init__(self, *fps, version=((10, 0, 6), "10.0.6")):
        self._protos = {fp.reference_field.text.value: copy.deepcopy(fp.proto)
                        for fp in fps}
        self.version = version
        self.calls: list[str] = []

    def get_footprints(self):
        return [FootprintInstance(p) for p in self._protos.values()]

    def footprint(self, ref):
        return FootprintInstance(self._protos[ref])

    def update_items(self, fp):
        self.calls.append("update_items")
        self._protos[fp.reference_field.text.value] = copy.deepcopy(fp.proto)
        return [fp]

    def begin_commit(self):
        self.calls.append("begin_commit")
        return object()

    def push_commit(self, commit, label):
        self.calls.append("push_commit")

    def drop_commit(self, commit):
        self.calls.append("drop_commit")


class _FlipBoard(_Board):
    """A KiCad with ``FlipItems``. ``mode``: ``"kicad"`` flips as KiCad does;
    ``"layer_only"`` only changes the footprint's layer field (the #424 bug);
    ``"unhandled"`` answers as a KiCad without the handler."""

    def __init__(self, *fps, mode="kicad", **kw):
        super().__init__(*fps, **kw)
        self.mode = mode

    def flip_items(self, items, direction=None):
        self.calls.append("flip_items")
        if self.mode == "unhandled":
            msg = "KiCad returned error: no handler"
            raise ApiError(msg, code=ApiStatusCode.AS_UNHANDLED)
        items = items if isinstance(items, list) else [items]
        out = []
        for fp in items:
            stored = FootprintInstance(self._protos[fp.reference_field.text.value])
            if self.mode == "layer_only":
                stored.layer = _swap(stored.layer)
            else:
                _kicad_flip(stored)
            self._protos[stored.reference_field.text.value] = copy.deepcopy(stored.proto)
            fp.proto.CopyFrom(stored.proto)
            out.append(stored)
        return out


@pytest.fixture
def board(monkeypatch):
    def install(b):
        monkeypatch.setattr(ipc, "_get_board_for_mutation", lambda batched: (b, None))
        monkeypatch.setattr(ipc, "KiCadCli", lambda: None)
        monkeypatch.setattr(footprint_flip, "kicad_version", lambda _b: b.version)
        return b
    return install


def _layers(fp):
    names = {L.Name(int(fp.layer))}
    for p in fp.definition.pads:
        names.update(L.Name(int(x)) for x in p.padstack.layers)
    names.update(L.Name(int(i.layer)) for i in fp.definition.items
                 if isinstance(i, BoardShape))
    names.update(L.Name(int(f.layer)) for f in (fp.reference_field, fp.value_field))
    return names


def test_a_layer_only_flip_is_a_failure(board):
    """The bug: the footprint says B.Cu, the pads and art stay on the front.
    The old code reported this ``ok: True``."""
    board(_FlipBoard(_footprint(), mode="layer_only"))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False
    sides = res["side_check"]
    assert sides["footprint_layer"] == "BL_B_Cu"
    stranded = {s["item"] for s in sides["stranded"]}
    assert {"Pad 1", "Pad 2", "reference_field", "value_field"} <= stranded
    assert sides["smd_pads_off_copper"] == ["1", "2"]
    assert len(sides["pads_not_mirrored"]) == 2
    assert "did not reach the B side" in res["reason"]
    assert "Pad 1" in res["reason"]


def test_an_old_kicad_is_refused_before_any_commit(board):
    b = board(_FlipBoard(_footprint(), version=((10, 0, 0), "10.0.0")))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False
    assert res["refused"] == "flip_unsupported"
    assert res["committed"] is False
    assert res["needs_kicad"] == "10.0.6"
    assert "10.0.6" in res["reason"] and "10.0.0" in res["reason"]
    assert b.calls == []
    assert int(b.footprint("C19").layer) == L.BL_F_Cu


def test_a_kicad_python_without_flip_items_is_refused(board):
    b = board(_Board(_footprint()))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False and res["refused"] == "flip_unsupported"
    assert "flip_items" in res["reason"]
    assert b.calls == []


def test_an_unknown_kicad_version_is_refused(board):
    b = board(_FlipBoard(_footprint(), version=(None, "ApiError: timeout")))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False and res["refused"] == "flip_unsupported"
    assert "unknown" in res["reason"]
    assert b.calls == []


def test_no_flipitems_handler_drops_the_commit(board):
    """A KiCad that claims a new version but has no handler: the commit is
    dropped, nothing is pushed, the refusal says why."""
    b = board(_FlipBoard(_footprint(), mode="unhandled"))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False and res["refused"] == "flip_unsupported"
    assert "no handler for FlipItems" in res["reason"]
    assert "push_commit" not in b.calls and "drop_commit" in b.calls
    assert "update_items" not in b.calls


def test_a_correct_flip_passes(board):
    b = board(_FlipBoard(_footprint()))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["before"]["layer"] == "BL_F_Cu" and res["after"]["layer"] == "BL_B_Cu"
    assert res["side_check"]["ok"] is True
    assert res["side_check"]["checked"] == 4 + 2 + 3   # fields, pads, segments
    assert res["footprint_items"]["ok"] is True
    assert res["footprint_items"]["models_after"] == [MODEL]
    assert b.calls == ["begin_commit", "flip_items", "push_commit"]
    fp = b.footprint("C19")
    assert _layers(fp) == {"BL_B_Cu", "BL_B_Mask", "BL_B_Paste", "BL_B_SilkS",
                           "BL_B_CrtYd", "BL_B_Fab"}
    # and back: the part is where it started
    back = ipc.flip_footprint("C19", run_drc=False)
    assert back["ok"], back.get("reason")
    assert back["side_check"]["side"] == "F"
    assert b.footprint("C19").proto == _footprint().proto


def test_a_through_hole_pad_is_two_sided_and_fine(board):
    board(_FlipBoard(_footprint(tht=True)))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["side_check"]["stranded"] == []


def test_set_layer_to_the_other_side_flips(board):
    b = board(_FlipBoard(_footprint()))
    res = ipc.set_footprint_layer("C19", "B.Cu", run_drc=False)
    assert res["ok"], res.get("reason")
    assert res["side_check"]["ok"] is True
    assert res["footprint_items"]["ok"] is True
    assert res["footprint_items"]["models_after"] == [MODEL]
    assert "flip_items" in b.calls and "update_items" not in b.calls


def test_set_layer_layer_only_is_a_failure(board):
    board(_FlipBoard(_footprint(), mode="layer_only"))
    res = ipc.set_footprint_layer("C19", "B.Cu", run_drc=False)
    assert res["ok"] is False
    assert res["side_check"]["stranded"]


def test_set_layer_on_an_old_kicad_is_refused(board):
    b = board(_FlipBoard(_footprint(), version=((10, 0, 0), "10.0.0")))
    res = ipc.set_footprint_layer("C19", "B.Cu", run_drc=False)
    assert res["ok"] is False and res["refused"] == "flip_unsupported"
    assert b.calls == []


def test_set_layer_to_the_same_side_is_a_no_op(board):
    b = board(_FlipBoard(_footprint(), version=((10, 0, 0), "10.0.0")))
    res = ipc.set_footprint_layer("C19", "F.Cu", run_drc=False)
    assert res["ok"] is True and res["changed"] is False
    assert res["before"] == res["after"]
    assert b.calls == []


def test_set_layer_refuses_a_non_outer_copper_layer(board):
    b = board(_FlipBoard(_footprint()))
    res = ipc.set_footprint_layer("C19", "F.SilkS", run_drc=False)
    assert res["ok"] is False and "F.Cu or B.Cu" in res["reason"]
    assert b.calls == []


def test_flip_fails_loudly_when_an_item_comes_back_missing(board):
    """#421's read-back still runs after a flip."""
    class Lossy(_FlipBoard):
        def flip_items(self, items, direction=None):
            out = super().flip_items(items, direction)
            stored = self.footprint("C19")
            stored.definition.items = [i for i in stored.definition.items
                                       if not isinstance(i, Footprint3DModel)]
            self._protos["C19"] = copy.deepcopy(stored.proto)
            return out

    board(Lossy(_footprint()))
    res = ipc.flip_footprint("C19", run_drc=False)
    assert res["ok"] is False
    assert res["footprint_items"]["models_missing"] == [MODEL]
    assert res["side_check"]["ok"] is True


@pytest.fixture
def batch(monkeypatch, tmp_path: Path):
    def install(b):
        monkeypatch.setattr(ipc, "KiCadCli", lambda: None)
        monkeypatch.setattr(footprint_flip, "kicad_version", lambda _b: b.version)
        state = ipc._BatchState(board=b, commit=object(), cli=None,
                                workdir=tmp_path, label="t")
        monkeypatch.setattr(ipc, "_active_batch", state)
        return state
    return install


def test_a_batched_flip_joins_the_batch_commit(batch):
    """KiCad's FlipItems handler takes the client's open commit, so a batched
    flip stages like any other batched mutation and is read back at once."""
    b = _FlipBoard(_footprint())
    state = batch(b)
    res = ipc.flip_footprint("C19", batched=True)
    assert res["ok"], res.get("reason")
    assert res["batched"] is True and res["side_check"]["ok"] is True
    assert b.calls == ["flip_items"]
    assert [op["op"] for op in state.operations] == ["flip C19"]


def test_a_batched_flip_on_an_old_kicad_records_nothing(batch):
    b = _FlipBoard(_footprint(), version=((10, 0, 0), "10.0.0"))
    state = batch(b)
    res = ipc.flip_footprint("C19", batched=True)
    assert res["ok"] is False and res["refused"] == "flip_unsupported"
    assert b.calls == [] and state.operations == []


def test_stranded_layers_rule():
    assert footprint_items.stranded_layers(
        ["BL_F_Cu", "BL_F_Mask", "BL_F_Paste"], "B") == ["BL_F_Cu", "BL_F_Mask", "BL_F_Paste"]
    assert footprint_items.stranded_layers(
        ["BL_F_Cu", "BL_B_Cu", "BL_F_Mask", "BL_B_Mask"], "B") == []
    assert footprint_items.stranded_layers(["BL_In1_Cu", "BL_Edge_Cuts"], "B") == []
