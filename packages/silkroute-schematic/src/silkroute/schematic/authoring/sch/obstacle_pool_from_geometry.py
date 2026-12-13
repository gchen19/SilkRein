"""Build an :class:`ObstaclePool` directly from the in-memory IR.

The honest-cost oracle in the refine passes pays a full ``serialize`` +
``sexpdata.loads`` (~8 ms) per candidate just to re-derive obstacle geometry it
already has in the ``Geometry``/``parts``/``catalog`` IR.  This module skips that
round-trip: it constructs the SAME synthetic s-expression nodes the serializer
would emit (node-by-node) and feeds them through the EXISTING parser
``_register_*`` helpers, so every bbox formula is reused unchanged.

Contract (``tests/test_pool_from_geometry.py``): on every fixture the pool built
here must be IDENTICAL to ``build_pool_from_sch(serialize(...))`` — same lex,
same honest cost, same obstacle multiset.  It is purely additive: nothing in the
production path imports it yet.

Side effect (intentional, to stay faithful): like ``serialize``, it runs
``_joint_relocate_boxed_ics``, which mutates blocking power symbols' ``sym_at`` /
``stub`` in place.  That pass is idempotent (it relocates the same blocker to the
same spot regardless of starting state), so repeated calls on one geometry don't
drift, and the mutation is EXACTLY the one ``serialize`` already applies — so a
caller that swaps a ``serialize``+reparse oracle for this is behaviour-preserving.

It mirrors ``sch_gd/serialize.py::serialize`` exactly:
  * subsystem boxes  → ``_register_sheet_rectangle`` + ``_register_textbox``
  * part symbols     → ``_register_symbol`` (+ property-text inside it)
  * power symbols    → ``_register_symbol`` (power branch)
  * PWR_FLAGs        → ``_register_symbol`` (power branch)
  * wires            → ``_register_wire``
  * labels           → ``_register_label``
  * no-connects      → ``_register_no_connect``

The serializer formats coordinates with ``%.4f`` (and grid-snaps power/label/
no-connect positions via ``_snap``); we reproduce both so the float values that
reach the parser match byte-for-byte.
"""
from __future__ import annotations

import functools
import os
from contextlib import suppress
from typing import Optional

import sexpdata
from sexpdata import Symbol as S
from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkroute.parts.authoring.symbol_lib import lib_symbols_body_style

from ..sch.emit import emit_subsystem_box
from ..sch.label_geometry import emitted_field_justify, power_value_text_anchor
from ..sch.power_symbols import power_symbol_for
from ..sch.text_layout import property_offsets
from . import obstacle_pool_parser as _p
from .obstacle_pool import Kind, ObstaclePool

_GRID_MM = 1.27


def _snap(pt: tuple[float, float]) -> tuple[float, float]:
    return (round(pt[0] / _GRID_MM) * _GRID_MM, round(pt[1] / _GRID_MM) * _GRID_MM)


def _q(v: float) -> float:
    """Round to 4 decimals — the precision the serializer's ``%.4f`` emits and
    the parser then reads back via ``float(...)``."""
    return round(float(v), 4)


def _effects(font_h: float = 1.27, *, justify: Optional[list[str]] = None,
             hide: bool = False, bold: bool = False) -> list:
    """Build an ``(effects (font (size H H)[ (bold yes)]) [(justify …)] [(hide yes)])``
    node mirroring the serializer's emitted effects clauses."""
    font = [S("font"), [S("size"), font_h, font_h]]
    if bold:
        font.append([S("bold"), S("yes")])
    eff = [S("effects"), font]
    if justify:
        eff.append([S("justify"), *[S(tok) for tok in justify]])
    if hide:
        eff.append([S("hide"), S("yes")])
    return eff


def _property(name: str, value: str, at: tuple[float, float, float],
              *, justify: Optional[list[str]] = None, hide: bool = False) -> list:
    return [
        S("property"), name, value,
        [S("at"), _q(at[0]), _q(at[1]), int(at[2])],
        _effects(justify=justify, hide=hide),
    ]


@functools.lru_cache(maxsize=16)
def _parse_lib(lib_text: str):
    """Parse the ``lib_symbols`` block → (body_bboxes_local, pin_table,
    unit_bodies, unit_pins) — the last two are ``build_pool_from_sch``'s per-unit
    maps for MULTI-unit symbols (SR-2246; empty for single-unit catalogs).

    Content-keyed cache: the lib block depends only on the catalog's symbol set,
    which is fixed across a refine pass's hundreds of pool builds, so this — the
    dominant per-call cost (a ~7 ms ``sexpdata.loads`` of the whole lib block) —
    is paid once per distinct catalog. The returned dicts are treated read-only by
    the ``_register_*`` consumers, so sharing them across calls is safe."""
    lib_block = lib_symbols_body_style(sexpdata.loads(lib_text))   # SR-1785
    return (_p._lib_symbol_body_bbox_local(lib_block), _p._lib_symbol_pins(lib_block),
            *_p._lib_symbol_unit_geometry(lib_block),
            _p._lib_symbol_body_ink_local(lib_block))   # SR-2419


def _extra_unit_nodes(part, catalog, lib_id: str, unit: int, mirror) -> list:
    """The coincident (or SR-658-offset) ``(symbol …)`` nodes ``emit_part_symbol``
    writes for ``part.extra_units`` after the primary unit (SR-2246): own unit,
    the body-relative default fields, both hidden. Empty for a single-unit part."""
    from ..sch.geometry import unit_world_offsets
    extras = [int(u) for u in (getattr(part, "extra_units", ()) or ()) if int(u) != unit]
    if not extras:
        return []
    offsets = unit_world_offsets(part, catalog)
    nodes = []
    for u in extras:
        dx, dy = offsets.get(u, (0.0, 0.0))
        at = (part.at_mm[0] + dx, part.at_mm[1] + dy) if (dx or dy) else part.at_mm
        (roff, rj), (voff, vj) = property_offsets(
            part.rotation_deg, catalog.body_bbox(lib_id))
        rj, vj = (emitted_field_justify(j, field_angle=0, symbol_rot=part.rotation_deg,
                                        symbol_mirror=mirror) for j in (rj, vj))
        node = [S("symbol"), [S("lib_id"), lib_id],
                [S("at"), _q(at[0]), _q(at[1]), int(part.rotation_deg)]]
        if mirror is not None:
            node.append([S("mirror"), S(mirror)])
        node += [[S("unit"), u],
                 _property("Reference", str(part.ref),
                           (at[0] + roff[0], at[1] + roff[1], 0),
                           justify=str(rj).split() if rj else None, hide=True),
                 _property("Value", str(part.value),
                           (at[0] + voff[0], at[1] + voff[1], 0),
                           justify=str(vj).split() if vj else None, hide=True)]
        nodes.append(node)
    return nodes


_EPS = 1e-6


class PartRegistryCache:
    """Per-descent memo of ``_register_symbol``'s obstacle output for the
    REGULAR part symbols emitted by :func:`build_pool_from_geometry`
    (S6-b1, SR-197).

    Every candidate in a legibility-refine descent rebuilds the whole pool
    to score it, yet a cap-nudge candidate moves ONE cap (plus a handful of
    neighbors whose annotation overrides flip). The other ~N−1 parts emit
    byte-identical obstacles frame after frame. ``_register_symbol`` for one
    part is a PURE function of the synthetic node — ``lib_id``, the part
    ``(at, rot)``, and the Reference/Value ``(text, position, justify)`` —
    plus ``sym_idx`` (which seeds every obstacle uuid) and the descent-fixed
    catalog tables / measurement flags. Key on exactly that surface and, on
    a hit, re-add the cached obstacles instead of re-parsing the node.

    Cached obstacles are SHARED, not copied: :class:`Obstacle` is a frozen
    dataclass and the part kinds this caches (BODY, PIN_TEXT/TIP/STUB,
    property FREE_TEXT) carry only immutable fields — no ``bbox_at_rotation``
    dict — so re-adding one object to a fresh pool cannot couple frames. The
    scorer reads obstacles; nothing on this path mutates them.

    ``sym_idx`` is part of the key (not merely asserted): it seeds the uuids,
    so a part re-emitted at a different ``sym_idx`` would produce DIFFERENT
    obstacles; the key mismatch full-recomputes. In practice ``sym_idx`` is
    stable across a descent (sorted refs, stable subsystem-box count).

    Shadow gate (development): ``KICAD_MCP_POOL_CACHE_SHADOW=N`` forces the
    real registration on every Nth cache hit and asserts the fresh obstacle
    list equals the cached one (frozen-dataclass ``==`` covers uuid + kind +
    name + anchor + bbox + order). N=1 is the per-part soak.
    """

    __slots__ = ("_entries", "_others", "_shadow_countdown", "_shadow_every", "hits",
                 "misses", "other_hits", "other_misses", "shadow_asserts")

    def __init__(self) -> None:
        self._entries: dict = {}
        self._others: dict = {}
        self.hits = 0
        self.misses = 0
        self.other_hits = 0
        self.other_misses = 0
        self.shadow_asserts = 0
        self._shadow_every = int(os.environ.get(
            "KICAD_MCP_POOL_CACHE_SHADOW", "0") or 0)
        self._shadow_countdown = self._shadow_every

    def get(self, key):
        return self._entries.get(key)

    def put(self, key, obstacles) -> None:
        self._entries[key] = obstacles

    def register(self, pool, key, emit) -> None:
        """Add to ``pool`` what ``emit()`` registers, from the memo when ``key`` was
        seen (SR-3044: the power symbols, wires, labels, no-connects and frame boxes,
        which a nudge leaves as unmoved as it leaves the other parts). ``key`` must
        be everything ``emit`` reads, the index that seeds the uuids included. A
        label's ``bbox_at_rotation`` table is shared with it; nothing writes one.
        Counted apart from the parts (``hits`` / ``misses`` / ``_entries``)."""
        cached = self._others.get(key)
        if cached is not None and not self.verify_due():
            for ob in cached:
                pool.add(ob)
            self.other_hits += 1
            return
        mark = pool.mark()
        emit()
        fresh = tuple(pool.obstacles_since(mark))
        if cached is None:
            self._others[key] = fresh
            self.other_misses += 1
            return
        assert cached == fresh, (
            f"PartRegistryCache shadow: cached obstacles diverged for {key!r}")
        self.other_hits += 1
        self.shadow_asserts += 1

    def verify_due(self) -> bool:
        """True when a shadow recompute is due on THIS cache-hit — forces the
        miss path so the caller can assert cached == fresh. Always False when
        the shadow env is unset, so hits replay directly."""
        if not self._shadow_every:
            return False
        self._shadow_countdown -= 1
        if self._shadow_countdown > 0:
            return False
        self._shadow_countdown = self._shadow_every
        return True


def _part_reg_key(sym_idx, lib_id, ref, value, at, rot, rpos, rj, vpos, vj,
                  mirror=None):
    """The exact input surface of a regular part's ``_register_symbol`` call,
    quantized to the ``%.4f`` the synthetic node carries so two positions that
    round to the same node hit. Excludes the descent-fixed catalog tables and
    measurement flags (constant per :class:`PartRegistryCache` lifetime).

    ``mirror`` is part of that surface (SR-399): since the parser stopped dropping
    ``(mirror …)`` on single-unit symbols, two otherwise-identical placements
    that differ only in reflection produce DIFFERENT obstacles, so a key without
    it would replay the wrong cached set when a lever flips a part's mirror.
    """
    return (
        sym_idx, lib_id, ref, value,
        _q(at[0]), _q(at[1]), rot,
        _q(rpos[0]), _q(rpos[1]), (str(rj) if rj else None),
        _q(vpos[0]), _q(vpos[1]), (str(vj) if vj else None),
        mirror,
    )


def _remember(part_cache, pool, key, emit) -> None:
    """``emit()``, through the caller's :class:`PartRegistryCache` when it has one."""
    if part_cache is None:
        emit()
    else:
        part_cache.register(pool, key, emit)


def _register_geometry_labels(geometry, pool, label_idx: int, flag_nets=frozenset(),
                              part_cache: PartRegistryCache | None = None) -> int:
    """Register ``geometry.labels`` as ``serialize`` emits them; returns the next
    ``label_idx``.

    ``flag_nets`` (SR-2959) are the nets whose labels the emit draws as a FLAG — a
    ``global_label`` / ``hierarchical_label``, the hex outline 3.35 mm longer than the
    text (``Geometry.hex_label_nets``: a sub-sheet's cross-sheet nets and its
    single-pin promoted ones). Their labels register as ``Kind.GLOBAL_LABEL`` so the
    box is the one ``build_pool_from_sch`` gives the shipped file. Empty (the default,
    and every single-sheet build) registers every label as plain text, as before —
    a caller that scores "the sheet as it ships" on a sub-sheet must pass them, or a
    glyph drawn on a flag's outline past the end of its text is priced as clear."""
    for lab in geometry.labels:
        at = _snap(lab.at)
        just = getattr(lab, "justify", "") or "left"
        net, flag, rot = str(lab.net), str(lab.net) in flag_nets, int(lab.rotation)
        toks = [just, "bottom"] if getattr(lab, "raised", False) else [just]   # SR-3146

        def emit(net=net, flag=flag, rot=rot, at=at, toks=toks, label_idx=label_idx):
            node = [
                S("global_label" if flag else "label"), net,
                [S("at"), _q(at[0]), _q(at[1]), rot],
                _effects(justify=toks),
            ]
            _p._register_label(node, pool, label_idx=label_idx,
                               kind=Kind.GLOBAL_LABEL if flag else Kind.LABEL)
        _remember(part_cache, pool, ("label", label_idx, net, flag, at, rot, *toks), emit)
        label_idx += 1
    return label_idx


def build_pool_from_geometry(
    geometry,
    parts: dict,
    catalog,
    *,
    driven_power_nets=frozenset(),
    destack: bool = True,
    with_segments: bool = False,
    part_cache: Optional["PartRegistryCache"] = None,
    subsys_boxes_override: dict | None = None,
    horizontal_fields: bool = False,
    ann_overrides_override: dict | None = None,
    drop_hidden_pin_names: bool = False,
    ship_glyph_passes: bool = False, flag_nets=frozenset(),
):
    """Construct an :class:`ObstaclePool` equivalent to
    ``build_pool_from_sch(serialize(geometry, parts, catalog,
    driven_power_nets=...))`` without serializing to text + reparsing.

    ``drop_hidden_pin_names`` (default False — ``build_pool_from_sch``'s default)
    is that function's flag of the same name: no PIN_TEXT obstacle for a symbol
    whose pin names KiCad does not draw. ``score_schematic`` has scored with it
    ON since SR-1290, so a gate that means "the sheet as ``score_schematic`` sees
    it" must pass True (SR-2002: a ``Conn_01x05`` power pin's new stub was charged
    a ``wire_over_pin_text`` on a hidden ``Pin_2``). It is not part of
    ``part_cache``'s key — hold it constant over a cache's lifetime.

    ``destack`` (default True — the ``serialize`` default): forwarded to
    ``_annotation_overrides``. The final-emit / honest-floor callers keep the
    default; the legibility-refine ``_score`` loop serializes with
    ``destack_annotations=False`` (annotation placement byte-stable across the
    descent), so it passes ``destack=False`` to stay byte-identical to its old
    serialize→reparse oracle.

    A de-stacked ``PWR_FLAG`` is ALWAYS modelled at the rotation ``serialize``
    actually emits it at (rot 180 when its stub descends into the anchor,
    #111c), so this pool stays byte-identical to
    ``build_pool_from_sch(serialize(...))``. That equivalence is the whole
    point of this function and ``test_pool_from_geometry`` enforces it —
    measured (SR-1117), 2 of its 8 fixtures carry a rot-180 de-stacked flag
    (``crystal_load_caps``, ``crystal_rotated``), so the faithful branch is a
    live gated path and not a default nothing reaches.

    That used to be a ``flag_rot_faithful`` keyword (SR-1117 deleted it). The
    rotation SEARCH and the ship-frame gates passed False to keep a flat rot-0
    flag model, because a faithful search once flipped ``i2c_pullup_pair``'s
    +3V3 rail glyph rot 90→0 into C1's "100nF" Value (1.82 mm² HARD). SR-622
    re-measured that at 2026-08-16 main: the regression is gone
    (SR-692/SR-656/SR-915/SR-126 moved the ground) and the faithful search instead
    CLEARS the ``same_net_power_symbol_overlap`` stacked-glyph cosmetics on
    6 of 7 affected fixtures, lethal/HARD/soft held everywhere
    (``timer_555_pwm`` trades its 2.45 mm² stack for 0.33 mm² of sub-threshold
    grazes — accepted, severity-weighted improvement), so ``2ac65b12`` removed
    all three False call sites. The knob went with them: its False model was
    deliberately NOT serialize-faithful, i.e. the negation of this function's
    only contract, so keeping it would have meant pinning a known-wrong pool
    with a test. Re-opening the split means reverting SR-622 — the seven goldens
    it re-recorded have to move back in the same commit.

    ``with_segments`` (default False): also return the wire-segment list
    ``[(a, b), …]`` (raw ``%.4f`` endpoints, degenerate segments dropped) —
    byte-identical to ``parse_wire_segments(serialize(...))`` because it is
    collected from the SAME synthetic wire nodes. Lets a caller feed both
    ``pool`` and ``segs`` to ``detect_wire_hygiene`` with zero extra parse.
    Returns ``(pool, segments)`` when set, else just ``pool``.

    ``part_cache`` (default None ⇒ today's path byte-identical): a
    :class:`PartRegistryCache` owned by the caller (one per descent). When
    present, regular part symbols reuse cached ``_register_symbol`` obstacles
    for unmoved parts — see that class. Byte-identical by construction.

    ``horizontal_fields`` (SR-656, default False ⇒ byte-identical): model each
    part's Reference/Value field at the angle ``emit_part_symbol`` writes under
    the SHIP frame's ``horizontal_fields=True`` (90 on a 90°/270° body, so the
    text renders horizontal), instead of the score frame's fixed 0. The two
    frames genuinely diverge — the widened horizontal text is what ships — so a
    ship-frame gate (``serialize._repair_ship_annotation_overlaps``) must score
    the pool at THIS angle or it measures a file the user never gets. Constant
    per :class:`PartRegistryCache` lifetime (like ``destack``), so the cache key
    doesn't carry it.

    ``ann_overrides_override`` (SR-656, default None ⇒ byte-identical): use these
    Reference/Value overrides VERBATIM instead of replaying
    ``_joint_relocate_boxed_ics`` + ``_annotation_overrides``. A mid-serialize
    caller has already run both on its geometry (re-running the joint relocate
    would double-mutate power symbols) and needs candidate override sets scored
    exactly as they would emit.

    ``ship_glyph_passes`` (SR-2034, default False ⇒ byte-identical): also run the
    two power-glyph actors the SHIP frame adds (``golden.SERIALIZE_KW``:
    ``relocate_crossing_stubs`` + ``pierce_clear``), in the order and at the
    point ``serialize`` runs them, so the pool models the glyphs where the
    shipped file draws them. Without it the pool is ``serialize()`` with both
    off, and a glyph-pierce count taken on it is the count BEFORE the
    serializer's own pierce-clear actor has re-faced anything — measured on
    the corpus, the actor clears 0-9 pierces per gate entry and the crossing
    relocate moves the count by -1..+2. Like the joint relocate, both mutate
    power symbols in place; callers snapshot/restore them. The pierce actor's
    own scorer calls this function WITHOUT the flag, so it does not recurse.

    See module docstring for the contract.
    """
    pool = ObstaclePool()
    if ship_glyph_passes:
        # serialize.prepare: the crossing-stub relocate runs first, before the
        # subsystem boxes are computed (title_bboxes=[] exactly as there).
        from ..sch_gd.serialize import _relocate_crossing_stubs
        with suppress(Exception):  # serialize never blocks emission on it either
            _relocate_crossing_stubs(parts, catalog, geometry, [])
    segments: list = []

    # --- lib data (parsed once per distinct catalog via the content-keyed cache;
    # same source + helpers the parser uses).
    lib_text = "(lib_symbols " + "".join(catalog.all_blocks()) + ")"
    body_bboxes_local, pin_table, unit_bodies, unit_pins, body_ink_local = _parse_lib(lib_text)

    def lib_of(p):
        return p.symbol or default_symbol_for(p.ref, p.footprint)

    # The serializer assigns these top-level form indices in emission ORDER:
    #   subsystem rects/text-boxes → part symbols → power syms/flags → wires →
    #   labels → no-connects.  `_register_sheet_rectangle` shares the `sym_idx`
    #   counter with `_register_symbol` (parser lines 357-402), `_register_textbox`
    #   shares the `label_idx` counter.  We reproduce those counters faithfully so
    #   the synthesized uuids (idx seeds) match — though uuids don't affect score.
    sym_idx = 0
    label_idx = 0
    wire_idx = 0
    nc_idx = 0

    def _add_wire(a: tuple[float, float], b: tuple[float, float]) -> None:
        """Register one wire segment AND collect it (raw %.4f endpoints) for the
        optional segment list. Mirrors ``emit_wire_segment`` + the parser's
        ``parse_wire_segments``: degenerate (zero-length after rounding) segments
        become a padded wire obstacle but are dropped from ``segments`` (the
        parser drops them too)."""
        nonlocal wire_idx
        qa = (_q(a[0]), _q(a[1]))
        qb = (_q(b[0]), _q(b[1]))

        def emit(wire_idx=wire_idx):
            node = [
                S("wire"),
                [S("pts"), [S("xy"), qa[0], qa[1]], [S("xy"), qb[0], qb[1]]],
            ]
            _p._register_wire(node, pool, wire_idx=wire_idx)
        _remember(part_cache, pool, ("wire", wire_idx, qa, qb), emit)
        wire_idx += 1
        if abs(qa[0] - qb[0]) > _EPS or abs(qa[1] - qb[1]) > _EPS:
            segments.append((qa, qb))

    # --- subsystem boxes (serialize.py:597-606). Each box emits a rectangle then
    # a text_box; the parser registers the rectangle (sym_idx) then the text_box
    # (label_idx). Emission order is sorted by subsystem name.
    from ..sch_gd.serialize import _expanded_subsystem_boxes

    subsys_boxes: dict = {}
    if subsys_boxes_override is not None:
        # SR-126 item 3: a mid-serialize gate (``_relocate_pierced_glyphs._score``)
        # must score the boxes the artifact will actually DRAW — serialize emits
        # its subsystem rect/title lines BEFORE the glyph-mutating passes run, so
        # recomputing boxes here from the (trial-)mutated geometry models a box
        # that conveniently reflows out of a moved glyph's way while the emitted
        # one stays put (diff_pair_mirror: the rot-180 GND re-face read clear in
        # the recomputed frame yet lands on the emitted 'receiver' title).
        # Default None keeps the oracle contract byte-identical.
        subsys_boxes = dict(subsys_boxes_override)
    else:
        try:
            subsys_boxes = _expanded_subsystem_boxes(parts, catalog, geometry)
        except Exception:
            subsys_boxes = {}
    for name, bbox in sorted(subsys_boxes.items()):
        def emit(name=name, bbox=bbox, sym_idx=sym_idx, label_idx=label_idx):
            rect_text, tb_text = emit_subsystem_box(name, bbox, seed=name)
            _p._register_sheet_rectangle(sexpdata.loads(rect_text), pool, rect_idx=sym_idx)
            _p._register_textbox(sexpdata.loads(tb_text), pool, label_idx=label_idx)
        _remember(part_cache, pool, ("frame", sym_idx, label_idx, name, tuple(bbox)), emit)
        sym_idx += 1
        label_idx += 1

    # --- annotation overrides (serialize.py:612-625). The serializer first runs
    # the bounded joint power↔annotation relocation (MUTATES blocking power
    # symbols' sym_at/stub in place), then computes the per-part Reference/Value
    # overrides. We replicate both so property positions match the emitted file.
    from ..sch_gd.serialize import (
        _annotation_overrides,
        _joint_relocate_boxed_ics,
        _title_bboxes_from,
    )

    if ann_overrides_override is not None:
        # SR-656: the caller (a mid-serialize ship-frame gate) already ran the
        # joint relocate + annotation pass on this geometry; replaying the
        # relocate would double-mutate power symbols, and replaying the
        # annotation pass would discard the caller's candidate overrides.
        ann_overrides = dict(ann_overrides_override)
    else:
        try:
            title_bboxes = _title_bboxes_from(subsys_boxes)
            try:
                _joint_relocate_boxed_ics(parts, catalog, geometry, title_bboxes)
            except Exception:
                pass
            if ship_glyph_passes:
                # serialize.pre_emit: the pierce-clear actor runs after the joint
                # relocate and before the annotation pass, on the boxes drawn.
                from ..sch_gd.serialize import _relocate_pierced_glyphs
                was = geometry.pierce_clear
                geometry.pierce_clear = True
                try:
                    with suppress(Exception):  # as serialize: never block on it
                        _relocate_pierced_glyphs(parts, catalog, geometry, title_bboxes,
                                                 driven_power_nets=driven_power_nets,
                                                 subsys_boxes=subsys_boxes)
                finally:
                    geometry.pierce_clear = was
            ann_overrides = _annotation_overrides(parts, catalog, geometry,
                                                  title_bboxes, destack=destack)
        except Exception:
            ann_overrides = {}

    # --- part symbols (serialize.py:626-629 → emit_part_symbol). Property
    # positions match emit_part_symbol EXACTLY (emit.py:479-488).
    #
    # S6-b1 (SR-197): with a per-descent `part_cache`, an UNMOVED part whose
    # annotation overrides didn't flip replays its cached obstacles (~N−1 of
    # N parts per cap-nudge candidate) instead of re-parsing the synthetic
    # node — byte-identical by purity of `_register_symbol`. See
    # `PartRegistryCache`.
    for ref in sorted(parts):
        part = parts[ref]
        lib_id = lib_of(part)
        ov = ann_overrides.get(ref)
        if ov is not None:
            (rx, ry, rj), (vx, vy, vj) = ov
        else:
            (roff, rj), (voff, vj) = property_offsets(
                part.rotation_deg, catalog.body_bbox(lib_id),
            )
            rx = part.at_mm[0] + roff[0]
            ry = part.at_mm[1] + roff[1]
            vx = part.at_mm[0] + voff[0]
            vy = part.at_mm[1] + voff[1]
        # SR-399: `serialize` emits `(mirror x|y)` right after `(at …)`
        # (sch/emit.py:541), and since the parser stopped dropping that flag on
        # single-unit symbols the synthetic node MUST carry it too — otherwise
        # this builder feeds `_register_symbol` an unmirrored node and the two
        # pools disagree on every mirrored part's pin tips/text
        # (test_pool_from_geometry, signal_bus_crossing's (mirror y) Conn_01x08).
        _mir = getattr(part, "mirror", None)
        _mir = _mir if _mir in ("x", "y") else None
        # SR-2246: a multi-unit part draws only ITS unit's pins (+ unit 0), and
        # its ``extra_units`` follow as their own (symbol …) forms — one sym_idx each.
        unit = int(getattr(part, "unit", 1) or 1)
        extras = tuple(getattr(part, "extra_units", ()) or ())
        cached = None
        pkey = None
        if part_cache is not None:
            pkey = (*_part_reg_key(
                sym_idx, lib_id, str(part.ref), str(part.value),
                part.at_mm, int(part.rotation_deg), (rx, ry), rj, (vx, vy), vj,
                _mir), unit, extras)
            cached = part_cache.get(pkey)
            if cached is not None and not part_cache.verify_due():
                for ob in cached:
                    pool.add(ob)
                part_cache.hits += 1
                sym_idx += 1 + sum(1 for u in extras if int(u) != unit)
                continue
        node = [
            S("symbol"),
            [S("lib_id"), lib_id],
            [S("at"), _q(part.at_mm[0]), _q(part.at_mm[1]), int(part.rotation_deg)],
        ]
        if _mir is not None:                       # emit.py order: right after (at …)
            node.append([S("mirror"), S(_mir)])
        node.append([S("unit"), unit])
        # SR-656: mirror ``emit_part_symbol``'s ``prop_angle`` — under the ship
        # frame's ``horizontal_fields`` a 90°/270° body's fields are counter-
        # rotated so the text renders horizontal; the score frame keeps 0.
        prop_rot = (90 if horizontal_fields
                    and int(part.rotation_deg) % 180 == 90 else 0)
        # SR-1742: mirror ``emit_part_symbol``'s justify translation too — the
        # emitter writes the token KiCad will DRAW as the intent, so the node
        # the parser sees here must carry that same written token.
        rj = emitted_field_justify(
            rj, field_angle=prop_rot, symbol_rot=part.rotation_deg,
            symbol_mirror=_mir) if rj else rj
        vj = emitted_field_justify(
            vj, field_angle=prop_rot, symbol_rot=part.rotation_deg,
            symbol_mirror=_mir) if vj else vj
        node += [
            _property("Reference", str(part.ref), (rx, ry, prop_rot),
                      justify=str(rj).split() if rj else None),
            _property("Value", str(part.value), (vx, vy, prop_rot),
                      justify=str(vj).split() if vj else None),
        ]
        mark = pool.mark() if part_cache is not None else 0
        for unit_node in [node, *_extra_unit_nodes(part, catalog, lib_id, unit, _mir)]:
            _p._register_symbol(
                unit_node, pool,
                body_bboxes_local=body_bboxes_local, pin_table=pin_table,
                unit_bodies=unit_bodies, unit_pins=unit_pins,
                sym_idx=sym_idx, drop_hidden_pin_names=drop_hidden_pin_names,
                body_ink_local=body_ink_local,
            )
            sym_idx += 1
        if part_cache is not None:
            fresh = tuple(pool.obstacles_since(mark))
            if cached is not None:
                # Shadow gate: this was a hit we forced through the real path.
                if tuple(cached) != fresh:
                    raise AssertionError(
                        "PartRegistryCache shadow: cached obstacles diverged "
                        f"from fresh registration for {part.ref!r}")
                part_cache.hits += 1
                part_cache.shadow_asserts += 1
            else:
                part_cache.put(pkey, fresh)
                part_cache.misses += 1

    # --- power symbols + PWR_FLAGs (serialize.py:631-660). The parser reads the
    # net from the (property "Value" …) child and the position from (at). It does
    # NOT use the Reference. SR-2230: the parser now also reads a VISIBLE Value's
    # own position and widens the glyph box when the text is drawn outside the
    # rotation model, so this synthetic node must carry the Value exactly as
    # ``emit_power_symbol`` writes it — at ``power_value_text_anchor`` for the
    # emitted rotation, hidden for GND / PWR_FLAG — or every glyph's box here
    # would grow by a phantom text box centred on the anchor.
    flagged: set[str] = set(driven_power_nets)
    for i, ps in enumerate(geometry.power_symbols):
        # Mirror serialize exactly: an explicit ``lib`` override wins (a motif-placed
        # PWR_FLAG on a net with no recognised rail glyph); a net whose glyph IS a
        # PWR_FLAG is already its own driver, so mark it flagged to suppress the
        # auto-flag below (else a second, coincident flag registers).
        explicit = getattr(ps, "lib", None)
        lib = explicit or power_symbol_for(ps.net) or "power:GND"
        if lib == "power:PWR_FLAG":
            flagged.add(ps.net)
        sym = _snap(ps.sym_at if ps.sym_at is not None else ps.at)
        rot = int(getattr(ps, "rotation", 0) or 0)

        def emit_glyph(lib=lib, net=str(ps.net), sym=sym, rot=rot, sym_idx=sym_idx):
            _vat = power_value_text_anchor(net, sym, rot, lib_id=lib)
            node = [
                S("symbol"),
                [S("lib_id"), lib],
                [S("at"), _q(sym[0]), _q(sym[1]), rot],
                _property("Value", net, (_vat[0], _vat[1], 0),
                          hide=lib.endswith(("PWR_FLAG", ":GND"))),
            ]
            _p._register_symbol(
                node, pool,
                body_bboxes_local=body_bboxes_local,
                pin_table=pin_table,
                sym_idx=sym_idx,
                drop_hidden_pin_names=drop_hidden_pin_names,
            )
        _remember(part_cache, pool, ("glyph", sym_idx, lib, str(ps.net), sym, rot), emit_glyph)
        sym_idx += 1
        # Stub wires connecting the symbol back to its part pin (serialize.py
        # 649-651): one emit_wire_segment per polyline segment, each _snap'd.
        for j in range(len(ps.stub) - 1):
            _add_wire(_snap(ps.stub[j]), _snap(ps.stub[j + 1]))
        if ps.net not in flagged:
            flagged.add(ps.net)
            # Mirror serialize.py:652-685 — when glue._place_flags has de-stacked
            # the flag (set ps.flag_at), the serializer emits the PWR_FLAG on its
            # own lateral stub instead of coincident with the power glyph. Reproduce
            # the flag obstacle at flag_at AND the stub wire segments so this pool
            # stays byte-identical to build_pool_from_sch(serialize(...)) in the
            # de-stacked state too. (serialize also emits a junction at the branch
            # node, but the parser registers no junction obstacle — so skip it.)
            flag_pos = _snap(ps.flag_at) if ps.flag_at is not None else sym
            # Mirror serialize._flag_descends_from_above (#111c): a de-stacked flag
            # whose stub's final leg descends INTO the anchor emits at rot 180 (body
            # below), so the pool's flag bbox matches the emitted one. Unconditional
            # since SR-622/SR-1117 — the oracle, the rotation search and the ship-frame
            # gates all need the EMITTED footprint. See the function docstring for
            # the flat rot-0 model that used to live behind ``flag_rot_faithful``.
            flag_rot = 0
            if ps.flag_at is not None:
                _fstub = [_snap(p) for p in ps.flag_stub] or [sym, flag_pos]
                _fprev = _fstub[-2] if len(_fstub) >= 2 else sym
                if abs(_fprev[0] - flag_pos[0]) < 1e-6 and _fprev[1] < flag_pos[1]:
                    flag_rot = 180

            def emit_flag(net=str(ps.net), at=flag_pos, rot=flag_rot, sym_idx=sym_idx):
                flag_node = [
                    S("symbol"),
                    [S("lib_id"), "power:PWR_FLAG"],
                    [S("at"), _q(at[0]), _q(at[1]), rot],
                    _property("Value", net, (at[0], at[1], 0), hide=True),
                ]
                _p._register_symbol(
                    flag_node, pool,
                    body_bboxes_local=body_bboxes_local,
                    pin_table=pin_table,
                    sym_idx=sym_idx,
                    drop_hidden_pin_names=drop_hidden_pin_names,
                )
            _remember(part_cache, pool,
                      ("flag", sym_idx, str(ps.net), flag_pos, flag_rot), emit_flag)
            sym_idx += 1
            if ps.flag_at is not None:
                stub = [_snap(p) for p in ps.flag_stub] or [sym, flag_pos]
                for j in range(len(stub) - 1):
                    _add_wire(stub[j], stub[j + 1])

    # --- wires (serialize.py:665-666 → emit_wire_segment, raw coords %.4f).
    for i, w in enumerate(geometry.wires):
        _add_wire(w.a, w.b)

    # --- labels (serialize.py → emit_label, _snap'd). A boundary PORT label
    # (Scope D port_labels lever, a81b1eb) carries an explicit justify so its
    # text grows outward; plain labels default to "left" — mirror the
    # serializer's `getattr(lab, "justify", "") or "left"` exactly or the
    # direct pool's label bboxes drift off the parsed ones (the 1.78 mm
    # x-shift caught by test_pool_from_geometry on opamp/mcu fixtures).
    label_idx = _register_geometry_labels(geometry, pool, label_idx, flag_nets, part_cache)

    # --- no-connects (serialize.py:674-675 → emit_no_connect, _snap'd).
    for i, nc in enumerate(geometry.no_connects):
        at = _snap(nc)

        def emit_nc(at=at, nc_idx=nc_idx):
            node = [S("no_connect"), [S("at"), _q(at[0]), _q(at[1])]]
            _p._register_no_connect(node, pool, nc_idx=nc_idx)
        _remember(part_cache, pool, ("nc", nc_idx, at), emit_nc)
        nc_idx += 1

    # Junctions: serialize emits (junction …) for ≥3 coincident wire endpoints,
    # but build_pool_from_sch registers NO junction obstacles (no "junction"
    # branch in its top-level walk), so we register none either.

    # SR-3146: drawn buses, as the parser records them (facts, not obstacles). The
    # bus LABEL is not registered here; no in-memory frame runs after the ship
    # step that draws a bus, and ``serialize_frame._content_bbox`` adds its extent.
    for bus in getattr(geometry, "buses", ()) or ():
        from .bus_ink import register_bus, register_bus_entry
        for a, b in bus.segments:
            register_bus(pool, _snap(a), _snap(b))
        for at, size in bus.entries:
            register_bus_entry(pool, _snap(at), size)

    from .cross_cluster import motif_drawing_segments  # SR-3431
    pool.motif_segments = motif_drawing_segments(geometry)

    if with_segments:
        return pool, segments
    return pool
