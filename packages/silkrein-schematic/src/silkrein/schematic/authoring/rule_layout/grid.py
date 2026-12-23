"""Lengths and small geometry shared by the rule layout. Millimetres unless a name says grid."""

from __future__ import annotations

from unicodedata import east_asian_width

G = 1.27  # the drawing grid
CHAR_W = 1.15  # drawn width of one character
_WIDE = 0.65  # by how much a Chinese or Japanese character is wider
TEXT_H = 1.6  # drawn height of a text


def drawn_width(s: str) -> float:
    """Drawn width of a text, in millimetres."""
    if s.isascii():
        return len(s) * CHAR_W
    return (len(s) + _WIDE * sum(east_asian_width(c) in "WF" for c in s)) * CHAR_W


def text_width(s: str) -> float:
    """Drawn width of a text, in grid units."""
    return drawn_width(s) / G


def snap(v: float) -> float:
    """The nearest grid line."""
    return round(round(v / G) * G, 4)


def point(p) -> tuple[float, float]:
    """A point with the noise of the arithmetic rounded off."""
    return (round(p[0], 4), round(p[1], 4))


def on_segment(p, a, b, eps=1e-3) -> bool:
    """Does ``p`` lie on the level or upright segment ``a``-``b``?"""
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
        and (abs(a[0] - b[0]) < eps or abs(a[1] - b[1]) < eps)
    )


def segment_in_box(a, b, box, inset=0.05) -> bool:
    """Does the segment enter the box by more than ``inset``?"""
    return (
        max(a[0], b[0]) > box[0] + inset
        and min(a[0], b[0]) < box[2] - inset
        and max(a[1], b[1]) > box[1] + inset
        and min(a[1], b[1]) < box[3] - inset
    )


def boxes_overlap(a, b, eps=0.1) -> bool:
    """Do two boxes share more than ``eps``?"""
    return a[0] < b[2] - eps and b[0] < a[2] - eps and a[1] < b[3] - eps and b[1] < a[3] - eps
