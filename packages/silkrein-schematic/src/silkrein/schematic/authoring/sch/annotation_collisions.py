"""Phase 4d-trace-tighten-9 — Annotation-vs-annotation collision walk.

Generalizes the K25 (4c-keepout-4) annotation-vs-body walker to treat
all emitted text — per-pin labels, power-symbol text, hier/global
labels, free-text annotations — as one obstacle pool. Each text
item's anchor shifts to clear ANY other text item, not just bodies.

Pure function. Deterministic.

Decision constraints (from the kickoff brief):

* Pinned items (cross-sheet bonded, author-set via R23
  ``criticality=high``) never shift. Locked.
* Order shifts by priority so high-priority items
  (power_symbol > hier_label > free_text > label) effectively get the
  "best position"; lower-priority items navigate around them.
* No semantic content changes — position shifts only.
* Solver-off path stays byte-identical. The dispatcher in
  ``sch_writer`` only invokes this walker when ``use_trace_solver``
  is on.
"""
from __future__ import annotations

import re
import warnings
from dataclasses import dataclass, replace
from typing import Optional

# SR-1815: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (model -> resolve -> parse -> rewrite). Every moved
# name is re-exported so ``annotation_collisions.X`` keeps resolving for every
# import site. Rebinding a MOVED name HERE changes nothing the moved code
# calls: each sibling binds what it uses at import, so a monkeypatch must
# target the module whose code makes the call (e.g.
# ``annotation_resolve._resolve_one_item``).
# ruff: noqa: F401
from .annotation_model import (
    _CARDINALS,
    _GRID_MM,
    _OCTANTS,
    _PRIORITY,
    _ROTATION_CANDIDATES,
    _SHIFT_DISTANCES_MM,
    ANNOTATION_CLEAR_RADIUS_MM,
    KNOWN_KINDS,
    MAX_ANNOTATION_SHIFT_ITERS,
    AnnotationItem,
    _bboxes_for_label_rotations,
    _bboxes_for_power_symbol_rotations,
    _collides_with_any,
    _padded,
    _priority_for,
    _shifted_bbox,
    _sort_key,
)
from .annotation_parse import (
    _DEFAULT_FREE_TEXT_FONT_MM,
    _DEFAULT_LABEL_FONT_MM,
    _GLOBAL_RE,
    _HIER_RE,
    _LABEL_RE,
    _POWER_SYM_RE,
    _TEXT_RE,
    _TEXTBOX_RE,
    _WIRE_BLOCK_RE,
    _build_wire_endpoint_index,
    _build_wire_segments_list,
    _classify_text,
    _classify_textbox,
    _outward_from_wire,
    _outward_from_wire_interior,
    _segment_contains_interior_point,
    _unescape,
    collect_items_from_lines,
)
from .annotation_resolve import (
    _MAX_STUB_LENGTH_MM,
    _STUB_EXTEND_DISTANCES_MM,
    _overlap_area,
    _resolve_one_item,
    _score,
    _try_co_rotation_rescue,
    _try_outward_shifts,
    _try_rotations,
    resolve_annotation_collisions,
)
from .annotation_rewrite import (
    _AT_RE,
    _WIRE_PTS_RE,
    _emit_interior_stub_blocks,
    _rewrite_wire_endpoint,
    _split_wire_at_pin_tips_through,
    dedup_annotations_in_lines,
    rewrite_anchor,
    split_all_wires_through_pin_tips,
)
from .geometry import bbox_overlap, segment_crosses_bbox
from .label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    bboxes_for_label_rotations,
    bboxes_for_power_symbol_rotations,
)
from .text_layout import annotation_text_bbox
