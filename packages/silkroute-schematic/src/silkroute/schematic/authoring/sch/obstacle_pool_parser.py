"""Parse an emitted ``.kicad_sch`` into an :class:`ObstaclePool`.

Reads back the schematic file the emitter just produced and registers
every obstacle class the pool knows about: component bodies, pin-name
text inside bodies, plain labels, global/hier labels, power symbols,
wire segments, free text, and text boxes.

This is the work-checking layer the user called out — the pool's
contents come directly from the emitted file, so what the overlay
draws is exactly what KiCad will render.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import replace
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr
from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.core.sexpr import tag_of
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkroute.parts.authoring.symbol_lib import lib_symbols_body_style

from .annotation_collisions import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    _bboxes_for_label_rotations,
    _bboxes_for_power_symbol_rotations,
)
from .geometry import _apply_mirror, rotate_2d
from .label_geometry import faithful_text_bbox, field_glyph_band, oriented_text_bbox
from .obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_label_obstacle,
    make_no_connect_obstacle,
    make_pin_stub_obstacle,
    make_pin_text_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from .obstacle_pool_parser_build import (
    _reconcile_cluster_titles,
    build_pool_from_sch,
)

# SR-1945: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (libsym -> sexpr -> register -> build). Every moved
# name is re-exported so ``obstacle_pool_parser.X`` keeps resolving for every
# import site. Rebinding a MOVED name HERE changes nothing the moved code
# calls: each sibling binds what it uses at import, so a monkeypatch must
# target the module whose code makes the call (e.g.
# ``obstacle_pool_parser_register._register_symbol``).
# ruff: noqa: F401
from .obstacle_pool_parser_libsym import (
    _lib_symbol_body_bbox_local,
    _lib_symbol_body_ink_local,
    _lib_symbol_pins,
    _lib_symbol_unit_geometry,
    _pin_names_hidden,
    _pin_numbers_hidden,
    _subsym_unit,
    _walk_arc_points,
    _walk_circles,
    _walk_pins,
    _walk_polyline_points,
    _walk_rectangles,
)
from .obstacle_pool_parser_register import (
    _PIN_TEXT_FONT_MM,
    _PIN_TEXT_INWARD_OFFSET_MM,
    _TEXTBOX_INK_PAD_MM,
    _cos_lib,
    _register_free_text,
    _register_label,
    _register_no_connect,
    _register_sheet_rectangle,
    _register_symbol,
    _register_symbol_property_text,
    _register_textbox,
    _register_wire,
    _sin_lib,
    _world_bbox,
)
from .obstacle_pool_parser_sexpr import (
    _atom_value,
    _find_atom,
    _symbol_mirror,
    _text_justify,
    _uuid_or,
    _xy,
    _xyr,
)
