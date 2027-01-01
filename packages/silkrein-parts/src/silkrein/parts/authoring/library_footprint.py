"""SR-320 — KiCad library-footprint pass-through for the PCB emitter.

The authoring PCB writer is otherwise catalog-only: ``PartSpec.footprint`` must
be one of the 26 parametric ``FOOTPRINT_CATALOG`` keys. This module lets a spec
reference **any real KiCad library footprint** by its fully-qualified
``Lib:Footprint`` id (a value containing ``:``), e.g.

    Package_SO:MSOP-8_3x3mm_P0.65mm
    Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical
    Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal

It resolves the ``.kicad_mod`` through the same on-disk roots
``fetch_footprint`` uses (KiCad's shipped ``*.pretty`` dirs; on macOS under
``/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints``, plus the
``KICAD_FOOTPRINT_DIR`` override), then registers a ``FOOTPRINT_CATALOG`` entry
so every geometry consumer (bbox, placer, DRC pad map) works unchanged. The
entry also stashes the raw ``.kicad_mod`` text so :func:`emit_library_footprint`
can render the footprint **verbatim-equivalent** — real pad names (``A4``/``B4``/
``SH``), through-hole drills, silk/courtyard/fab graphics, and the ``(model …)``
3D reference are all preserved. Nets bind by pad **name**, not index.
The library's child uuids are the one thing not kept: each part gets its own
(SR-3461).

Design note (CLAUDE.md pad-rotation gotcha): each pad's local ``(at px py)``
offset is emitted un-rotated exactly as the library stores it; the footprint's
outer ``(at fx fy frot)`` carries the placement rotation. We never pre-rotate
pad offsets.
"""
from __future__ import annotations

import contextlib
import re
import uuid as _uuid
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Optional

import sexpdata
from silkrein.core import sexpr
from silkrein.core.lib_id_policy import check_lib_id, within_library
from silkrein.core.pad_rect import trapezoid_bound
from silkrein.parts.authoring.pcb import back_side as _back_side
from silkrein.parts.authoring.pcb import board_frame as _board_frame
from silkrein.parts.authoring.pcb import text_angle as _text_angle
from silkrein.parts.authoring.pcb.hole_keepout import keepout_node
from silkrein.parts.authoring.pcb.pad_offsets import entry_pads, shape_offsets
from silkrein.parts.footprints.parse import Footprint, parse_kicad_mod


class FootprintResolutionError(ValueError):
    """A ``Lib:Footprint`` id could not be resolved to a ``.kicad_mod`` on disk.

    Carries the tried search roots so the caller (build_project) can surface a
    clear "here's what I looked for" message instead of a silent substitution.

    A strict ``parse_spec`` raises one for all its parts (:meth:`for_parts`,
    #1039): ``parts`` holds every ``(ref, footprint)`` pair, and ``fp_id`` /
    ``tried`` are the first id's.
    """

    HINT = ("Check the Lib:Footprint id (KiCad's footprint chooser shows the exact "
            "library + name), or set KICAD_FOOTPRINT_DIR to the .pretty parent dir.")

    def __init__(self, fp_id: str, tried: list[str], *, message: str | None = None):
        self.fp_id = fp_id
        self.tried = tried
        self.parts: list[tuple[str, str]] = []
        super().__init__(message if message is not None else f"{self.reason()}\n{self.HINT}")

    def reason(self, where: str = "") -> str:
        """The id, ``where`` the spec names it, and what was tried for it."""
        joined = "\n  ".join(self.tried) if self.tried else "(no library roots found)"
        return f"could not resolve library footprint {self.fp_id!r}{where}. Tried:\n  {joined}"

    @classmethod
    def for_parts(cls, first: FootprintResolutionError, parts: list[tuple[str, str]],
                  reasons: list[str]) -> FootprintResolutionError:
        """One error for every part in ``parts``; ``reasons`` has a line per id."""
        err = cls(first.fp_id, first.tried, message="\n".join([*reasons, cls.HINT]))
        err.parts = parts
        return err


def is_library_footprint_id(footprint: str) -> bool:
    """A footprint value is a library reference iff it contains ``:`` — the KiCad
    ``Lib:Footprint`` separator. (The dynamic ``11d:`` resolver keys also contain
    ``:`` but are registered into the catalog before emission, so they never
    reach this path.)"""
    return isinstance(footprint, str) and ":" in footprint


# --- SR-315 through-hole catalog families (aliases to the pass-through) ------
#
# Rather than hand-roll TH land geometry (drills, courtyards, silk) — which
# would duplicate what KiCad already ships and drift from it — the SR-315 catalog
# families are implemented as ALIASES that map a friendly parametric key to a
# real ``Lib:Footprint`` id resolved through the milestone-2 pass-through. This
# gives correct pads/drills/silk/3D-model for free, stays in lock-step with the
# installed KiCad libraries, and needs zero geometry code. See PROGRESS_320.md
# for the rationale.
#
# Parametric families (``N`` = pin count):
#   DIP-<N>            -> Package_DIP:DIP-<N>_W7.62mm            (300-mil row)
#   PinHeader_1x<N>    -> Connector_PinHeader_2.54mm:PinHeader_1x<NN>_P2.54mm_Vertical
#   PinHeader_2x<N>    -> Connector_PinHeader_2.54mm:PinHeader_2x<NN>_P2.54mm_Vertical
#   ScrewTerminal_1x<N>-> TerminalBlock_Phoenix:...MKDS-1,5-<N>-5.08_1x<NN>_P5.08mm_Horizontal
# Exact-name families:
#   Potentiometer_3386 -> Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical (3-lead trimmer)
#   R_Axial_THT        -> Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal
#   C_Radial_THT       -> Capacitor_THT:CP_Radial_D5.0mm_P2.50mm  (radial electrolytic)
#   C_Disc_THT         -> Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm (disc / film)
_TH_ALIAS_EXACT: dict[str, str] = {
    "Potentiometer_3386": "Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical",
    "R_Axial_THT": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",
    "C_Radial_THT": "Capacitor_THT:CP_Radial_D5.0mm_P2.50mm",
    "C_Disc_THT": "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm",
}

_TH_ALIAS_PATTERNS = [
    (re.compile(r"^DIP-(\d+)$"),
     lambda n: f"Package_DIP:DIP-{n}_W7.62mm"),
    (re.compile(r"^PinHeader_1x(\d+)$"),
     lambda n: f"Connector_PinHeader_2.54mm:PinHeader_1x{n:02d}_P2.54mm_Vertical"),
    (re.compile(r"^PinHeader_2x(\d+)$"),
     lambda n: f"Connector_PinHeader_2.54mm:PinHeader_2x{n:02d}_P2.54mm_Vertical"),
    (re.compile(r"^ScrewTerminal_1x(\d+)$"),
     lambda n: (f"TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-{n}-5.08"
                f"_1x{n:02d}_P5.08mm_Horizontal")),
]


def resolve_th_alias(key: str) -> Optional[str]:
    """Map a friendly SR-315 TH catalog key to a real ``Lib:Footprint`` id, else None.

    Recognises the exact-name families and the parametric ``DIP-<N>`` /
    ``PinHeader_1x<N>`` / ``PinHeader_2x<N>`` / ``ScrewTerminal_1x<N>`` forms.
    Returning an id does not guarantee the footprint is installed — resolution
    (and a clear error on a miss) happens in :func:`register_library_footprint`."""
    if not isinstance(key, str):
        return None
    if key in _TH_ALIAS_EXACT:
        return _TH_ALIAS_EXACT[key]
    for pat, build in _TH_ALIAS_PATTERNS:
        m = pat.match(key)
        if m:
            return build(int(m.group(1)))
    return None


def is_th_catalog_alias(key: str) -> bool:
    """True if ``key`` is a recognised SR-315 TH catalog family alias."""
    return resolve_th_alias(key) is not None


def footprint_search_roots() -> list[Path]:
    """The on-disk ``*.pretty`` parent roots, same as ``fetch_footprint`` uses."""
    from silkrein.parts.footprints.kicad_builtin import _footprint_roots, _symbol_roots
    return _footprint_roots(_symbol_roots())


def _lazy_search_roots() -> Iterator[Path]:
    """:func:`footprint_search_roots` in the same order, listing ``/tmp`` for an
    AppImage mount (about 2 ms on a busy box, 90 % of the cost) only for a
    caller the fixed roots did not satisfy. A re-check of registered footprints
    runs on every ``parse_spec`` — over 1000 times in one schematic build."""
    from silkrein.parts.authoring.symbol_lib import _fixed_stock_library_roots
    from silkrein.parts.footprints.kicad_builtin import _footprint_roots
    fixed = _footprint_roots([r for r in _fixed_stock_library_roots() if r.is_dir()])
    yield from fixed
    yield from (r for r in footprint_search_roots() if r not in fixed)


def resolve_library_footprint_path(
    fp_id: str, *, roots: Iterable[Path] | None = None,
) -> tuple[Path | None, list[str]]:
    """``Lib:Name`` → the first matching ``<root>/<Lib>.pretty/<Name>.kicad_mod``.

    Returns ``(path_or_None, tried)`` where ``tried`` is the list of candidate
    paths checked (for a clear error message on a miss). ``roots`` is
    :func:`footprint_search_roots` (the default), from a caller that resolves
    many ids at once."""
    lib, _, name = fp_id.partition(":")
    tried: list[str] = []
    if not lib or not name:
        return None, tried
    # SR-2655: under a workspace root neither half may be a path.
    check_lib_id(fp_id, what="footprint id")
    for root in footprint_search_roots() if roots is None else roots:
        cand = root / f"{lib}.pretty" / f"{name}.kicad_mod"
        tried.append(str(cand))
        if cand.is_file():
            return within_library(cand, root / f"{lib}.pretty", lib_id=fp_id,
                                  what="footprint id"), tried
    return None, tried


def _pad_geometry(fp: Footprint) -> tuple[list, dict]:
    """Build the ``(pads, pad_meta)`` a ``FOOTPRINT_CATALOG`` entry needs.

    ``pads`` are ``(number, (x, y), (w, h))`` tuples (the shape every geometry
    consumer expects); a 90°/270° pad swaps ``(w, h)`` so the axis-aligned land
    bbox stays correct (mirrors :func:`footprint_resolver.footprint_to_catalog_entry`).
    ``pad_meta`` carries per-pad through-hole info so even the *catalog* emit path
    would render drills correctly — the verbatim path uses the raw text instead."""
    pads: list = []
    pad_meta: dict = {}
    # a mechanical pad beside numbered ones is not netlisted and has no bbox weight
    for p in entry_pads(fp.pads):
        # SR-3531: a trapezoid's box is the rectangle that holds its wide side
        # (``size`` itself for every other shape — the delta is then zero)
        w, h = trapezoid_bound(p.size_mm, p.rect_delta_mm)
        rot = p.rotation_deg % 360.0
        if rot in (90.0, 270.0):
            w, h = h, w
        pads.append((p.number, (p.position_mm[0], p.position_mm[1]), (w, h)))
        if p.pad_type in ("thru_hole", "np_thru_hole"):
            pad_meta[p.number] = {
                "pad_type": p.pad_type,
                "shape": p.shape,
                "drill_mm": p.drill_mm,
                "layers": list(p.layers) if p.layers else ["*.Cu", "*.Mask"],
            }
    return pads, pad_meta


def _custom_rows(fp: Footprint) -> dict:
    """``pad_primitives`` for the numbered custom pads of ``fp`` (#192), as
    :func:`footprint_resolver.footprint_to_catalog_entry` builds them; its
    warnings are the catalog path's, the verbatim emit writes the land as is."""
    from silkrein.parts.authoring.pcb.custom_pad import custom_pad_row
    out: dict = {}
    for p in fp.pads:
        if p.number and p.shape == "custom":
            row, _warnings = custom_pad_row(p)
            if row is not None:
                out.setdefault(p.number, []).append(row)
    return out


def build_catalog_entry(fp_id: str, path: Path) -> dict:
    """Parse ``path`` into a catalog entry that both places and emits verbatim.

    Extra keys beyond the standard ``{pads, attr, namespace}``:
      * ``pad_meta``     — per-pad TH metadata (belt-and-suspenders catalog emit)
      * ``library_fp_id``      — the lib-qualified id, emitted as the footprint name
      * ``library_source_text``— raw ``.kicad_mod`` text for verbatim emission
      * ``pad_shapes``   — ``{number: [shape, roundrect_rratio]}`` for every
        numbered pad (SR-2032): the verbatim emit writes the library's own pad
        shape, which the pad-collision test (:mod:`.pcb.pad_clash`) must judge —
        a stock ``rect`` switch or inductor land is not the catalog families'
        ``roundrect`` 0.25.
      * ``pad_angles``   — ``{number: degrees}`` for every numbered pad drawn at
        an angle that is not a multiple of 90° (SR-2032): ``pads`` keeps such a
        pad's size un-swapped, so :mod:`.pcb.pad_clash` turns its box by this on
        top of the footprint's rotation. A 90° / 270° pad is already swapped
        into ``pads`` and is not listed.
      * ``pad_shape_offsets`` — ``{number: [(x, y, w, h, dx, dy), ...]}`` for
        every numbered pad whose drill carries an ``(offset …)`` (SR-3531):
        ``pads`` keeps the pad's POSITION (its hole), and the copper sits
        ``(dx, dy)`` from it, footprint-local. A reader of pad copper iterates
        :func:`.pcb.pad_offsets.copper_pads`. Absent when no pad has one.
      * ``pad_primitives`` — ``{number: [(x, y, options, primitives), ...]}``
        for every numbered ``custom`` pad (#192), the rows the catalog path
        carries (:mod:`.pcb.custom_pad`): ``pads`` holds only the anchor, and
        the readers before the board exists read the land from these. The
        verbatim emit does not use them. Absent when no pad is custom.
    """
    # One read: pads and verbatim text must come from the same version of a
    # file that may be rewritten under us (SR-3056).
    text = path.read_text()
    fp = parse_kicad_mod(path, text=text)
    pads, pad_meta = _pad_geometry(fp)
    if not pads:
        raise FootprintResolutionError(fp_id, [f"{path} (parsed but has no numbered pads)"])
    offsets = shape_offsets(fp.pads, pads)
    primitives = _custom_rows(fp)
    held = entry_pads(fp.pads)
    return {
        "pads": pads,
        **({"pad_shape_offsets": offsets} if offsets else {}),
        **({"pad_primitives": primitives} if primitives else {}),
        "attr": fp.attr or "smd",
        "namespace": fp_id,
        "pad_meta": pad_meta,
        "pad_shapes": {p.number: [p.shape, p.roundrect_rratio] for p in held},
        "pad_angles": {p.number: p.rotation_deg % 360.0 for p in held
                       if (p.rotation_deg % 90.0) != 0.0},
        "library_fp_id": fp_id,
        "library_source_text": text,
    }


class _FromFile(dict):
    """A catalog entry :func:`register_library_footprint` read from a file —
    the only kind :func:`refresh_library_footprints` may replace (SR-3056).

    The ownership travels with the entry: a built-in family, a Phase 11d entry,
    a caller's own ``register_footprint`` or a ``{**entry, ...}`` derived from
    this one is a plain ``dict`` and is never touched."""


class _Replay:
    """An iterator's items, pulled once and replayed for every later pass."""

    def __init__(self, items: Iterator[Path]):
        self._rest = items
        self._seen: list[Path] = []

    def __iter__(self) -> Iterator[Path]:
        yield from self._seen
        for item in self._rest:
            self._seen.append(item)
            yield item


def _is_current(entry: _FromFile, roots: Iterable[Path]) -> bool:
    """Would resolving its id now read the text ``entry`` was built from?

    The content itself is compared, not ``(path, mtime, size)``: a same-size
    rewrite inside one mtime tick is invisible to a stat, and an id that now
    resolves to another file with the same text is the same footprint. Any
    failure to resolve or read is "no"; re-registering reports it."""
    try:
        path, _tried = resolve_library_footprint_path(entry["library_fp_id"], roots=roots)
        return path is not None and path.read_text() == entry["library_source_text"]
    except (OSError, ValueError):   # LibIdRefused / undecodable are ValueErrors
        return False


def _load(key: str, fp_id: str) -> None:
    """Read the file ``fp_id`` resolves to now and register it under ``key``."""
    from silkrein.parts.authoring.pcb.footprint_registry import (
        register_footprint,  # lazy: import cycle
    )

    path, tried = resolve_library_footprint_path(fp_id)
    if path is None:
        raise FootprintResolutionError(fp_id, tried)
    register_footprint(key, _FromFile(build_catalog_entry(fp_id, path)))


def refresh_library_footprints(keys) -> list[str]:
    """Re-read every catalog entry among ``keys`` that this module registered
    from a ``.kicad_mod`` which has since been rewritten, shadowed by another
    file on the search roots, or removed (SR-3056); return the keys that changed.

    ``parse_spec`` calls this once per spec, so a long-lived server answers as
    a fresh process would. An entry whose file is gone or no longer parses is
    removed, not kept: registering the id again then raises what a fresh
    process raises. The geometry caches in :mod:`.pcb.footprint_geom` compare
    the source text they were computed from, so they follow the new entry."""
    from silkrein.parts.authoring.pcb.footprint_catalog import (
        FOOTPRINT_CATALOG,  # lazy: import cycle
    )

    catalog = FOOTPRINT_CATALOG
    held = {k: catalog[k] for k in keys
            if isinstance(k, str) and isinstance(catalog.get(k), _FromFile)}
    if not held:
        return []
    roots = _Replay(_lazy_search_roots())
    changed: list[str] = []
    for key, entry in held.items():
        if _is_current(entry, roots):
            continue
        catalog.pop(key, None)
        changed.append(key)
        # A failure leaves it unregistered; the caller that needs it registers
        # it again and gets the error.
        with contextlib.suppress(Exception):
            _load(key, entry["library_fp_id"])
    return changed


def register_library_footprint(fp_id: str, *, catalog_key: Optional[str] = None) -> str:
    """Resolve + register ``fp_id`` into ``FOOTPRINT_CATALOG``; return the key.

    ``catalog_key`` (default ``fp_id``) is the key the entry is registered under
    — used by the SR-315 TH aliases so a friendly key (``DIP-8``) registers the
    resolved library footprint (``Package_DIP:DIP-8_W7.62mm``) while the emitted
    footprint still carries the real lib-qualified name.

    Idempotent while the file behind the id is unchanged; a rewritten file is
    read again (:func:`refresh_library_footprints`). A key this module did not
    register — a built-in family, a caller's own entry — is a no-op. Raises
    :class:`FootprintResolutionError` on a miss (no silent substitution)."""
    from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
    key = catalog_key or fp_id
    refresh_library_footprints((key,))
    if key not in FOOTPRINT_CATALOG:
        _load(key, fp_id)
    return key


def register_th_alias(alias_key: str) -> str:
    """Register a SR-315 TH catalog alias (``DIP-8``, ``PinHeader_1x04``, …).

    Resolves the alias to a real ``Lib:Footprint`` id and registers it under the
    friendly ``alias_key``. Raises :class:`FootprintResolutionError` if the alias
    is unknown or the resolved footprint isn't installed."""
    lib_id = resolve_th_alias(alias_key)
    if lib_id is None:
        raise FootprintResolutionError(alias_key, ["not a known TH catalog alias"])
    return register_library_footprint(lib_id, catalog_key=alias_key)


# --- verbatim emission -----------------------------------------------------


def _sym(name: str) -> sexpdata.Symbol:
    return sexpdata.Symbol(name)


def _fmt_atom(a) -> str:
    if isinstance(a, sexpdata.Symbol):
        return a.value()
    if isinstance(a, bool):
        return "yes" if a else "no"
    if isinstance(a, int):
        return str(a)
    if isinstance(a, float):
        s = f"{a:.6f}".rstrip("0").rstrip(".")
        return "0" if s in ("", "-0") else s
    return _quote(str(a))


# KiCad refuses to load a board with a raw line break inside a quoted string
# (measured, 10.0: ``Failed to load board``), and our parser reads one back
# without complaint. A library's multi-line text is stored escaped
# (``(fp_text_box "Main\nport" …)``) and has to be written back that way (SR-3512).
# Since SR-3518 the writer is the one every emitter shares.
_quote = sexpr.quote


def _dump_node(node, level: int) -> str:
    """Serialize a parsed S-expr node to KiCad-style tab-indented text.

    Leading scalar atoms ride the head line (``(pad "1" thru_hole roundrect``);
    every list child nests one tab deeper on its own line. Not byte-identical to
    KiCad's own writer, but structurally faithful and round-trip parseable —
    "verbatim-equivalent" per the issue."""
    tab = "\t" * level
    if not isinstance(node, list):
        return tab + _fmt_atom(node)
    if not node:
        return tab + "()"
    inline = [_fmt_atom(node[0])]
    i = 1
    while i < len(node) and not isinstance(node[i], list):
        inline.append(_fmt_atom(node[i]))
        i += 1
    line = tab + "(" + " ".join(inline)
    child_lines: list[str] = []
    while i < len(node):
        child = node[i]
        if isinstance(child, list):
            child_lines.append(_dump_node(child, level + 1))
        else:  # a scalar following a list child (rare) — own line
            child_lines.append("\t" * (level + 1) + _fmt_atom(child))
        i += 1
    if child_lines:
        return line + "\n" + "\n".join(child_lines) + "\n" + tab + ")"
    return line + ")"


# Footprint-level nodes that describe the *library template* instance and must
# be replaced with this board placement's own values.
_DROP_FP_LEVEL = {"version", "generator", "generator_version", "layer",
                  "uuid", "at", "tstamp", "path", "sheetname", "sheetfile"}

# --- SR-491 / SR-3506 back-side emission ---------------------------------------
#
# Library footprints are stored front-side. A part placed on ``B.Cu`` gets what
# KiCad's own flip would write: side layers swapped (SR-491 — or its copper is on
# the FRONT and shorts whatever is above it) and every footprint-local ``y`` and
# angle negated (SR-3506 — or its land pattern is the mirror image of the
# package). The transform is :func:`.pcb.back_side.flip_node`.


def _flip_to_back(node) -> None:
    """Move a parsed footprint child to the back side, in place."""
    _back_side.flip_node(node, _sym)


def _mark_dnp(kept: list) -> None:
    """Add ``dnp`` to the footprint's ``(attr …)`` node (one is added when the
    library footprint has none)."""
    attr = next((c for c in kept if isinstance(c, list)
                 and sexpr.tag_of(c) == "attr"), None)
    if attr is None:
        kept.insert(0, [_sym("attr"), _sym("dnp")])
    elif not any(str(t) == "dnp" for t in attr[1:]):
        attr.append(_sym("dnp"))


# --- SR-3461 per-instance child UUIDs ------------------------------------------
#
# A ``.kicad_mod`` carries one ``(uuid …)`` per pad, property and graphic. Kept
# as they are, every part on the same library footprint shares all of them, and
# KiCad resolves a DRC item by uuid: a violation at one part is reported with
# another part's reference, net, layer and position.

_UUID_TAGS = ("uuid", "tstamp")     # ``tstamp`` is the KiCad 6 / 7 spelling


def _instance_uuid(ref: str, library_uuid: str, repeat: int = 0) -> str:
    """The uuid of one library child on the part ``ref``: a UUID-5 over the
    part's reference and the library's own uuid for the child, so it is the
    same on every build and survives a reordering of the library file.

    Same construction as the catalog emitter's
    ``pcb.sexpr_emit._deterministic_uuid`` (which this package may not import).
    The ``:lib:`` seed keeps it apart from that emitter's ``<ref>:pad:<n>`` /
    ``<ref>:courtyard`` seeds — ``placement_board._is_emitted_envelope`` tells
    an emitted courtyard from a drawn one by the latter. ``repeat`` separates a
    uuid the library file itself uses more than once."""
    seed = f"{ref}:lib:{library_uuid}" + (f":{repeat}" if repeat else "")
    return str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"kicad_mcp://{seed}"))


def _rekey_child_uuids(nodes: list, ref: str) -> None:
    """Replace every uuid under ``nodes`` with the part's own, in place, and
    carry a ``(group … (members …))`` list over to the new values."""
    seen: dict[str, int] = {}
    stack = [n for n in reversed(nodes) if isinstance(n, list)]
    while stack:                                   # document order
        node = stack.pop()
        tag = sexpr.tag_of(node)
        if tag in _UUID_TAGS and len(node) == 2 and not isinstance(node[1], list):
            lib = str(sexpr._sym(node[1]) or node[1])
            node[1] = _instance_uuid(ref, lib, seen.get(lib, 0))
            seen[lib] = seen.get(lib, 0) + 1
            continue
        if tag == "members":
            for i, atom in enumerate(node[1:], start=1):
                if not isinstance(atom, list):
                    node[i] = _instance_uuid(ref, str(sexpr._sym(atom) or atom))
            continue
        stack.extend(c for c in reversed(node) if isinstance(c, list))


def _place_board_frame_children(kept: list, part, bx: float, by: float, brot: float) -> None:
    """SR-3511: a keep-out ``(zone …)`` and a ``(point …)`` are stored in BOARD
    coordinates (:mod:`.pcb.board_frame`); move the library's footprint-local
    ones to where the part is. One the library gives no uuid (every ``point``,
    a KiCad 6 zone) gets the part's own, or KiCad invents a new one on every
    load and a DRC item naming it cannot be found again."""
    back = _back_side.is_back(part)
    unnamed: dict[str, int] = {}
    for c in kept:
        if not _board_frame.place_node(c, (float(bx), float(by)), float(brot or 0.0), back=back):
            continue
        if not any(isinstance(k, list) and sexpr.tag_of(k) in _UUID_TAGS for k in c):
            tag = sexpr.tag_of(c)
            nth = unnamed.get(tag, 0)
            unnamed[tag] = nth + 1
            c.append([_sym("uuid"), _instance_uuid(part.ref, f"{tag}:{nth}")])


#: A footprint's two named texts, in the KiCad 6 / 7 spelling and as the field they are now.
_NAMED_TEXTS = {"reference": "Reference", "value": "Value"}


def _as_field(node):
    """An ``(fp_text reference …)`` / ``(fp_text value …)`` as the ``property`` it is since
    KiCad 8; any other node as it is. A bare ``hide`` is the old ``(hide yes)``."""
    if sexpr.tag_of(node) != "fp_text" or len(node) < 3:
        return node
    name = _NAMED_TEXTS.get(str(sexpr._sym(node[1]) or node[1]))
    if name is None:
        return node
    return [_sym("property"), name, node[2],
            *([_sym("hide"), _sym("yes")] if sexpr._sym(a) == "hide" else a for a in node[3:])]


def _name_the_part(kept: list, part) -> list:
    """``kept`` with the part's reference and value written into it (#1203).

    KiCad 6 and 7 store the two as ``(fp_text reference …)`` / ``(fp_text value …)``,
    KiCad 8 on as ``(property "Reference" …)`` / ``(property "Value" …)``. KiCad reads
    either on a board, but the board readers here look for the property, so the old
    form is written as the new one, at the library's place and with its own look: what
    KiCad itself writes when it saves such a footprint. A file with neither form
    gets a hidden property; KiCad would otherwise call the part ``""``."""
    wanted = {"Reference": str(part.ref), "Value": str(part.value)}
    out = [_as_field(c) for c in kept]
    have = set()
    for c in out:
        if (sexpr.tag_of(c) == "property" and len(c) >= 3
                and isinstance(c[1], str) and c[1] in wanted):
            c[2] = wanted[c[1]]
            have.add(c[1])
    side = "B" if _back_side.is_back(part) else "F"
    missing = [
        [_sym("property"), name, text, [_sym("at"), 0, 0], [_sym("layer"), f"{side}.Fab"],
         [_sym("hide"), _sym("yes")],
         [_sym("uuid"), f"property:{name}"]]     # _rekey_child_uuids makes it the part's
        for name, text in wanted.items() if name not in have]
    return [*missing, *out]


#: A property KiCad itself writes as a name and a value alone: it is no text of the board.
_NOT_A_TEXT = "ki_fp_filters"


def _place_the_fields(kept: list, part) -> None:
    """Give each property of ``kept`` that has no position one, in place, and hide it (#1249).

    KiCad draws such a field at the part's origin, visible, on ``F.Fab``: the library's
    ``(property "MPN" "…")`` was printed once per part. It is written as
    :func:`_name_the_part` writes a missing name. A layer or ``(hide …)`` the file does
    give stays."""
    side = "B" if _back_side.is_back(part) else "F"
    for c in kept:
        if (sexpr.tag_of(c) != "property" or len(c) < 3 or sexpr.first(c, "at") is not None
                or str(sexpr._sym(c[1]) or c[1]) == _NOT_A_TEXT):
            continue
        name = str(sexpr._sym(c[1]) or c[1])
        given = {sexpr.tag_of(k) for k in c[3:] if isinstance(k, list)}
        new = {"at": [0, 0], "layer": [f"{side}.Fab"], "hide": [_sym("yes")]}
        c[3:3] = [[_sym(tag), *value] for tag, value in new.items() if tag not in given]
        if given.isdisjoint(_UUID_TAGS):
            c.append([_sym("uuid"), f"property:{name}"])    # as in _name_the_part


def _kicad_5_error(fp_ids: Iterable[str]) -> FootprintResolutionError:
    """The refusal of footprint files whose first word is ``module`` (#1203)."""
    fp_ids = list(fp_ids)
    many = len(fp_ids) > 1
    msg = (f"library footprint{'s' if many else ''} {', '.join(map(repr, fp_ids))} "
           f"{'are' if many else 'is'} in the KiCad 5 format: "
           f"{'their files start' if many else 'its file starts'} with "
           "(module …) and a board needs (footprint …). KiCad 6 and later formats are "
           "accepted. Convert the library with `kicad-cli fp upgrade <library>.pretty`, "
           "or open the footprint in KiCad's Footprint Editor and save it.")
    return FootprintResolutionError(fp_ids[0], [], message=msg)


def kicad_5_footprint_error(parts) -> FootprintResolutionError | None:
    """The one refusal for every part of ``parts`` whose registered library footprint is a
    KiCad 5 ``(module …)`` file, ``None`` when there is none: what
    :func:`emit_library_footprint` raises, from the catalog alone (#1250).

    ``.parts`` holds the ``(ref, footprint)`` pairs."""
    from silkrein.parts.authoring.pcb.footprint_catalog import (
        FOOTPRINT_CATALOG,  # lazy: import cycle
    )
    held = {p.footprint: FOOTPRINT_CATALOG.get(p.footprint) or {} for p in parts}
    old = {key: cat.get("library_fp_id", key) for key, cat in held.items()
           if _MODULE_FILE.match(cat.get("library_source_text") or "")}
    if not old:
        return None
    err = _kicad_5_error(dict.fromkeys(old.values()))
    err.parts = list(dict.fromkeys(
        (str(p.ref), str(p.footprint)) for p in parts if p.footprint in old))
    return err


_MODULE_FILE = re.compile(r"\s*\(\s*module\b")


def emit_library_footprint(part, cat: dict, pad_net_assignments: dict,
                           bx: float, by: float, brot: float, fp_uuid: str) -> str:
    """Render a resolved library footprint as a board ``(footprint …)`` block.

    ``cat`` is the entry :func:`build_catalog_entry` registered (carries
    ``library_source_text``). ``pad_net_assignments[pad_name]`` = ``(net_id,
    net_name)`` — nets bind by pad NAME. ``(bx, by, brot)`` is the board pose;
    ``brot`` goes on the footprint's outer ``(at …)`` (pad offsets stay local).
    The two kinds of child a board stores in board coordinates — keep-out zones
    and ``point`` items — are moved to that pose here (SR-3511).
    """
    root = sexpr.loads(cat["library_source_text"])
    if sexpr.tag_of(root) == "module":
        raise _kicad_5_error([cat.get("library_fp_id", part.footprint)])
    if sexpr.tag_of(root) != "footprint":
        raise FootprintResolutionError(
            cat.get("library_fp_id", part.footprint),
            ["source text did not parse as a (footprint …) block"])

    fp_id = cat["library_fp_id"]
    children = list(root[2:])
    kept = [c for c in children
            if not (isinstance(c, list) and sexpr.tag_of(c) in _DROP_FP_LEVEL)]
    if (area := keepout_node(part)) is not None:            # #1302, moved with the others
        kept.append(area)

    # SR-491 / SR-3506: library footprints are stored front-side; a part on the back
    # gets KiCad's flip. First, so the pad angles below are the flipped ones
    # (back: footprint rotation MINUS the library's own pad angle).
    back = _back_side.is_back(part)
    if back:
        for c in kept:
            _flip_to_back(c)

    kept = _name_the_part(kept, part)
    _place_the_fields(kept, part)
    # Inject per-pad nets in place.
    for c in kept:
        if not isinstance(c, list):
            continue
        tag = sexpr.tag_of(c)
        if tag == "pad":
            pad_name = str(c[1]) if len(c) >= 2 else ""
            assign = pad_net_assignments.get(pad_name)
            if assign is not None:
                net_id, net_name = assign
                c.append([_sym("net"), int(net_id), str(net_name)])
            # SR-1253: a pad's ``(at x y angle)`` angle is ABSOLUTE in KiCad's file
            # format — the footprint rotation moves the pad's centre, the pad's
            # own angle orients its shape. A stock library stores pads at 0°, so
            # under a rotated outer ``(at … brot)`` the shapes stayed world-
            # aligned while their centres swung round (TPS62130 C1, a 1210 at
            # −120°: upright pads off a diagonal body). Mirror the catalog
            # emitter (``sexpr_emit._emit_pad``): add the footprint rotation to
            # every pad angle, normalised to [0, 360), omitted at 0 so unrotated
            # parts stay byte-identical. Local offsets are NOT rotated.
            if brot:
                at = sexpr.first(c, "at")
                if at is not None and len(at) >= 3:
                    local = float(at[3]) if len(at) >= 4 else 0.0
                    ang = (local + float(brot)) % 360.0
                    del at[3:]
                    if ang:
                        at.append(ang)
        # SR-3556: a text's angle is absolute too (``fp_text_box`` is not: SR-3527).
        # Value and Reference are set above; a front-side part at rotation 0
        # keeps the library's node as it is.
        _text_angle.store_text_angle(c, brot, back=back)

    # SR-2607: a DNP part is DNP on the board too — ``pcb export pos
    # --exclude-dnp`` reads the footprint, the BOM reads the symbol.
    if getattr(part, "dnp", False):
        _mark_dnp(kept)

    # SR-3461: the library's child uuids are the template's, not this part's.
    _rekey_child_uuids(kept, part.ref)
    # SR-3511: after the rekey, so the uuids it adds are not hashed a second time.
    _place_board_frame_children(kept, part, bx, by, brot)

    at_node = [_sym("at"), float(bx), float(by)]
    if brot:
        at_node.append(float(brot))
    new_root = [
        _sym("footprint"), fp_id,
        [_sym("layer"), str(part.layer)],
        [_sym("uuid"), fp_uuid],
        at_node,
        *kept,
    ]
    return _dump_node(new_root, 1)


__all__ = [
    "FootprintResolutionError",
    "is_library_footprint_id",
    "resolve_library_footprint_path",
    "register_library_footprint",
    "refresh_library_footprints",
    "resolve_th_alias",
    "is_th_catalog_alias",
    "register_th_alias",
    "build_catalog_entry",
    "emit_library_footprint",
    "kicad_5_footprint_error",
]
