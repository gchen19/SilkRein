"""A footprint on the back of the board, in the frame the board file stores (SR-3506).

KiCad does not mirror a ``B.Cu`` footprint when it reads one: a pad sits at
``footprint_at + R(-rot)·(x, y)`` on either side (SR-3459, measured against
``kicad-cli pcb drc`` and the Gerber pad attributes). What puts a part on the
back is KiCad's *flip*, and the flip rewrites the footprint's own children —
every footprint-local ``y`` negated, every angle negated, side layers swapped,
text marked ``mirror``. So a library footprint, which is drawn as seen from
the front, has to be stored that way for a back-side part or its land pattern
is the mirror image of the package: pads 1, 2, 3 … run clockwise where the
part's pins run counter-clockwise, and a chiral package cannot be soldered on
with its pins on their nets.

The convention, fixed here and nowhere else:

* a back-side part's ``rotation_deg`` is the angle the board file stores for
  it — what KiCad's properties dialog shows;
* its footprint-local geometry is the front-side footprint with ``y`` negated.

That is exactly what KiCad's default (left-right) flip makes of the front-side
footprint at rotation ``180 - rotation_deg``.

Two entry points keep the file and the in-memory model in step:

* :func:`back_entry` — a catalog entry with its geometry in the stored frame,
  which ``footprint_registry.catalog_entry(part)`` returns for a back-side
  part, so every consumer that asks for a part's pads gets the pads the
  emitter writes;
* :func:`flip_node` — the same transform on a parsed footprint child, for the
  emitters that copy a library's own graphics.
"""
from __future__ import annotations

from silkroute.core import sexpr
from silkroute.parts.authoring.pcb import board_frame as _board_frame
from silkroute.parts.authoring.pcb import text_angle as _text_angle

__all__ = [
    "back_entry",
    "flip_node",
    "is_back",
    "mirror_bbox",
    "mirror_point",
    "mirror_points",
    "mirror_rects",
    "swap_side_layer",
]


def is_back(part) -> bool:
    """Is ``part`` mounted on the back (``layer`` is a ``B.*`` layer)?"""
    return str(getattr(part, "layer", "") or "").startswith("B.")


def mirror_point(pt: tuple[float, float]) -> tuple[float, float]:
    """A footprint-local point of the front-side footprint, as stored on the back."""
    x, y = pt
    return (x, -y if y else 0.0)


def mirror_points(pts) -> list[tuple[float, float]]:
    return [mirror_point(p) for p in pts]


def mirror_bbox(bbox):
    """A footprint-local ``(x0, y0, x1, y1)`` box, as stored on the back."""
    x0, y0, x1, y1 = bbox
    return (x0, -y1 if y1 else 0.0, x1, -y0 if y0 else 0.0)


def mirror_rects(rects) -> list:
    return [mirror_bbox(r) for r in rects]


# --- catalog entries -------------------------------------------------------

# Entry keys holding footprint-local geometry. Everything else (``attr``,
# ``namespace``, ``pad_meta``, ``pad_shapes``, ``model`` …) has no side. The two
# source-text keys stay as the library wrote them: an emitter parses them and
# applies :func:`flip_node`, and a reader that parses them mirrors what it reads.
_BBOX_KEYS = ("body_bbox", "courtyard_bbox")


class BackEntry(dict):
    """A catalog entry in the back-side stored frame (:func:`back_entry`)."""


_BACK_CACHE: dict[int, tuple[dict, tuple, BackEntry]] = {}


def _stamp(entry: dict) -> tuple:
    return tuple((k, id(v)) for k, v in entry.items())


def back_entry(entry: dict) -> dict:
    """``entry`` with its geometry as the board file stores it for a back-side
    part: pad centres, pad drill offsets, custom-pad primitives and drawn boxes
    with ``y`` negated, off-axis pad angles negated. Pad sizes are unchanged
    (a 90° pad is still a 90° pad).

    Cached per entry object and rebuilt when a value is replaced, so a
    re-registered footprint (SR-3056) is never served stale.
    """
    if isinstance(entry, BackEntry):
        return entry
    stamp = _stamp(entry)
    hit = _BACK_CACHE.get(id(entry))
    if hit is not None and hit[0] is entry and hit[1] == stamp:
        return hit[2]
    out = BackEntry(entry)
    out["pads"] = [(num, mirror_point(pos), size)
                   for (num, pos, size) in entry.get("pads", ())]
    for key in _BBOX_KEYS:
        if entry.get(key) is not None:
            out[key] = mirror_bbox(entry[key])
    if entry.get("pad_angles"):
        out["pad_angles"] = {num: (-float(a)) % 360.0
                             for num, a in entry["pad_angles"].items()}
    if entry.get("pad_shape_offsets"):
        # SR-3531: a drill offset is footprint-local like the centre it moves.
        out["pad_shape_offsets"] = {
            num: [(*mirror_point((x, y)), w, h, *mirror_point((dx, dy)))
                  for (x, y, w, h, dx, dy) in rows]
            for num, rows in entry["pad_shape_offsets"].items()}
    if entry.get("pad_primitives"):
        # #183: a custom pad's shape is pad-local; KiCad's flip mirrors it too.
        from silkroute.parts.authoring.pcb.custom_pad import flip_rows
        out["pad_primitives"] = flip_rows(entry["pad_primitives"])
    _BACK_CACHE[id(entry)] = (entry, stamp, out)
    return out


# --- parsed footprint children --------------------------------------------

_SIDE_LAYER_PAIRS = (
    ("F.Cu", "B.Cu"), ("F.Mask", "B.Mask"), ("F.Paste", "B.Paste"),
    ("F.SilkS", "B.SilkS"), ("F.CrtYd", "B.CrtYd"), ("F.Fab", "B.Fab"),
    ("F.Adhes", "B.Adhes"),
)
_FLIPPED_LAYER = {f: b for f, b in _SIDE_LAYER_PAIRS}
_FLIPPED_LAYER.update({b: f for f, b in _SIDE_LAYER_PAIRS})

# Nodes carrying text: on a back layer KiCad wants ``(justify mirror)`` (else
# DRC raises ``nonmirrored_text_on_back_layer``), and the flip leaves the
# text's angle ``a`` at ``180 - a`` (:func:`_flip_text_angle`).
_TEXT_TAGS = _text_angle.TEXT_TAGS

# A text box is text too, but it has corners where the others have an ``(at …)``
# and its angle is a node of its own: :func:`_flip_text_box_angle` (SR-3527).
_TEXT_BOX_TAG = "fp_text_box"

# Children that are one footprint-local point.
_POINT_TAGS = {"start", "end", "mid", "center", "xy"}

# Footprint children a board file stores in BOARD coordinates, not footprint-
# local ones (measured: KiCad's flip mirrors them about the footprint's board
# x). Only their layers are moved here; :func:`.board_frame.place_node` puts
# them at the part's pose, mirror included (SR-3511).
_BOARD_FRAME_TAGS = _board_frame.BOARD_FRAME_TAGS

# A chamfered-rectangle pad names its cut corners; a top-bottom mirror swaps them.
_CHAMFER_SWAP = {"top_left": "bottom_left", "bottom_left": "top_left",
                 "top_right": "bottom_right", "bottom_right": "top_right"}


def swap_side_layer(name: str) -> str:
    """``F.<x>`` ↔ ``B.<x>`` for the side-paired layers; anything else as is
    (``*.Cu`` / ``*.Mask`` on a through-hole pad span both sides already)."""
    return _FLIPPED_LAYER.get(name, name)


def _atom(a) -> str:
    s = sexpr._sym(a)
    return s if s is not None else (a if isinstance(a, str) else "")


def _neg(v):
    """``-v`` keeping the atom's type, and never ``-0``."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return v
    return type(v)(0) if v == 0 else -v


def _flip_layer_atoms(node: list) -> None:
    for i, atom in enumerate(node[1:], start=1):
        if isinstance(atom, str) and atom in _FLIPPED_LAYER:
            node[i] = _FLIPPED_LAYER[atom]


def _node_is_back(node: list) -> bool:
    layer = sexpr.first(node, "layer")
    return (layer is not None and len(layer) >= 2
            and isinstance(layer[1], str) and layer[1].startswith("B."))


def _set_mirror_justify(node: list, sym) -> None:
    """Toggle ``mirror`` on a text node's ``(effects (justify …))`` so that it
    is set exactly when the text is on a back layer."""
    effects = sexpr.first(node, "effects")
    if effects is None:
        return
    justify = sexpr.first(effects, "justify")
    want = _node_is_back(node)
    if justify is None:
        if want:
            effects.append([sym("justify"), sym("mirror")])
        return
    has = any(_atom(a) == "mirror" for a in justify[1:])
    if want and not has:
        justify.append(sym("mirror"))
    elif has and not want:
        justify[:] = [a for a in justify if _atom(a) != "mirror"]
        if len(justify) == 1:
            effects.remove(justify)


def _flip_angle(at: list) -> None:
    """Negate the angle of a pad's ``(at x y angle)`` node."""
    if len(at) < 4 or isinstance(at[3], bool) or not isinstance(at[3], (int, float)):
        return
    ang = (-float(at[3])) % 360.0
    if not ang:
        del at[3]
    else:
        at[3] = int(ang) if isinstance(at[3], int) and ang == int(ang) else ang


def _flip_text_angle(at: list) -> None:
    """Give a flipped text's ``(at x y angle)`` the angle KiCad's flip leaves it
    at in the footprint's own frame: ``180 - a`` (SR-3556, measured — a pad's is
    ``-a``). The emitter adds the footprint's rotation and applies the upright
    fold (:func:`.text_angle.store_text_angle`); neither can be done here,
    because the fold depends on the sum."""
    if len(at) < 3:
        return
    _text_angle.set_text_angle(at, 180.0 - _text_angle.text_angle(at))


def _flip_text_box_angle(node: list, sym) -> None:
    """Give a flipped ``fp_text_box`` the angle KiCad's flip stores (SR-3527).

    A text box's ``(angle a)`` is relative to the footprint (unlike a pad's),
    and KiCad's flip leaves it at ``180 - a``: a library box with no angle is
    stored with ``(angle 180)`` on the back. With the corners mirrored and the
    angle left alone, the text reads turned by half a turn. A new node goes
    where KiCad writes it (before ``layer``); an angle of 0 is left out."""
    old = sexpr.first(node, "angle")
    had = old[1] if old is not None and len(old) >= 2 else 0
    if isinstance(had, bool) or not isinstance(had, (int, float)):
        return
    ang = (180.0 - float(had)) % 360.0
    if not ang:
        node.remove(old)
        return
    value = int(ang) if isinstance(had, int) and ang == int(ang) else ang
    if old is not None:
        old[1:] = [value]
        return
    before = next((i for i, c in enumerate(node) if isinstance(c, list)
                   and sexpr.tag_of(c) == "layer"), len(node))
    node.insert(before, [sym("angle"), value])


def flip_node(node, sym=None) -> None:
    """Move one parsed footprint child to the other side of the board, in place:
    KiCad's flip, in the footprint's own frame.

    * every footprint-local point (``at``, ``start``, ``end``, ``mid``,
      ``center``, ``xy``) has ``y`` negated — pads, graphics, text anchors, a
      custom pad's primitives (not a ``zone`` or a ``point``, which the board
      stores in board coordinates: :mod:`.board_frame`);
    * a pad's angle is negated and a text's angle ``a`` becomes ``180 - a``
      (both are then the library's footprint-relative ones; the emitter adds
      the footprint rotation after, and for text the upright fold —
      :func:`.text_angle.store_text_angle`, SR-3556);
    * a text box's angle ``a`` becomes ``180 - a`` (SR-3527);
    * a drill ``offset`` and a trapezoid ``rect_delta`` follow the mirror, and
      a chamfered pad's named corners swap top for bottom;
    * side-paired layers swap, and text on a back layer gets ``justify mirror``.

    ``sym`` builds a symbol atom for a node this adds (``sexpdata.Symbol``).
    """
    if not isinstance(node, list):
        return
    if sym is None:
        import sexpdata
        sym = sexpdata.Symbol
    _flip(node, sym, in_pad=False)


def _flip_leaf(node: list, tag: str | None, sym, in_pad: bool) -> bool:
    """Apply the rule for a child that is handled whole; ``False`` when ``node``
    is a container to walk instead."""
    if tag in ("layer", "layers"):
        _flip_layer_atoms(node)
    elif tag == "model":
        pass                            # KiCad places the 3-D model by side itself
    elif tag in _BOARD_FRAME_TAGS:
        for child in node:
            if isinstance(child, list) and sexpr.tag_of(child) in ("layer", "layers"):
                _flip_layer_atoms(child)
    elif (tag in _POINT_TAGS or tag == "at"
          or (in_pad and tag in ("offset", "rect_delta"))) and len(node) >= 3:
        node[2] = _neg(node[2])
    elif tag == "chamfer" and in_pad:
        node[1:] = [sym(_CHAMFER_SWAP[_atom(a)]) if _atom(a) in _CHAMFER_SWAP else a
                    for a in node[1:]]
    else:
        return False
    return True


def _flip(node: list, sym, *, in_pad: bool) -> None:
    tag = sexpr.tag_of(node)
    if _flip_leaf(node, tag, sym, in_pad):
        return
    is_pad = tag == "pad"
    for child in node:
        if isinstance(child, list):
            _flip(child, sym, in_pad=in_pad or is_pad)
    if is_pad or tag in _TEXT_TAGS:
        at = sexpr.first(node, "at")
        if at is not None:
            (_flip_angle if is_pad else _flip_text_angle)(at)
    if tag == _TEXT_BOX_TAG:
        _flip_text_box_angle(node, sym)
    if tag in _TEXT_TAGS or tag == _TEXT_BOX_TAG:
        _set_mirror_justify(node, sym)
