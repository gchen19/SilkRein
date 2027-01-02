"""The emitter: ``serialize`` / ``serialize_to_file`` and the spec-annotation lines they write.

Split out of :mod:`serialize` (SR-1825); re-exported there.
"""
from __future__ import annotations

import re as _re
from contextlib import suppress as _suppress
from dataclasses import replace as _dc_replace
from itertools import pairwise as _pairwise
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.authoring.pcb.spec_model import untitled_layout_groups

from ..sch.constants import KICAD_SCH_FORMAT_VERSION
from ..sch.emit import (
    emit_annotation,
    emit_global_label,
    emit_hierarchical_label,
    emit_junction,
    emit_label,
    emit_no_connect,
    emit_part_symbol,
    emit_subsystem_box,
    emit_title_block,
    emit_wire_segment,
)
from ..sch.multi_unit_instances import real_ref_of
from ..sch.power_symbols import emit_power_symbol, power_symbol_for
from ..sch.uuids import deterministic_uuid
from .flag_own_place import (
    callout_boxes,
    place_flag,
    place_named_flag,
    ridden_glyph,
    shares_a_label,
)
from .glyph_reface import repair_glyph_drawn_into_own_body
from .ir import Geometry
from .pwr_flag_unstack import _on_segment, place_coincident_flag
from .serialize_annotations import (
    _annotation_overrides,
    _repair_ship_annotation_overlaps,
)
from .serialize_frame import (
    _PAGE_DIMS,
    PinnedFrame,
    _content_bbox,
    _expanded_subsystem_boxes,
    _flag_descends_from_above,
    _label_glyph_bbox,
    _page_translation,
    _paper_for_content,
    _paper_for_pinned,
    _pwr_glyph_bbox,
    _title_bboxes_from,
    _translate_geometry,
)
from .serialize_glyphs import (
    _joint_relocate_boxed_ics,
    _relocate_crossing_stubs,
    _relocate_pierced_glyphs,
)
from .serialize_grid import (
    _emits_as_point,
    _junction_points_from,
    _pin_tip_set,
    _snap,
    snap_wire_ends,
    written_leg,
)
from .unplaced_notes import in_lines, off_page, places

_CONN_LIB_RE = _re.compile(r"^Connector_Generic:Conn_\d+x\d+$")


def _connector_as_ic_libs(parts: dict) -> set:
    """lib_ids of connector-as-IC PLACEHOLDER symbols (see
    ``circuit_to_spec.map_ic_footprint``): a generic ``Connector_Generic:Conn_NNxMM``
    symbol standing in for an unmapped part package. The placeholder's sequential
    1..N pin numbers are not the part's real pin functions — they're unreadable noise
    crammed under the net labels (the ``label_over_pin_text`` mass, SR-181).

    Gate (SR-181 fix A, broadened S4 2026-07-08): hide numbers for any placeholder whose
    ref is NOT a real connector — i.e. ``ref`` does not start with ``J`` or ``P``. This
    covers ICs (``U*``) AND unmapped multi-pin parts rendered as connectors: MOSFETs
    (``Q*`` — tps59124's Q1-Q4 as ``Conn_01x06``, mosfet_gate_drive's Q1), etc. A REAL
    connector (``J*``/``P*``) keeps its pad numbers visible — those ARE its real pins.

    Resolve the lib_id exactly as the serializer's ``lib_of`` does: an emitted part
    may carry an EMPTY ``symbol`` and fall back to ``default_symbol_for(ref, footprint)``
    (the multi-section fixtures adp5052/tps59124/tps546c25 hit this — the connector
    lib_id is synthesised from the footprint, not stored on ``symbol``)."""
    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
    libs = set()
    for ref, p in parts.items():
        lib = (getattr(p, "symbol", "") or "") or default_symbol_for(
            ref, getattr(p, "footprint", "") or "")
        if _CONN_LIB_RE.match(lib or "") and str(ref)[:1].upper() not in ("J", "P"):
            libs.add(lib)
    return libs


def _hide_pin_numbers_in_blocks(blocks: list, libs: set) -> list:
    """Insert ``(pin_numbers (hide yes))`` into each lib_symbol block whose lib_id
    is in ``libs`` (connector-as-IC placeholders). KiCad then draws no pin-number
    text for those symbols — the netlist pin→pad mapping in the instance data is
    unchanged, only the rendered number glyph is suppressed. Idempotent: blocks
    that already carry a ``(pin_numbers`` directive (e.g. Device:C) are left as-is;
    the stock connector block has none, so the insert branch is the placeholder path."""
    if not libs:
        return blocks
    out = []
    for b in blocks:
        m = _re.match(r'\s*\(symbol\s+"([^"]+)"', b)
        if m and m.group(1) in libs and "(pin_numbers" not in b:
            b = _re.sub(r'(\(symbol\s+"[^"]+"\s*\n)',
                        r'\1\t\t(pin_numbers\n\t\t\t(hide yes)\n\t\t)\n', b, count=1)
        out.append(b)
    return out


def _spec_annotation_lines(annotations, parts: dict, catalog, paper: str,
                           geometry=None, title_bboxes=(), wires=()) -> list:
    """SR-685: emit the spec's free-text ``annotations`` as ``(text …)`` /
    ``(text_box …)`` blocks, in the FINAL (post-centering) coordinate frame.

    ``Annotation.at_mm`` is a **page-absolute** anchor, exactly as the legacy
    writer treats it (``sch_writer._emit_annotation`` at the spec anchor). It is
    deliberately NOT put through :func:`_center_translation`:

      - Neither engine honours the spec's part ``at_mm`` by default (both
        re-place: for the SR-685 repro spec legacy moved U1 from the spec's
        (100, 50) to (121.92, 76.2), sch_gd to (149.86, 105.41)), so an
        annotation anchor has no surviving spatial relation to "the circuit" in
        the spec frame to preserve. What translating WOULD preserve is the
        offset to sch_gd's internal PLACER frame, which is an arbitrary
        emitter-private origin the spec author never saw — strictly worse.
      - Page-absolute is what the issue asks for ("the same annotation
        ``(text …)`` / ``(text_box …)`` elements as legacy for the same spec")
        and it is the only anchor semantics a spec author can reason about:
        "put the caption at (40, 30) on the sheet" lands at (40, 30).

    What centering DOES make non-trivial is collision: sch_gd re-frames the
    circuit, so a page-absolute anchor can land on ink that legacy's frame left
    clear. So the anchor is run through the same
    :func:`collision_shift_annotation` walk legacy uses (bounded detour, warn +
    emit-anyway on non-convergence), against the FINAL-frame obstacle set —
    part bodies, power glyphs, net labels and subsystem titles, i.e. sch_gd's own
    occupancy vocabulary rather than legacy's bodies-only list, because sch_gd
    actually HAS those glyphs in hand here. Anchors outside the page warn (a
    caption that renders off-sheet is the same silent-loss class of defect as
    SR-685 itself).

    Known residual: Reference/Value field text is NOT in the obstacle set — it is
    placed by ``_annotation_overrides`` as property offsets, not as world bboxes,
    so a caption forced onto the circuit can still graze a value string. Legacy
    has the identical gap (its obstacle list is bodies only). Bodies are the ones
    that matter for legibility, and the ordinary case — an author-chosen anchor in
    clear space — takes ``collision_shift_annotation``'s fast path and emits
    verbatim.

    Annotations do NOT feed ``_content_bbox`` / ``_paper_for_content`` /
    ``_center_translation`` — matching legacy, whose paper heuristic also
    ignores them — so a spec with no annotations is byte-identical.
    """
    import warnings

    from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ..sch.geometry import body_world_bbox
    from ..sch.text_layout import collision_shift_annotation

    anns = list(annotations or ())
    if not anns:
        return []

    def _body(ref, p):
        """Body bbox, or None when the symbol won't resolve (can't avoid what we
        can't measure)."""
        try:
            return body_world_bbox(
                p, p.symbol or default_symbol_for(ref, getattr(p, "footprint", "") or ""),
                catalog)
        except Exception:
            return None

    # Obstacle set, all in the emitted frame. Bodies carry no pin extent — a
    # caption grazing a 2.54 mm pin stub is fine, and legacy allows it too.
    bodies = {ref: bb for ref, p in parts.items() if (bb := _body(ref, p)) is not None}
    obstacles: list[tuple[float, float, float, float]] = list(bodies.values())
    if geometry is not None:
        try:
            obstacles += [_pwr_glyph_bbox(ps) for ps in geometry.power_symbols]
            obstacles += [_label_glyph_bbox(lab) for lab in geometry.labels]
        except Exception:
            pass  # glyph bboxes are best-effort; bodies alone still guard legibility
    obstacles += list(title_bboxes or ())

    pw, ph = _PAGE_DIMS.get(paper, _PAGE_DIMS["A4"])
    anns = [in_lines(ann, (pw, ph)) for ann in anns]
    at: dict[int, tuple[float, float]] = {}
    for i, ann in enumerate(anns):
        if ann.at_mm is None:
            continue
        anchor = (float(ann.at_mm[0]), float(ann.at_mm[1]), float(ann.rotation_deg))
        explicit = (None if ann.style == "note"
                    else (float(ann.size_mm[0]), float(ann.size_mm[1])))
        at[i] = collision_shift_annotation(
            ann.text, anchor, obstacles,
            font_size_mm=float(ann.font_size_mm),
            explicit_size_mm=explicit,
        )
    if len(at) < len(anns):  # #1006: the ones that name no place, off everything there is
        ends = [*wires, *((w.a, w.b) for w in getattr(geometry, "wires", ()))]
        lines = [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                 for a, b in ends]
        named = [(real_ref_of(parts[r], catalog) or parts[r].ref, b) for r, b in bodies.items()]
        at |= places(anns, named, [*obstacles, *lines], at, (pw, ph))

    out: list = []
    for i, ann in enumerate(anns):
        shifted = at[i]
        if not (0.0 <= shifted[0] <= pw and 0.0 <= shifted[1] <= ph) or (
                ann.at_mm is None and off_page(ann, shifted, (pw, ph))):
            warnings.warn(
                f"annotation {i} ({ann.text[:40]!r}) anchors at {shifted} which is "
                f"outside the {paper} page ({pw} x {ph} mm) — it will not render. "
                + ("Annotation at_mm is a page-absolute coordinate." if ann.at_mm else
                   "There is no room for it on the page: give it an at_mm."),
                stacklevel=2,
            )
        out.append(emit_annotation(ann, i, anchor_override=shifted))
    return out


class _SerializePass:
    """SR-1846 — the state ``serialize`` threads through its emission stages.

    One instance per call: the 26 inputs (several are normalised in ``prepare``) and the
    names one stage hands the next — above all ``lines``, the growing file. A stage binds
    the attributes it touches to the local names its body always used, runs the original
    statements, and writes back what it assigned.
    """

    def __init__(self, geometry, parts, catalog, metadata, annotations, paper, sheet_uuid,
                 instance_project, subsystem_boxes, driven_power_nets, joint_boxed_ic,
                 destack_annotations, destack_escape_rings, center_on_page, snap_wires,
                 relocate_crossing_stubs, horizontal_fields, hide_placeholder_pin_numbers,
                 _run_pierce_pass, pierce_clear, global_nets, hierarchical_nets, instance_path,
                 emit_sheet_instances_block, skip_pwr_flag_for, net_intent,
                 omit_invented_titles=False, collapse_point_wires=False,
                 turn_stacked_flags=False, turn_flags_off_own_pin=False,
                 subsystem_titles=None, strip_caption_repair=False, flags_own_place=True):
        self.geometry, self.parts, self.catalog = geometry, parts, catalog
        self.metadata, self.annotations, self.paper = metadata, annotations, paper
        self.sheet_uuid, self.instance_project = sheet_uuid, instance_project
        self.subsystem_boxes, self.driven_power_nets = subsystem_boxes, driven_power_nets
        self.joint_boxed_ic, self.destack_annotations = joint_boxed_ic, destack_annotations
        self.destack_escape_rings, self.center_on_page = destack_escape_rings, center_on_page
        self.snap_wires, self.relocate_crossing_stubs = snap_wires, relocate_crossing_stubs
        self.horizontal_fields = horizontal_fields
        self.omit_invented_titles = omit_invented_titles
        self.collapse_point_wires = collapse_point_wires
        self.turn_stacked_flags = turn_stacked_flags
        self.flags_own_place = turn_stacked_flags and flags_own_place
        self.turn_flags_off_own_pin = turn_flags_off_own_pin
        self.strip_caption_repair = strip_caption_repair      # #443
        self.subsystem_titles = dict(subsystem_titles or {})   # #406: cluster ``title``s
        self.hide_placeholder_pin_numbers = hide_placeholder_pin_numbers
        self._run_pierce_pass, self.pierce_clear = _run_pierce_pass, pierce_clear
        self.global_nets, self.hierarchical_nets = global_nets, hierarchical_nets
        self.instance_path = instance_path
        self.emit_sheet_instances_block = emit_sheet_instances_block
        self.skip_pwr_flag_for, self.net_intent = skip_pwr_flag_for, net_intent
        self.ann_overrides = None
        self.lines = None
        self._relocated: list = []      # SR-2179: keep-outs of flags moved along a net
        self._flag_wires: list = []     # #1111: the stubs drawn for those flags
        self._flag_dots: set = set()    # #1239: the dots drawn where those flags join
        self._branches: dict = {}       # ... and, by symbol, where a flag placed earlier branches
        self._emitted_flags: list = []  # #1324: (net, at) of each PWR_FLAG emitted by emit_power
        self._label_only: set = set()   # #1324: id(ps) of each PowerSym written as a plain label
        self._pin_tips = None
        self._legs = None               # #1231: :func:`written_leg` of every wire written
        self._field_boxes = None
        self._numbers_hidden = None
        self._callouts: list = []       # #915: every title and note, drawn or withheld

    def _part_field_boxes(self):
        """Boxes of every visible part field (Reference, Value, ...) as already
        WRITTEN by ``emit_parts`` — a SR-2179 relocated flag must not land on one."""
        if self._field_boxes is None:
            from silkrein.core import sexpr

            from ..sch.netclass_flags import _field_text_boxes
            body = "\n".join(ln for ln in self.lines if ln.lstrip().startswith("(symbol"))
            try:
                tree = sexpr.loads(f"(sheet\n{body}\n)")
                # placed instances only (a lib_symbols definition has no lib_id)
                tree = [tree[0], *(n for n in tree[1:]
                                   if isinstance(n, list) and sexpr.first(n, "lib_id"))]
                self._field_boxes = _field_text_boxes(tree)
            except Exception:
                self._field_boxes = []
        return self._field_boxes

    def _hidden_numbers(self):
        """The symbols of the sheet whose pin numbers are not drawn, read once."""
        if self._numbers_hidden is None:
            from .rail_value_slot import numbers_hidden_libs
            self._numbers_hidden = numbers_hidden_libs(self.lines)
        return self._numbers_hidden

    @staticmethod
    def _is_rail_symbol(q) -> bool:
        """True when ``q`` is emitted as a named rail glyph (not a PWR_FLAG or plain label)."""
        lib = getattr(q, "lib", None) or power_symbol_for(q.net)
        return lib is not None and lib != "power:PWR_FLAG"

    def _needs_junction(self, net, p, *, stub=True, mark=None):
        """What a moved flag brings to ``p`` makes a junction there: its ``stub`` or, without
        one, the flag itself (``mark``). It does on a wire's span (a T), and where three things
        of the net meet, two of them wires: a wire end, the rail glyph on the point (#1239),
        the flag. Pass ``stub=False, mark=False`` for a label-only PowerSym whose own stub
        may still form a wire-only joint or T (#1324)."""
        if mark is None:
            mark = not stub

        def close(a):
            return abs(a[0] - p[0]) < 1e-3 and abs(a[1] - p[1]) < 1e-3
        ends, tee = int(stub), False
        marks = int(mark) + sum(
            q.net == net and self._is_rail_symbol(q)
            and close(_snap(q.sym_at if q.sym_at is not None else q.at))
            for q in self.geometry.power_symbols)
        seen = {frozenset((round(x, 3), round(y, 3)) for x, y in seg): seg
                for seg in self._net_segments(net, written=True)}
        for key, (a, b) in seen.items():                 # a wire written twice is one wire
            if len(key) < 2:
                continue                                 # a point is not written at all
            if close(a) or close(b):
                ends += 1
            elif _on_segment(p, a, b, eps=1e-3):
                tee = True
        return (tee and (ends > 0 or marks > 0)) or (ends >= 2 and ends + marks >= 3)

    def _emit_glyph_dots(self, drawn):
        """#1239: the dot where two wires meet at a rail glyph (or an unmoved PWR_FLAG, #1324)
        and no flag brought one. The routed wires alone do not show it: the glyph, and its own
        stub, are not among them. A label-only PowerSym is still visited with ``mark=False`` so
        its drawn stub keeps any real three-wire joint or T (#1324). Ship frame only."""
        if not self.flags_own_place:
            return
        for i, q in enumerate(self.geometry.power_symbols):
            at = _snap(q.sym_at if q.sym_at is not None else q.at)
            key = (round(at[0], 3), round(at[1], 3))
            is_rail = self._is_rail_symbol(q)
            if ((is_rail or id(q) in self._label_only) and key not in drawn
                    and self._needs_junction(q.net, at, stub=False, mark=is_rail)):
                drawn.add(key)
                self.lines.append(emit_junction(at, deterministic_uuid(f"glyphjunc/{i}")))
        for j, (net, at) in enumerate(self._emitted_flags):
            key = (round(at[0], 3), round(at[1], 3))
            if key not in drawn and self._needs_junction(net, at, stub=False):
                drawn.add(key)
                self.lines.append(emit_junction(at, deterministic_uuid(f"pwrflagjunc/{j}")))

    def _routed_ends(self):
        """``[(a, b)]`` of the routed wires as ``emit_wires`` writes them."""
        geometry = self.geometry
        if self._pin_tips is None:
            self._pin_tips = (_pin_tip_set(self.parts, self.catalog)
                              if self.snap_wires else set())
        return (snap_wire_ends(geometry.wires, self._pin_tips) if self.snap_wires   # SR-3287
                else [(w.a, w.b) for w in geometry.wires])

    def _emit_lead(self, net, a, b, uuid):
        """Write one leg of a glyph's or flag's lead, unless the sheet has that wire (#1231).

        The pierce pass may park a glyph at the far end of a run its own net already has
        there (tps61088: R2's GND on the run to R5). The lead is then that routed wire,
        which ``emit_wires`` writes; the glyph hangs on its end either way."""
        if self._legs is None:
            self._legs = {written_leg(getattr(w, "net", None), *e) for e, w in
                          zip(self._routed_ends(), self.geometry.wires, strict=True)}
        leg = written_leg(net, a, b)
        if leg not in self._legs:
            self._legs.add(leg)
            self.lines.append(emit_wire_segment(a, b, uuid))

    def _net_segments(self, net, *, written=False):
        """Every wire of ``net`` as WRITTEN (routed wires, power stubs, flag
        stubs) — where a SR-2179 relocated flag may attach. A flag's stub is planned before
        it is known who draws the flag (another sheet may, or another glyph of the net);
        ``written`` leaves out those not drawn here so far (#1239)."""
        geometry = self.geometry
        segs = [e for e, w in zip(self._routed_ends(), geometry.wires, strict=True)
                if getattr(w, "net", None) == net]
        for q in geometry.power_symbols:
            if q.net == net:
                planned = q.flag_stub if not written or id(q) in self._branches else ()
                for run in (q.stub or (), planned or ()):
                    segs.extend(_pairwise(_snap(p) for p in run))
        return segs

    def _net_points(self, net):
        return [p for seg in self._net_segments(net) for p in seg]

    def _node_points(self, ps, sym, labels=()):
        """The points of ``ps.net``'s written wiring that are electrically the
        node of its glyph at ``sym`` — where a SR-2179 relocated flag may go.

        A spec net is not always ONE drawn node: the SR-319 fixture draws +3V3 as
        U1 VOUT's wiring plus a separate glyph island, and a flag moved onto the
        VOUT island left the glyph undriven and shorted two power_out pins
        (SR-2216). Kept: the wire components touching the anchor or another real
        rail glyph of the net (same-Value power symbols are one global net), or one of
        ``labels``, the anchors of the net's labels."""
        segs = self._net_segments(ps.net)
        seeds = [sym, *labels]
        for q in self.geometry.power_symbols:
            if q is ps or q.net != ps.net:
                continue
            lib = getattr(q, "lib", None) or power_symbol_for(q.net)
            if lib and lib != "power:PWR_FLAG":
                seeds.append(getattr(q, "sym_at", None) or q.at)

        def close(p, q):
            return abs(p[0] - q[0]) < 1e-3 and abs(p[1] - q[1]) < 1e-3

        def touches(p, seg):
            return close(p, seg[0]) or close(p, seg[1]) or _on_segment(p, *seg, eps=1e-3)

        parent = list(range(len(segs)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i, s in enumerate(segs):
            for j in range(i):
                t = segs[j]
                if any(touches(p, t) for p in s) or any(touches(p, s) for p in t):
                    parent[find(i)] = find(j)
        keep = {find(i) for i, s in enumerate(segs)
                if any(touches(p, s) for p in seeds if p is not None)}
        return [p for i, s in enumerate(segs) if find(i) in keep for p in s]

    def _emit_net_label(self, text, pos, uuid, *, rotation_deg=0, justify="left"):
        """Plain / global / hierarchical label for ``text``, per the maps above.

        Hierarchical wins over global when a net appears in both (an explicit
        ``net_style="hierarchical"`` is a deliberate author choice; the SR-545
        promotion that fills ``global_nets`` is a default).
        """
        global_nets, hierarchical_nets = self.global_nets, self.hierarchical_nets
        if text in hierarchical_nets:
            return emit_hierarchical_label(
                text, pos, uuid, shape=hierarchical_nets[text] or "bidirectional",
                rotation_deg=rotation_deg, justify=justify)
        if text in global_nets:
            return emit_global_label(
                text, pos, uuid, shape=global_nets[text] or "bidirectional",
                rotation_deg=rotation_deg, justify=justify)
        return emit_label(text, pos, uuid, rotation_deg=rotation_deg,
                          justify=justify)

    def prepare(self):
        """Defaults, the opt-in crossing-stub relocate, paper size, pierce-clear flag, centring."""
        geometry, parts, catalog, paper = self.geometry, self.parts, self.catalog, self.paper
        sheet_uuid, driven_power_nets = self.sheet_uuid, self.driven_power_nets
        center_on_page = self.center_on_page
        relocate_crossing_stubs, pierce_clear = self.relocate_crossing_stubs, self.pierce_clear
        global_nets, hierarchical_nets = self.global_nets, self.hierarchical_nets
        skip_pwr_flag_for = self.skip_pwr_flag_for
        sheet_uuid = sheet_uuid or deterministic_uuid("sheet/sch_gd")
        global_nets = global_nets or {}
        hierarchical_nets = hierarchical_nets or {}
        skip_pwr_flag_for = frozenset(skip_pwr_flag_for or ())
        if relocate_crossing_stubs:
            # F2 (Phase B): relocate power stubs that cross a foreign-net wire. Run
            # BEFORE the page-centering translate so it mutates the CALLER's geometry
            # IN PLACE — centering deep-copies, so a relocation after it would land only
            # on the throwaway copy and the in-memory crossing metric / faithfulness
            # tripwire (both read the caller's geometry) would never see the fix. Rigid
            # translation preserves crossings, so fixing pre-translate is equivalent.
            # title_bboxes=[]: the title block sits at the page corner, far from the
            # circuit in the placer frame, so a bounded stub relocation never reaches it.
            try:
                # SR-3638: the flags ride along in the SHIP frame only (the rung
                # every flag repair here rides, ``turn_stacked_flags``), so the
                # selector's frames, and the picks they make, are unchanged.
                _relocate_crossing_stubs(parts, catalog, geometry, [],
                                         carry_flags=self.turn_stacked_flags)
            except Exception:
                pass  # never block emission on the crossing-stub pass
        if paper == "auto":
            # SR-279 follow-up: smallest page whose usable area holds the content.
            # Resolves BEFORE centering and the (paper ...) line so both agree.
            # Boards that fit A4 resolve to "A4" ⇒ byte-identical to the old
            # hardcoded default; only overflowing boards get a bigger sheet.
            bb = _content_bbox(geometry, parts, catalog, driven_power_nets)
            paper = (_paper_for_pinned(bb, center_on_page)          # #405
                     if isinstance(center_on_page, PinnedFrame) else
                     _paper_for_content((bb[2] - bb[0], bb[3] - bb[1]) if bb else None))
        # SR-126 item 2: caller-driven pierce-clear, ORed so it can only ever ADD the
        # pass — passing pierce_clear=False never disables a guard the pipeline set.
        # Set BEFORE centering so _translate_geometry carries it onto the emitted frame.
        if pierce_clear:
            geometry.pierce_clear = True
        # SR-3453: the shift actually applied, so a caller that scores this sheet
        # can carry its own placer-frame data (motif segments) onto it.
        self.page_translation = (0.0, 0.0)
        if center_on_page:
            # SR-2352: a ``(dx, dy)`` holds a lock-preserving rebuild's frame.
            dx, dy = _page_translation(
                geometry, parts, catalog, paper, driven_power_nets, center_on_page)
            if dx or dy:
                geometry, parts = _translate_geometry(geometry, parts, dx, dy)
                self.page_translation = (float(dx), float(dy))
        self.geometry, self.parts, self.paper = geometry, parts, paper
        self.sheet_uuid, self.global_nets = sheet_uuid, global_nets
        self.hierarchical_nets, self.skip_pwr_flag_for = hierarchical_nets, skip_pwr_flag_for

    def header(self):
        """The version/uuid/paper header, the title block and ``lib_symbols``."""
        parts, catalog, metadata, paper = self.parts, self.catalog, self.metadata, self.paper
        sheet_uuid = self.sheet_uuid
        hide_placeholder_pin_numbers, lines = self.hide_placeholder_pin_numbers, self.lines
        lines: list[str] = [
            "(kicad_sch",
            f"\t(version {KICAD_SCH_FORMAT_VERSION})",
            '\t(generator "kicad_mcp_sch_gd")',
            '\t(generator_version "0.1")',
            f'\t(uuid "{sheet_uuid}")',
            f'\t(paper "{sexpr.escape(paper)}")',
        ]
        # SR-685: (title_block …) sits between (paper …) and (lib_symbols …), exactly
        # where the legacy writer puts it. Page furniture — no coupling to placement,
        # so it needs nothing from the centering translate. ``None``/all-empty
        # metadata yields None ⇒ the header is byte-identical to pre-SR-685.
        _title_block = emit_title_block(metadata)
        if _title_block:
            lines.append(_title_block)
        lines.append("\t(lib_symbols")
        _blocks = catalog.all_blocks()
        if hide_placeholder_pin_numbers:
            _blocks = _hide_pin_numbers_in_blocks(
                _blocks, _connector_as_ic_libs(parts))
        lines.extend(_blocks)
        lines.append("\t)")
        self.lines = lines

    def pre_emit(self):
        """Subsystem and title boxes, the relocate actors and the Reference/Value overrides."""
        geometry, parts, catalog = self.geometry, self.parts, self.catalog
        annotations, paper = self.annotations, self.paper
        subsystem_boxes, driven_power_nets = self.subsystem_boxes, self.driven_power_nets
        joint_boxed_ic, destack_annotations = self.joint_boxed_ic, self.destack_annotations
        destack_escape_rings = self.destack_escape_rings
        horizontal_fields, _run_pierce_pass = self.horizontal_fields, self._run_pierce_pass
        ann_overrides, lines = self.ann_overrides, self.lines
        # Subsystem boundary boxes (legibility; reuse the existing emitter). Boxes
        # are expanded to enclose their power symbols so the title strip clears them.
        subsys_boxes: dict = {}
        if subsystem_boxes:
            try:
                subsys_boxes = _expanded_subsystem_boxes(parts, catalog, geometry)
                # SR-2003: on the SHIPPED file a cluster whose NAME the grouping
                # invented keeps its box and draws no title — ``subsystem_0`` is not
                # a name anybody gave the block. Only the text line is withheld:
                # ``subsys_boxes`` and everything derived from it (title keep-outs,
                # the oracle's title obstacle, annotation placement) is computed
                # exactly as if the title were there, and nothing reads ``lines``
                # back, so the flag changes this one element and nothing else.
                untitled = (untitled_layout_groups(parts.values())
                            if self.omit_invented_titles else frozenset())
                for name, bbox in sorted(subsys_boxes.items()):
                    rect, text = emit_subsystem_box(
                        name, bbox, seed=name, text=self.subsystem_titles.get(name))
                    lines.append(rect)
                    self._callouts.append(text)
                    if name not in untitled:
                        lines.append(text)
            except Exception:
                subsys_boxes = {}  # boxes are cosmetic — never block emission on them

        # Part symbol instances. Reference/Value annotations are placed occupancy-
        # aware: the default body-relative spot is kept when clear, else shifted off
        # power symbols / labels / wires / neighbor bodies (kills label_over_annotation
        # + annotation_over_foreign_body HARDs).
        title_bboxes: list = []
        try:
            title_bboxes = _title_bboxes_from(subsys_boxes)
            if joint_boxed_ic:
                # Bounded joint relocation (mutates blocking power symbols in place)
                # BEFORE the annotation pass, so the freed side is reflected in the
                # annotation occupancy and the relocated symbols emit at their new
                # position below. Cascade-free: nothing upstream re-runs.
                try:
                    _joint_relocate_boxed_ics(parts, catalog, geometry, title_bboxes)
                except Exception:
                    pass  # never block emission on the joint pass
            # SR-247 (lever-carried; own_stub_pierce_guard from label_outward_justify):
            # clear power glyphs / coincident flags a shifted placement dropped onto a
            # through-wire (wire_through_own_power_body). Runs BEFORE the annotation pass
            # so it sees moved glyphs; no-op + byte-exact on the default path.
            if _run_pierce_pass:
                try:
                    _relocate_pierced_glyphs(parts, catalog, geometry, title_bboxes,
                                             driven_power_nets=driven_power_nets,
                                             subsys_boxes=subsys_boxes)
                except Exception:
                    pass  # never block emission on the pierce-clear pass
            ann_overrides = _annotation_overrides(parts, catalog, geometry, title_bboxes,
                                                  destack=destack_annotations,
                                                  escape_rings=destack_escape_rings,
                                                  subsys_boxes=subsys_boxes)
        except Exception:
            ann_overrides = {}  # never block emission on annotation placement
        if horizontal_fields:
            # SR-656: the ship frame's horizontal_fields widens rotated parts' field
            # text AFTER every scoring gate has run, shipping label_over_annotation
            # HARDs the selector frame never sees. Bounded text-only repair, gated
            # on the actually-scored ship-frame defect (defect-free sheets stay
            # byte-identical) and score-gated per candidate so it can never buy a
            # new defect. Runs only here — the score frame (horizontal_fields
            # False, every internal gate) is untouched, so selection never reflows.
            with _suppress(Exception):  # never block emission on the repair pass
                _repair_ship_annotation_overlaps(
                    parts, catalog, geometry, ann_overrides,
                    driven_power_nets=driven_power_nets,
                    subsys_boxes=subsys_boxes, title_bboxes=title_bboxes)
            if self.strip_caption_repair:
                # #443: a caption in an IC's pin-name strip, moved to another side
                # of its own part. Ship-frame only (``golden.SHIP_RUNGS``).
                from .strip_caption_repair import repair_strip_captions
                with _suppress(Exception):  # never block emission on the repair pass
                    repair_strip_captions(
                        parts, catalog, geometry, ann_overrides,
                        driven_power_nets=driven_power_nets,
                        subsys_boxes=subsys_boxes, title_bboxes=title_bboxes)

        # SR-685: spec-supplied free-text annotations (R3/R15/R18 in the legacy writer).
        # Emitted HERE — after the joint/pierce relocation passes above — so the
        # collision walk sees the power glyphs at their FINAL positions. ``parts`` and
        # ``geometry`` are already the post-centering frame (the translate ran before
        # the header), so every obstacle bbox is the one KiCad will draw. A caption
        # never moves the circuit; it only yields to it. A callout is cosmetic, so a
        # failure in the collision walk must never block emission of the sheet.
        with _suppress(Exception):
            notes = _spec_annotation_lines(
                annotations, parts, catalog, paper,
                geometry=geometry, title_bboxes=title_bboxes)
            lines.extend(notes)
            self._callouts.extend(notes)
        self.ann_overrides = ann_overrides

    def emit_parts(self):
        """One symbol instance per placed part."""
        parts, catalog, sheet_uuid = self.parts, self.catalog, self.sheet_uuid
        instance_project, horizontal_fields = self.instance_project, self.horizontal_fields
        instance_path, net_intent = self.instance_path, self.net_intent
        ann_overrides, lines = self.ann_overrides, self.lines
        for ref in sorted(parts):
            _p = parts[ref]
            # SR-1038: a SR-229 placement alias (``U1#u2``) serializes under the REAL
            # shared Reference — KiCad ties the instances into one component by
            # matching it — with its own ``(unit N)``. ``emit_part_symbol`` already
            # unit-suffixes the symbol-UUID seed, so restored-ref siblings never
            # collide. ``real_ref_of`` is None for every non-alias part (guarded on
            # the declared unit + a genuinely multi-unit symbol): byte-identical.
            _real = real_ref_of(_p, catalog)
            if _real is not None:
                _p = _dc_replace(_p, ref=_real)
            lines.append(emit_part_symbol(_p, sheet_uuid, catalog,
                                          instance_path=instance_path,
                                          instance_project=instance_project,
                                          prop_overrides=ann_overrides.get(ref),
                                          horizontal_fields=horizontal_fields,
                                          extra_properties=(net_intent or {}).get(ref)))

    def emit_power(self):
        """Power symbols, their stubs, and the PWR_FLAG each undriven net needs."""
        geometry, parts, catalog = self.geometry, self.parts, self.catalog
        driven_power_nets = self.driven_power_nets
        skip_pwr_flag_for, lines = self.skip_pwr_flag_for, self.lines
        _emit_net_label = self._emit_net_label
        # Power symbols (one per power-net pin) + one PWR_FLAG per power net so
        # ERC's power_pin_not_driven is satisfied — EXCEPT nets already driven by a
        # power_out pin (a flag there would be a second driver → pin_to_pin conflict).
        #
        # ``skip_pwr_flag_for`` (SR-706) seeds the same set: on a multi-sheet project one
        # elected sheet owns each power net's flag. Seeding here suppresses only the
        # FLAG — every sheet still draws its own rail glyphs, which is what a reader
        # expects and what keeps each sheet's GND pins visibly grounded.
        flagged: set[str] = set(driven_power_nets) | set(skip_pwr_flag_for)
        # SR-2387 second pass: (line index, ps, emit args) per glyph; every flag drawn
        rails, flags = [], []
        for i, ps in enumerate(geometry.power_symbols):
            # An explicit ``lib`` override wins (a motif-placed PWR_FLAG on a net with no
            # recognised rail glyph, e.g. an op-amp's V± supply); otherwise pick the
            # rail glyph for the net.
            explicit = getattr(ps, "lib", None)
            rail_lib = power_symbol_for(ps.net)
            lib = explicit or rail_lib
            fallback_flag = lib is None
            if fallback_flag:
                # SR-468: a bare PowerSym whose net has NO recognised rail glyph used to
                # fall back to a GND triangle — an electrically-misleading "this rail
                # is grounded" symbol (shipped in the wild: lm2662's VIN/VOUT, the 555
                # pwm CV net via the comb tooth). Render honestly instead: a PWR_FLAG
                # with the net name VISIBLE (what a hand-drawn sheet does for a rail
                # the library has no glyph for). Warn so upstream still gets fixed —
                # the net should either carry a rail name or stay a plain label.
                import warnings
                warnings.warn(
                    f"power symbol on net {ps.net!r} has no recognised rail glyph; "
                    f"rendering as a PWR_FLAG with the net name visible. Give the "
                    f"net a power-rail name, emit it as a plain label, or set "
                    f"PowerSym.lib explicitly.",
                    stacklevel=3,  # one frame deeper than serialize: still its caller
                )
                if ps.net in flagged:
                    # A flag already drives this net — a second power_out would be an
                    # ERC pin conflict. Keep the planned stub but name the node with a
                    # plain local label instead of a glyph.
                    sym = _snap(ps.sym_at if ps.sym_at is not None else ps.at)
                    lines.append(_emit_net_label(
                        ps.net, sym, deterministic_uuid(f"pwrlbl/{i}/{ps.net}")))
                    for j in range(len(ps.stub) - 1):
                        self._emit_lead(ps.net, _snap(ps.stub[j]), _snap(ps.stub[j + 1]),
                                        deterministic_uuid(f"pwrstub/{i}/{j}"))
                    self._label_only.add(id(ps))
                    continue
                lib = "power:PWR_FLAG"
            # A PWR_FLAG IS the net's power-driver, so this net is already flagged — the
            # auto-flag pass below must not add a second (coincident) one.
            if lib == "power:PWR_FLAG":
                flagged.add(ps.net)
            # Symbol sits at its keepout-resolved position (glue placed it clear of
            # bodies / foreign pins / other power symbols); a stub wire connects it
            # back to the part pin. The pin's outward sends the Value text away.
            sym = _snap(ps.sym_at if ps.sym_at is not None else ps.at)
            # EXP-1: emit at the placer-chosen rotation (glyph body extends along
            # +outward), so the scorer reads the SAME bbox the placer cleared.
            rot = int(getattr(ps, "rotation", 0) or 0)
            rot = repair_glyph_drawn_into_own_body(
                lib, ps, sym, rot, parts, catalog, geometry,
                turn_off_pin=self.turn_flags_off_own_pin)
            if explicit == "power:PWR_FLAG":
                sym, rot = self._flag_off_label(ps, sym, rot)
            self._emit_rail(rails, i, ps, lib, sym, rot, fallback_flag)
            if lib == "power:PWR_FLAG":
                self._emitted_flags.append((ps.net, sym))
            for j in range(len(ps.stub) - 1):
                self._emit_lead(ps.net, _snap(ps.stub[j]), _snap(ps.stub[j + 1]),
                                deterministic_uuid(f"pwrstub/{i}/{j}"))
            if ps.net not in flagged:
                flagged.add(ps.net)
                # De-stack the PWR_FLAG. A flag coincident with this net's power symbol
                # is a full-glyph same_net_power_symbol_overlap — the single largest
                # term in the honest area-cost gap to the hand gold (gold never stacks
                # them). It read as an "already-clear spot" only because the internal
                # light pool omits power symbols. ``glue._place_flags`` picks an
                # occupancy-clear lateral offset (``ps.flag_at`` + ``ps.flag_stub``);
                # we emit the flag there on its stub, with a JUNCTION at the branch
                # node (the stub joins the power-symbol node ≥3-way, which KiCad won't
                # auto-connect). Fall back to coincident when nothing cleared, so a
                # dense board is never regressed.
                # A flag handed to another glyph of the net rides that glyph's anchor.
                carrier, drawn = (ridden_glyph(ps, geometry) if self.flags_own_place
                                  else (None, geometry))
                if ps.flag_at is not None and carrier is None:
                    flag_pos = _snap(ps.flag_at)
                    stub = [_snap(p) for p in ps.flag_stub] or [sym, flag_pos]
                    # Body-up (rot 0) unless the stub's final leg descends INTO the
                    # anchor — then the body would sit ON that leg (the
                    # wire_through_own_power_body HARD, crystal_load_caps GND).
                    # Flip 180 so the body hangs below the anchor instead.
                    flag_rot = 180 if _flag_descends_from_above(
                        stub[-2] if len(stub) >= 2 else sym, flag_pos) else 0
                    self._emit_flag(flags, ps, flag_pos, flag_rot)
                    for j in range(len(stub) - 1):
                        self._emit_lead(ps.net, stub[j], stub[j + 1],
                                        deterministic_uuid(f"flagstub/{ps.net}/{j}"))
                    lines.append(emit_junction(
                        stub[0], deterministic_uuid(f"flagjunc/{ps.net}")))
                    self._branches[id(ps)] = (round(stub[0][0], 3), round(stub[0][1], 3))
                else:
                    # #915: on its own piece of the net where there is room, else on
                    # the glyph's anchor, turned or moved (SR-2167, SR-2179). Ship
                    # frame only — see serialize()'s ``turn_stacked_flags``.
                    flag_pos, flag_rot, reloc_stub = sym, 0, []
                    if self.turn_stacked_flags:
                        flag_pos, flag_rot, reloc_stub = self._place_flag(
                            carrier or ps, lib, rot if carrier is None
                            else int(carrier.rotation or 0), drawn)
                    self._emit_flag_joint(ps.net, reloc_stub, flag_pos, sym)
                    self._emit_flag(flags, ps, flag_pos, flag_rot)
        self._reslot_rail_values(rails, flags)

    def _emit_flag_joint(self, net, stub, flag_pos, anchor):
        """The wire that a flag moved off ``anchor`` brings along (``[start, flag point]`` or
        empty), and the dot where that wire, or the flag without one, joins the net."""
        if stub:
            self._emit_lead(net, stub[0], stub[1], deterministic_uuid(f"flagreloc/{net}"))
        elif flag_pos == anchor:
            return
        at = stub[0] if stub else flag_pos
        if self._needs_junction(net, at, stub=bool(stub)):
            self._flag_dots.add((round(at[0], 3), round(at[1], 3)))
            self.lines.append(emit_junction(
                at, deterministic_uuid(f"flagrelocjunc/{net}")))

    def _place_flag(self, ps, lib, rot, geometry):
        """``(anchor, rotation, stub)`` of the driver flag that shares ``ps``'s glyph."""
        sym = _snap(ps.sym_at if ps.sym_at is not None else ps.at)
        if not self.flags_own_place:
            return place_coincident_flag(
                ps, lib, sym, rot, self.parts, self.catalog, geometry,
                points=self._node_points(ps, sym), taken=self._relocated,
                fields=self._part_field_boxes)
        return place_flag(
            ps, getattr(ps, "lib", None) or lib, sym, rot, self.parts, self.catalog, geometry,
            points=self._node_points(ps, sym), moved=self._relocated,
            drawn=self._flag_wires, fields=self._part_field_boxes,
            hidden_numbers=self._hidden_numbers(), callouts=callout_boxes(self._callouts))

    def _flag_off_label(self, ps, sym, rot):
        """#915: ``(anchor, rotation)`` for a flag that is its net's only symbol, off the
        label that names the net (ship frame only)."""
        if not self.flags_own_place or not shares_a_label(ps, sym, self.geometry):
            return sym, rot
        seeds = [_snap(q.at) for q in self.geometry.labels if q.net == ps.net]
        at, rot, stub = place_named_flag(
            ps, sym, rot, self.parts, self.catalog, self.geometry,
            points=self._node_points(ps, sym, seeds), moved=self._relocated,
            drawn=self._flag_wires, fields=self._part_field_boxes,
            hidden_numbers=self._hidden_numbers(), callouts=callout_boxes(self._callouts))
        self._emit_flag_joint(ps.net, stub, at, sym)
        return at, rot

    def _emit_rail(self, rails, i, ps, lib, sym, rot, fallback_flag):
        """Write ``ps``'s glyph and remember where, for :meth:`_reslot_rail_values`."""
        kw = {"seed": f"{i}_{ps.net}", "outward": ps.outward,
              "instance_path": self.instance_path,
              "instance_project": self.instance_project,
              "show_value": True if fallback_flag else None}
        args = (lib, ps.net, sym, rot, deterministic_uuid(f"pwr/{i}/{ps.net}"),
                self.sheet_uuid)
        rails.append((len(self.lines), ps, args, kw))
        self.lines.append(emit_power_symbol(*args, **kw))

    def _emit_flag(self, flags, ps, flag_pos, flag_rot):
        """Write ``ps``'s net's PWR_FLAG and remember where it is drawn."""
        flags.append((ps.net, flag_pos, flag_rot))
        self.lines.append(emit_power_symbol(
            "power:PWR_FLAG", ps.net, flag_pos, flag_rot,
            deterministic_uuid(f"flag/{ps.net}"), self.sheet_uuid,
            seed=f"flag_{ps.net}", outward=ps.outward,
            instance_path=self.instance_path, instance_project=self.instance_project,
        ))

    def _reslot_rail_values(self, rails, flags):
        """SR-2387: re-emit a rail whose name, drawn above its arrow, would touch a
        part field, pin number, no-connect, wire, body or glyph — beside the
        arrowhead instead (:mod:`.rail_value_slot`). Runs once every glyph and
        flag of the sheet is decided; a clear name is left exactly as written."""
        from ..sch.label_geometry import power_value_text_anchor
        from . import rail_value_slot as rvs
        if not rvs.RAIL_VALUE_SLOT:
            return
        visible = [r for r in rails
                   if not r[2][0].endswith((":GND", "PWR_FLAG")) or r[3]["show_value"]]
        if not visible:
            return
        scene = rvs.scene_obstacles(self.geometry, self.parts, self.catalog,
                                    fields=lambda: rvs.part_field_ink(self.lines),
                                    hidden_numbers=rvs.numbers_hidden_libs(self.lines))
        flag_ink = [rvs.glyph_ink(net, at, rot, rvs.PRIMITIVE_PWR_FLAG)
                    for net, at, rot in flags]
        names = {id(r[1]): rvs.value_ink(
            r[2][1], power_value_text_anchor(r[2][1], r[2][2], r[2][3], lib_id=r[2][0]),
            r[2][3]) for r in visible}
        for idx, ps, args, kw in visible:
            lib, net, sym, rot = args[:4]
            others = [n for k, n in names.items() if k != id(ps)]
            glyphs = [g for q, g in scene["glyphs"] if q is not ps]
            at, ink = rvs.choose_value_at(
                net, sym, rot, lib, scene["boxes"] + glyphs + flag_ink + others)
            names[id(ps)] = ink
            if at != power_value_text_anchor(net, sym, rot, lib_id=lib):
                self.lines[idx] = emit_power_symbol(*args, **kw, value_at=at)

    def emit_wires(self):
        """Wires (snapped, dangling-trimmed), labels, no-connects and junctions."""
        geometry, parts, catalog = self.geometry, self.parts, self.catalog
        snap_wires, lines, _emit_net_label = self.snap_wires, self.lines, self._emit_net_label
        # Wires (the pipeline's own routed segments). The router / Layer-2 templates
        # leak off-grid FREE CORNERS (not pin tips) that raise ``endpoint_off_grid``
        # ERC warnings; ``snap_wires`` quantizes those to the 1.27 mm grid while
        # leaving pin-coincident endpoints exact so a wire never shears off its pin
        # (a symbol with off-grid pins keeps its off-grid connection). Adjacent
        # segments share a corner, so both snap identically — connectivity-safe.
        pin_tips = _pin_tip_set(parts, catalog) if snap_wires else set()
        # SR-3287: a free run the snap would lay on another net's wire takes its other grid line.
        _raw_wire_ends = (snap_wire_ends(geometry.wires, pin_tips) if snap_wires
                          else [(w.a, w.b) for w in geometry.wires])
        # Drop degenerate ZERO-LENGTH segments (start == end). A wire whose two
        # endpoints collapse onto the same point — either emitted coincident by a
        # template/router or snapped together onto one grid node — is invisible but
        # serializes as a malformed segment and can seed a phantom junction dot. It
        # is never load-bearing: whatever it "connected" already shares that exact
        # coordinate. Filter it here so the wire list (and the parallel net list the
        # junction pass reads) never carries one.
        #
        # SR-2077: ``a != b`` compares FLOATS, and a pin-coincident endpoint is kept
        # exact rather than snapped — so two ends on one pin tip that differ in the
        # last bit survive it and are WRITTEN as a zero-length wire (9 of them in 6
        # committed goldens, 8 of which also seeded a junction dot on a pin with one
        # wire). ``collapse_point_wires`` judges the written coordinates instead.
        _point = _emits_as_point if self.collapse_point_wires else (lambda a, b: a == b)
        _kept = [(a, b, w.net) for (a, b), w in zip(_raw_wire_ends, geometry.wires)
                 if not _point(a, b)]
        wire_ends = [(a, b) for (a, b, _n) in _kept]
        _wire_nets = [n for (_a, _b, n) in _kept]
        for i, (a, b) in enumerate(wire_ends):
            lines.append(emit_wire_segment(a, b, deterministic_uuid(f"wire/{i}")))

        # Net labels (the pipeline's label decisions). A boundary PORT label carries
        # an explicit justify (Scope D) so its text grows OUTWARD off the cluster;
        # a LEFT-side pin-anchored plain label carries justify=right for the same
        # reason (SR-192 S0 — KiCad takes horizontal text direction from justify, not
        # rotation); all other plain labels leave justify empty (default "left").
        for i, lab in enumerate(geometry.labels):
            just = getattr(lab, "justify", "") or "left"
            if getattr(lab, "raised", False):        # SR-3146: text above its own wire
                just += " bottom"
            lines.append(_emit_net_label(
                lab.net, _snap(lab.at), deterministic_uuid(f"label/{i}/{lab.net}"),
                rotation_deg=int(lab.rotation), justify=just))

        # No-connects on floating pins (silences pin_not_connected).
        for i, nc in enumerate(geometry.no_connects):
            lines.append(emit_no_connect(_snap(nc), deterministic_uuid(f"nc/{i}")))

        # Junctions where 3+ wire endpoints coincide (KiCad needs an explicit dot).
        # Computed from the (possibly snapped) emitted endpoints so the dot lands on
        # the same node the wires now meet at. ``_wire_nets`` is kept index-parallel
        # to ``wire_ends`` above (both drop the degenerate zero-length segments).
        routed = _junction_points_from(wire_ends, _wire_nets)
        for i, jx in enumerate(routed):
            if jx not in self._flag_dots:
                lines.append(emit_junction(_snap(jx), deterministic_uuid(f"junc/{i}")))
        self._emit_glyph_dots(self._flag_dots.union(self._branches.values(), routed))

        # SR-3146: drawn buses (ship-only; none on any other frame).
        from .bus_run import emit_buses
        lines.extend(emit_buses(getattr(geometry, "buses", ()) or ()))

    def finish(self):
        """The sheet-instances block and the closing paren; returns the text."""
        emit_sheet_instances_block, lines = self.emit_sheet_instances_block, self.lines
        # Root sheet only (SR-706): a sub-sheet that declares its own page "1" gives the
        # project two competing page-1 declarations.
        if emit_sheet_instances_block:
            lines.append("\t(sheet_instances")
            lines.append('\t\t(path "/" (page "1"))')
            lines.append("\t)")
        lines.append(")")
        return "\n".join(lines) + "\n"


def serialize(
    geometry: Geometry,
    parts: dict,
    catalog,
    *,
    metadata=None,
    annotations=(),
    paper: str = "A4",
    sheet_uuid: Optional[str] = None,
    instance_project: str = "",
    subsystem_boxes: bool = True,
    driven_power_nets=frozenset(),
    joint_boxed_ic: bool = True,
    destack_annotations: bool = True,
    destack_escape_rings: bool = False,
    center_on_page: bool = False,
    snap_wires: bool = True,
    relocate_crossing_stubs: bool = False,
    horizontal_fields: bool = False,
    hide_placeholder_pin_numbers: bool = False,
    _run_pierce_pass: bool = True,
    pierce_clear: bool = False,
    global_nets: dict | None = None,
    hierarchical_nets: dict | None = None,
    instance_path: str | None = None,
    emit_sheet_instances_block: bool = True,
    skip_pwr_flag_for=(),
    net_intent: dict | None = None,
    omit_invented_titles: bool = False,
    collapse_point_wires: bool = False,
    turn_stacked_flags: bool = False,
    turn_flags_off_own_pin: bool = False,
    strip_caption_repair: bool = False,
    flags_own_place: bool = True,
    frame_out: dict | None = None,
    subsystem_titles: dict | None = None,
) -> str:
    """Render a `Geometry` (+ placed ``parts`` + ``catalog``) to ``.kicad_sch`` text.

    ``net_intent`` (SR-1102/SR-1411): ``{carrier_ref: {property_name: value}}`` — the
    R25 driver/consumers/purpose carrier ``RunResult.net_intent`` holds (see
    ``sch.emit.net_intent_properties``). Each entry is emitted as HIDDEN
    properties on that ref's symbol instance. No ink is added, so the lex is
    invariant and only the public callers (``golden._serialize``, the
    ``gd_bridge`` build) forward it; a scoring serialization may leave it off.

    ``center_on_page`` (default OFF here; default ON in :func:`serialize_to_file`):
    rigid-translate the whole layout so the content is centered in the page's
    usable area and clears the bottom-right title block. The placer emits from a
    fixed origin, so without this the left ~third of the sheet is empty and a
    bottom cluster can clip the title strip. Because it's a rigid translation
    every ``boundary_score`` metric is invariant — the lex tuple does not change,
    so the internal score-gated passes (which call this with the default OFF)
    stay byte-identical and only the final file artifact is re-framed.

    ``parts`` is ``{ref: PartSpec}`` at the final placement (carried on
    ``RunResult``). Power symbols, wires, labels, and no-connects come from the
    Geometry the glue completed from the pipeline's net-render decisions.

    ``metadata`` / ``annotations`` (SR-685): the DOCUMENT layer the spec carries and
    this serializer used to drop on the floor — ``CircuitSpec.metadata`` becomes the
    ``(title_block …)`` (via the legacy :func:`emit_title_block`, reused as-is) and
    ``CircuitSpec.annotations`` become free-text ``(text …)`` / ``(text_box …)``
    callouts (see :func:`_spec_annotation_lines` for the page-absolute anchor
    semantics). Both default empty, so every existing caller — the score-gated
    internal passes, the corpus/golden emit, ``serialize_to_file`` — is
    byte-identical; only ``sch_writer._build_sch_via_sch_gd`` forwards them.

    ``joint_boxed_ic`` (default ON): run the bounded joint power↔annotation
    relocation (:func:`_joint_relocate_boxed_ics`) before placing annotations —
    for an IC ringed by power on all four sides, move the ONE power symbol
    blocking its least-conflicting annotation side so the Value text gets a clear
    side. Cascade-free (it runs here, the last actor; upstream placement is
    untouched). Behaviour-preserving when no boxed-in IC exists (it relocates
    nothing and the annotation pass is identical).

    ``destack_annotations`` (default ON): in the annotation placer's last-resort
    branch, prefer a Value side that does NOT stack on the part's own Reference
    (R4/R5 — kills the ``C5100nF`` merge). Default True for the FINAL/public emit.
    The internal score-gated passes in ``glue.run_on_spec`` (label-slide,
    crossing-reroute) serialize with ``destack_annotations=False`` so their lex
    comparison is unperturbed by this text-only change — otherwise the shifted
    score makes those greedy gates accept a different wire move (measured to
    introduce an opamp_inverter wire crossing). De-stacking moves only Value TEXT
    (never wires/connectivity), so the final wires equal the gate-chosen wires.

    ``destack_escape_rings`` (default OFF, SR-1025): the de-stack ladder's last
    rung before "keep the self-stack" — the same scorer-faithful re-search over
    the OUTWARD rings (``+1`` / ``+2`` text-rows past the first ring). It is a
    ship-frame-only cosmetic, threaded explicitly by the public writer
    (``sch.gd_bridge``), the golden harness, the L6 floor and the scaffold gates,
    and deliberately NOT part of ``golden.SERIALIZE_KW``. Three emits INSIDE the
    placement pass run this ladder with ``destack_annotations`` at its default
    (``_nudge_pierced_hosts._emit_score``, ``_stack_divider_floaters._emit``, the
    SR-985 label-eclipse gate) and gate wire/glyph moves on the resulting lex, and
    ``_ship_frame_lex_cost`` / ``registry._final_frame_shorts`` score
    ``SERIALIZE_KW`` frames inside refine/selection. Measured: with the rung
    visible to them, lmr33630 re-sat its GND glyph onto U1's body
    (``wire_through_own_power_body`` 0 -> 1) although its ship-frame annotations
    never moved. Default OFF keeps every one of those gates byte-for-byte.

    ``omit_invented_titles`` (default OFF, SR-2003): withhold the TITLE text of a
    cluster box whose group name the grouping invented (a Louvain ``subsystem_0``;
    ``spec_model.untitled_layout_groups``). The box, its title strip and every
    keep-out stay. Ship-frame-only, threaded like ``destack_escape_rings`` by the
    public writer (``sch.gd_bridge``) and the golden harness, and for the same
    reason NOT part of ``golden.SERIALIZE_KW``: the title is a scored obstacle in
    the candidate and selection frames, and taking it out of THEM was measured to
    move layout (lmr33630: two power glyphs re-sat) and selection (tps56a37: the
    pick fell from ``{decap_anchor, pin_anchor}`` to ``{}``, shipped HARD 1 -> 3).
    So every scoring frame — and the in-memory oracle, ``build_pool_from_geometry``
    — still carries the title; the shipped file differs from them by exactly this
    one text element. A score taken on the shipped FILE can therefore differ from
    the in-pipeline score by whatever touched the title (lt8640: one cosmetic graze).

    ``collapse_point_wires`` (default OFF, SR-2077): drop a wire whose two endpoints
    are WRITTEN identically (``%.4f``), not only one whose floats compare equal.
    The pipeline leaves last-bit-noisy segments on pin tips — a port label kept
    at its pin by ``_slide_clear_anchor``'s ``k = 0`` step is "stubbed" from the
    raw pin to ``_snap(pin)``, a repair route splices a raw endpoint onto a
    snapped vertex — and ``snap_wires`` keeps pin-coincident endpoints exact, so
    nothing collapsed them: they shipped as zero-length ``(wire …)`` blocks, and
    their two endpoints pushed a pin with ONE real wire to the junction pass's
    three, drawing a dot there. Ship-frame-only, threaded like
    ``omit_invented_titles`` by the public writer (``sch.gd_bridge``) and the
    golden harness, and for the same reason: with it on in every frame the
    in-pipeline scoring frames change too, and that was measured to re-seat a
    decoupling cap on ``dual_ldo_power_tree``, a sheet with no such wire in its
    shipped file. A zero-length wire bonds nothing its point does not already
    bond (ERC and the kicad-cli netlist are identical with and without it).

    ``snap_wires`` (default ON): quantize every router wire endpoint to the
    1.27 mm connection grid, EXCEPT endpoints that coincide with a pin tip (those
    stay exact so the wire never shears off its pin). Power stubs, labels,
    no-connects and junctions are already snapped at emit; only the pipeline's
    own routed ``geometry.wires`` were trusted to be pre-snapped, and the router
    /templates leak off-grid free corners (``endpoint_off_grid`` ERC warnings).
    Snapping free corners is connectivity-safe — adjacent segments share the
    corner, so both snap to the same point. The internal score-gated passes pass
    ``snap_wires=False`` so their lex comparison reads the raw routed geometry
    (the corners they reason about), staying byte-identical; the public artifact
    is snapped. See :func:`offgrid_connectivity_points` for the invariant.

    ``horizontal_fields`` (default OFF here; ON for the final/public emit): emit each
    part's Reference/Value field angle so the text renders HORIZONTAL regardless of
    body rotation. KiCad combines the field angle with the symbol rotation, so a
    90°/270° part with the default field angle 0 renders its value text VERTICAL,
    piling it across the body/wires (corpus-wide value-over-body, 2026-06-15). Like
    ``snap_wires`` / ``center_on_page`` this is final-emit-only: it changes only the
    field angle digit (never a position or wire), so the internal score-gated passes
    (default OFF) stay byte-identical and the refine never reflows — turning it on
    mid-pipeline shifts the gate's annotation bbox and was measured to introduce wire
    lethals (crystal_rotated). UNLIKE snap_wires/center_on_page this is NOT lex-
    invariant (wider horizontal text can graze a neighbor), so ``serialize_to_file``
    does NOT default it on (that function is also the scoring serialization for
    ``_serialized_lex`` / the scorecard); only the genuine public-build callers
    (``sch_writer.build_sch`` and ``golden.SERIALIZE_KW``) opt in, so the shipped /
    rendered schematic is legible while every scorer stays on the legacy artifact.

    MULTI-SHEET (SR-706). Five arguments carry the hierarchy contract that
    ``sch/hierarchy.build_multi_sheet_project`` already applies to the legacy
    emitter; every one defaults to the single-sheet behaviour, so a single-sheet
    emit is byte-identical and the corpus does not move:

    ``global_nets`` / ``hierarchical_nets`` — ``{net: shape}``. A net named here
    emits ``(global_label …)`` / ``(hierarchical_label …)`` instead of a plain
    ``(label …)``, which is what makes a net readable across sheets. Note this
    covers MORE than genuinely cross-sheet nets: SR-545 promotes even sheet-LOCAL
    nets to global on a multi-sheet design, because KiCad qualifies a plain label
    with its sheet path (``/buzzer/BUZZ_DRV``) while the PCB side writes the bare
    name, and every such pad then reads as a ``net_conflict`` under
    ``kicad-cli pcb drc --schematic-parity``.

    ``instance_path`` — the ``/<root_uuid>/<instance_uuid>`` this sheet is
    instantiated at. Symbol instance blocks must carry it or KiCad cannot resolve
    the sub-sheet's references.

    ``emit_sheet_instances_block`` — a SUB-sheet must not emit one; only the root
    does. Emitting it on every sheet gives the project two competing page-1
    declarations.

    ``turn_stacked_flags`` (default OFF, SR-2167): a driver PWR_FLAG that falls back to
    the anchor of its rail glyph, or of the label that names its net, is given a place of
    its own on the net (#915, ``flag_own_place``). Where there is no room it stays on the
    anchor, turned to a side clear of the glyph, or is moved farther along its net
    (SR-2179, ``pwr_flag_unstack.place_coincident_flag``). Ship-frame-only, like
    ``collapse_point_wires``: it changes the flag's footprint, and turning it in the
    candidate and selection frames was measured to re-rank them (the in-memory
    frames run ink-blind, and the stacked flag's box was what priced a glyph on a
    label there) — solar_charger_pd +1 LETHAL, a reshuffled lmr33630 and a
    mcu_quad_decoupling ``{}`` build with a new inter-net glyph overlap.

    ``flags_own_place=False`` (#1145) leaves out the first of these, the place of its own:
    ``side_comb`` plans on that sheet, where the flag still takes its room at the mark.

    ``turn_flags_off_own_pin`` (default OFF, SR-2314): a stubless glyph whose DRAWN
    body points back along its own pin (an op-amp's ``V+``/``V-`` PWR_FLAG,
    rotated by the GND table its net would get) is turned to point along
    ``+outward`` (``glyph_reface._turn_off_own_pin``). Ship-frame-only, like
    ``turn_stacked_flags``: inside the refine loops the labels it must stay off
    are still moving, and with the turn visible there the op-amp decaps were
    re-placed (measured: 8 goldens re-laid-out, opamp_buffer's Cvp rotated).

    ``strip_caption_repair`` (default OFF, #443): a part's Reference / Value the ship
    frame draws in an IC's pin-name strip is moved to another side of its part
    (``strip_caption_repair.repair_strip_captions``, score-gated). Ship-frame-only,
    like ``turn_flags_off_own_pin``: it runs only with ``horizontal_fields``, and no
    candidate or selection frame asks for it.

    ``frame_out`` (SR-3453): when a dict is passed, ``frame_out["translation"]``
    is set to the ``(dx, dy)`` the page centring applied (``(0.0, 0.0)`` when it
    did not move the sheet). A scorer that reads this sheet and also holds
    placer-frame coordinates (``_serialized_lex``'s motif segments) shifts them
    by it. Output text is unchanged.

    ``skip_pwr_flag_for`` — net names whose PWR_FLAG another sheet already owns.
    KiCad needs exactly one flag per net PROJECT-wide, and the flag's UUID seed is
    keyed on net name alone, so a per-sheet flag would both over-drive the net and
    collide on UUID.
    """
    p = _SerializePass(geometry, parts, catalog, metadata, annotations, paper, sheet_uuid,
                        instance_project, subsystem_boxes, driven_power_nets, joint_boxed_ic,
                        destack_annotations, destack_escape_rings, center_on_page, snap_wires,
                        relocate_crossing_stubs, horizontal_fields,
                        hide_placeholder_pin_numbers, _run_pierce_pass, pierce_clear,
                        global_nets, hierarchical_nets, instance_path,
                        emit_sheet_instances_block, skip_pwr_flag_for, net_intent,
                        omit_invented_titles=omit_invented_titles,
                        collapse_point_wires=collapse_point_wires,
                        turn_stacked_flags=turn_stacked_flags,
                        turn_flags_off_own_pin=turn_flags_off_own_pin,
                        subsystem_titles=subsystem_titles,
                        strip_caption_repair=strip_caption_repair,
                        flags_own_place=flags_own_place)
    p.prepare()
    if frame_out is not None:
        frame_out["translation"] = p.page_translation
    p.header()
    p.pre_emit()
    p.emit_parts()
    p.emit_power()
    p.emit_wires()
    return p.finish()


def serialize_to_file(
    geometry: Geometry, parts: dict, catalog, out_path: Path | str, **kw
) -> Path:
    # The file is the consumable artifact, so center it on the page by default.
    # Callers that need the raw placer frame (golden-position diffs) pass
    # center_on_page=False explicitly. serialize() itself defaults OFF so the
    # internal score-gated text passes stay byte-identical.
    kw.setdefault("center_on_page", True)
    # F2: fix foreign-net stub crossings on the consumable artifact too. serialize()
    # defaults this OFF so the internal score-gated passes stay byte-identical; the
    # final-emit wrapper turns it on (mirrors center_on_page). It mutates geometry
    # in place BEFORE centering, so the caller's crossing metric sees the fix.
    kw.setdefault("relocate_crossing_stubs", True)
    # NOTE: ``horizontal_fields`` is NOT defaulted on here. Unlike center_on_page /
    # snap_wires (lex-invariant cosmetics), horizontalizing rotated-part field text
    # CHANGES the annotation bboxes the scorer sees (wider horizontal vs narrow
    # vertical text), so it is not score-preserving. serialize_to_file is the scoring
    # serialization for _serialized_lex / the scorecard / score_schematic_lex as well
    # as the public build, so forcing it on here would perturb selection (reflow) and
    # flip the corpus lethal/HARD floor. The genuine public-build caller
    # (sch_writer.build_sch) and the golden/corpus emit (golden.SERIALIZE_KW) opt in
    # explicitly; every scoring caller leaves it OFF (byte-identical to legacy).
    out = Path(out_path)
    out.write_text(serialize(geometry, parts, catalog, **kw))
    return out
