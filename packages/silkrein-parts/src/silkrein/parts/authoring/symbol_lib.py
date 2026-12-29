"""Extract stock symbols from KiCad's `.kicad_sym` libraries for inline splicing.

A `.kicad_sch` file must contain a full copy of every symbol it references
inside its `(lib_symbols ...)` block. The symbol body in a library file is
named by the unqualified name (``"R"``), but inside a schematic's lib_symbols
it must carry the full library-qualified name (``"Device:R"``) — otherwise
KiCad's pin-resolver can't link instance to definition and ERC reports every
pin as unconnected. The rename is the core job of this module.

Also exposes :func:`parse_pins_from_symbol_block` — used by ``sch_writer`` to
resolve any symbol's pin positions without hardcoding per-symbol tables.

Supports macOS's default KiCad install path; override via ``stock_library_root``.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Optional

from silkrein.core.kicad_install import find_kicad_spice_library as _find_spice
from silkrein.core.kicad_install import fixed_stock_symbol_roots, stock_symbol_roots

from . import symbol_text


def _default_stock_library_roots() -> list[Path]:
    """Conventional KiCad symbol-library locations across platforms: the
    :func:`_fixed_stock_library_roots`, then a live AppImage mount (see
    :func:`silkrein.core.kicad_install.stock_symbol_roots`). Users with a
    stable Linux install should set ``KICAD_SYMBOL_DIR`` or extract the
    AppImage once (see ``python -m silkrein.parts.threed install`` for the
    3D-models equivalent)."""
    return stock_symbol_roots(_fixed_stock_library_roots())


def _fixed_stock_library_roots() -> list[Path]:
    """:func:`_default_stock_library_roots` without the AppImage mounts that end
    it: the part that needs no listing of ``/tmp`` (SR-3056). The list itself is
    :func:`silkrein.core.kicad_install.fixed_stock_symbol_roots` (SR-3092)."""
    return fixed_stock_symbol_roots()


# Lazy-loaded so a Path("/tmp/.mount_kicad*") added at import time doesn't
# go stale across AppImage restarts. Callers should use _default_stock_library_roots()
# instead of this constant; preserved at module level for back-compat with
# tests that reach in directly.
DEFAULT_STOCK_LIBRARY_ROOTS = _default_stock_library_roots()


class SymbolNotFound(LookupError):
    pass


def _find_library(lib_name: str, roots: list[Path]) -> Path:
    """Locate a library by name across the legacy and KiCad 10 layouts.

    Two on-disk layouts are supported:

      * **Legacy (KiCad ≤ 9):** one monolithic ``<lib_name>.kicad_sym``
        file containing every symbol in the library.
      * **KiCad 10:** a ``<lib_name>.kicad_symdir/`` directory with one
        ``<symbol>.kicad_sym`` per symbol.

    Returns the matching path. The caller dispatches on
    ``path.is_dir()`` — see :func:`extract_symbol_block`.
    """
    for root in roots:
        legacy = root / f"{lib_name}.kicad_sym"
        if legacy.is_file():
            return legacy
        symdir = root / f"{lib_name}.kicad_symdir"
        if symdir.is_dir():
            return symdir
    raise SymbolNotFound(
        f"library {lib_name!r} not found in any of: {[str(r) for r in roots]}"
    )


def find_kicad_spice_library() -> Path | None:
    """Locate KiCad's bundled ``Simulation_SPICE.sp`` model library under
    :func:`_default_stock_library_roots`. Returns the first hit or ``None``.
    The search is :func:`silkrein.core.kicad_install.find_kicad_spice_library`
    since SR-3092; ``kicad_mcp.simulation`` asks core directly."""
    return _find_spice(_default_stock_library_roots())


def _resolve_roots(stock_library_root: Optional[Path | str]) -> list[Path]:
    if stock_library_root is not None:
        return [Path(stock_library_root)]
    # Re-discover at call time so a live AppImage mount that appeared
    # since import is picked up. Filter to actually-extant dirs.
    fresh = _default_stock_library_roots()
    return [r for r in fresh if r.is_dir()] or fresh


def _locate_library(lib_name: str, stock_library_root: Path | str | None) -> Path:
    """:func:`_find_library` over the roots, listing ``/tmp`` for an AppImage
    mount only when no fixed root has the library (SR-3064: every symbol read so
    far is located again when a build starts)."""
    if stock_library_root is None:
        fixed = [r for r in _fixed_stock_library_roots() if r.is_dir()]
        try:
            return _find_library(lib_name, fixed)
        except SymbolNotFound:
            pass
    return _find_library(lib_name, _resolve_roots(stock_library_root))


def find_symbol_file(
    lib_name: str, sym_name: str, stock_library_root: Path | str | None = None,
) -> Path:
    """The ``.kicad_sym`` that holds ``lib_name:sym_name`` (the whole library in
    the legacy layout). Raises :class:`SymbolNotFound`."""
    lib_path = _locate_library(lib_name, stock_library_root)
    if not lib_path.is_dir():
        return lib_path
    # KiCad 10 layout: one .kicad_sym per symbol inside the .kicad_symdir.
    from silkrein.core.lib_id_policy import within_library
    sym_file = lib_path / f"{sym_name}.kicad_sym"
    if not sym_file.is_file():
        raise SymbolNotFound(f"symbol {sym_name!r} not found in {lib_path}")
    return within_library(sym_file, lib_path, lib_id=f"{lib_name}:{sym_name}",
                          what="symbol id")


def list_symbol_names(
    lib_name: str, stock_library_root: Path | str | None = None,
) -> list[str]:
    """The names of the symbols in library ``lib_name``, sorted; ``[]`` when there is no
    such library (or no KiCad) here."""
    try:
        path = _locate_library(lib_name, stock_library_root)
    except SymbolNotFound:
        return []
    if path.is_dir():
        return sorted(f.stem for f in path.glob("*.kicad_sym"))
    # A unit is ``(symbol "R_0_1"`` inside its symbol, one level deeper.
    return sorted(re.findall(r'^(?:\t| {2})\(symbol\s+"([^"]+)"', path.read_text(), re.MULTILINE))


def extract_symbol_block(
    lib_id: str,
    stock_library_root: Optional[Path | str] = None,
) -> str:
    """Return the ``(symbol "Lib:Name" ...)`` block for embedding in a .kicad_sch.

    ``lib_id`` is the full ``Library:SymbolName`` identifier (e.g. ``"Device:R"``).
    The returned block is the library's symbol body with two modifications:
      * Outer symbol name changed from the bare name to the full ``lib_id``.
      * Indentation adjusted to one tab deeper (suitable for nesting inside
        the schematic's ``(lib_symbols ...)`` block).

    Raises :class:`SymbolNotFound` if the library or symbol is missing.
    """
    if ":" not in lib_id:
        raise ValueError(f"lib_id must be 'Library:Name', got {lib_id!r}")
    lib_name, sym_name = lib_id.split(":", 1)
    # SR-2655: under a workspace root neither half may be a path.
    from silkrein.core.lib_id_policy import check_lib_id
    check_lib_id(lib_id, what="symbol id")

    # SR-3064: the file as it reads now — as it read when the build started, inside one.
    read = symbol_text.read_symbol_file(lib_name, sym_name, stock_library_root)
    if read.error is not None:
        raise copy.copy(read.error)

    block = _extract_symbol_text(read.text, sym_name)
    if block is None:
        msg = f"symbol {sym_name!r} not found in {read.path}"
        raise SymbolNotFound(msg)

    # Resolve a derived symbol: KiCad's `(extends "Parent")` means this symbol has NO
    # geometry of its own — its pins, body graphics, and multi-unit sub-symbols are
    # INHERITED from a base symbol in the SAME library (Device:* base symbols, op-amps,
    # named transistors/LDOs all use this). Without resolution the block carries zero pins,
    # so the catalog reports 0 pads and the constructive placer can't wire the part. Flatten
    # it here: splice the parent's graphics under this symbol's identity. The parent may
    # itself extend another symbol — the recursive extract returns it already flattened.
    ext_m = re.search(r'\(extends\s+"([^"]+)"\)', block)
    if ext_m:
        parent_name = ext_m.group(1)
        parent_block = extract_symbol_block(
            f"{lib_name}:{parent_name}", stock_library_root=stock_library_root)
        block = _flatten_extends(block, parent_block, sym_name, parent_name)

    # Rename the outer symbol header: (symbol "R" ...)  →  (symbol "Device:R" ...)
    pattern = rf'^(\s*)\(symbol\s+"{re.escape(sym_name)}"'
    replacement = rf'\1(symbol "{lib_id}"'
    block = re.sub(pattern, replacement, block, count=1)

    return block


def _matching_close(text: str, open_idx: int) -> int:
    """Index just past the ``)`` matching the ``(`` at ``open_idx`` (string-aware)."""
    depth, i, in_str, esc = 0, open_idx, False, False
    while i < len(text):
        ch = text[i]
        if esc:
            esc = False
        elif ch == "\\" and in_str:
            esc = True
        elif ch == '"':
            in_str = not in_str
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return len(text)


def _top_level_props(block: str) -> list[tuple[str, str]]:
    """``(name, text)`` for each symbol-level ``(property "Name" …)`` (2-tab indent —
    sub-unit properties are deeper and excluded, matching ``_extract_symbol_text``'s
    single-tab convention for the symbol header). A ``(property private "Name" …)``
    is a property too (SR-2020): missing it dropped a derived symbol's private fields."""
    out = []
    for m in re.finditer(r'\n\t\t\(property\s+(?:private\s+)?"([^"]+)"', block):
        start = m.start() + 1                       # past the leading newline
        out.append((m.group(1), block[start:_matching_close(block, block.index("(", start))]))
    return out


# KiCad's ``MANDATORY_FIELDS`` — the only fields whose EMPTY text on a derived symbol
# means "inherit the parent's" rather than "override with nothing".
_MANDATORY_FIELDS = frozenset(
    {"Reference", "Value", "Footprint", "Datasheet", "Description"})


def _inherits_parent_field(name: str, child_text: str, parent_props: dict[str, str]) -> bool:
    """True when the child's ``(property "name" "" …)`` is an empty mandatory field the
    parent also carries — the case where KiCad's flatten keeps the parent's field."""
    if name not in _MANDATORY_FIELDS or name not in parent_props:
        return False
    return re.match(r'\s*\(property\s+(?:private\s+)?"[^"]+"\s+""', child_text) is not None


def _flatten_extends(child_block: str, parent_block: str,
                     child_name: str, parent_name: str) -> str:
    """Splice a derived symbol's identity onto its parent's geometry.

    ``parent_block`` (already flattened, header ``"Lib:Parent"``, sub-units ``"Parent_u_s"``)
    supplies pins / body graphics / unit sub-symbols. The result carries the BARE
    ``child_name`` header (the caller's trailing rename lifts it to the full lib_id), the
    child's properties OVERRIDING same-named parent properties (Value, Footprint, Datasheet
    redefine; parent-only props like ``ki_locked`` are kept; an EMPTY mandatory field on
    the child inherits the parent's field whole, as KiCad's own flatten does — SR-2020), and
    the multi-unit sub-symbol prefix renamed ``Parent_u_s`` → ``child_u_s`` so KiCad still
    binds the units to this symbol. The child's own ``(extends …)`` is dropped (we build
    from the parent)."""
    # Parent geometry under the child's bare name: rename the outer header + every
    # sub-unit prefix ("LM2904_1_1" → "LM358_1_1"). The `"<parent>_` guard (quote +
    # trailing underscore) only hits unit headers, never a property value like "LM2904".
    merged = parent_block.replace(f'"{parent_name}_', f'"{child_name}_')
    merged = re.sub(r'(\(symbol\s+)"[^"]+"', rf'\1"{child_name}"', merged, count=1)

    # Property override: parent props as the base, replaced/extended by the child's.
    # SR-2020: an EMPTY mandatory field on the child is not an override — KiCad's
    # ``LIB_SYMBOL::Flatten`` keeps the parent's field WHOLE (text, position, effects)
    # and ERC's ``lib_symbol_mismatch`` compares against exactly that.
    parent_props = dict(_top_level_props(merged))
    child_props = [
        (n, parent_props[n] if _inherits_parent_field(n, t, parent_props) else t)
        for n, t in _top_level_props(child_block)
    ]
    child_names = {n for n, _ in child_props}
    kept_parent = [(n, t) for n, t in parent_props.items() if n not in child_names]
    # Strip parent props from the merged text, then re-insert the merged property set
    # right after the header line (KiCad orders properties before pins / sub-symbols).
    for _n, t in _top_level_props(merged):
        merged = merged.replace("\n" + t, "", 1)
    props_text = "".join("\n" + t for n, t in (kept_parent + child_props))
    hdr_end = merged.index("\n")                     # end of the "(symbol …" header line
    return merged[:hdr_end] + props_text + merged[hdr_end:]


def parse_body_bbox(block: str) -> tuple[float, float, float, float]:
    """Return library-local bbox (min_x, min_y, max_x, max_y) of the symbol's body.

    Scans rectangle corners, polyline ``(xy …)`` points, arc start/mid/end
    points, and circle (center, radius) for every body geometry tag inside
    subunit blocks. Without arc and circle coverage, inductor (arc-defined)
    and test-point (circle-defined) bodies report no extent and DRC's body
    overlap check misses them entirely — labels then land on the rendered
    body. The obstacle-pool parser already handled all four primitives;
    matching it here keeps DRC and the audit in agreement.

    Returns the small default box ``(-1.27, -1.27, 1.27, 1.27)`` when no
    body geometry is found.
    """
    xs: list[float] = []
    ys: list[float] = []
    # Rectangles — explicit corner extraction (the (xy …) regex below
    # doesn't apply since rectangles use (start …) / (end …)).
    for m in re.finditer(
        r"\(rectangle\s+\(start\s+([-\d.]+)\s+([-\d.]+)\)\s*\(end\s+([-\d.]+)\s+([-\d.]+)\)",
        block,
    ):
        xs.extend([float(m.group(1)), float(m.group(3))])
        ys.extend([float(m.group(2)), float(m.group(4))])
    # Polylines use (xy …) so this picks them up automatically.
    for m in re.finditer(r"\(xy\s+([-\d.]+)\s+([-\d.]+)\)", block):
        xs.append(float(m.group(1)))
        ys.append(float(m.group(2)))
    # Arcs: scan (start …), (mid …), (end …) clauses inside (arc …)
    # blocks. KiCad lib_symbol arcs use these three control points.
    for m in re.finditer(
        r"\(arc\s+\(start\s+([-\d.]+)\s+([-\d.]+)\)"
        r"\s*\(mid\s+([-\d.]+)\s+([-\d.]+)\)"
        r"\s*\(end\s+([-\d.]+)\s+([-\d.]+)\)",
        block,
    ):
        for i in range(3):
            xs.append(float(m.group(1 + 2 * i)))
            ys.append(float(m.group(2 + 2 * i)))
    # Circles: (circle (center cx cy) (radius r)). Bbox extends r in
    # each axis from the center.
    for m in re.finditer(
        r"\(circle\s+\(center\s+([-\d.]+)\s+([-\d.]+)\)"
        r"\s*\(radius\s+([-\d.]+)\)",
        block,
    ):
        cx, cy, r = float(m.group(1)), float(m.group(2)), float(m.group(3))
        xs.extend([cx - r, cx + r])
        ys.extend([cy - r, cy + r])
    if not xs:
        return (-1.27, -1.27, 1.27, 1.27)
    return (min(xs), min(ys), max(xs), max(ys))


def parse_pins_from_symbol_block(block: str) -> list[dict]:
    """Extract pin definitions from a symbol block.

    Returns a list of ``{"number", "name", "at": (x, y, rot), "length", "type"}``
    dicts in declaration order. ``at`` is the pin's connection point (tip);
    rotation is the pin's orientation in degrees. ``name`` is the rendered
    pin-name string ("VBAT", "PB6", "SPI_CS", etc.) — empty string if the
    symbol leaves it blank.

    The parser is intentionally simple: it scans for ``(pin <type> <style>``
    headers and then the matching ``(at ...)``, ``(length ...)``, ``(name "...")``,
    and ``(number "..."`` tokens that belong to that pin's body. Stops at the
    pin's closing paren to avoid bleeding into the next.
    """
    pins: list[dict] = []
    # Match each pin header and then its body up to the matching close. The
    # trailing ``\s`` (not ``\s*\n``) accepts BOTH KiCad's stock multi-line
    # layout (``(pin power_in line\n  (at …)``) AND single-line vendor exports
    # like UltraLibrarian's (``(pin power_in line (at …) (length …)``) — same
    # pins found either way (only the header position + type/style groups are
    # used; the paren-walker below reads the body).
    pin_iter = re.finditer(
        r"\(pin\s+(\w+)\s+(\w+)\s",
        block,
    )
    for match in pin_iter:
        pin_start = match.start()
        pin_type = match.group(1)
        # Walk forward counting parens to find the pin's closing paren
        depth = 0
        i = pin_start
        end = None
        while i < len(block):
            ch = block[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
            i += 1
        if end is None:
            continue
        body = block[pin_start:end]
        at_m = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)(?:\s+([-\d.]+))?\s*\)", body)
        length_m = re.search(r"\(length\s+([-\d.]+)\s*\)", body)
        num_m = re.search(r'\(number\s+"([^"]+)"', body)
        name_m = re.search(r'\(name\s+"([^"]*)"', body)
        if not (at_m and num_m):
            continue
        # ``(hide yes)`` directly in the pin body (KiCad 9+ hidden pin); the
        # name/number effects blocks may carry their own ``(hide yes)`` which
        # hides only that text, so look before the first ``(name``.
        _head = body[:name_m.start()] if name_m else body
        _hidden = bool(re.search(r"\(hide\s+yes\s*\)", _head)
                       or re.search(r"\(length\s+[-\d.]+\s*\)\s+hide\b", _head))
        pins.append({
            "hide": _hidden,
            "number": num_m.group(1),
            "name": name_m.group(1) if name_m else "",
            "at": (float(at_m.group(1)), float(at_m.group(2)),
                   float(at_m.group(3) or "0")),
            "length": float(length_m.group(1)) if length_m else 0.0,
            "type": pin_type,
        })
    return pins


def _subsymbol_spans(block: str):
    """Yield ``(name, start, end)`` for every ``(symbol "NAME" …)`` occurrence in
    ``block`` (the outer wrapper AND its nested ``BASE_<unit>_<style>`` sub-units),
    via balanced-paren scanning — a regex can't match the nested parens. ``end`` is
    the index one past the matching close paren."""
    i = 0
    while True:
        j = block.find('(symbol "', i)
        if j < 0:
            return
        q = block.find('"', j + 9)
        name = block[j + 9:q]
        depth, k = 0, j
        while k < len(block):
            c = block[k]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        yield name, j, k + 1
        i = j + 9   # advance just past this header so nested sub-units are found


def subsymbol_body_style(name: str) -> int | None:
    """The ``<style>`` field of a ``BASE_<unit>_<style>`` sub-symbol name, or
    ``None`` for the outer wrapper (no two trailing integer fields)."""
    m = re.search(r"_\d+_(\d+)$", name)
    return int(m.group(1)) if m else None


def select_body_style(block: str, body_style: int = 1) -> str:
    """``block`` without the sub-symbols of every OTHER body style (SR-1785).

    A symbol with a De Morgan / alternate body style draws each unit twice —
    ``BASE_<unit>_1`` and ``BASE_<unit>_2`` — often with the SAME pin numbers at
    DIFFERENT positions. Style 0 is common to every style. A placed instance
    renders one style (``1`` unless it says otherwise), so pin geometry must come
    from style 0 ∪ that style only; parsing the whole block let style 2 overwrite
    style 1 and every wire landed on the wrong pin. A block with no alternate
    style comes back unchanged (same string)."""
    # The outer symbol is no unit, whatever its name ends in (``Raspberry_Pi_2_3``).
    drop = [(s, e) for name, s, e in _subsymbol_spans(block)
            if '(symbol "' not in block[s + 9:e]
            and (st := subsymbol_body_style(name)) is not None and st not in (0, body_style)]
    if not drop:
        return block
    out = block
    for s, e in sorted(drop, reverse=True):
        out = out[:s] + out[e:]
    return out


def lib_symbols_body_style(lib_symbols: list | None, body_style: int = 1) -> list | None:
    """:func:`select_body_style` for a PARSED ``(lib_symbols …)`` tree (sexpdata
    lists): each top-level ``(symbol …)`` loses the sub-symbols of every other
    body style. Returns the input object itself when nothing is dropped, so a
    sheet with no De Morgan symbol takes exactly the path it always did."""
    if not lib_symbols:
        return lib_symbols

    def _is_symbol(node) -> bool:
        return (isinstance(node, list) and len(node) >= 2 and str(node[0]) == "symbol"
                and isinstance(node[1], str))

    def _other_style(node) -> bool:
        st = subsymbol_body_style(node[1]) if _is_symbol(node) else None
        return st is not None and st not in (0, body_style)

    if not any(_is_symbol(top) and any(_other_style(c) for c in top[2:])
               for top in lib_symbols[1:]):
        return lib_symbols
    return [lib_symbols[0]] + [
        [c for c in top if not _other_style(c)] if _is_symbol(top) else top
        for top in lib_symbols[1:]
    ]


def parse_pin_units(block: str) -> dict[str, int]:
    """Map each pad number → its KiCad *unit* number.

    KiCad multi-unit symbols hold their pins in nested ``(symbol "BASE_<unit>_<style>" …)``
    sub-units: unit 1 is gate A, unit 2 gate B, …, and unit 0 holds graphics/pins
    *common to all units*. A dual op-amp like LM2904 therefore splits its pins
    ``{1,2,3}→unit 1``, ``{5,6,7}→unit 2``, ``{4,8}→unit 3`` (the shared V± supply unit).

    Returns ``{pad_num: unit}``. Pads whose containing sub-unit can't be identified
    default to unit 1 (the single-unit case). Used to emit per-unit symbol instances:
    a placed ``(unit N)`` renders only the pins in unit 0 ∪ unit N.
    """
    units: dict[str, int] = {}
    for name, s, e in _subsymbol_spans(block):
        m = re.search(r"_(\d+)_\d+$", name)
        if not m:
            continue   # the outer wrapper ("Lib:BASE") — not a sub-unit
        unit = int(m.group(1))
        for p in parse_pins_from_symbol_block(block[s:e]):
            units[p["number"]] = unit
    return units


def parse_unit_pins(block: str) -> list[tuple[int, dict]]:
    """``(unit, pin)`` for every pin :func:`parse_pins_from_symbol_block` finds, one per
    DRAWN pin. A number drawn in two units (``Diode:BAT54SDW`` pin 6) is listed twice,
    where :func:`parse_pin_units` keeps only its last unit."""
    return [(int(m.group(1)), p) for name, s, e in _subsymbol_spans(block)
            if (m := re.search(r"_(\d+)_\d+$", name)) and "(symbol " not in block[s + 9:e]
            for p in parse_pins_from_symbol_block(block[s:e])]


def extends_parent(block: str) -> Optional[str]:
    """Return the bare parent symbol name from a derived symbol's ``(extends "NAME")``
    clause, or ``None`` for a standalone symbol.

    KiCad *derived* symbols (LM358 ``(extends "LM2904")``, 2N7002 ``(extends
    "Q_NMOS_GSD")``) carry no body/pins of their own — they inherit the parent's.
    The parent name is bare (no library prefix); callers re-qualify it with the
    derived symbol's library."""
    m = re.search(r'\(extends\s+"([^"]+)"', block)
    return m.group(1) if m else None


def flatten_extends(child_block: str, parent_block: str, child_lib_id: str,
                    parent_bare: str) -> str:
    """Resolve a derived symbol's ``(extends …)`` into a SELF-CONTAINED block.

    A derived symbol's own block is just ``(extends "Parent")`` + property overrides —
    no body or pins. KiCad resolves the inheritance at load time, but it does NOT
    reliably re-resolve an ``(extends …)`` carried in a *sheet's* embedded
    ``(lib_symbols)``: a placed instance then renders with NO pins, so nothing
    connects (empirically verified — LM2904 placed directly connects, LM358 via
    extends does not). So we materialise the parent's drawing/pins under the child's
    name, exactly as KiCad's own ``LIB_SYMBOL::Flatten`` does: take the parent block,
    rename its outer header + ``PARENT_<u>_<s>`` sub-units to the child, and adopt the
    child's Value. The result is a standalone multi-unit symbol KiCad renders directly.
    """
    prefix = child_lib_id.split(":", 1)[0] if ":" in child_lib_id else ""
    child_bare = child_lib_id.split(":", 1)[1] if ":" in child_lib_id else child_lib_id
    parent_lib_id = f"{prefix}:{parent_bare}" if prefix else parent_bare
    flat = parent_block
    # Outer header: (symbol "Lib:Parent" …) → (symbol "Lib:Child" …)
    flat = flat.replace(f'(symbol "{parent_lib_id}"', f'(symbol "{child_lib_id}"', 1)
    # Sub-unit headers: "Parent_<unit>_<style>" → "Child_<unit>_<style>" (the trailing
    # underscore pins this to sub-unit names, never the bare-id or prose mentions).
    flat = flat.replace(f'"{parent_bare}_', f'"{child_bare}_')
    # Adopt the child's Value (the derived part's name), if the child declared one.
    cm = re.search(r'\(property\s+"Value"\s+"([^"]*)"', child_block)
    if cm:
        flat = re.sub(r'(\(property\s+"Value"\s+")[^"]*(")',
                      lambda m: m.group(1) + cm.group(1) + m.group(2), flat, count=1)
    return flat


def _extract_symbol_text(lib_text: str, symbol_name: str) -> Optional[str]:
    """Scan ``lib_text`` for the top-level ``(symbol "<symbol_name>" ...)`` block.

    Returns the block text including its opening line and matching close paren,
    preserving source indentation. Returns ``None`` if not found.

    Indentation-agnostic + CRLF-tolerant (SR-267): KiCad-current exports indent
    top-level symbols with one tab, but RAW vendor exports (KiCad-6-era
    SnapEDA/UltraLibrarian files — exactly what sits in the shared
    ``~/.local/share/kicad_mcp/symbols`` cache between setup-env's ``cp`` and
    its ``kicad-cli sym upgrade``) use 2-space indents and CRLF line ends; the
    old tab-only marker made every read in that window a ``SymbolNotFound``.
    Any line-start indent is accepted — the EXACT-name match already excludes
    sub-units (they carry ``<name>_<unit>_<style>`` suffixes, and only they are
    indented deeper). CRLF is normalized to LF so the returned block splices
    cleanly into emitted ``.kicad_sch`` files (always LF).
    """
    if "\r" in lib_text:
        lib_text = lib_text.replace("\r\n", "\n").replace("\r", "\n")
    m = re.search(rf'^[ \t]*\(symbol\s+"{re.escape(symbol_name)}"',
                  lib_text, flags=re.MULTILINE)
    if m is None:
        return None
    start = m.start()

    # Walk forward, tracking paren depth, until depth returns to 0.
    depth = 0
    i = start
    in_string = False
    escape = False
    while i < len(lib_text):
        ch = lib_text[i]
        if escape:
            escape = False
        elif ch == "\\" and in_string:
            escape = True
        elif ch == '"':
            in_string = not in_string
        elif not in_string:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return lib_text[start : i + 1]
        i += 1
    return None
