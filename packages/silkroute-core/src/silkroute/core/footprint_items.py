"""Footprint child items across an IPC edit: rotate without dropping, census (#421).

kicad-python 0.9.3's ``FootprintInstance.orientation`` setter rotates the
footprint's children on the client and then rebuilds ``definition.items`` from
the five kinds it rotates (fields, pads, texts, zones, shapes). Every other
item is dropped, ``Footprint3DModel`` included, so a rotation pushed with
``board.update_items`` deletes the part's 3D model. kicad-python's main branch
(not released as of 0.9.3) keeps every item.

:func:`set_orientation_keeping_items` does what that fix does on 0.9.3: the
same rotation for the kinds 0.9.3 rotates, a text box rotated as main does,
and every other item kept as it is. It can go once a kicad-python newer than
0.9.3 is pinned. :func:`item_census` / :func:`items_lost` are the read-back
check that makes a future loss loud, whichever setter did it.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

# Kinds whose geometry is relative to the footprint (a 3D model's offset and
# rotation are), so keeping them unchanged is the right rotation.
_FOOTPRINT_RELATIVE = frozenset({"Footprint3DModel"})


def set_orientation_keeping_items(fp: Any, orientation: Any) -> list[str]:
    """Set ``fp``'s orientation and rotate its children about its position.

    The rotation of fields, pads, texts, zones and shapes is kipy 0.9.3's own
    (so the result is byte-for-byte what its setter gives for those); a
    ``BoardTextBox`` is rotated as kicad-python main does. Every other child
    is kept where it is, in its original order.

    Returns the type names of children kept unrotated that are *not*
    footprint-relative (a dimension, a barcode, …): they stay where they were
    on the board while the part turns, and the caller reports them.
    """
    from kipy.board_types import (
        BoardPolygon,
        BoardRectangle,
        BoardShape,
        BoardText,
        BoardTextBox,
        Field,
        Pad,
        Zone,
        to_concrete_board_shape,
    )

    orientation.normalize180()
    delta = orientation - fp.orientation
    centre = fp.position
    fp.proto.orientation.CopyFrom(orientation.proto)

    for field in (fp.reference_field, fp.value_field,
                  fp.datasheet_field, fp.description_field):
        field.text.position = field.text.position.rotate(delta, centre)
        field.text.attributes.angle += delta.degrees

    kept: list[Any] = []
    unrotated: list[str] = []
    for child in fp.definition.items:
        item = child
        if isinstance(item, Field):
            item.text.position = item.text.position.rotate(delta, centre)
            item.text.attributes.angle += delta.degrees
        elif isinstance(item, Pad):
            item.position = item.position.rotate(delta, centre)
            item.padstack.angle += delta
        elif isinstance(item, BoardText):
            item.position = item.position.rotate(delta, centre)
            item.attributes.angle += delta.degrees
        elif isinstance(item, BoardTextBox):
            item.top_left = item.top_left.rotate(delta, centre)
            item.bottom_right = item.bottom_right.rotate(delta, centre)
            item.attributes.angle += delta.degrees
        elif isinstance(item, Zone):
            item.rotate(delta, centre)
        elif isinstance(item, BoardShape):
            shape = to_concrete_board_shape(item)
            if shape is not None:
                if (isinstance(shape, BoardRectangle)
                        and delta.normalize().degrees % 90 != 0):
                    shape = BoardPolygon.from_rectangle(shape)
                shape.rotate(delta, centre)
                item = shape
        elif type(item).__name__ not in _FOOTPRINT_RELATIVE:
            unrotated.append(type(item).__name__)
        kept.append(item)

    fp.definition.items = kept
    return unrotated


def item_census(fp: Any) -> dict[str, int]:
    """Count ``fp``'s definition items by kind (``{"Pad": 2, ...}``), sorted."""
    counts = Counter(type(item).__name__ for item in fp.definition.items)
    return dict(sorted(counts.items()))


def model_files(fp: Any) -> list[str]:
    """The filenames of ``fp``'s 3D models, in order."""
    return [str(m.filename) for m in fp.definition.models]


def items_lost(before: dict[str, int], after: dict[str, int]) -> dict[str, dict]:
    """The kinds with fewer items after than before: ``{kind: {before, after}}``."""
    return {kind: {"before": n, "after": after.get(kind, 0)}
            for kind, n in before.items() if after.get(kind, 0) < n}


def snapshot(fp: Any) -> dict:
    """What :func:`read_back` compares: the item census and the model files.
    Take it before the edit; the edit mutates ``fp`` in place."""
    return {"census": item_census(fp), "models": model_files(fp)}


def read_back(before: dict, after_fp: Any) -> dict:
    """Compare a footprint's children (``before`` from :func:`snapshot`) with
    the footprint as KiCad returns it after the edit.

    ``{"ok", "before", "after", "lost", "models_before", "models_after",
    "models_missing"}``; ``ok`` is false when any kind lost an item or a
    model filename went missing. ``after_fp=None`` (the part could not be
    read back) is not ok.
    """
    census, models_before = before["census"], before["models"]
    if after_fp is None:
        return {"ok": False, "before": census, "after": None, "lost": None,
                "models_before": models_before, "models_after": None,
                "models_missing": None}
    after = item_census(after_fp)
    models_after = model_files(after_fp)
    lost = items_lost(census, after)
    missing_models = [m for m in models_before if m not in models_after]
    return {"ok": not lost and not missing_models, "before": census,
            "after": after, "lost": lost, "models_before": models_before,
            "models_after": models_after, "models_missing": missing_models}


# --- the side a footprint is on, read back after a flip (#424) ---------------
#
# Setting a footprint's ``layer`` field over IPC (kipy's setter, pushed with
# ``update_items``) moves nothing else: KiCad stores a part that says ``B.Cu``
# with its pads on F.Cu/F.Mask/F.Paste and its silk, courtyard and fab art on the
# front. Only KiCad's own flip (``Board.flip_items``) moves the children.
# :func:`side_check` is the read-back that tells the two apart.

_SIDES = {"F": "B", "B": "F"}


def _side_layer(name: str) -> tuple[str, str] | None:
    """``("F", "Mask")`` for ``"BL_F_Mask"``; ``None`` for a layer with no
    side (inner copper, Edge.Cuts, User.*)."""
    parts = name.split("_", 2)
    if len(parts) == 3 and parts[0] == "BL" and parts[1] in _SIDES:
        return parts[1], parts[2]
    return None


def _layer_names(layers) -> list[str]:
    from kipy.board_types import BoardLayer
    names = {value: name for name, value in BoardLayer.items()}
    return [names.get(int(layer), str(layer)) for layer in layers]


def stranded_layers(names: list[str], side: str) -> list[str]:
    """The layers in ``names`` on the side opposite ``side`` whose mirror is
    not also there: a through-hole pad's F.Cu + B.Cu is two-sided and fine, an
    SMD pad's F.Paste on a ``B`` part is stranded."""
    have = set(names)
    out = []
    for name in names:
        parsed = _side_layer(name)
        if parsed is None or parsed[0] == side:
            continue
        mirror = f"BL_{side}_{parsed[1]}"
        if mirror not in have:
            out.append(name)
    return out


def _children_with_layers(fp: Any):
    """``(label, kind, layer names)`` for every child of ``fp`` that sits on
    a layer: the four standard fields, then each definition item."""
    from kipy.board_types import Pad, Zone
    for attr in ("reference_field", "value_field", "datasheet_field",
                 "description_field"):
        field = getattr(fp, attr, None)
        if field is not None:
            yield attr, "Field", _layer_names([field.layer])
    for index, item in enumerate(fp.definition.items):
        kind = type(item).__name__
        if isinstance(item, Pad):
            yield f"Pad {item.number or index}", kind, _layer_names(item.padstack.layers)
        elif isinstance(item, Zone):
            yield f"{kind}[{index}]", kind, _layer_names(item.layers)
        elif hasattr(item, "layer"):
            yield f"{kind}[{index}]", kind, _layer_names([item.layer])


def pad_positions(fp: Any) -> list[tuple[str, int, int]]:
    """``(pad id, x_nm, y_nm)`` in board coordinates, in definition order."""
    return [(str(p.id.value), int(p.position.x), int(p.position.y))
            for p in fp.definition.pads]


def side_check(fp_after: Any, side: str, *, centre: tuple[int, int] | None = None,
               pads_before: list[tuple[str, int, int]] | None = None,
               tol_nm: int = 2) -> dict:
    """Is ``fp_after`` wholly on ``side`` (``"F"`` or ``"B"``)?

    ``{"ok", "side", "footprint_layer", "checked", "stranded", "smd_pads_off_copper",
    "pads_not_mirrored"}``. ``stranded`` lists every child that still has a
    one-sided layer on the other side (an SMD pad's copper, mask or paste; a
    silk, courtyard or fab line; a field); ``smd_pads_off_copper`` the SMD pads
    without ``side``'s copper. Given ``pads_before`` (:func:`pad_positions`
    before the flip) and the footprint ``centre``, every pad must also have been
    mirrored left-right about it (KiCad's default flip, ``BFD_LEFT_RIGHT``):
    ``x' = 2 cx - x``, ``y' = y``. ``fp_after=None`` is not ok.
    """
    from kipy.board_types import PadType
    out: dict[str, Any] = {"ok": False, "side": side, "footprint_layer": None,
                           "checked": 0, "stranded": [], "smd_pads_off_copper": [],
                           "pads_not_mirrored": []}
    if fp_after is None:
        out["reason"] = "the footprint could not be read back"
        return out
    fp_layer = _layer_names([fp_after.layer])[0]
    out["footprint_layer"] = fp_layer
    for label, _kind, names in _children_with_layers(fp_after):
        out["checked"] += 1
        bad = stranded_layers(names, side)
        if bad:
            out["stranded"].append({"item": label, "layers": names, "stranded": bad})
    copper = f"BL_{side}_Cu"
    for index, pad in enumerate(fp_after.definition.pads):
        if pad.pad_type == PadType.PT_SMD and copper not in _layer_names(pad.padstack.layers):
            out["smd_pads_off_copper"].append(pad.number or str(index))
    if pads_before is not None and centre is not None:
        out["pads_not_mirrored"] = _unmirrored(
            pads_before, pad_positions(fp_after), centre, tol_nm)
    out["ok"] = (fp_layer == copper and not out["stranded"]
                 and not out["smd_pads_off_copper"] and not out["pads_not_mirrored"])
    return out


def _unmirrored(before, after, centre, tol_nm) -> list[dict]:
    """Pads whose position after is not ``before`` mirrored about ``centre``.
    Matched by pad id when every id is set and unique, else by order."""
    ids = [b[0] for b in before]
    if all(ids) and len(set(ids)) == len(ids):
        now = {a[0]: a for a in after}
        pairs = [(b, now.get(b[0])) for b in before]
    else:
        pairs = list(zip(before, after + [None] * (len(before) - len(after)), strict=False))
    cx = centre[0]
    bad = []
    for b, a in pairs:
        want = (2 * cx - b[1], b[2])
        if a is None or abs(a[1] - want[0]) > tol_nm or abs(a[2] - want[1]) > tol_nm:
            bad.append({"pad": b[0], "before_nm": [b[1], b[2]],
                        "expected_nm": list(want),
                        "after_nm": None if a is None else [a[1], a[2]]})
    return bad
