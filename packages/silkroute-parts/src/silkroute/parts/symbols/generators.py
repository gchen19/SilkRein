"""Parametric KiCad schematic symbol (.kicad_sym) emitter.

Renders a ``Symbol`` (or a list of them) as KiCad v10 S-expression text and
optionally writes it to a ``.kicad_sym`` library file. Mirrors the design of
``kicad_mcp.footprints.generators`` on the schematic side: deterministic
inputs → deterministic textual output.

Format reference: KiCad 10's ``kicad_symbol_lib`` schema (version 20251024).
The emitter is hand-rolled, like the footprint side's ``footprints/writer.py``.

The visual layout of pins is delegated to :mod:`.layout`; this module is
purely concerned with rendering a :class:`SymbolLayout` into KiCad's text
format.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr
from silkroute.parts.symbols.layout import PIN_LENGTH, SymbolLayout
from silkroute.parts.symbols.library_text import (
    extract_symbol_blocks as _extract_symbol_blocks,  # noqa: F401
)
from silkroute.parts.symbols.library_text import merge_into_file, read_library

# KiCad 10 library format version. Stable enough that we can hard-code it;
# bump alongside KiCad-format updates when KiCad starts rejecting older.
KICAD_SYM_VERSION = "20251024"
GENERATOR_NAME = "kicad_mcp"
GENERATOR_VERSION = "10.0"

PROP_FONT_SIZE = 1.27
PIN_FONT_SIZE = 1.27
PIN_NAME_OFFSET = 0.508
RECT_STROKE_WIDTH = 0.254


@dataclass
class SymbolProperty:
    """One ``(property ...)`` field on a symbol.

    KiCad v10 dropped the explicit ``(id N)`` from properties — they're
    addressed by name now. ``hide`` controls whether KiCad renders the
    property text in the schematic (Reference + Value default visible;
    everything else default hidden).
    """
    name: str
    value: str
    x: float = 0.0
    y: float = 0.0
    angle: int = 0
    hide: bool = False
    justify: Optional[str] = None  # "left" | "right" | None


@dataclass
class Symbol:
    """A single symbol entry — properties + body(s) + pins.

    For SINGLE-unit symbols (the common case — most ICs, transistors,
    passives), pass ``layout`` only. The renderer emits a single inner
    ``(symbol "Name_1_1" ...)`` block carrying the body rectangle + pins.

    For MULTI-unit symbols (op-amps with N independent op-amps in one
    package, hex inverters, etc.), pass ``units`` as a list of N
    :class:`SymbolLayout` objects — one per placeable unit. The renderer
    emits ``Name_1_1`` through ``Name_N_1`` inner blocks. KiCad's
    schematic editor lets the user drop each unit on a different sheet;
    pin numbers across units share the same footprint pads.

    When ``units`` is set, ``layout`` is ignored (back-compat with
    callers that pass both); the recommended pattern is to pass either
    one or the other.
    """
    name: str
    layout: SymbolLayout
    properties: list[SymbolProperty] = field(default_factory=list)
    units: Optional[list[SymbolLayout]] = None


def render_symbol(sym: Symbol) -> str:
    """Render one :class:`Symbol` to KiCad v10 S-expression text.

    Output is indented to match KiCad's own formatter (tab indent). The
    surrounding ``(kicad_symbol_lib ...)`` wrapper comes from
    :func:`render_library` — call that for a complete library file.
    """
    name = _escape(sym.name)

    lines: list[str] = []
    lines.append(f'\t(symbol "{name}"')
    lines.append('\t\t(pin_names')
    lines.append(f'\t\t\t(offset {PIN_NAME_OFFSET})')
    lines.append('\t\t)')
    lines.append('\t\t(exclude_from_sim no)')
    lines.append('\t\t(in_bom yes)')
    lines.append('\t\t(on_board yes)')
    lines.append('\t\t(in_pos_files yes)')
    lines.append('\t\t(duplicate_pin_numbers_are_jumpers no)')
    for p in sym.properties:
        lines.append(_render_property(p))

    # Single-unit (back-compat) or multi-unit. The body S-expression name
    # is "<symbol>_<unit>_<style>". Style is always 1 here — deMorgan style
    # 2 (alternate body shape) is rare enough that we don't expose it.
    layouts = sym.units if sym.units is not None else [sym.layout]
    for unit_idx, layout in enumerate(layouts, start=1):
        lines.append(_render_unit_body(name, unit_idx, layout))

    lines.append('\t\t(embedded_fonts no)')
    lines.append('\t)')
    return '\n'.join(lines)


def _render_unit_body(symbol_name: str, unit_index: int, layout: SymbolLayout) -> str:
    """Render one ``(symbol "Name_<unit>_1" ...)`` inner block.

    The same renderer handles single-unit (unit_index=1) and multi-unit
    (unit_index 1..N) — the format is identical, only the suffix changes.
    """
    half_w = layout.body_half_width
    half_h = layout.body_half_height
    parts = [f'\t\t(symbol "{symbol_name}_{unit_index}_1"']
    parts.extend(_render_outline(layout))
    for laid in layout.pins:
        parts.append(_render_pin(laid))
    parts.append('\t\t)')
    return '\n'.join(parts)


def _render_outline(layout: SymbolLayout) -> list[str]:
    """The unit's body graphic: a box, the op-amp triangle, or none at all for a
    supply unit that sits on its gate."""
    half_w, half_h = layout.body_half_width, layout.body_half_height
    if layout.outline == "none":
        return []
    if layout.outline == "triangle":
        corners = ((-half_w, half_h), (half_w, 0.0), (-half_w, -half_h), (-half_w, half_h))
        shape = '(polyline\n\t\t\t\t(pts\n' + ''.join(
            f'\t\t\t\t\t(xy {_fnum(x)} {_fnum(y)})\n' for x, y in corners) + '\t\t\t\t)\n'
    else:
        shape = (f'(rectangle\n'
                 f'\t\t\t\t(start {_fnum(-half_w)} {_fnum(-half_h)})\n'
                 f'\t\t\t\t(end {_fnum(half_w)} {_fnum(half_h)})\n')
    return [(
        f'\t\t\t{shape}'
        f'\t\t\t\t(stroke\n'
        f'\t\t\t\t\t(width {RECT_STROKE_WIDTH})\n'
        f'\t\t\t\t\t(type default)\n'
        f'\t\t\t\t)\n'
        f'\t\t\t\t(fill\n'
        f'\t\t\t\t\t(type background)\n'
        f'\t\t\t\t)\n'
        f'\t\t\t)'
    )]


def render_library(symbols: list[Symbol]) -> str:
    """Render a list of symbols as a complete ``(kicad_symbol_lib ...)`` text.

    Empty libraries are valid KiCad — the wrapper still emits correctly
    with zero ``(symbol ...)`` entries inside.
    """
    body = '\n'.join(render_symbol(s) for s in symbols)
    return (
        f'(kicad_symbol_lib\n'
        f'\t(version {KICAD_SYM_VERSION})\n'
        f'\t(generator "{GENERATOR_NAME}")\n'
        f'\t(generator_version "{GENERATOR_VERSION}")\n'
        + (body + '\n' if body else '')
        + ')\n'
    )


def write_symbol_library(symbols: list[Symbol], out_path: Path | str) -> Path:
    """Render and write a ``.kicad_sym`` library file. Returns the path.

    Overwrites unconditionally. For append/merge semantics (the HTTP-library
    workflow that aggregates many parts into one growing library), use
    :func:`merge_into_library` instead.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_library(symbols))
    return out_path


def merge_into_library(
    new_symbols: list[Symbol], lib_path: Path | str,
    *, notes: list[str] | None = None,
) -> Path:
    """Append ``new_symbols`` to an existing ``.kicad_sym`` library, or
    create the file if it doesn't exist. Idempotent: re-adding a symbol
    with the same ``name`` replaces the previous entry, where it stands.

    Used by the HTTP-library workflow where every :func:`generate_part`
    call grows a single shared library file (the user adds one
    sym-lib-table row pointing at it, then every generated part shows
    up there). Same rules as :func:`merge_library_files`.
    """
    symbols = {s.name: s for s in new_symbols}
    return _merge(Path(lib_path), render_library(list(symbols.values())),
                  "the new symbols", notes)


def merge_library_files(
    target_lib_path: Path | str,
    source_lib_path: Path | str,
    *, notes: list[str] | None = None,
) -> Path:
    """Text-merge every symbol from ``source_lib_path`` into
    ``target_lib_path``. Same dedup-by-name rule as :func:`merge_into_library`.

    Used by the HTTP-library workflow to fold LCSC-generated symbol files
    (where we don't have the parametric :class:`Symbol` object) into the
    shared library. The source's symbols are spliced verbatim; the target keeps
    its header and the bytes of every symbol that is not replaced.

    Replacing a *different* symbol of the same name adds a line to ``notes``
    (a ``UserWarning`` without one). :class:`SymbolLibraryMergeError`: the merge
    was refused and the target is untouched (SR-3081).
    """
    source_lib_path = Path(source_lib_path)
    if not source_lib_path.is_file():
        raise FileNotFoundError(f"source library not found: {source_lib_path}")
    return _merge(Path(target_lib_path), read_library(source_lib_path),
                  str(source_lib_path), notes)


def _merge(
    target: Path, source_text: str, source: str, notes: list[str] | None,
) -> Path:
    found = merge_into_file(target, source_text, render_library([]),
                            newest=int(KICAD_SYM_VERSION), source=source)
    if notes is not None:
        notes.extend(found)
    else:
        for note in found:
            warnings.warn(note, stacklevel=3)
    return target


def default_properties(
    *, name: str, ref_prefix: str,
    body_half_height: float,
    footprint_lib_name: Optional[str] = None,
    datasheet_url: Optional[str] = None,
    description: Optional[str] = None,
    keywords: Optional[str] = None,
    fp_filters: Optional[str] = None,
    layout: SymbolLayout | None = None,
) -> list[SymbolProperty]:
    """Build the canonical 4-7 KiCad properties for a symbol.

    Reference + Value sit above the body (visible); Footprint + Datasheet +
    Description + ki_keywords + ki_fp_filters are hidden by default — they
    populate KiCad's symbol library browser and BOM exports without
    cluttering the schematic.

    ``body_half_height`` positions the Reference / Value text just above
    the body's top edge with a 2.54 mm clearance. Given ``layout``, they also
    start right of the last top / bottom pin instead of across it.
    """
    text_y = body_half_height + PIN_LENGTH

    def beside(side: str) -> float:
        columns = [p.x for p in layout.pins if p.side == side] if layout else []
        return max(columns) + PIN_LENGTH / 2 if columns else 0

    props = [
        SymbolProperty("Reference", ref_prefix, x=beside("T"), y=text_y, justify="left"),
        SymbolProperty("Value", name, x=beside("B"), y=-text_y, justify="left"),
        SymbolProperty("Footprint", footprint_lib_name or "", hide=True),
        SymbolProperty("Datasheet", datasheet_url or "", hide=True),
    ]
    if description:
        props.append(SymbolProperty("Description", description, hide=True))
    if keywords:
        props.append(SymbolProperty("ki_keywords", keywords, hide=True))
    if fp_filters:
        props.append(SymbolProperty("ki_fp_filters", fp_filters, hide=True))
    return props


# --- internal helpers --------------------------------------------------------


def _render_property(p: SymbolProperty) -> str:
    name = _escape(p.name)
    value = _escape(p.value)
    lines = [
        f'\t\t(property "{name}" "{value}"',
        f'\t\t\t(at {_fnum(p.x)} {_fnum(p.y)} {p.angle})',
        '\t\t\t(show_name no)',
        '\t\t\t(do_not_autoplace no)',
    ]
    if p.hide:
        lines.append('\t\t\t(hide yes)')
    lines.append('\t\t\t(effects')
    lines.append('\t\t\t\t(font')
    lines.append(f'\t\t\t\t\t(size {PROP_FONT_SIZE} {PROP_FONT_SIZE})')
    lines.append('\t\t\t\t)')
    if p.justify:
        lines.append(f'\t\t\t\t(justify {p.justify})')
    lines.append('\t\t\t)')
    lines.append('\t\t)')
    return '\n'.join(lines)


def _render_pin(p) -> str:
    """Render one ``LaidOutPin`` to a ``(pin ...)`` block."""
    name = _escape(p.name)
    number = _escape(p.number)
    return (
        f'\t\t\t(pin {p.electrical_type} line\n'
        f'\t\t\t\t(at {_fnum(p.x)} {_fnum(p.y)} {p.angle})\n'
        f'\t\t\t\t(length {_fnum(p.length)})\n'
        f'\t\t\t\t(name "{name}"\n'
        f'\t\t\t\t\t(effects\n'
        f'\t\t\t\t\t\t(font\n'
        f'\t\t\t\t\t\t\t(size {PIN_FONT_SIZE} {PIN_FONT_SIZE})\n'
        f'\t\t\t\t\t\t)\n'
        f'\t\t\t\t\t)\n'
        f'\t\t\t\t)\n'
        f'\t\t\t\t(number "{number}"\n'
        f'\t\t\t\t\t(effects\n'
        f'\t\t\t\t\t\t(font\n'
        f'\t\t\t\t\t\t\t(size {PIN_FONT_SIZE} {PIN_FONT_SIZE})\n'
        f'\t\t\t\t\t\t)\n'
        f'\t\t\t\t\t)\n'
        f'\t\t\t\t)\n'
        f'\t\t\t)'
    )


_escape = sexpr.escape          # the shared KiCad string writer (SR-3518)


def _fnum(x: float) -> str:
    """Format a float compactly — strip trailing zeros and dots."""
    if x == int(x):
        return str(int(x))
    s = f"{x:.6f}".rstrip('0').rstrip('.')
    return s if s else "0"
