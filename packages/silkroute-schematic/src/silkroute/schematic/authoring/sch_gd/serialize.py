"""Geometry → ``.kicad_sch`` serializer (the emit layer).

This is the piece that turns the new pipeline from "scores a number" into
"produces a verifiable artifact". It emits the pipeline's OWN geometry — its
placement, its routed wires, its wire/label decisions, its power symbols — as a
valid KiCad schematic, so the file can be ERC-checked and rendered. Until this
existed we borrowed ``build_sch`` (which re-did its own wiring), so we were never
evaluating the redesign's actual output.

Reuses the existing element emitters (``sch/emit.py``, ``sch/power_symbols.py``)
and the symbol catalog's ``lib_symbols`` blocks — only the document assembly +
glyph-from-Geometry mapping is new here.

Acceptance gate (per the development standard): the emitted file must pass
``kicad-cli sch erc`` (isolated-pin warnings on interface pins are OK) and render
to a PNG that reflects the Geometry. Run that gate after every phase.
"""

from __future__ import annotations

import re as _re
from contextlib import suppress as _suppress
from dataclasses import replace as _dc_replace
from pathlib import Path
from typing import Optional

from ..sch.boundary_score import SHEET_DIMS_MM
from ..sch.constants import KICAD_SCH_FORMAT_VERSION
from ..sch.emit import (
    compute_subsystem_bboxes,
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
from .glyph_reface import repair_glyph_drawn_into_own_body
from .ir import Geometry, LabelGlyph, PowerSym, WireSeg
from .serialize_annotations import (
    _INLINE_CAPTION_GAP_MM,
    _annotation_overrides,
    _annotation_repair_occ,
    _annotation_repair_targets,
    _annotation_side_candidates,
    _inline_caption_candidates,
    _rect_overlap_area,
    _repair_ship_annotation_overlaps,
    _ship_prop_box,
    _try_repair_field,
)
from .serialize_emit import (
    _CONN_LIB_RE,
    _connector_as_ic_libs,
    _hide_pin_numbers_in_blocks,
    _spec_annotation_lines,
    serialize,
    serialize_to_file,
)
from .serialize_frame import (
    _AUTO_PAPER_LADDER,
    _PAGE_DIMS,
    _PAGE_MARGIN_MM,
    _TITLE_BLOCK_H_MM,
    _TITLE_BLOCK_W_MM,
    _center_translation,
    _content_bbox,
    _expanded_subsystem_boxes,
    _flag_descends_from_above,
    _flag_prev_point,
    _label_glyph_bbox,
    _lift_title_strips_clear_of_bodies,
    _lift_title_strips_clear_of_wires,
    _paper_for_content,
    _pwr_glyph_bbox,
    _title_bboxes_from,
    _translate_geometry,
    _wire_thin_bbox,
    _xlate,
)
from .serialize_glyphs import (
    _PWR_LATS_MM,
    _PWR_STUBS_MM,
    _cand_rakes_foreign_pin,
    _foreign_pin_stub_obstacles,
    _joint_relocate_boxed_ics,
    _pierce_probe,
    _point_on_other_wire,
    _pwr_stub_candidates,
    _relocate_crossing_stubs,
    _relocate_pierced_glyphs,
    _seg_foreign_contact,
    _seg_pair_interior_cross,
    _seg_through_bbox,
    _slide_pierced_wire_corner,
    _try_slide_zbend,
    _vkey,
    _zbend_around,
)

# SR-1825: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (grid -> frame -> glyphs -> annotations -> emit).
# Every moved name is re-exported so ``serialize.X`` keeps resolving for every
# import site. Rebinding a MOVED name HERE changes nothing the moved code
# calls: each sibling binds what it uses at import, so a monkeypatch must
# target the module whose code makes the call (e.g.
# ``serialize_glyphs._relocate_pierced_glyphs``).
# ruff: noqa: F401
from .serialize_grid import (
    _GRID_MM,
    _junction_points,
    _junction_points_from,
    _on_grid,
    _on_segment_interior,
    _pin_tip_set,
    _snap,
    _snap_endpoint,
    offgrid_connectivity_points,
)
