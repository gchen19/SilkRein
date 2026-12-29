"""#971 — the stroke of silkscreen text against the fab's minimum.

JLCPCB publishes "Characters width less than 0.15mm will be unidentifiable". The
figure was in the profile and nothing read it: pin labels were drawn at 0.10 mm, and
some stock footprints bring their own text at 0.075 to 0.12 mm.

A build draws every silkscreen text at the profile's ``min_silk_stroke_mm`` or more
(:func:`hold_silk_strokes`, over the emitted text, so that no emitter needs the
figure), and ``validate_against_fab`` reads a written board with the same reader
(:func:`scan_silk_strokes`). Only a figure the fab file STATES counts
(:func:`drawn_minimum`): the attribute has a default, and a profile without a figure
keeps its boards as they were.

A stroke is limited by the height of its text. KiCad plots ``min(thickness,
0.25 * height)``, measured in the gerbers of kicad-cli 10.0.9 (1.0 mm text at 0.26 and
at 0.40 plots 0.25; 0.5 mm text at 0.15 plots 0.125). So a height is never chosen
under :func:`min_text_height_mm`, and a footprint's own text that is too small for the
stroke is hidden and named in the build's warnings.

Lines, arcs and shapes are not text and are left alone: stock footprints draw their
outlines at 0.12 mm, and the rigid page's figure is about characters.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from .. import sexpr
from ..npth_layers import _block_end
from .fab_capabilities import fab_floor, is_stated

#: KiCad plots no text stroke wider than this share of the text's smaller dimension.
STROKE_PER_HEIGHT = 0.25
#: What KiCad plots where a file states no size, and no thickness (1/8, bold 1/5).
_DEFAULT_SIZE_MM = 1.27
_AUTO, _AUTO_BOLD = 1 / 8, 1 / 5
_EPS = 1e-6

_STRING = r'"(?:[^"\\]|\\.)*"'
_STR = re.compile(_STRING)
#: Quoted strings are matched first, so that a label reading "(gr_text x" is no text item.
_HEAD = re.compile(_STRING + r"|\((footprint|module|property|fp_text_box|fp_text|gr_text_box|"
                             r"gr_text)(?=\s)")
_LAYER = re.compile(r'\(layer\s+"?[FB]\.(?:SilkS|Silkscreen)\b[^()]*\)')
_HIDDEN = re.compile(r"\(hide(?:\s+yes)?\s*\)|\shide(?=[\s()])")
_SIZE = re.compile(r"\(size\s+([\d.]+)\s+([\d.]+)\s*\)")
_THICKNESS = re.compile(r"\(thickness\s+([\d.]+)\s*\)")
_BOLD = re.compile(r"\(bold(?:\s+yes)?\s*\)|\sbold(?=[\s()])")
_HIDEABLE = ("property", "fp_text")


def drawn_minimum(profile) -> float | None:
    """The stroke a build on ``profile`` draws at least; ``None`` = no figure stated."""
    return profile.min_silk_stroke_mm if is_stated(profile, "min_silk_stroke_mm") else None


def min_text_height_mm(profile) -> float:
    """The smallest silkscreen text a build may choose: the profile's height floor, or
    taller where its stated stroke needs more height."""
    stroke = drawn_minimum(profile)
    return max(profile.min_silk_text_height_mm,
               0.0 if stroke is None else round(stroke / STROKE_PER_HEIGHT, 4))


@dataclass(frozen=True)
class SilkText:
    """One visible silkscreen text; ``start`` / ``end`` are its place in the file."""
    tag: str
    text: str
    footprint: str | None
    ref: str | None
    height_mm: float
    stroke_mm: float                       # as KiCad plots it
    start: int
    end: int
    body: str                              # its s-expression, quoted strings blanked


def _strings(blk: str) -> list[str]:
    return [sexpr.unescape(m[0][1:-1]) for m in _STR.finditer(blk)]


def _read(blk: str, tag: str, start: int) -> SilkText | None:
    body = _STR.sub(lambda m: '"' + "_" * (len(m[0]) - 2) + '"', blk)
    if not _LAYER.search(blk) or _HIDDEN.search(body) or "(face " in body:
        return None                        # a TrueType face has outlines, no stroke
    size, thick = _SIZE.search(body), _THICKNESS.search(body)
    height = min(float(size[1]), float(size[2])) if size else _DEFAULT_SIZE_MM
    stroke = float(thick[1]) if thick else 0.0
    if not stroke:
        stroke = height * (_AUTO_BOLD if _BOLD.search(body) else _AUTO)
    said = _strings(blk)
    return SilkText(tag, (said[1:] if tag == "property" else said)[0] if said else "",
                    None, None, height, min(stroke, STROKE_PER_HEIGHT * height),
                    start, start + len(blk), body)


def silk_texts(text: str) -> Iterator[SilkText]:
    """The visible silkscreen texts of a board, or of one emitted block of it."""
    owner = ref = None
    for m in _HEAD.finditer(text):
        tag = m[1]
        if tag is None:
            continue
        if tag in ("footprint", "module"):
            name = re.match(r'\s+(?:"((?:[^"\\]|\\.)*)"|([^\s()"]+))', text[m.end():m.end() + 400])
            owner, ref = (name[1] or name[2] or "") if name else "", None
            continue
        blk = text[m.start():_block_end(text, m.start())]
        if tag == "property" and blk.startswith('(property "Reference"'):
            ref = [*_strings(blk), "", ""][1]
        got = _read(blk, tag, m.start())
        if got is not None:
            mine = not tag.startswith("gr_")
            yield SilkText(**{**vars(got), "footprint": owner if mine else None,
                              "ref": ref if mine else None})


def _raised(blk: str, item: SilkText, stroke: float) -> str | None:
    """``blk`` drawn at ``stroke``, or ``None`` where its height cannot carry it."""
    size, thick = _SIZE.search(item.body), _THICKNESS.search(item.body)
    if size is None or item.height_mm * STROKE_PER_HEIGHT < stroke - _EPS:
        return None
    new = f"(thickness {stroke:g})"
    if thick is None:
        return f"{blk[:size.end()]} {new}{blk[size.end():]}"
    return blk[:thick.start()] + new + blk[thick.end():]


def _dropped(blk: str, tag: str) -> str:
    """``blk`` hidden; a text of a kind KiCad cannot hide is left out."""
    if tag not in _HIDEABLE:
        return ""
    end = _LAYER.search(blk).end()
    return f"{blk[:end]} (hide yes){blk[end:]}"


def hold_silk_strokes(text: str, profile) -> tuple[str, list[SilkText]]:
    """``text`` with every silkscreen text at the profile's minimum stroke or more, and
    the ones left out because they are too small for it. Unchanged without a figure."""
    stroke = drawn_minimum(profile)
    if stroke is None:
        return text, []
    parts, last, dropped = [], 0, []
    for item in silk_texts(text):
        if item.stroke_mm >= stroke - _EPS:
            continue
        blk = text[item.start:item.end]
        new = _raised(blk, item, stroke)
        if new is None:
            dropped.append(item)
            new = _dropped(blk, item.tag)
        parts += [text[last:item.start], new]
        last = item.end
    return "".join([*parts, text[last:]]), dropped


def hold_board_lines(lines: list[str], board, warnings_out: list) -> None:
    """:func:`hold_silk_strokes` over the emitted blocks of ``board``, in place, with one
    warning per text left out."""
    from .board_spec_fabs import get_fab_profile
    profile = get_fab_profile(getattr(board, "fab_profile", None))
    stroke = drawn_minimum(profile)
    if stroke is None:
        return
    for i, block in enumerate(lines):
        if "Silk" in block:
            lines[i] = hold_block(block, profile, warnings_out)


def hold_block(block: str, profile, warnings_out: list) -> str:
    """:func:`hold_silk_strokes` over one emitted block, with one warning per text left
    out: a board's and a panel's say the same."""
    text, dropped = hold_silk_strokes(block, profile)
    stroke = drawn_minimum(profile)
    warnings_out.extend(
        f"silkscreen text {t.text!r} of {t.ref} ({t.footprint}) is not drawn: at "
        f"{t.height_mm:g} mm tall it carries a stroke of at most "
        f"{t.height_mm * STROKE_PER_HEIGHT:g} mm, under {profile.key}'s {stroke:g} mm "
        f"minimum" for t in dropped)
    return text


def scan_silk_strokes(text: str, profile) -> tuple[list[dict], list[dict]]:
    """``(warnings, not_checked)`` of a written board: one warning for all silkscreen
    texts under what the fab states, with each of them in ``texts``. A warning, not a
    violation: the fab makes such a board, and the text on it cannot be read."""
    if not is_stated(profile, "min_silk_stroke_mm"):
        return [], []
    floor = fab_floor(profile, "min_silk_stroke_mm")
    not_checked = [{"rule": "silkscreen line width", "minimum": floor, "tool": None,
                    "why": "only the strokes of text are read here, not the lines and shapes "
                           "of footprints, nor text in a TrueType font"}]
    low = [t for t in silk_texts(text) if t.stroke_mm < floor - _EPS]
    if not low:
        return [], not_checked
    worst = min(low, key=lambda t: t.stroke_mm)
    where = f" of {worst.ref}" if worst.ref else ""
    return [{
        "rule": "silkscreen text stroke", "severity": "warning",
        "requested": round(worst.stroke_mm, 4), "minimum": floor, "count": len(low),
        "texts": [{"text": t.text, "ref": t.ref, "height_mm": t.height_mm,
                   "stroke_mm": round(t.stroke_mm, 4)} for t in low],
        "message": (f"{len(low)} silkscreen text(s) are drawn with a stroke under "
                    f"{profile.key}'s {floor:g} mm minimum and may be unreadable; the thinnest "
                    f"is {worst.text!r}{where} at {worst.stroke_mm:g} mm"),
    }], not_checked
