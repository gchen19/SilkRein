"""The angle a board file stores for a footprint's text (SR-3556).

In a ``.kicad_pcb`` the angle in a footprint text's ``(at x y angle)`` is
ABSOLUTE, like a pad's (SR-1253): the library's angle plus the footprint's
rotation. Its anchor stays footprint-local. A ``property`` (Reference, Value,
any other field, shown or hidden) and an ``fp_text`` follow this rule; an
``fp_text_box`` does not — its ``(angle …)`` is relative to the footprint
(SR-3527, :func:`.back_side._flip_text_box_angle`) and is never touched here.

Measured against pcbnew 10.0.0 placing a library footprint at rotations
0 / 90 / 180 / 270 / 30 / 150 on both sides (``tests/fixtures/text_angle_3556``),
with ``a`` the library's angle and ``r`` the rotation the file stores for the
footprint:

* front: ``(a + r) mod 360``. Nothing else changes, and nothing is folded: a
  Reference on a part at 180 is stored at 180 (KiCad draws text it keeps
  upright the readable way round whatever is stored).
* back (the editor's left-right flip, which is what a back-side part is here —
  :mod:`.back_side`): ``(r - a + 180) mod 360``, and then, for text KiCad keeps
  upright (no ``(unlocked yes)``), a result of 180 or more is stored 180 less
  with its justification swapped left for right and top for bottom — the same
  drawn text. Unlocked text keeps the full angle.

:func:`.back_side.flip_node` writes the ``180 - a`` half of the back rule (the
flipped text's angle in the footprint's own frame); :func:`store_text_angle`
adds the rotation and folds.

Angles are written in [0, 360) and left out at 0, as for pads. pcbnew writes
the 0; both load as the same text.
"""
from __future__ import annotations

from silkroute.core import sexpr

__all__ = ["TEXT_TAGS", "is_kept_upright", "set_text_angle", "store_text_angle", "text_angle"]

# Footprint children whose ``(at x y angle)`` angle is absolute in a board file
# (``gr_text`` for a footprint written with one; KiCad's own are ``fp_text``).
TEXT_TAGS = frozenset({"property", "fp_text", "gr_text"})

_JUSTIFY_SWAP = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


def _atom(a) -> str:
    s = sexpr._sym(a)
    return s if s is not None else (a if isinstance(a, str) else "")


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def text_angle(at: list) -> float:
    """The angle of an ``(at x y [angle])`` node, 0 when it has none."""
    return float(at[3]) if len(at) >= 4 and _is_number(at[3]) else 0.0


def set_text_angle(at: list, angle: float) -> None:
    """Write ``angle`` into an ``(at x y [angle])`` node: in [0, 360), an
    integer when it is one, left out at 0. A trailing atom that is not a
    number (KiCad 7's ``unlocked``) stays where it is."""
    ang = round(float(angle), 6) % 360.0
    had = len(at) >= 4 and _is_number(at[3])
    if not ang:
        if had:
            del at[3]
        return
    value = int(ang) if ang == int(ang) else ang
    if had:
        at[3] = value
    else:
        at.insert(3, value)


def is_kept_upright(node: list) -> bool:
    """Does KiCad keep this text upright? Every footprint text unless it is
    ``(unlocked yes)`` (KiCad 7: ``unlocked`` inside its ``(at …)``)."""
    unlocked = sexpr.first(node, "unlocked")
    if unlocked is not None and (len(unlocked) < 2 or _atom(unlocked[1]) != "no"):
        return False
    at = sexpr.first(node, "at")
    return at is None or not any(_atom(a) == "unlocked" for a in at[3:])


def _swap_justify(node: list) -> None:
    effects = sexpr.first(node, "effects")
    justify = sexpr.first(effects, "justify") if effects is not None else None
    if justify is None:
        return                      # centred both ways: its own mirror image
    for i, atom in enumerate(justify[1:], start=1):
        swapped = _JUSTIFY_SWAP.get(_atom(atom))
        if swapped is not None:
            justify[i] = type(atom)(swapped)


def store_text_angle(node: list, brot: float, *, back: bool) -> None:
    """Turn one ``property`` / ``fp_text`` child's angle into the absolute one
    a board file stores for a part at rotation ``brot``, in place.

    ``node`` is the library's node for a front-side part, and what
    :func:`.back_side.flip_node` made of it for a back-side one. A front-side
    node at rotation 0 is not touched at all."""
    if sexpr.tag_of(node) not in TEXT_TAGS:
        return
    at = sexpr.first(node, "at")
    if at is None or len(at) < 3 or not (brot or back):
        return
    ang = round(text_angle(at) + float(brot or 0.0), 6) % 360.0
    if back and ang >= 180.0 and is_kept_upright(node):
        ang -= 180.0
        _swap_justify(node)
    set_text_angle(at, ang)
