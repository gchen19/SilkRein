"""Panelization (issue SR-759) — one DRC-clean board → the array the line runs.

An assembly house does not run single boards; it runs a **panel**: an N x M
array of the same board, held together by break tabs, surrounded by rails wide
enough for the conveyor to clamp and for the tooling/fiducial features the
placement machine needs. Everything about that panel is a fab-side artifact, so
this module deliberately produces a **real** ``.kicad_pcb`` — copies + rails +
breaks on ``Edge.Cuts`` — and the existing DRC / gerber / render / fab-package
loop applies to it unchanged. Nothing here invents a parallel verification path.

Four pieces:

* :class:`PanelSpec` + :func:`parse_panel_spec` — the panel is **declared**
  (rows x cols, rail width and which sides carry rails, break method, tab count
  and width, tooling holes, fiducials), never inferred. Every per-fab minimum
  (rail width, routed-street width, tab length, edge clearance, V-score
  thickness window, panel size) lives on :class:`~.board_spec.FabProfile` and
  is checked **at parse**, so a 3 mm rail against a 5 mm-minimum line is
  refused before anything is emitted rather than discovered at fab.
* :func:`plan_panel` — resolves board origins, the routed streets between them,
  and the break tabs that interrupt those streets.
* :func:`panelize` — replicates the source board into the plan and writes the
  panel. Each copy gets its own UUIDs, its own refdes suffix and its own net
  identities, because a panel with four footprints sharing one UUID is not a
  board KiCad will open, and four boards sharing one ``VIN`` net is a ratsnest
  that says the copies must be wired together.
* the break-tab / SMD-pad audit — a tab that lands over a pad near the board
  edge means the depanel router (or the residual tab stub, or the snapping
  stress) is on top of a solder joint. Tabs are first **slid along the edge** to
  a clear position; whatever cannot be cleared is reported in
  ``tab_pad_conflicts`` and mirrored into ``warnings``. Never silent.

Panel frame
-----------

Panel coordinates start at ``(0, 0)`` (top-left, KiCad's y-down frame). Boards
are laid out row-major. Between anything that must separate — board/board,
board/rail — sits a *street* of ``gap_mm``.

``Edge.Cuts`` is **not** drawn as "panel rectangle plus one rectangle per
street". Two cut rectangles that share an edge (a vertical street meeting a
horizontal one) or that sit exactly on the panel boundary (a street reaching an
un-railed side) give KiCad a self-touching outline, which its outline resolver
rejects. Instead the substrate — panel minus streets plus tabs — is rasterized
onto the arrangement grid of every street/tab coordinate and its boundary is
traced into closed loops (:func:`trace_substrate`). One loop per connected
boundary, emitted as a ``gr_poly``: the panel's real edge with its notches, and
one hole per enclosed slot. The same trace answers "would a board fall out?" —
more than one solid component means the tabs do not hold the panel together.

V-score panels have no streets at all (``gap_mm`` must be 0): the boards butt
together, ``Edge.Cuts`` is the panel rectangle alone, and the score lines are
documentation, emitted on ``User.Comments`` running the full width/height of
the panel because that is how the blade travels.

Mouse-bite perforations are drilled along the **centre line of the street**,
spanning the tab, so the hole line is symmetric between the two boards it
separates and keeps maximum clearance to both cut edges. Each board is left
with at most ``gap_mm / 2`` of stub, which is what a deburring pass removes.
"""
from __future__ import annotations

import copy as _copy
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import sexpdata
from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import FabProfile, get_fab_profile
from silkrein.core.authoring.fab_capabilities import panel_limit
from silkrein.core.authoring.fab_profile_name import board_copper_layers as _cu_layers
from silkrein.core.inputs import as_number, number, refuse_unknown, whole
from silkrein.core.pad_copper import file_pad_box, is_custom_pad
from silkrein.core.pad_rect import file_pad_rect, pad_rect_delta, pad_shape_offset, parse_at
from silkrein.fab.authoring import panel_coupons
from silkrein.fab.authoring.panel_edges import (
    SHAPED_OUTLINE_WARNING,
    _coords,
    _edge_bbox,
    cutouts_of,
)
from silkrein.fab.authoring.panel_fiducials import fiducial_label_at, fiducial_offset
from silkrein.fab.authoring.panel_project import copy_net_name, write_panel_project
from silkrein.layout.authoring.pcb.feature_outline import report_features

# --- vocabulary --------------------------------------------------------------

#: How the boards come apart. ``mouse_bites`` = perforated tabs (default, works
#: at any thickness); ``v_score`` = scored lines, no streets, thickness-gated by
#: the fab profile; ``tab_route`` = routed streets with plain (un-perforated)
#: tabs the depaneller cuts.
BREAK_METHODS = ("mouse_bites", "v_score", "tab_route")

#: Which panel sides carry a solid rail.
RAIL_SIDES = ("top_bottom", "left_right", "all", "none")

# Edge.Cuts stroke width, matching the single-board emitter.
_EDGE_WIDTH_MM = 0.1

# KiCad layer record for the documentation layer V-score lines land on. The
# minimal emitter's layer table omits it, so panelize splices it in — but ONLY
# when a V-score panel actually needs it (an unused enabled layer would show up
# as an empty extra gerber).
_CMTS_USER_LAYER = '\t\t(19 "Cmts.User" user "User.Comments")'

# Tab-vs-pad audit: how far in from the board edge a break tab is considered to
# threaten a pad. A mouse-bite stub plus the deburring pass reaches roughly a
# millimetre; the router bit that cuts a plain tab reaches further. Overridable
# per spec via ``tab_keepout_mm``.
_DEFAULT_TAB_KEEPOUT_MM = 1.0

# Tab-sliding search step (how finely a tab is walked along its edge looking for
# a pad-free position before it is flagged).
_TAB_SLIDE_STEP_MM = 0.25

# Clear space kept between the outermost mouse-bite hole and the end of the tab
# (i.e. the routed street's cut edge), on top of the hole radius.
_MOUSE_BITE_END_MARGIN_MM = 0.5

# Geometry epsilon. Panel coordinates are millimetres rounded to 4 dp.
_EPS = 1e-6


# --- panel spec --------------------------------------------------------------


@dataclass
class PanelSpec:
    """A declared panel. See :func:`parse_panel_spec` for the validated door.

    ``rail_mm`` is the SOLID rail; the separating street between rail and board
    is ``gap_mm`` on top of it, so the panel is
    ``rail + gap + cols*w + (cols-1)*gap + gap + rail`` wide when both side
    rails are present.
    """
    rows: int = 1
    cols: int = 1
    rail_mm: float = 5.0
    rail_sides: str = "top_bottom"
    gap_mm: float = 2.0
    break_method: str = "mouse_bites"
    tabs_per_edge: int = 2
    tab_width_mm: float = 5.0
    mouse_bite_hole_mm: float = 0.5
    mouse_bite_pitch_mm: float = 1.0
    tooling_hole_mm: float = 3.175
    tooling_hole_inset_mm: float = 5.0
    fiducials: bool = True
    fiducial_copper_mm: float = 1.0
    fiducial_mask_mm: float = 2.0
    tab_keepout_mm: float = _DEFAULT_TAB_KEEPOUT_MM
    fab_profile: str | None = None
    # SR-2640: impedance coupons on a rail (panel_coupons.CouponRailSpec); its
    # resolved rail_width_mm widens that one rail.
    coupons: Any = None

    @property
    def board_count(self) -> int:
        return self.rows * self.cols

    def to_dict(self) -> dict:
        return {
            "rows": self.rows, "cols": self.cols,
            "rail_mm": self.rail_mm, "rail_sides": self.rail_sides,
            "gap_mm": self.gap_mm, "break_method": self.break_method,
            "tabs_per_edge": self.tabs_per_edge,
            "tab_width_mm": self.tab_width_mm,
            "mouse_bite_hole_mm": self.mouse_bite_hole_mm,
            "mouse_bite_pitch_mm": self.mouse_bite_pitch_mm,
            "tooling_hole_mm": self.tooling_hole_mm,
            "tooling_hole_inset_mm": self.tooling_hole_inset_mm,
            "fiducials": self.fiducials,
            "fiducial_copper_mm": self.fiducial_copper_mm,
            "fiducial_mask_mm": self.fiducial_mask_mm,
            "tab_keepout_mm": self.tab_keepout_mm,
            "fab_profile": self.fab_profile,
            "coupons": self.coupons.to_dict() if self.coupons else None,
        }


def _rail_widths(spec: PanelSpec) -> tuple[float, float, float, float]:
    """``(left, top, right, bottom)`` solid-rail widths for ``rail_sides``."""
    r = spec.rail_mm
    lr = r if spec.rail_sides in ("left_right", "all") else 0.0
    tb = r if spec.rail_sides in ("top_bottom", "all") else 0.0
    out = [lr, tb, lr, tb]
    if spec.coupons is not None and spec.coupons.rail_width_mm:
        out[panel_coupons.RAIL_INDEX[spec.coupons.rail]] = spec.coupons.rail_width_mm
    return tuple(out)


def _positive(raw: dict, key: str, default: float) -> float:
    v = raw.get(key)
    if v is None:
        return float(default)
    v = number(as_number(v), f"panel.{key}", unit="mm")
    if v < 0:
        msg = f"panel.{key} must be >= 0, got {v}"
        raise ValueError(msg)
    return v


def _check_rails(spec: PanelSpec, profile: FabProfile) -> None:
    """Rail width + tooling-hole fit against the fab minimums."""
    rails = _rail_widths(spec)
    if any(r > 0 for r in rails) and spec.rail_mm < profile.min_panel_rail_mm - _EPS:
        msg = (f"panel.rail_mm {spec.rail_mm} < {profile.min_panel_rail_mm} mm "
               f"minimum rail for fab profile {profile.key!r} — a narrower rail "
               f"flexes on the conveyor and the depanel router has nothing to "
               f"clamp. Widen the rail, or set rail_sides='none' to declare a "
               f"rail-less panel.")
        raise ValueError(msg)
    if spec.rail_sides == "none" and spec.tooling_hole_mm > 0:
        msg = ("panel.tooling_hole_mm needs a rail to live in; set rail_sides "
               "to something other than 'none', or tooling_hole_mm=0")
        raise ValueError(msg)
    if spec.tooling_hole_mm <= 0:
        return
    if spec.tooling_hole_mm < profile.min_hole_mm - _EPS:
        msg = (f"panel.tooling_hole_mm {spec.tooling_hole_mm} < "
               f"{profile.min_hole_mm} mm minimum hole for fab profile "
               f"{profile.key!r}")
        raise ValueError(msg)
    need = spec.tooling_hole_mm + 2 * profile.min_panel_edge_clearance_mm
    if need > spec.rail_mm + _EPS:
        msg = (f"panel.tooling_hole_mm {spec.tooling_hole_mm} does not fit a "
               f"{spec.rail_mm} mm rail: it needs {need:g} mm with "
               f"{profile.min_panel_edge_clearance_mm} mm edge clearance either "
               f"side. Widen the rail or shrink the hole.")
        raise ValueError(msg)


def _check_vscore(spec: PanelSpec, profile: FabProfile,
                  board_thickness_mm: float | None) -> None:
    if spec.gap_mm > _EPS:
        msg = (f"panel.gap_mm must be 0 for break_method='v_score' (got "
               f"{spec.gap_mm}): a scored panel has no routed street — the "
               f"boards butt together and the blade cuts the shared line.")
        raise ValueError(msg)
    lo = profile.vscore_min_board_thickness_mm
    hi = profile.vscore_max_board_thickness_mm
    if board_thickness_mm is not None and not (
            lo - _EPS <= board_thickness_mm <= hi + _EPS):
        msg = (f"break_method='v_score' needs a finished board thickness in "
               f"[{lo}, {hi}] mm for fab profile {profile.key!r}; this board is "
               f"{board_thickness_mm} mm. Use break_method='mouse_bites'.")
        raise ValueError(msg)


def _check_breaks(spec: PanelSpec, profile: FabProfile,
                  board_thickness_mm: float | None) -> None:
    """Break-method geometry (street width, tab length, V-score window)."""
    if spec.break_method == "v_score":
        _check_vscore(spec, profile, board_thickness_mm)
        return
    if spec.gap_mm < profile.min_panel_gap_mm - _EPS:
        msg = (f"panel.gap_mm {spec.gap_mm} < {profile.min_panel_gap_mm} mm "
               f"minimum routed street for fab profile {profile.key!r} — the "
               f"depanel router bit does not fit.")
        raise ValueError(msg)
    if spec.tabs_per_edge < 1:
        msg = "panel.tabs_per_edge must be >= 1 for a routed panel"
        raise ValueError(msg)
    shortest = panel_limit(profile, "min_panel_tab_mm", spec.break_method)
    if spec.tab_width_mm < shortest - _EPS:
        msg = (f"panel.tab_width_mm {spec.tab_width_mm} < {shortest:g} mm minimum "
               f"break tab for fab profile {profile.key!r}")
        raise ValueError(msg)
    if spec.break_method != "mouse_bites":
        return
    if spec.mouse_bite_hole_mm < profile.min_hole_mm - _EPS:
        msg = (f"panel.mouse_bite_hole_mm {spec.mouse_bite_hole_mm} < "
               f"{profile.min_hole_mm} mm minimum drill for fab profile {profile.key!r}")
        raise ValueError(msg)
    if spec.mouse_bite_pitch_mm <= spec.mouse_bite_hole_mm + _EPS:
        msg = (f"panel.mouse_bite_pitch_mm {spec.mouse_bite_pitch_mm} must "
               f"exceed mouse_bite_hole_mm {spec.mouse_bite_hole_mm} — the "
               f"perforation would be a slot, not a row of holes")
        raise ValueError(msg)


def parse_panel_spec(
    raw: dict,
    *,
    board_thickness_mm: float | None = None,
    fab_profile: str | None = None,
    layers: int | None = None,
) -> PanelSpec:
    """Validate a ``panel`` dict into a :class:`PanelSpec`.

    Raises ``ValueError`` on structural errors AND on any per-fab minimum the
    declared panel would violate — rail width, routed-street width, tab length,
    tooling-hole drill and rail fit, mouse-bite geometry, and (given
    ``board_thickness_mm``) the V-score thickness window. This is deliberate:
    the issue's contract is that a sub-minimum rail is *refused at panel-spec
    parse, not discovered at fab*, so every check that can be made from the
    declaration alone is made here.

    ``fab_profile`` is the fallback profile key when the panel dict does not
    name one (pass the board's, so a panel inherits its board's fab); ``layers``.
    """
    if not isinstance(raw, dict):
        msg = f"'panel' must be a dict, got {type(raw).__name__}"
        raise TypeError(msg)

    refuse_unknown(raw, [f.name for f in fields(PanelSpec)], "panel")
    rows, cols = (whole(as_number(raw.get(k, 1)), f"panel.{k}", 1) for k in ("rows", "cols"))
    method = str(raw.get("break_method", "mouse_bites"))
    if method not in BREAK_METHODS:
        msg = f"panel.break_method {method!r} not in {list(BREAK_METHODS)}"
        raise ValueError(msg)
    sides = str(raw.get("rail_sides", "top_bottom"))
    if sides not in RAIL_SIDES:
        msg = f"panel.rail_sides {sides!r} not in {list(RAIL_SIDES)}"
        raise ValueError(msg)

    profile_key = raw.get("fab_profile", fab_profile)
    profile = get_fab_profile(str(profile_key) if profile_key else None, layers=layers)
    default_gap = 0.0 if method == "v_score" else profile.min_panel_gap_mm
    spec = PanelSpec(
        rows=rows, cols=cols,
        rail_mm=_positive(raw, "rail_mm", profile.min_panel_rail_mm),
        rail_sides=sides,
        gap_mm=_positive(raw, "gap_mm", default_gap),
        break_method=method,
        tabs_per_edge=whole(as_number(raw.get("tabs_per_edge", 2)), "panel.tabs_per_edge", 0),
        tab_width_mm=_positive(raw, "tab_width_mm",
                               max(5.0, panel_limit(profile, "min_panel_tab_mm", method))),
        mouse_bite_hole_mm=_positive(raw, "mouse_bite_hole_mm",
                                     profile.mouse_bite_hole_mm),
        mouse_bite_pitch_mm=_positive(raw, "mouse_bite_pitch_mm",
                                      profile.mouse_bite_pitch_mm),
        tooling_hole_mm=_positive(raw, "tooling_hole_mm",
                                  profile.panel_tooling_hole_mm
                                  if sides != "none" else 0.0),
        tooling_hole_inset_mm=_positive(raw, "tooling_hole_inset_mm", 5.0),
        fiducials=bool(raw.get("fiducials", sides != "none")),
        fiducial_copper_mm=_positive(raw, "fiducial_copper_mm", 1.0),
        fiducial_mask_mm=_positive(raw, "fiducial_mask_mm", 2.0),
        tab_keepout_mm=_positive(raw, "tab_keepout_mm", _DEFAULT_TAB_KEEPOUT_MM),
        fab_profile=profile.key if profile_key else None,
        coupons=panel_coupons.parse_coupon_spec(raw.get("coupons"), sides),
    )
    _check_rails(spec, profile)
    _check_breaks(spec, profile, board_thickness_mm)
    return spec


# --- S-expression writer -----------------------------------------------------
#
# ``sexpr`` parses; nothing in the tree writes back. Panelization is the first
# transform that has to REPLICATE existing board content rather than emit fresh
# text, so it needs the other half. Quoting fidelity comes free from the parse:
# a quoted string comes back as ``str`` and a bare token as ``Symbol``/number,
# so re-emitting on that distinction round-trips.


def _fmt_atom(atom: Any) -> str:
    if isinstance(atom, sexpdata.Symbol):
        return atom.value()
    if isinstance(atom, int):
        return str(atom)
    if isinstance(atom, float):
        if atom == 0:
            return "0"
        return f"{atom:.6f}".rstrip("0").rstrip(".") or "0"
    return sexpr.quote(atom)       # SR-3518: a line break is written ``\\n``, as KiCad does


def _dump_lines(node: Any, depth: int) -> list[str]:
    indent = "\t" * depth
    if not isinstance(node, list):
        return [indent + _fmt_atom(node)]
    if not any(isinstance(c, list) for c in node):
        return [indent + "(" + " ".join(_fmt_atom(c) for c in node) + ")"]
    head = 1
    while head < len(node) and not isinstance(node[head], list):
        head += 1
    lines = [indent + "(" + " ".join(_fmt_atom(c) for c in node[:head])]
    for child in node[head:]:
        lines.extend(_dump_lines(child, depth + 1))
    lines.append(indent + ")")
    return lines


def dumps(node: Any, depth: int = 0) -> str:
    """Serialize a parsed S-expression node back to KiCad-style text."""
    return "\n".join(_dump_lines(node, depth))


# --- source-board reading ----------------------------------------------------

# Top-level tags panelize re-emits ONCE, verbatim, from the source board.
_HEADER_TAGS = ("version", "generator", "generator_version", "general",
                "paper", "layers", "setup")
# Not replicated per copy: the net table is rebuilt, groups/generators carry raw
# UUID cross-references a copy would dangle, and the rest are document-level
# singletons.
_SINGLETON_TAGS = frozenset({
    "version", "generator", "generator_version", "general", "paper", "layers",
    "setup", "net", "title_block", "property", "embedded_fonts", "group",
    "generated",
})


@dataclass
class SourceBoard:
    """The parsed single board a panel replicates."""
    path: Path
    tree: list
    bbox: tuple[float, float, float, float]
    nets: list[tuple[int, str]]
    # Nets the board NAMES on its copper but declares in no table — all of them
    # on a KiCad-10-saved board, which has no table at all (SR-1931).
    name_only_nets: list[str] = field(default_factory=list)
    items: list = field(default_factory=list)
    keep_once: list = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    # The board's own edge is not its bounding box; the panel cuts the box.
    shaped_outline: bool = False

    @property
    def size_mm(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.bbox
        return (round(x1 - x0, 4), round(y1 - y0, 4))

    @property
    def thickness_mm(self) -> float | None:
        """Finished board thickness from ``(general (thickness …))``.

        This is what gates V-scoring, so reading it off the board beats asking
        the caller to restate it (and to restate it correctly)."""
        general = sexpr.first(self.tree, "general")
        if general is None:
            return None
        value = sexpr.value_of(general, "thickness")
        return float(value) if isinstance(value, (int, float)) else None


def read_source_board(pcb_path: Path | str) -> SourceBoard:
    """Parse a ``.kicad_pcb`` into the pieces :func:`panelize` replicates."""
    path = Path(pcb_path)
    tree = sexpr.load(path)
    nets: list[tuple[int, str]] = []
    items: list = []
    keep_once: list = []
    skipped: list[str] = []
    edges: list = []
    for node in tree[1:]:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node)
        if tag == "net" and len(node) >= 3:
            nets.append((int(node[1]), str(node[2])))
        elif tag in ("group", "generated"):
            skipped.append(str(tag))
        elif tag in ("title_block", "property", "embedded_fonts"):
            keep_once.append(node)
        elif tag in _SINGLETON_TAGS:
            continue
        elif sexpr.value_of(node, "layer") != "Edge.Cuts":
            items.append(node)
        else:
            edges.append(node)  # the panel draws its own board edge …
    cutouts, shaped = cutouts_of(edges)
    items += cutouts  # … and every copy keeps its cutouts
    return SourceBoard(path=path, tree=tree, bbox=_edge_bbox(tree), nets=nets,
                       name_only_nets=_name_only_nets(path, tree, nets),
                       items=items, keep_once=keep_once, skipped=skipped,
                       shaped_outline=shaped)


def _name_only_nets(path: Path, tree: list, declared: list[tuple[int, str]]
                    ) -> list[str]:
    """Net names the board's copper carries that its table does not declare.

    Read through the shared two-dialect reader (:func:`pdn_parse._net_tables`):
    it interns every ``(net "name")`` it meets, in document order, so on a
    KiCad-10-saved board — no table, names only — this is the whole net list.
    Raises :class:`pdn_parse.NetsNotReadable` for copper that carries a bare id
    no table declares: nothing can rename that per copy, so every board in the
    panel would sit on the same net and the file would still look fine.
    """
    from silkrein.core.analysis.pdn_parse import (
        _NET_BEARING_TAGS,
        NetsNotReadable,
        _net_tables,
    )
    known = {nid for nid, _ in declared}
    dangling: set[int] = set()
    for tag in _NET_BEARING_TAGS:
        for node in sexpr.find_all(tree, tag):
            nref = sexpr.first(node, "net")
            if (nref is not None and len(nref) == 2 and isinstance(nref[1], int)
                    and nref[1] != 0 and nref[1] not in known):
                dangling.add(nref[1])
    if dangling:
        msg = (f"{path}: copper refers to net id(s) {sorted(dangling)} that the "
               "board declares nowhere — its nets could not be read, so the "
               "copies in a panel could not be given nets of their own")
        raise NetsNotReadable(msg)
    id_to_name, _ = _net_tables(tree)
    declared_names = {name for _, name in declared}
    return [name for _, name in sorted(id_to_name.items())
            if name and name not in declared_names]


# --- per-copy transforms -----------------------------------------------------

# Coordinate-bearing tags translated for a replicated item. Footprints are the
# exception and are handled separately: everything inside a footprint block is
# in FOOTPRINT-LOCAL coordinates, so only the block's own ``(at …)`` moves.
_XY_TAGS = frozenset({"xy", "start", "end", "mid", "center", "at"})


def _translate(node: Any, dx: float, dy: float) -> None:
    """Recursively shift every absolute coordinate in ``node`` by (dx, dy)."""
    if not isinstance(node, list):
        return
    tag = sexpr.tag_of(node)
    if tag == "footprint":
        at = sexpr.first(node, "at")
        if at is not None and len(at) >= 3:
            at[1] = round(float(at[1]) + dx, 6)
            at[2] = round(float(at[2]) + dy, 6)
        return
    if tag in _XY_TAGS and len(node) >= 3:
        node[1] = round(float(node[1]) + dx, 6)
        node[2] = round(float(node[2]) + dy, 6)
    for child in node:
        if isinstance(child, list):
            _translate(child, dx, dy)


def _remap_uuids(node: Any, seed: str) -> None:
    from silkrein.layout.authoring.pcb_writer import _deterministic_uuid
    if not isinstance(node, list):
        return
    if sexpr.tag_of(node) == "uuid" and len(node) >= 2:
        node[1] = _deterministic_uuid(f"panel/{seed}/{node[1]}")
    for child in node:
        if isinstance(child, list):
            _remap_uuids(child, seed)


def _remap_nets(node: Any, id_map: dict[int, int],
                name_map: dict[str, str]) -> None:
    """Rewrite a copy's net references onto its own nets, in the dialect the
    item is already in: ``(net id)`` / ``(net id "name")`` / ``(net_name
    "name")`` on a board with a net table, and KiCad 10's name-only ``(net
    "name")`` (SR-1931 — that form was left untouched, so every copy in the panel
    kept the source's net names and KiCad joined them into one net)."""
    if not isinstance(node, list):
        return
    tag = sexpr.tag_of(node)
    if tag == "net" and len(node) >= 2 and isinstance(node[1], int):
        node[1] = id_map.get(node[1], node[1])
        if len(node) >= 3:
            node[2] = name_map.get(str(node[2]), node[2])
    elif tag == "net" and len(node) == 2 and isinstance(node[1], str):
        node[1] = name_map.get(node[1], node[1])
    elif tag == "net_name" and len(node) >= 2:
        node[1] = name_map.get(str(node[1]), node[1])
    for child in node:
        if isinstance(child, list):
            _remap_nets(child, id_map, name_map)


def _remap_refs(node: Any, suffix: str) -> tuple[str, str | None]:
    """Suffix a footprint's ``Reference`` property; returns ``(old, new)``."""
    for child in node:
        if (isinstance(child, list) and sexpr.tag_of(child) == "property"
                and len(child) >= 3 and child[1] == "Reference"):
            old = str(child[2])
            child[2] = f"{old}{suffix}"
            return (old, child[2])
    return None


# --- panel geometry ----------------------------------------------------------


@dataclass(frozen=True)
class Street:
    """A routed gap between boards (or between a board and a rail)."""
    axis: str                                   # "h" (runs in x) | "v"
    rect: tuple[float, float, float, float]     # x0, y0, x1, y1
    boards: tuple[int, ...]                     # board indices it separates


@dataclass(frozen=True)
class Tab:
    """A break tab bridging one street."""
    index: int
    axis: str                                   # street axis: "h" | "v"
    centre_mm: tuple[float, float]
    span_mm: float
    street_rect: tuple[float, float, float, float]
    boards: tuple[int, ...]

    @property
    def rect(self) -> tuple[float, float, float, float]:
        """The tab's own rectangle — the piece of substrate it preserves."""
        cx, cy = self.centre_mm
        half = self.span_mm / 2
        x0, y0, x1, y1 = self.street_rect
        if self.axis == "h":
            return (cx - half, y0, cx + half, y1)
        return (x0, cy - half, x1, cy + half)

    def to_dict(self) -> dict:
        return {
            "index": self.index, "axis": self.axis,
            "centre_mm": [round(v, 4) for v in self.centre_mm],
            "span_mm": round(self.span_mm, 4),
            "boards": list(self.boards),
        }


@dataclass
class PanelLayout:
    """Resolved panel geometry: where the boards, streets and tabs land."""
    spec: PanelSpec
    board_size_mm: tuple[float, float]
    panel_size_mm: tuple[float, float]
    rails: tuple[float, float, float, float]     # left, top, right, bottom
    origins: list[tuple[float, float]]           # per board, row-major
    streets: list[Street]
    tabs: list[Tab]
    vscore_x: list[float] = field(default_factory=list)
    vscore_y: list[float] = field(default_factory=list)


def _board_origins(spec: PanelSpec, w: float, h: float,
                   rails: tuple[float, float, float, float],
                   ) -> tuple[list[tuple[float, float]], tuple[float, float]]:
    rail_l, rail_t, rail_r, rail_b = rails
    g = spec.gap_mm
    x0 = rail_l + (g if rail_l > 0 else 0.0)
    y0 = rail_t + (g if rail_t > 0 else 0.0)
    origins = [
        (round(x0 + j * (w + g), 4), round(y0 + i * (h + g), 4))
        for i in range(spec.rows) for j in range(spec.cols)
    ]
    panel_w = x0 + spec.cols * w + (spec.cols - 1) * g \
        + (g if rail_r > 0 else 0.0) + rail_r
    panel_h = y0 + spec.rows * h + (spec.rows - 1) * g \
        + (g if rail_b > 0 else 0.0) + rail_b
    return origins, (round(panel_w, 4), round(panel_h, 4))


def _streets(spec: PanelSpec, origins: list[tuple[float, float]],
             w: float, h: float, rails: tuple[float, float, float, float],
             panel: tuple[float, float]) -> list[Street]:
    """The gaps to cut: full-width horizontal bands + per-row vertical strips.

    They deliberately touch and overlap at the corners between four boards —
    :func:`trace_substrate` unions them, so the decomposition here only has to
    cover the right area, not tile it.
    """
    rail_l, rail_t, rail_r, rail_b = rails
    g = spec.gap_mm
    if g <= 0:
        return []
    out: list[Street] = []
    cols, rows = spec.cols, spec.rows
    x_lo, x_hi = rail_l, panel[0] - rail_r
    for i in range(rows + 1):
        if (i == 0 and rail_t <= 0) or (i == rows and rail_b <= 0):
            continue
        y = (origins[0][1] - g) if i == 0 else (origins[(i - 1) * cols][1] + h)
        above = tuple(range((i - 1) * cols, i * cols)) if i > 0 else ()
        below = tuple(range(i * cols, (i + 1) * cols)) if i < rows else ()
        out.append(Street("h", (x_lo, round(y, 4), x_hi, round(y + g, 4)),
                          above + below))
    for i in range(rows):
        oy = origins[i * cols][1]
        for j in range(cols + 1):
            if (j == 0 and rail_l <= 0) or (j == cols and rail_r <= 0):
                continue
            x = (origins[i * cols][0] - g) if j == 0 \
                else (origins[i * cols + j - 1][0] + w)
            left = (i * cols + j - 1,) if j > 0 else ()
            right = (i * cols + j,) if j < cols else ()
            out.append(Street("v", (round(x, 4), oy, round(x + g, 4),
                                    round(oy + h, 4)), left + right))
    return out


# --- substrate rasterize + boundary trace ------------------------------------


def _axis_grid(values: list[float], lo: float, hi: float) -> list[float]:
    keep = sorted({round(v, 4) for v in [*values, lo, hi]
                   if lo - _EPS <= v <= hi + _EPS})
    out = [keep[0]]
    for v in keep[1:]:
        if v - out[-1] > _EPS:
            out.append(v)
    return out


def _inside(rects: list[tuple[float, float, float, float]],
            x: float, y: float) -> bool:
    return any(x0 - _EPS < x < x1 + _EPS and y0 - _EPS < y < y1 + _EPS
               for x0, y0, x1, y1 in rects)


def _solid_grid(panel: tuple[float, float],
                cuts: list[tuple[float, float, float, float]],
                keeps: list[tuple[float, float, float, float]],
                ) -> tuple[list[float], list[float], list[list[bool]]]:
    """Rasterize panel-minus-cuts-plus-keeps onto the arrangement grid."""
    pw, ph = panel
    xs = _axis_grid([v for r in cuts + keeps for v in (r[0], r[2])], 0.0, pw)
    ys = _axis_grid([v for r in cuts + keeps for v in (r[1], r[3])], 0.0, ph)
    solid = [[True] * (len(ys) - 1) for _ in range(len(xs) - 1)]
    for i in range(len(xs) - 1):
        cx = (xs[i] + xs[i + 1]) / 2
        for j in range(len(ys) - 1):
            cy = (ys[j] + ys[j + 1]) / 2
            if _inside(cuts, cx, cy) and not _inside(keeps, cx, cy):
                solid[i][j] = False
    return xs, ys, solid


def _boundary_edges(xs: list[float], ys: list[float], solid: list[list[bool]]
                    ) -> dict[tuple[float, float], list[tuple[float, float]]]:
    """Directed cell-edge segments where solid meets void, keyed by start point."""
    out: dict[tuple[float, float], list[tuple[float, float]]] = {}

    def add(a: tuple[float, float], b: tuple[float, float]) -> None:
        out.setdefault(a, []).append(b)

    nx, ny = len(xs) - 1, len(ys) - 1
    for i in range(nx):
        for j in range(ny):
            if not solid[i][j]:
                continue
            x0, x1, y0, y1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            if j == 0 or not solid[i][j - 1]:
                add((x0, y0), (x1, y0))
            if i == nx - 1 or not solid[i + 1][j]:
                add((x1, y0), (x1, y1))
            if j == ny - 1 or not solid[i][j + 1]:
                add((x1, y1), (x0, y1))
            if i == 0 or not solid[i - 1][j]:
                add((x0, y1), (x0, y0))
    return out


def _chain_loops(edges: dict[tuple[float, float], list[tuple[float, float]]]
                 ) -> list[list[tuple[float, float]]]:
    loops: list[list[tuple[float, float]]] = []
    while edges:
        start = next(iter(edges))
        loop = [start]
        cur = start
        while True:
            nxt_list = edges.get(cur)
            if not nxt_list:
                break
            nxt = nxt_list.pop()
            if not nxt_list:
                del edges[cur]
            if nxt == start:
                break
            loop.append(nxt)
            cur = nxt
        if len(loop) >= 4:
            loops.append(_drop_collinear(loop))
    return loops


def _drop_collinear(loop: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    n = len(loop)
    for k in range(n):
        prev, cur, nxt = loop[k - 1], loop[k], loop[(k + 1) % n]
        if ((abs(prev[0] - cur[0]) < _EPS and abs(nxt[0] - cur[0]) < _EPS)
                or (abs(prev[1] - cur[1]) < _EPS and abs(nxt[1] - cur[1]) < _EPS)):
            continue
        out.append(cur)
    return out


def _components(solid: list[list[bool]]) -> int:
    """Count 4-connected solid regions — >1 means a board falls out."""
    nx, ny = len(solid), len(solid[0]) if solid else 0
    seen = [[False] * ny for _ in range(nx)]
    count = 0
    for i in range(nx):
        for j in range(ny):
            if not solid[i][j] or seen[i][j]:
                continue
            count += 1
            stack = [(i, j)]
            seen[i][j] = True
            while stack:
                a, b = stack.pop()
                for da, db in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    p, q = a + da, b + db
                    if 0 <= p < nx and 0 <= q < ny and solid[p][q] and not seen[p][q]:
                        seen[p][q] = True
                        stack.append((p, q))
    return count


def trace_substrate(layout: PanelLayout
                    ) -> tuple[list[list[tuple[float, float]]], int]:
    """Closed ``Edge.Cuts`` loops for the panel substrate + its component count.

    The substrate is the panel rectangle minus every street plus every break
    tab. Tracing the union's boundary — instead of emitting one rectangle per
    street — is what keeps the emitted outline free of the coincident and
    self-touching edges KiCad's outline resolver rejects.
    """
    cuts = [s.rect for s in layout.streets]
    keeps = [t.rect for t in layout.tabs]
    xs, ys, solid = _solid_grid(layout.panel_size_mm, cuts, keeps)
    loops = _chain_loops(_boundary_edges(xs, ys, solid))
    return loops, _components(solid)


# --- break-tab / SMD-pad audit ----------------------------------------------


@dataclass(frozen=True)
class PadRect:
    """One SMD pad of the source board, in board-local (0,0-origin) mm."""
    ref: str
    number: str
    layer: str
    rect: tuple[float, float, float, float]


def _footprint_ref(fp: list) -> str:
    for child in fp:
        if (isinstance(child, list) and sexpr.tag_of(child) == "property"
                and len(child) >= 3 and child[1] == "Reference"):
            return str(child[2])
    return "?"


def _pad_rects(source: SourceBoard) -> list[PadRect]:
    """Every SMD pad of the source board as an axis-aligned local rectangle.

    The box is the pad's COPPER as the file states it
    (:func:`silkrein.core.pad_rect.file_pad_rect`): turned by the pad's own
    absolute angle, moved by its drill ``(offset …)`` and, for a trapezoid,
    wide enough for its long side (SR-3531)."""
    bx0, by0 = source.bbox[0], source.bbox[1]
    out: list[PadRect] = []
    for fp in sexpr.find_all(source.tree, "footprint"):
        at = sexpr.first(fp, "at")
        if at is None or len(at) < 3:
            continue
        fp_at = parse_at(fp)
        ref = _footprint_ref(fp)
        layer = str(sexpr.value_of(fp, "layer") or "F.Cu")
        for pad in sexpr.find_all(fp, "pad"):
            if len(pad) < 3 or _fmt_atom(pad[2]) != "smd":
                continue
            centre, size = _coords(pad, "at"), _coords(pad, "size")
            if centre is None or size is None:
                continue
            if is_custom_pad(pad):
                # #310: a custom pad's (size …) is its anchor; the box of its copper
                x0, y0, x1, y1 = file_pad_box(fp_at, pad).aabb()
                out.append(PadRect(ref=ref, number=str(pad[1]), layer=layer,
                                   rect=(x0 - bx0, y0 - by0, x1 - bx0, y1 - by0)))
                continue
            x0, y0, x1, y1 = file_pad_rect(
                fp_at, parse_at(pad), size, pad_shape_offset(pad),
                pad_rect_delta(pad)).aabb()
            out.append(PadRect(ref=ref, number=str(pad[1]), layer=layer,
                               rect=(x0 - bx0, y0 - by0, x1 - bx0, y1 - by0)))
    return out


def _edge_forbidden(pads: list[PadRect], w: float, h: float, depth: float,
                    ) -> dict[str, list[tuple[float, float, PadRect]]]:
    """Per board edge, the along-edge intervals a break tab must not land on.

    A pad within ``depth`` of an edge projects its extent along that edge; a tab
    whose span overlaps the projection would be routed / snapped on top of a
    solder joint.
    """
    out: dict[str, list[tuple[float, float, PadRect]]] = {
        "top": [], "bottom": [], "left": [], "right": []}
    for pad in pads:
        px0, py0, px1, py1 = pad.rect
        if py0 < depth:
            out["top"].append((px0, px1, pad))
        if py1 > h - depth:
            out["bottom"].append((px0, px1, pad))
        if px0 < depth:
            out["left"].append((py0, py1, pad))
        if px1 > w - depth:
            out["right"].append((py0, py1, pad))
    return out


def _hits(centre: float, span: float,
          intervals: list[tuple[float, float, PadRect]],
          ) -> list[tuple[float, float, PadRect]]:
    lo, hi = centre - span / 2, centre + span / 2
    return [iv for iv in intervals if iv[0] < hi - _EPS and iv[1] > lo + _EPS]


def _slide_offsets(slack: float) -> list[float]:
    out = [0.0]
    for k in range(1, int(slack / _TAB_SLIDE_STEP_MM) + 1):
        out.extend((k * _TAB_SLIDE_STEP_MM, -k * _TAB_SLIDE_STEP_MM))
    return out


def _place_tabs(length: float, count: int, span: float,
                intervals: list[tuple[float, float, PadRect]],
                ) -> tuple[list[float], list[int]]:
    """Tab centres along one board edge, slid clear of pad projections.

    Returns ``(centres, unresolved)`` — ``unresolved`` indexes the tabs that
    could not be cleared anywhere inside their slot and therefore get flagged.
    """
    pitch = length / (count + 1)
    slack = max(0.0, pitch / 2 - span / 2)
    centres: list[float] = []
    unresolved: list[int] = []
    for k in range(count):
        ideal = pitch * (k + 1)
        chosen, clear = ideal, not _hits(ideal, span, intervals)
        if not clear:
            for delta in _slide_offsets(slack):
                cand = ideal + delta
                if cand - span / 2 < 0 or cand + span / 2 > length:
                    continue
                if not _hits(cand, span, intervals):
                    chosen, clear = cand, True
                    break
        if not clear:
            unresolved.append(k)
        centres.append(round(chosen, 4))
    return centres, unresolved


def _clash(axis: str, edge: str, slot: int, centre: float, span: float,
           depth: float, hit: tuple[float, float, PadRect]) -> dict:
    lo, hi, pad = hit
    return {
        "axis": axis, "edge": edge, "tab_slot": slot,
        "tab_centre_local_mm": round(centre, 4),
        "tab_span_mm": span,
        "pad": f"{pad.ref}.{pad.number}",
        "pad_layer": pad.layer,
        "pad_rect_local_mm": [round(v, 4) for v in pad.rect],
        "pad_projection_mm": [round(lo, 4), round(hi, 4)],
        "keepout_depth_mm": depth,
        "message": (
            f"break tab at {centre:.2f} mm along the {edge} board edge "
            f"overhangs SMD pad {pad.ref}.{pad.number} (within {depth} mm of "
            f"that edge) — no clear position exists on this edge. Reduce "
            f"tabs_per_edge / tab_width_mm, or move the part off the edge."),
    }


def _tabbed_edges(spec: PanelSpec, rails: tuple[float, ...]) -> set[str]:
    """Board edges with a street — the only ones a tab can touch (#109): none on
    a V-score panel, and not an outer edge with no rail."""
    inner = (spec.cols > 1, spec.rows > 1) * 2
    edges = zip(("left", "top", "right", "bottom"), rails, inner, strict=True)
    return {e for e, rail, between in edges if spec.gap_mm > 0 and (rail > 0 or between)}


def _tab_offsets(spec: PanelSpec, pads: list[PadRect], w: float, h: float,
                 tabbed: set[str]) -> tuple[list[float], list[float], list[dict]]:
    """Board-local tab centres for the x and y edges, plus the flagged clashes.

    One set of offsets serves EVERY copy: a street is shared by the two boards
    either side of it, so the tab pattern has to be identical on both or the
    tabs would not line up. The forbidden set is therefore the union of the two
    edges a given street axis serves; an edge no tab can touch forbids nothing.
    """
    depth = spec.tab_keepout_mm
    forbidden = {edge: rows if edge in tabbed else []
                 for edge, rows in _edge_forbidden(pads, w, h, depth).items()}
    span, n = spec.tab_width_mm, spec.tabs_per_edge
    xs, x_bad = _place_tabs(w, n, span, forbidden["top"] + forbidden["bottom"])
    ys, y_bad = _place_tabs(h, n, span, forbidden["left"] + forbidden["right"])
    clashes: list[dict] = []
    for axis, centres, bad, edges in (
            ("x", xs, x_bad, ("top", "bottom")),
            ("y", ys, y_bad, ("left", "right"))):
        for k in bad:
            for edge in edges:
                clashes.extend(
                    _clash(axis, edge, k, centres[k], span, depth, hit)
                    for hit in _hits(centres[k], span, forbidden[edge]))
    return xs, ys, clashes


def _build_tabs(spec: PanelSpec, streets: list[Street],
                origins: list[tuple[float, float]],
                x_off: list[float], y_off: list[float]) -> list[Tab]:
    seeds: list[tuple[str, tuple[float, float], Street]] = []
    for street in streets:
        x0, y0, x1, y1 = street.rect
        if street.axis == "h":
            cy = round((y0 + y1) / 2, 4)
            seeds.extend(("h", (round(origins[j][0] + off, 4), cy), street)
                         for j in range(spec.cols) for off in x_off)
        else:
            cx = round((x0 + x1) / 2, 4)
            seeds.extend(("v", (cx, round(y0 + off, 4)), street)
                         for off in y_off)
    return [Tab(i, axis, centre, spec.tab_width_mm, street.rect, street.boards)
            for i, (axis, centre, street) in enumerate(seeds)]


def _vscore_lines(spec: PanelSpec, origins: list[tuple[float, float]],
                  w: float, h: float, rails: tuple[float, float, float, float],
                  panel: tuple[float, float]) -> tuple[list[float], list[float]]:
    rail_l, rail_t, rail_r, rail_b = rails
    vx = [round(origins[j][0] + w, 4) for j in range(spec.cols - 1)]
    vy = [round(origins[i * spec.cols][1] + h, 4) for i in range(spec.rows - 1)]
    if rail_l > 0:
        vx.insert(0, round(rail_l, 4))
    if rail_r > 0:
        vx.append(round(panel[0] - rail_r, 4))
    if rail_t > 0:
        vy.insert(0, round(rail_t, 4))
    if rail_b > 0:
        vy.append(round(panel[1] - rail_b, 4))
    return vx, vy


def plan_panel(spec: PanelSpec, source: SourceBoard
               ) -> tuple[PanelLayout, list[dict]]:
    """Resolve the full panel geometry from a spec + a source board."""
    w, h = source.size_mm
    rails = _rail_widths(spec)
    origins, panel_size = _board_origins(spec, w, h, rails)
    streets = _streets(spec, origins, w, h, rails, panel_size)
    x_off, y_off, clashes = _tab_offsets(spec, _pad_rects(source), w, h,
                                         _tabbed_edges(spec, rails))
    tabs = _build_tabs(spec, streets, origins, x_off, y_off)
    layout = PanelLayout(spec=spec, board_size_mm=(w, h), panel_size_mm=panel_size,
                         rails=rails, origins=origins, streets=streets, tabs=tabs)
    if spec.break_method == "v_score":
        layout.vscore_x, layout.vscore_y = _vscore_lines(
            spec, origins, w, h, rails, panel_size)
    return layout, clashes


# --- emitters ----------------------------------------------------------------


def _uuid(seed: str) -> str:
    from silkrein.layout.authoring.pcb_writer import _deterministic_uuid
    return _deterministic_uuid(f"panel/{seed}")


def _emit_edge_poly(points: list[tuple[float, float]], seed: str) -> str:
    xy = "\n".join(f"\t\t\t(xy {x:.4f} {y:.4f})" for x, y in points)
    return (f"\t(gr_poly\n"
            f"\t\t(pts\n{xy}\n\t\t)\n"
            f"\t\t(stroke (width {_EDGE_WIDTH_MM}) (type solid))\n"
            f"\t\t(fill no)\n"
            f'\t\t(layer "Edge.Cuts")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t)")


def _emit_vscore_line(x0: float, y0: float, x1: float, y1: float,
                      seed: str) -> str:
    return (f"\t(gr_line\n"
            f"\t\t(start {x0:.4f} {y0:.4f})\n"
            f"\t\t(end {x1:.4f} {y1:.4f})\n"
            f"\t\t(stroke (width 0.2) (type dash))\n"
            f'\t\t(layer "Cmts.User")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t)")


def _emit_vscore_label(x: float, y: float, seed: str) -> str:
    return (f'\t(gr_text "V-SCORE"\n'
            f"\t\t(at {x:.4f} {y:.4f} 0)\n"
            f'\t\t(layer "Cmts.User")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t\t(effects (font (size 1 1) (thickness 0.15)) (justify left))\n"
            f"\t)")


def _mouse_bite_positions(tab: Tab, spec: PanelSpec) -> list[tuple[float, float]]:
    """Perforation centres for one tab, along the street's centre line."""
    dia, pitch = spec.mouse_bite_hole_mm, spec.mouse_bite_pitch_mm
    usable = tab.span_mm - 2 * (dia / 2 + _MOUSE_BITE_END_MARGIN_MM)
    if usable <= 0 or pitch <= 0:
        return []
    count = max(1, int(usable // pitch) + 1)
    reach = (count - 1) * pitch / 2
    cx, cy = tab.centre_mm
    if tab.axis == "h":
        return [(round(cx - reach + k * pitch, 4), round(cy, 4))
                for k in range(count)]
    return [(round(cx, 4), round(cy - reach + k * pitch, 4)) for k in range(count)]


def _emit_mouse_bites(tab: Tab, holes: list[tuple[float, float]],
                      dia: float) -> str:
    cx, cy = tab.centre_mm
    seed = f"mousebite/{tab.index}"
    pads = "\n".join(
        f'\t\t(pad "" np_thru_hole circle\n'
        f"\t\t\t(at {hx - cx:.4f} {hy - cy:.4f})\n"
        f"\t\t\t(size {dia:g} {dia:g})\n"
        f"\t\t\t(drill {dia:g})\n"
        f'\t\t\t(layers "*.Cu" "*.Mask")\n'
        f'\t\t\t(uuid "{_uuid(f"{seed}/pad/{i}")}")\n'
        f"\t\t)"
        for i, (hx, hy) in enumerate(holes))
    return (f'\t(footprint "kicad_mcp:MouseBites"\n'
            f'\t\t(layer "F.Cu")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t\t(at {cx:.4f} {cy:.4f})\n"
            f"\t\t(attr exclude_from_pos_files exclude_from_bom "
            f"allow_missing_courtyard)\n"
            f'\t\t(property "Reference" "MB{tab.index + 1}"\n'
            f"\t\t\t(at 0 0 0)\n"
            f'\t\t\t(layer "F.Fab")\n'
            f'\t\t\t(uuid "{_uuid(f"{seed}/ref")}")\n'
            f"\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n"
            f"\t\t)\n"
            f"{pads}\n"
            f"\t\t(embedded_fonts no)\n"
            f"\t)")


def _emit_fiducial(ref: str, x: float, y: float, copper: float,
                   mask: float, *, net_table: bool = True, label_at: str = "0 -1.5") -> str:
    seed = f"fiducial/{ref}"
    # A no-net pad is ``(net 0 "")`` where the panel has a net table and simply
    # carries no ``(net …)`` on a table-less (KiCad 10 dialect) one.
    net_line = '\t\t\t(net 0 "")\n' if net_table else ""
    return (f'\t(footprint "kicad_mcp:Fiducial"\n'
            f'\t\t(layer "F.Cu")\n'
            f'\t\t(uuid "{_uuid(seed)}")\n'
            f"\t\t(at {x:.4f} {y:.4f})\n"
            f"\t\t(attr exclude_from_bom allow_missing_courtyard)\n"
            f'\t\t(property "Reference" "{sexpr.escape(ref)}"\n'
            f"\t\t\t(at {label_at} 0)\n"
            f'\t\t\t(layer "F.SilkS")\n'
            f'\t\t\t(uuid "{_uuid(f"{seed}/ref")}")\n'
            f"\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n"
            f"\t\t)\n"
            f'\t\t(pad "1" smd circle\n'
            f"\t\t\t(at 0 0)\n"
            f"\t\t\t(size {copper:g} {copper:g})\n"
            f'\t\t\t(layers "F.Cu" "F.Mask")\n'
            f"\t\t\t(solder_mask_margin {(mask - copper) / 2:g})\n"
            f"{net_line}"
            f'\t\t\t(uuid "{_uuid(f"{seed}/pad")}")\n'
            f"\t\t)\n"
            f"\t\t(embedded_fonts no)\n"
            f"\t)")


def _rail_feature_points(layout: PanelLayout, inset: float, count: int, *,
                         across: Callable[[float], float] = lambda rail: rail / 2,
                         ) -> list[tuple[float, float]]:
    """Points in the rails, used for tooling holes and fiducials: ``inset`` along a
    rail, and ``across(rail width)`` from the panel's edge, by default the middle.

    Walks whichever rails exist, alternating ends, so a two-rail panel spreads
    its features across both rather than crowding them onto one.
    """
    rail_l, rail_t, rail_r, rail_b = layout.rails
    pw, ph = layout.panel_size_mm
    pts: list[tuple[float, float]] = []
    if rail_t > 0:
        pts += [(inset, across(rail_t)), (pw - inset, across(rail_t))]
    if rail_b > 0:
        pts += [(pw - inset, ph - across(rail_b)), (inset, ph - across(rail_b))]
    if rail_l > 0 and rail_t <= 0:
        pts += [(across(rail_l), inset), (across(rail_l), ph - inset)]
    if rail_r > 0 and rail_b <= 0:
        pts += [(pw - across(rail_r), ph - inset), (pw - across(rail_r), inset)]
    return [(round(x, 4), round(y, 4)) for x, y in pts[:count]]


# --- the entry point ---------------------------------------------------------


def _copy_board(source: SourceBoard, idx: int, dx: float, dy: float,
                id_map: dict[int, int], name_map: dict[str, str], suffix: str,
                ) -> tuple[list[str], list[tuple[str, str]]]:
    """One replicated board instance: translated, re-UUID'd, re-netted."""
    blocks: list[str] = []
    renames: list[tuple[str, str]] = []
    for item in source.items:
        node = _copy.deepcopy(item)
        _remap_uuids(node, str(idx))
        _remap_nets(node, id_map, name_map)
        if sexpr.tag_of(node) == "footprint":
            pair = _remap_refs(node, suffix)
            if pair is not None:
                renames.append(pair)
        _translate(node, dx, dy)
        blocks.append(dumps(node, 1))
    return blocks, renames


def _net_table(source: SourceBoard, count: int
               ) -> tuple[list[str], list[tuple[dict[int, int], dict[str, str]]]]:
    """Panel net table + the per-copy ``(id_map, name_map)`` pair.

    Each board instance gets its OWN nets. Sharing them would tell KiCad that
    ``VIN`` on board 1 and ``VIN`` on board 4 are one node, and the panel's
    ratsnest would sprout connections that must never be routed.

    The panel is written in the SOURCE's net dialect (SR-1931). A net the source
    declares gets a table line and an id per copy; a net it only names on its
    copper (every net of a KiCad-10-saved board) gets a per-copy NAME and no
    table line — a table-less source makes a table-less panel, which is what
    KiCad 10 reads names against.
    """
    lines = ['\t(net 0 "")'] if source.nets else []
    maps: list[tuple[dict[int, int], dict[str, str]]] = []
    next_id = 1
    for k in range(count):
        id_map: dict[int, int] = {0: 0}
        name_map: dict[str, str] = {"": ""}
        for old_id, name in source.nets:
            if old_id == 0:
                continue
            new_name = copy_net_name(name, k + 1)
            id_map[old_id] = next_id
            name_map[name] = new_name
            lines.append(f"\t(net {next_id} {sexpr.quote(new_name)})")
            next_id += 1
        for name in source.name_only_nets:
            name_map[name] = copy_net_name(name, k + 1)
        maps.append((id_map, name_map))
    return lines, maps


def _header_blocks(source: SourceBoard, *, need_cmts: bool) -> list[str]:
    out: list[str] = []
    for tag in _HEADER_TAGS:
        node = sexpr.first(source.tree, tag)
        if node is None:
            continue
        text = dumps(node, 1)
        if tag == "layers" and need_cmts and '"Cmts.User"' not in text:
            lines = text.split("\n")
            lines.insert(len(lines) - 1, _CMTS_USER_LAYER)
            text = "\n".join(lines)
        out.append(text)
    return out


def _emit_breaks(layout: PanelLayout, spec: PanelSpec) -> tuple[list[str], int]:
    """Mouse-bite footprints + V-score documentation lines."""
    blocks: list[str] = []
    holes = 0
    if spec.break_method == "mouse_bites":
        for tab in layout.tabs:
            pts = _mouse_bite_positions(tab, spec)
            if not pts:
                continue
            holes += len(pts)
            blocks.append(_emit_mouse_bites(tab, pts, spec.mouse_bite_hole_mm))
    pw, ph = layout.panel_size_mm
    for i, x in enumerate(layout.vscore_x):
        blocks.append(_emit_vscore_line(x, 0.0, x, ph, f"vscore/x/{i}"))
        blocks.append(_emit_vscore_label(x + 0.4, 1.6, f"vscore/xl/{i}"))
    for i, y in enumerate(layout.vscore_y):
        blocks.append(_emit_vscore_line(0.0, y, pw, y, f"vscore/y/{i}"))
        blocks.append(_emit_vscore_label(1.0, y - 0.4, f"vscore/yl/{i}"))
    return blocks, holes


def _emit_rail_features(layout: PanelLayout, spec: PanelSpec, profile: FabProfile, *,
                        net_table: bool = True,
                        ) -> tuple[list[str], list[dict], list[dict], list[str]]:
    """Tooling holes + panel fiducials in the rails."""
    from silkrein.core.authoring.board_spec import MountingHole
    from silkrein.core.authoring.silk_stroke import hold_block
    from silkrein.layout.authoring.pcb_writer import _emit_mounting_hole

    blocks: list[str] = []
    tooling: list[dict] = []
    fids: list[dict] = []
    warnings: list[str] = []
    if spec.tooling_hole_mm > 0:
        pts = _rail_feature_points(layout, spec.tooling_hole_inset_mm, 4)
        if not pts:
            warnings.append("tooling holes requested but the panel has no rail")
        for i, (x, y) in enumerate(pts):
            ref = f"TH{i + 1}"
            blocks.append(_emit_mounting_hole(ref, MountingHole(
                at_mm=(x, y), diameter_mm=spec.tooling_hole_mm, ref=ref)))
            tooling.append({"ref": ref, "at_mm": [x, y],
                            "diameter_mm": spec.tooling_hole_mm})
    if spec.fiducials:
        inset = spec.tooling_hole_inset_mm + max(spec.tooling_hole_mm, 0.0) + 2.0
        pts = _rail_feature_points(layout, inset, 3,
                                   across=fiducial_offset(profile, spec.fiducial_mask_mm))
        if not pts:
            warnings.append("panel fiducials requested but the panel has no rail")
        middles = _rail_feature_points(layout, inset, 3)
        for i, ((x, y), middle) in enumerate(zip(pts, middles, strict=True)):
            ref = f"FID{i + 1}"
            block = _emit_fiducial(ref, x, y, spec.fiducial_copper_mm,
                                   spec.fiducial_mask_mm, net_table=net_table,
                                   label_at=fiducial_label_at((x, y), middle))
            blocks.append(hold_block(block, profile, warnings))      # #971
            fids.append({"ref": ref, "at_mm": [x, y],
                         "copper_mm": spec.fiducial_copper_mm,
                         "mask_mm": spec.fiducial_mask_mm})
    return blocks, tooling, fids, warnings


def _panel_checks(layout: PanelLayout, spec: PanelSpec, profile: FabProfile,
                  pads: list[PadRect], components: int) -> list[str]:
    """Advisory panel-level checks (the hard ones already raised at parse)."""
    out: list[str] = []
    pw, ph = layout.panel_size_mm
    if components > 1:
        out.append(
            f"panel substrate falls into {components} disconnected pieces — the "
            f"break tabs do not hold every board to the panel. Increase "
            f"tabs_per_edge, or add rails.")
    mx = panel_limit(profile, "max_panel_size_mm", spec.break_method)
    if mx is not None and not (
            (pw <= mx[0] + _EPS and ph <= mx[1] + _EPS)
            or (pw <= mx[1] + _EPS and ph <= mx[0] + _EPS)):
        out.append(
            f"panel is {pw:g} x {ph:g} mm, larger than the {mx[0]:g} x {mx[1]:g} "
            f"mm maximum for fab profile {profile.key!r} — reduce rows/cols or "
            f"split the order")
    clr = profile.min_panel_edge_clearance_mm
    w, h = layout.board_size_mm
    rail_l, rail_t, rail_r, rail_b = layout.rails
    open_edge = {"left": rail_l <= 0 and spec.gap_mm <= 0,
                 "top": rail_t <= 0 and spec.gap_mm <= 0,
                 "right": rail_r <= 0 and spec.gap_mm <= 0,
                 "bottom": rail_b <= 0 and spec.gap_mm <= 0}
    for pad in pads:
        px0, py0, px1, py1 = pad.rect
        for edge, dist in (("left", px0), ("top", py0),
                           ("right", w - px1), ("bottom", h - py1)):
            if open_edge[edge] and dist < clr - _EPS:
                out.append(
                    f"pad {pad.ref}.{pad.number} is {dist:.3f} mm from the "
                    f"{edge} board edge, under the {clr} mm panel edge clearance "
                    f"for fab profile {profile.key!r} — on this panel that edge "
                    f"IS the panel edge (no rail, no street)")
    return out


def _panel_result(out: Path, source: SourceBoard, spec: PanelSpec,
                  profile: FabProfile, layout: PanelLayout, *, loops: int,
                  holes: int, tooling: list[dict], fids: list[dict],
                  nets: int, refdes: dict[str, list[str]],
                  clashes: list[dict], warnings: list[str]) -> dict:
    return {
        "ok": True,
        "path": str(out),
        "source_pcb": str(source.path),
        "profile": profile.key,
        "panel": spec.to_dict(),
        "rows": spec.rows, "cols": spec.cols,
        "board_count": spec.board_count,
        "board_size_mm": list(layout.board_size_mm),
        "panel_size_mm": list(layout.panel_size_mm),
        "rails_mm": {"left": layout.rails[0], "top": layout.rails[1],
                     "right": layout.rails[2], "bottom": layout.rails[3]},
        "board_origins_mm": [[x, y] for x, y in layout.origins],
        "street_count": len(layout.streets),
        "edge_cut_loops": loops,
        "tab_count": len(layout.tabs),
        "tabs": [t.to_dict() for t in layout.tabs],
        "mouse_bite_holes": holes,
        "vscore_lines_mm": {"x": layout.vscore_x, "y": layout.vscore_y},
        "tooling_holes": tooling,
        "fiducials": fids,
        "net_count": nets,
        "footprint_count": sum(len(v) for v in refdes.values()),
        "refdes_map": refdes,
        "tab_pad_conflicts": clashes,
        "warnings": warnings,
        "bytes": out.stat().st_size,
    }


def panelize(
    pcb_path: Path | str,
    out_path: Path | str,
    panel: PanelSpec | dict,
    *,
    board_thickness_mm: float | None = None,
    fab_profile: str | None = None,
) -> dict:
    """Emit a panel ``.kicad_pcb`` from a single-board ``.kicad_pcb``.

    ``panel`` may be a :class:`PanelSpec` or the raw dict
    :func:`parse_panel_spec` validates (pass the dict when the panel came from
    user input, so a sub-minimum rail is refused before anything is written).

    Returns the geometry the caller has to reason about — full lists, not
    counts alone: ``panel_size_mm``, ``board_origins_mm``, ``tabs``,
    ``mouse_bite_holes``, ``tooling_holes``, ``fiducials``, ``refdes_map``
    (source ref → per-copy refs), ``tab_pad_conflicts`` and ``warnings``.
    """
    source = read_source_board(pcb_path)
    if board_thickness_mm is None:
        board_thickness_mm = source.thickness_mm
    spec = (panel if isinstance(panel, PanelSpec)
            else parse_panel_spec(panel, board_thickness_mm=board_thickness_mm,
                                  fab_profile=fab_profile, layers=_cu_layers(pcb_path)))
    profile = get_fab_profile(spec.fab_profile or fab_profile, layers=_cu_layers(pcb_path))
    band = rail_src = None
    if spec.coupons is not None:
        spec, band, rail_src = panel_coupons.prepare(source.path, spec)
    layout, clashes = plan_panel(spec, source)
    loops, components = trace_substrate(layout)

    net_lines, net_maps = _net_table(source, spec.board_count)
    rail_blocks, tooling, fids, warnings = _emit_rail_features(
        layout, spec, profile, net_table=bool(net_lines))
    coupon = None if spec.coupons is None else panel_coupons.place_on_rail(
        source.path, layout, spec.coupons, band, tooling=tooling, fids=fids,
        next_net_id=len(net_lines), net_table=bool(net_lines),
        edge_clearance_mm=profile.min_panel_edge_clearance_mm, rail_source=rail_src)
    if coupon is not None:
        net_lines.extend(coupon.net_lines)
        rail_blocks.extend(coupon.blocks)
    lines: list[str] = ["(kicad_pcb"]
    lines.extend(_header_blocks(
        source, need_cmts=bool(layout.vscore_x or layout.vscore_y)))
    lines.extend(dumps(node, 1) for node in source.keep_once)
    lines.extend(net_lines)
    lines.extend(_emit_edge_poly(loop, f"outline/{i}")
                 for i, loop in enumerate(loops))
    break_blocks, hole_count = _emit_breaks(layout, spec)
    lines.extend(break_blocks)

    bx0, by0 = source.bbox[0], source.bbox[1]
    refdes: dict[str, list[str]] = {}
    for idx, (ox, oy) in enumerate(layout.origins):
        id_map, name_map = net_maps[idx]
        blocks, renames = _copy_board(source, idx, ox - bx0, oy - by0,
                                      id_map, name_map, f"_{idx + 1}")
        lines.extend(blocks)
        for old, new in renames:
            refdes.setdefault(old, []).append(new)
    lines.extend(rail_blocks)
    lines.append(")")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")

    warnings.extend(c["message"] for c in clashes)
    warnings.extend(_panel_checks(layout, spec, profile, _pad_rects(source),
                                  components))
    if source.shaped_outline:
        warnings.append(SHAPED_OUTLINE_WARNING)
    if source.skipped:
        warnings.append(
            f"source board carries {sorted(set(source.skipped))} blocks that "
            f"cross-reference UUIDs; they were NOT replicated into the panel")
    res = _panel_result(out, source, spec, profile, layout, loops=len(loops),
                        holes=hole_count, tooling=tooling, fids=fids,
                        nets=1 + sum(len(nm) - 1 for _, nm in net_maps),
                        refdes=refdes, clashes=clashes,
                        warnings=warnings)
    report_features(res, out, warnings)     # #901
    if coupon is not None:
        res["coupons"] = panel_coupons.finish(out, source.path, coupon,
                                              spec.coupons, band, spec.board_count)
        warnings.extend(res["coupons"]["warnings"])
    else:  # SR-2712: the copies' nets keep their source classes on the panel
        pro = write_panel_project(source.path, out, spec.board_count)
        res["panel_project"] = None if pro is None else str(pro)
    return res
