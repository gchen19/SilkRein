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
