"""Bare-board fab quoting (epic SR-266): normalized quote inputs + pricing.

The repo already prices *components* (``footprints.supply.resolve_supply``)
and emits a full fab package (``manufacturing.export_fab_package``); this
module adds the missing piece — pricing the bare board itself.

Layer 1 (issue SR-259, this file's foundation): :class:`QuoteSpec`, the single
normalized struct every quote backend consumes. It is extractable from either
side of the design lifecycle:

* pre-route — :func:`quote_spec_from_board_spec` resolves a
  :class:`~kicad_mcp.authoring.board_spec.BoardSpec` (explicit values win,
  fab-profile floors fill the rest);
* post-route — :func:`quote_spec_from_pcb` parses the ``.kicad_pcb``
  S-expression directly (no KiCad, no IPC), optionally enriched with real
  drill statistics from an exported gerber folder via
  ``gerber_inspect.inspect_gerbers``.

Backends never touch KiCad state; they see only a ``QuoteSpec``.

Microvia detection: a via node tagged ``micro``/``blind``/``buried``, or any
plated drill below the standard mechanical floor (0.30 mm — the shared
JLCPCB-standard floor in ``board_spec._JLC_FLOORS``), marks the board as
needing an HDI/laser-via process tier.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from silkrein.core.authoring.board_spec import (
    _JLC_FLOORS,
    _OZ_COPPER_MM,
    BoardSpec,
    get_fab_profile,
    resolve_design_rules,
    resolve_stackup,
)
from silkrein.core.authoring.fab_stackup_catalog import published_copper_weight
from silkrein.core.kicad_files import read_project
from silkrein.core.unrun_check import TOOL_FAILURES, mark

__all__ = [
    "QuoteSpec",
    "quote_spec_from_board_spec",
    "quote_spec_from_pcb",
    "FabQuote",
    "FabQuoteBackend",
    "FabQuoteError",
    "AnalyticalQuoteBackend",
]


class FabQuoteError(RuntimeError):
    """A backend could not produce a quote (transport failure after
    retries, vendor-side error envelope, backend not configured). Distinct
    from ``ValueError``, which means the *spec* itself is malformed or
    outside the vendor's capability menu."""

# The drill floor of the standard (mechanical-drill) process tier; anything
# smaller implies laser microvia / HDI. Shared with the fab profiles.
_STD_MIN_VIA_DRILL_MM: float = _JLC_FLOORS["min_via_drill_mm"]

# Legacy emit default 1.6 mm — also the industry default board thickness.
_DEFAULT_THICKNESS_MM = 1.6


@dataclass
class QuoteSpec:
    """Everything a PCB fab needs to price a bare board, normalized.

    ``board_width_mm``/``board_height_mm`` are the outline **bounding box**
    (what a fab's panelizer actually consumes); ``area_mm2`` is the true
    outline area when a polygon outline is known (shoelace), else the bbox
    area.

    ``min_track_mm``/``min_space_mm``/``min_drill_mm`` are the smallest
    geometry the board *uses* (post-route) or *promises* (pre-route floors) —
    the axes that trip a fab's fine-geometry surcharge. ``None`` = unknown
    (a backend should assume the standard process).

    ``via_count``/``drill_hits``/``distinct_drill_sizes`` are ``None`` when
    the design stage can't know them yet (pre-route without mounting holes).

    ``source`` records provenance: ``"board_spec"`` (pre-route intent) or
    ``"routed_pcb"`` (measured geometry).
    """

    quantity: int
    board_width_mm: float
    board_height_mm: float
    area_mm2: float
    layers: int = 2
    thickness_mm: float = _DEFAULT_THICKNESS_MM
    outer_copper_oz: float = 1.0
    inner_copper_oz: Optional[float] = None   # None on 2-layer boards
    surface_finish: str = "HASL"
    min_track_mm: Optional[float] = None
    min_space_mm: Optional[float] = None
    min_drill_mm: Optional[float] = None
    via_count: Optional[int] = None
    drill_hits: Optional[int] = None
    distinct_drill_sizes: Optional[int] = None
    has_microvia: bool = False
    # SR-2954: filled + capped via landed in a pad (IPC-4761 Type VII), the
    # escape ``report_bga_escape`` asks for. Priced only where a fab page
    # states the price (see :mod:`kicad_mcp.quoting.via_in_pad`).
    via_in_pad: bool = False
    controlled_impedance: bool = False
    solder_mask_color: str = "green"
    silkscreen_color: str = "white"
    source: str = "board_spec"                # "board_spec" | "routed_pcb"
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.quantity < 1:
            raise ValueError(f"quantity must be >= 1 (got {self.quantity})")
        if self.board_width_mm <= 0 or self.board_height_mm <= 0:
            raise ValueError(
                f"board dimensions must be positive "
                f"(got {self.board_width_mm} x {self.board_height_mm} mm)")

    def to_dict(self) -> dict:
        """JSON-friendly dict for the MCP layer."""
        return asdict(self)


_QUOTE_FIELDS = None  # populated lazily; dataclass fields() at import order


def is_standard_thickness(thickness_mm: float, standard_mm: float) -> bool:
    """Does a LAMINATED thickness order as the fab's ``standard_mm`` (SR-2553)?

    A fab sells a nominal finished thickness with a tolerance, and the sum of
    its own published layer table sits inside that tolerance, not on the
    nominal: JLC06161H-3313 laminates to 1.538 mm and is sold as 1.6. The
    test used to be a flat +/-0.05 mm, which billed the non-standard-thickness
    fee for that stackup (and for the generic 6-layer table's 1.51).
    JLCPCB's published tolerance is +/-10 % at 1.0 mm and above, +/-0.1 mm
    below (https://jlcpcb.com/capabilities/pcb-capabilities, 2026-11-09)."""
    tol = 0.10 * standard_mm if standard_mm >= 1.0 else 0.1
    return abs(thickness_mm - standard_mm) <= tol + 1e-9


def _default_inner_oz(board: BoardSpec, profile: Any) -> float:
    """Inner copper weight when the spec sets none (SR-2553): the published
    stackup's — the one ``fab_stackup`` names, else the profile's default —
    (0.5 oz at JLCPCB and OSH Park), else the profile's single
    ``copper_weight_oz``."""
    name = (None if board.stackup
            else board.fab_stackup
            or profile.default_stackup_names.get(board.layers))
    if name:
        from silkrein.core.authoring.fab_stackup_catalog import get_stackup

        inner = get_stackup(name).inner_copper_oz
        if inner is not None:
            return inner
    return profile.copper_weight_oz


def _apply_overrides(spec: QuoteSpec, overrides: dict[str, Any]) -> QuoteSpec:
    """``replace`` with a helpful error on unknown field names."""
    if not overrides:
        return spec
    global _QUOTE_FIELDS
    if _QUOTE_FIELDS is None:
        _QUOTE_FIELDS = {f.name for f in fields(QuoteSpec)}
    unknown = sorted(set(overrides) - _QUOTE_FIELDS)
    if unknown:
        raise TypeError(
            f"unknown QuoteSpec override(s): {unknown} "
            f"(valid: {sorted(_QUOTE_FIELDS)})")
    return replace(spec, **overrides)


def _shoelace_mm2(pts: list[tuple[float, float]]) -> float:
    area = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


# --------------------------------------------------------------------------
# pre-route: BoardSpec → QuoteSpec
# --------------------------------------------------------------------------


def quote_spec_from_board_spec(board: BoardSpec, quantity: int,
                               **overrides: Any) -> QuoteSpec:
    """Extract a :class:`QuoteSpec` from a pre-route :class:`BoardSpec`.

    Resolution mirrors the emitter: explicit board values win, the fab
    profile fills the rest (``resolve_design_rules`` / ``resolve_stackup``).
    A board with neither ``size_mm`` nor ``outline_polygon`` has no
    quotable outline yet (the emitter derives it from part placement at
    build time) — pass ``board_width_mm``/``board_height_mm``/``area_mm2``
    overrides, or extract from the built ``.kicad_pcb`` instead.

    ``has_microvia`` pre-route means the *design asks* for a sub-mechanical
    drill (resolved ``min_via_drill_mm`` below the 0.30 mm standard floor);
    profile HDI *capability* alone doesn't tag the board. Override if the
    design will use laser vias regardless.
    """
    warnings: list[str] = []

    # Outline: explicit polygon wins over explicit rect (same rule as emit).
    if board.outline_polygon:
        xs = [p[0] for p in board.outline_polygon]
        ys = [p[1] for p in board.outline_polygon]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        area = _shoelace_mm2([(float(x), float(y))
                              for x, y in board.outline_polygon])
    elif board.size_mm:
        width, height = float(board.size_mm[0]), float(board.size_mm[1])
        area = width * height
    elif {"board_width_mm", "board_height_mm"} <= set(overrides):
        width = float(overrides["board_width_mm"])
        height = float(overrides["board_height_mm"])
        area = float(overrides.get("area_mm2", width * height))
    else:
        raise ValueError(
            "BoardSpec has no size_mm/outline_polygon (outline comes from "
            "part placement at build time). Pass board_width_mm/"
            "board_height_mm overrides, or quote the built .kicad_pcb via "
            "quote_spec_from_pcb().")

    dr = resolve_design_rules(board)
    profile = get_fab_profile(board.fab_profile)
    stackup = resolve_stackup(board)
    thickness = (board.target_thickness_mm
                 if board.target_thickness_mm is not None
                 else round(sum(l.thickness_mm for l in stackup), 4))

    outer_oz = (float(board.copper_weight_oz)
                if board.copper_weight_oz is not None
                else profile.copper_weight_oz)
    inner_oz: Optional[float] = None
    if board.layers > 2:
        if board.inner_copper_weight_oz is not None:
            inner_oz = float(board.inner_copper_weight_oz)
        elif board.copper_weight_oz is not None:
            inner_oz = float(board.copper_weight_oz)
        else:
            inner_oz = _default_inner_oz(board, profile)

    # "None" is the legacy KiCad copper_finish default = no stated finish;
    # quote as HASL, the baseline finish every fab prices from.
    finish = board.surface_finish
    if finish == "None":
        finish = "HASL"
        warnings.append(
            "surface_finish not set on BoardSpec; quoting baseline HASL")

    # SR-2577: a profile's via-hole floor is what the fab accepts (0.20 mm on the
    # JLC standard tiers), not what this design drills. With no via-drill rule
    # of its own the emitter writes vias at max(via floor, hole floor), so that
    # is the smallest hole to quote; an explicit rule is taken at its word.
    asked = board.design_rules is not None and board.design_rules.min_via_drill_mm is not None
    via_drill = dr.min_via_drill_mm if asked else max(dr.min_via_drill_mm, dr.min_hole_mm)
    min_drill = min(via_drill, dr.min_hole_mm)
    # SR-2553: a profile with no microvia process whose MECHANICAL drill floor
    # is below the JLC standard tier's (OSH Park drills 0.254 mm) is not HDI.
    std_drill = _STD_MIN_VIA_DRILL_MM
    if profile.min_microvia_drill_mm is None:
        std_drill = min(std_drill, profile.min_via_drill_mm)
    has_microvia = dr.min_via_drill_mm < std_drill - 1e-9

    drill_hits: Optional[int] = None
    distinct: Optional[int] = None
    if board.mounting_holes:
        drill_hits = len(board.mounting_holes)
        distinct = len({round(mh.diameter_mm, 4) for mh in board.mounting_holes})

    spec = QuoteSpec(
        quantity=quantity,
        board_width_mm=round(width, 4),
        board_height_mm=round(height, 4),
        area_mm2=round(area, 4),
        layers=board.layers,
        thickness_mm=thickness,
        outer_copper_oz=outer_oz,
        inner_copper_oz=inner_oz,
        surface_finish=finish,
        min_track_mm=dr.min_track_width_mm,
        min_space_mm=dr.min_clearance_mm,
        min_drill_mm=min_drill,
        via_count=None,
        drill_hits=drill_hits,
        distinct_drill_sizes=distinct,
        has_microvia=has_microvia,
        controlled_impedance=board.controlled_impedance,
        source="board_spec",
        warnings=warnings,
    )
    return _apply_overrides(spec, overrides)


# --------------------------------------------------------------------------
# post-route: .kicad_pcb (+ optional gerber dir) → QuoteSpec
# --------------------------------------------------------------------------


def _has_flag(node: list, name: str) -> bool:
    """True when ``node`` carries a bare symbol atom ``name`` (e.g. the
    ``micro`` in ``(via micro (at …))``). sexpdata Symbols are str
    subclasses, so plain equality works without importing sexpdata here."""
    return any(not isinstance(el, list) and el == name for el in node[1:4])


def _edge_cuts_bbox(root: list) -> Optional[tuple[float, float, float, float]]:
    """(min_x, min_y, max_x, max_y) over top-level Edge.Cuts graphics."""
    from silkrein.core import sexpr

    xs: list[float] = []
    ys: list[float] = []

    def _take(x: Any, y: Any) -> None:
        xs.append(float(x))
        ys.append(float(y))

    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_curve", "gr_circle",
                "gr_poly"):
        for node in sexpr.find_all(root, tag):
            if sexpr.value_of(node, "layer") != "Edge.Cuts":
                continue
            if tag == "gr_circle":
                c = sexpr.first(node, "center")
                e = sexpr.first(node, "end")
                if c and e:
                    r = ((float(e[1]) - float(c[1])) ** 2
                         + (float(e[2]) - float(c[2])) ** 2) ** 0.5
                    _take(float(c[1]) - r, float(c[2]) - r)
                    _take(float(c[1]) + r, float(c[2]) + r)
                continue
            if tag == "gr_poly":
                pts = sexpr.first(node, "pts")
                for xy in (pts or [])[1:]:
                    if isinstance(xy, list) and len(xy) >= 3:
                        _take(xy[1], xy[2])
                continue
            for sub in ("start", "mid", "end"):
                pt = sexpr.first(node, sub)
                if pt is not None:
                    _take(pt[1], pt[2])

    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _stackup_copper_oz(root: list) -> tuple[Optional[float], Optional[float]]:
    """(outer_oz, inner_oz) from the ``(setup (stackup …))`` block, reading
    each copper layer's thickness back through the 0.035 mm/oz constant."""
    from silkrein.core import sexpr

    setup = sexpr.first(root, "setup")
    stack = sexpr.first(setup, "stackup") if setup else None
    if stack is None:
        return None, None
    outer: list[float] = []
    inner: list[float] = []
    for layer in sexpr.find_all(stack, "layer"):
        if sexpr.value_of(layer, "type") != "copper":
            continue
        th = sexpr.value_of(layer, "thickness")
        if th is None:
            continue
        name = layer[1] if len(layer) > 1 else ""
        # SR-2553: a fab's published foil thickness is its nominal weight, not
        # thickness / 0.035 (JLC's 0.5 oz inner is 0.0152 mm = "0.43 oz";
        # OSH Park's plated 1 oz outer is 0.0432 mm = "1.23 oz").
        oz = published_copper_weight(float(th))
        if oz is None:
            oz = round(float(th) / _OZ_COPPER_MM, 2)
        (outer if name in ("F.Cu", "B.Cu") else inner).append(oz)
    return (max(outer) if outer else None), (max(inner) if inner else None)


def quote_spec_from_pcb(pcb_path: Path | str, quantity: int, *,
                        gerber_dir: Optional[Path | str] = None,
                        **overrides: Any) -> QuoteSpec:
    """Extract a :class:`QuoteSpec` from a routed ``.kicad_pcb`` file.

    Pure S-expression parse — no KiCad install, no IPC session. Dims come
    from the Edge.Cuts bounding box (falling back to the copper extents with
    a warning when the board has no outline yet); layer count from the
    ``(layers …)`` table; thickness from ``(general (thickness …))``;
    copper weights + finish from the ``(stackup …)`` block when present.

    Drill statistics come from the via list + through-hole pads. When
    ``gerber_dir`` (an ``export_fab_package`` output folder) is given, the
    real Excellon histogram from ``inspect_gerbers`` wins — it counts what
    the fab actually drills.

    ``min_space_mm`` is not recoverable from the board file (clearance is a
    net-class rule in the ``.kicad_pro``); a sibling project file is
    consulted when present, else it stays ``None``.
    """
    from silkrein.core import sexpr

    path = Path(pcb_path)
    root = sexpr.load(path)
    warnings: list[str] = []

    # Layers: copper entries in the (layers …) table.
    layers_tbl = sexpr.first(root, "layers")
    copper = [e for e in (layers_tbl or [])[1:]
              if isinstance(e, list) and len(e) >= 2
              and str(e[1]).endswith(".Cu")]
    layer_count = len(copper) or 2

    # Outline bbox.
    bbox = _edge_cuts_bbox(root)
    if bbox is None:
        xs: list[float] = []
        ys: list[float] = []
        for tag in ("segment", "via", "footprint"):
            for node in sexpr.find_all(root, tag):
                for sub in ("at", "start", "end"):
                    pt = sexpr.first(node, sub)
                    if pt is not None:
                        xs.append(float(pt[1]))
                        ys.append(float(pt[2]))
        if not xs:
            raise ValueError(f"{path}: no Edge.Cuts outline and no copper "
                             f"to infer an extent from")
        bbox = min(xs), min(ys), max(xs), max(ys)
        warnings.append("no Edge.Cuts outline; board size estimated from "
                        "copper/footprint extents")
    width = round(bbox[2] - bbox[0], 4)
    height = round(bbox[3] - bbox[1], 4)

    general = sexpr.first(root, "general")
    thickness = float(sexpr.value_of(general, "thickness",
                                     _DEFAULT_THICKNESS_MM)
                      if general else _DEFAULT_THICKNESS_MM)

    outer_oz, inner_oz = _stackup_copper_oz(root)
    if outer_oz is None:
        outer_oz = 1.0
    if layer_count <= 2:
        inner_oz = None
    elif inner_oz is None:
        inner_oz = 1.0

    setup = sexpr.first(root, "setup")
    stack = sexpr.first(setup, "stackup") if setup else None
    finish = sexpr.value_of(stack, "copper_finish") if stack else None
    if not finish or finish == "None":
        finish = "HASL"

    # Vias + microvia flag + drill sizes.
    via_count = 0
    has_microvia = False
    min_drill: Optional[float] = None
    drill_sizes: dict[float, int] = {}
    for via in sexpr.find_all(root, "via"):
        at = sexpr.first(via, "at")
        if at is None:      # e.g. the (vias …) rule block inside (setup …)
            continue
        via_count += 1
        if _has_flag(via, "micro") or _has_flag(via, "blind") \
                or _has_flag(via, "buried"):
            has_microvia = True
        d = sexpr.value_of(via, "drill")
        if d is not None:
            d = round(float(d), 4)
            drill_sizes[d] = drill_sizes.get(d, 0) + 1
            if min_drill is None or d < min_drill:
                min_drill = d

    # Through-hole pads (plated and non-plated both get drilled).
    pad_hits = 0
    for pad in sexpr.find_all(root, "pad"):
        drill = sexpr.first(pad, "drill")
        if drill is None:
            continue
        dims = [float(x) for x in drill[1:] if isinstance(x, (int, float))]
        if not dims:
            continue
        pad_hits += 1
        d = round(min(dims), 4)
        drill_sizes[d] = drill_sizes.get(d, 0) + 1
        if min_drill is None or d < min_drill:
            min_drill = d

    drill_hits: Optional[int] = via_count + pad_hits
    distinct: Optional[int] = len(drill_sizes)

    if min_drill is not None and min_drill < _STD_MIN_VIA_DRILL_MM - 1e-9:
        has_microvia = True

    # Real drill stats from the fab output when available.
    if gerber_dir is not None:
        try:
            from silkrein.fab.gerber_inspect import inspect_gerbers

            insp = inspect_gerbers(gerber_dir)
            ds = insp.drill_summary or {}
            if ds.get("incomplete"):
                # SR-3397: a drill file gerbonara could not count leaves the
                # total SHORT — price the board's own count instead.
                warnings.append("gerber drill stats incomplete, using the "
                                f"board's drill count: {insp.errors[-1]}")
            elif ds.get("total_hits"):
                drill_hits = int(ds["total_hits"])
                distinct = int(ds.get("distinct_sizes") or distinct or 0)
                sizes = [float(k[:-2]) for k in (ds.get("by_size") or {})]
                if sizes:
                    min_drill = min(sizes)
                    if min_drill < _STD_MIN_VIA_DRILL_MM - 1e-9:
                        has_microvia = True
            elif insp.errors:
                warnings.append(f"gerber drill stats unavailable: "
                                f"{insp.errors[0]}")
        except Exception as exc:  # gerbonara missing / unreadable folder
            warnings.append(f"gerber drill stats unavailable: {exc!r}")
            # SR-3371: the quote then prices default drill stats; a defect in the
            # inspection says it is one rather than reading "unavailable".
            warnings.extend(mark({}, exc, expected=(ImportError, *TOOL_FAILURES),
                                 what="gerber drill stats for the quote"))

    # Smallest routed track.
    min_track: Optional[float] = None
    for seg in sexpr.find_all(root, "segment"):
        w = sexpr.value_of(seg, "width")
        if w is not None and (min_track is None or float(w) < min_track):
            min_track = float(w)

    # Clearance lives in the sibling .kicad_pro net classes, if one exists.
    min_space: Optional[float] = None
    pro = path.with_suffix(".kicad_pro")
    if pro.is_file():
        try:

            classes = (read_project(pro).get("net_settings", {})
                       .get("classes", []))
            clearances = [c["clearance"] for c in classes
                          if isinstance(c, dict) and "clearance" in c]
            if clearances:
                min_space = float(min(clearances))
        except Exception:
            pass

    spec = QuoteSpec(
        quantity=quantity,
        board_width_mm=width,
        board_height_mm=height,
        area_mm2=round(width * height, 4),
        layers=layer_count,
        thickness_mm=thickness,
        outer_copper_oz=outer_oz,
        inner_copper_oz=inner_oz,
        surface_finish=str(finish),
        min_track_mm=min_track,
        min_space_mm=min_space,
        min_drill_mm=min_drill,
        via_count=via_count,
        drill_hits=drill_hits,
        distinct_drill_sizes=distinct,
        has_microvia=has_microvia,
        controlled_impedance=False,
        source="routed_pcb",
        warnings=warnings,
    )
    return _apply_overrides(spec, overrides)


# --------------------------------------------------------------------------
# issue SR-260: FabQuoteBackend protocol + analytical local cost model
# --------------------------------------------------------------------------


@dataclass
class FabQuote:
    """One backend's price for a :class:`QuoteSpec`.

    ``line_items`` breaks the per-unit price into named contributions
    (setup amortization, base area cost, per-process adders) so the
    cost-delta estimator can explain *where* an upgrade's cost comes from.
    ``display_only`` mirrors ``SupplyOffer.display_only`` — a ToS flag a
    live backend sets when its numbers must not be persisted into outputs.
    """

    backend: str
    unit_price: float
    currency: str
    qty: int
    total_price: float
    lead_time_days: Optional[int] = None
    price_breaks: list = field(default_factory=list)   # [{"qty", "unit_price"}]
    line_items: dict = field(default_factory=dict)     # name -> $/unit ONLY
    display_only: bool = False
    warnings: list[str] = field(default_factory=list)
    # Backend-specific context that is NOT money (chosen service tier, raw
    # vendor build-time string, …) — keeps line_items safely summable.
    meta: dict = field(default_factory=dict)
    # SR-2954: processes the spec asks for that this backend could not price
    # from a cited source — ``[{item, reason, sources}]``. ``unit_price``
    # excludes them, so a non-empty list makes it a lower bound.
    unpriced: list = field(default_factory=list)
    # Cited coefficients behind priced line items: item -> {sources, …}.
    price_sources: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@runtime_checkable
class FabQuoteBackend(Protocol):
    """A source of bare-board fab prices. Mirrors ``FootprintBackend``:
    ``available()`` gates on keys/network *before* ``quote`` is attempted,
    so callers can degrade gracefully per-backend."""

    key: str
    display_name: str

    def available(self) -> tuple[bool, str]:
        """Is the backend usable right now (keys set, service reachable)?"""
        ...

    def quote(self, spec: QuoteSpec) -> FabQuote:
        """Price ``spec``. Raises only on a malformed spec; availability /
        network problems should be reported via ``available()``."""
        ...


# Parametric cost model (documented coefficients — sources & rationale).
#
# This is an ESTIMATE calibrated for order-of-magnitude accuracy and correct
# *relative* ordering of process choices, not to-the-cent vendor parity.
# Anchor points (published price sheets, checked 2026):
#
# * OSHPark: $5.00/in² 2-layer, $10.00/in² 4-layer — each including 3
#   copies, no setup fee ⇒ $0.258 / $0.517 per cm² per board. Prototype
#   tier: zero setup, high per-area rate.
# * JLCPCB instant calculator: 100×100 mm 2-layer ≈ $4-8 per 5 pcs
#   (heavily amortized setup ≈ $5-8, tiny per-area rate ≈ $0.01/cm²);
#   4-layer jumps mostly in the setup/tooling term (≈ $25); ENIG adds a
#   ~$16 flat fee; 2 oz outer copper roughly +40% on the variable part.
# * PCBWay published adders: controlled impedance ≈ +$40/order; HDI
#   (laser microvia) tooling ≈ +$60/order and a thicker per-area rate.
#
# unit_price(spec) = setup(spec)/qty + variable(spec)
#   setup    = layer setup + flat process adders (ENIG, CI, HDI, …)
#   variable = area_cm2 × rate(layers) × Π process multipliers
_COST_MODEL: dict[str, Any] = {
    # Tooling/setup per order, by copper layer count (interpolated upward
    # at +$30 per layer pair beyond 6).
    "setup_usd": {2: 6.0, 4: 25.0, 6: 60.0},
    "setup_usd_per_extra_pair": 30.0,
    # Volume-tier variable rate, $/cm² per board, by layer count
    # (+$0.012 per extra pair beyond 6).
    "area_rate_usd_per_cm2": {2: 0.010, 4: 0.022, 6: 0.038},
    "area_rate_usd_per_extra_pair": 0.012,
    # Flat per-order adders.
    "enig_setup_usd": 16.0,             # JLCPCB ENIG flat fee
    "impedance_setup_usd": 40.0,        # PCBWay-style CI test coupon fee
    "hdi_setup_usd": 60.0,              # laser drill tooling
    "fine_geometry_setup_usd": 20.0,    # sub-0.127 mm track/space tier
    "nonstandard_thickness_setup_usd": 10.0,
    # Variable multipliers.
    "enig_variable_mult": 1.10,
    "impedance_variable_mult": 1.10,
    "hdi_variable_mult": 1.40,
    "fine_geometry_variable_mult": 1.25,
    "thin_board_mult": 1.20,            # < 0.6 mm: fragile handling
    "thick_board_mult": 1.15,           # > 2.0 mm: extra lamination
    "copper_extra_oz_mult": 0.40,       # per oz above 1 oz, outer
    "inner_copper_extra_oz_mult": 0.20, # per oz above 1 oz, inner
    # Standard finished thicknesses that carry no surcharge.
    "standard_thicknesses_mm": (0.8, 1.0, 1.2, 1.6, 2.0),
    # Fine-geometry floor: the shared JLCPCB standard-tier track/space floor.
    "fine_track_floor_mm": _JLC_FLOORS["min_track_width_mm"],
    # Every quote is floored at a minimum order value (no fab ships cheaper).
    "min_order_usd": 5.0,
    # Quantities reported in price_breaks.
    "break_quantities": (1, 5, 10, 25, 50, 100, 250, 500, 1000),
    # Lead time: base days + per-condition adders.
    "lead_base_days": 2,
    "lead_per_extra_pair_days": 1,
    "lead_enig_days": 1,
    "lead_impedance_days": 2,
    "lead_hdi_days": 3,
}

# Finishes that price at the ENIG (gold) tier rather than baseline HASL/OSP.
_GOLD_FINISHES = ("ENIG", "ENEPIG", "Hard gold", "HT_OSP + ENIG")


def _is_gold_finish(finish: str) -> bool:
    f = finish.lower()
    return "enig" in f or "gold" in f or "enepig" in f


class AnalyticalQuoteBackend:
    """No-network parametric fab-price model (see :data:`_COST_MODEL`).

    Always available: no API key, no rate limit, deterministic — usable in
    CI and as the engine under the process cost-delta estimator. Accuracy
    target is order-of-magnitude + correct relative ordering of process
    choices; every quote carries an explicit estimate warning.
    """

    key = "analytical"
    display_name = "Analytical parametric model (offline estimate)"

    def __init__(self, model: Optional[dict[str, Any]] = None) -> None:
        self._m = dict(_COST_MODEL)
        if model:
            self._m.update(model)

    def available(self) -> tuple[bool, str]:
        return True, "offline parametric model — always available"

    # -- pricing ------------------------------------------------------------

    def _layer_setup(self, layers: int) -> float:
        m = self._m
        table = m["setup_usd"]
        if layers in table:
            return float(table[layers])
        top = max(table)
        extra_pairs = max(0, (layers - top) // 2)
        return float(table[top]) + m["setup_usd_per_extra_pair"] * extra_pairs

    def _area_rate(self, layers: int) -> float:
        m = self._m
        table = m["area_rate_usd_per_cm2"]
        if layers in table:
            return float(table[layers])
        top = max(table)
        extra_pairs = max(0, (layers - top) // 2)
        return float(table[top]) + m["area_rate_usd_per_extra_pair"] * extra_pairs

    def _price_parts(self, spec: QuoteSpec) -> tuple[float, dict[str, float]]:
        """(per-order setup $, per-unit variable line items)."""
        m = self._m
        area_cm2 = spec.area_mm2 / 100.0

        setup = self._layer_setup(spec.layers)
        setup_items: dict[str, float] = {}

        base_rate = self._area_rate(2)
        variable = area_cm2 * self._area_rate(spec.layers)
        items: dict[str, float] = {
            "base_area": round(area_cm2 * base_rate, 4),
            "layer_adder": round(
                area_cm2 * (self._area_rate(spec.layers) - base_rate), 4),
        }

        def _mult(name: str, factor: float) -> None:
            nonlocal variable
            before = variable
            variable *= factor
            items[name] = round(variable - before, 4)

        # Copper weight above 1 oz (outer + inner separately).
        if spec.outer_copper_oz > 1.0:
            _mult("outer_copper_adder",
                  1.0 + m["copper_extra_oz_mult"] * (spec.outer_copper_oz - 1.0))
        if spec.inner_copper_oz is not None and spec.inner_copper_oz > 1.0:
            _mult("inner_copper_adder",
                  1.0 + m["inner_copper_extra_oz_mult"]
                  * (spec.inner_copper_oz - 1.0))

        # Thickness deviation from the standard menu.
        if spec.thickness_mm < 0.6:
            _mult("thickness_adder", m["thin_board_mult"])
        elif spec.thickness_mm > 2.0:
            _mult("thickness_adder", m["thick_board_mult"])
        if not any(is_standard_thickness(spec.thickness_mm, t)
                   for t in m["standard_thicknesses_mm"]):
            setup += m["nonstandard_thickness_setup_usd"]
            setup_items["nonstandard_thickness_setup"] = \
                m["nonstandard_thickness_setup_usd"]

        # Surface finish: gold tier over baseline HASL/OSP.
        if _is_gold_finish(spec.surface_finish):
            setup += m["enig_setup_usd"]
            setup_items["finish_setup"] = m["enig_setup_usd"]
            _mult("finish_adder", m["enig_variable_mult"])

        if spec.controlled_impedance:
            setup += m["impedance_setup_usd"]
            setup_items["impedance_setup"] = m["impedance_setup_usd"]
            _mult("impedance_adder", m["impedance_variable_mult"])

        if spec.has_microvia:
            setup += m["hdi_setup_usd"]
            setup_items["hdi_setup"] = m["hdi_setup_usd"]
            _mult("hdi_adder", m["hdi_variable_mult"])

        # Track/space below the standard-process floor (drill below the
        # mechanical floor is already the HDI flag above).
        floor = m["fine_track_floor_mm"]
        fine = any(v is not None and v < floor - 1e-9
                   for v in (spec.min_track_mm, spec.min_space_mm))
        if fine:
            setup += m["fine_geometry_setup_usd"]
            setup_items["fine_geometry_setup"] = m["fine_geometry_setup_usd"]
            _mult("fine_geometry_adder", m["fine_geometry_variable_mult"])

        items["_setup_items"] = setup_items  # threaded out for line_items
        return setup, items

    def _unit_price(self, spec: QuoteSpec, qty: int,
                    setup: float, items: dict[str, float]) -> float:
        variable = sum(v for k, v in items.items() if k != "_setup_items")
        total = setup + variable * qty
        total = max(total, self._m["min_order_usd"])
        return total / qty

    def quote(self, spec: QuoteSpec) -> FabQuote:
        m = self._m
        setup, items = self._price_parts(spec)
        setup_items = items.pop("_setup_items")

        qty = spec.quantity
        unit = self._unit_price(spec, qty, setup, items)

        line_items = {"setup_amortized": round(setup / qty, 4), **items}
        # Per-order floor: surface any topping-up the min-order clamp did.
        clamp = unit - (setup / qty + sum(items.values()))
        if clamp > 1e-9:
            line_items["min_order_clamp"] = round(clamp, 4)

        breaks = [
            {"qty": q, "unit_price": round(
                self._unit_price(spec, q, setup, items), 4)}
            for q in m["break_quantities"]
        ]

        lead = m["lead_base_days"]
        lead += m["lead_per_extra_pair_days"] * max(0, (spec.layers - 2) // 2)
        if _is_gold_finish(spec.surface_finish):
            lead += m["lead_enig_days"]
        if spec.controlled_impedance:
            lead += m["lead_impedance_days"]
        if spec.has_microvia:
            lead += m["lead_hdi_days"]

        warnings = list(spec.warnings)
        warnings.append(
            "analytical estimate from a parametric model — not a vendor "
            "quote; expect real prices to deviate (order-of-magnitude / "
            "relative-ordering accuracy only)")
        if setup_items:
            # Keep the per-order adders visible next to their amortization.
            line_items.update(
                {f"{k}_per_order": v for k, v in setup_items.items()})
        unpriced, price_sources = _via_in_pad_line(spec, line_items, warnings)

        return FabQuote(
            backend=self.key,
            unit_price=round(unit, 4),
            currency="USD",
            qty=qty,
            total_price=round(unit * qty, 2),
            lead_time_days=lead,
            price_breaks=breaks,
            line_items=line_items,
            display_only=False,
            warnings=warnings,
            unpriced=unpriced,
            price_sources=price_sources,
        )


def _via_in_pad_line(spec: QuoteSpec, line_items: dict,
                     warnings: list[str]) -> tuple[list, dict]:
    """SR-2954: the via-in-pad line item, cited or reported unpriced.

    A cited price adds ``via_in_pad_adder`` (today only JLCPCB's stated free
    6-20 layer default, so 0.0). A missing price is never a zero. It goes in
    ``unpriced`` with the reason, and a warning says the unit price is a
    lower bound.
    """
    if not spec.via_in_pad:
        return [], {}
    from silkrein.fab.quoting.via_in_pad import via_in_pad_price

    vp = via_in_pad_price(spec.layers)
    if vp["priced"]:
        line_items["via_in_pad_adder"] = round(vp["adder_usd"] / spec.quantity, 4)
        return [], {"via_in_pad_adder": {"adder_usd_per_order": vp["adder_usd"],
                                         "sources": vp["sources"]}}
    warnings.append(
        f"via-in-pad is UNPRICED ({vp['reason']}); unit_price excludes it "
        f"and is a lower bound")
    return ([{"item": "via_in_pad", "reason": vp["reason"],
              "sources": vp["sources"]}], {})


# --------------------------------------------------------------------------
# issue SR-264: backend registry + orchestration for the MCP tool surface
# --------------------------------------------------------------------------
#
# Vendor submodules import from this package, so the registry resolves them
# lazily — never at module import time.

# "auto" tries real vendors in this order before falling back to the
# analytical estimate. (jlcpcb joins here when SR-261 lands.)
_AUTO_ORDER: tuple[str, ...] = ("pcbway", "oshpark", "analytical")


def _backend_factories() -> dict[str, Any]:
    from silkrein.fab.quoting.oshpark import OshparkQuoteBackend
    from silkrein.fab.quoting.pcbway import PcbwayQuoteBackend

    return {
        "analytical": AnalyticalQuoteBackend,
        "oshpark": OshparkQuoteBackend,
        "pcbway": PcbwayQuoteBackend,
    }


def get_backend(key: str) -> FabQuoteBackend:
    """Instantiate a quote backend by key (``list_backends`` for the menu)."""
    factories = _backend_factories()
    if key not in factories:
        raise ValueError(
            f"unknown fab-quote backend {key!r} (known: {sorted(factories)})")
    return factories[key]()


def list_backends() -> list[dict]:
    """Catalog of quote backends with live ``available()`` state."""
    out = []
    for key, factory in sorted(_backend_factories().items()):
        backend = factory()
        ok, reason = backend.available()
        out.append({
            "key": key,
            "display_name": backend.display_name,
            "available": ok,
            "reason": reason,
        })
    return out


def quote_with_backend(spec: QuoteSpec, backend: str = "auto") -> dict:
    """Quote ``spec`` on one backend, or ``"auto"`` (first vendor that can
    price it, else the analytical estimate). Returns
    ``{ok, backend, quote, attempts}`` — ``attempts`` records why earlier
    auto candidates were skipped."""
    attempts: list[dict] = []
    keys = list(_AUTO_ORDER) if backend == "auto" else [backend]
    for key in keys:
        b = get_backend(key)
        ok, reason = b.available()
        if not ok:
            attempts.append({"backend": key, "skipped": reason})
            continue
        try:
            quote = b.quote(spec)
        except (ValueError, FabQuoteError) as exc:
            attempts.append({"backend": key, "error": str(exc)})
            if backend != "auto":
                return {"ok": False, "backend": key, "error": str(exc),
                        "attempts": attempts}
            continue
        return {"ok": True, "backend": key, "quote": quote.to_dict(),
                "attempts": attempts}
    return {"ok": False, "backend": backend,
            "error": "no backend could quote this spec",
            "attempts": attempts}


def compare_quotes(spec: QuoteSpec,
                   backends: Optional[list[str]] = None) -> dict:
    """Quote ``spec`` on every requested backend (default: all), ranked
    cheapest-first among the ones that produced a price. Unavailable /
    refusing backends are reported, not dropped silently."""
    keys = backends or sorted(_backend_factories())
    quotes: list[dict] = []
    failures: list[dict] = []
    for key in keys:
        b = get_backend(key)
        ok, reason = b.available()
        if not ok:
            failures.append({"backend": key, "available": False,
                             "reason": reason})
            continue
        try:
            q = b.quote(spec)
        except (ValueError, FabQuoteError) as exc:
            failures.append({"backend": key, "available": True,
                             "error": str(exc)})
            continue
        quotes.append({"backend": key, **q.to_dict()})
    quotes.sort(key=lambda q: q["unit_price"])
    return {
        "ok": bool(quotes),
        "quantity": spec.quantity,
        "quotes": quotes,
        "failures": failures,
        "cheapest": quotes[0]["backend"] if quotes else None,
    }


def resolve_quote_spec(
    spec: Optional[dict] = None,
    pcb: Optional[str] = None,
    *,
    quantity: int,
    gerber_dir: Optional[str] = None,
    overrides: Optional[dict] = None,
) -> QuoteSpec:
    """Build a :class:`QuoteSpec` from either a circuit/board spec dict or
    a routed ``.kicad_pcb`` path — the shared front door for the MCP tools.

    ``spec`` accepts a full circuit spec (its ``board`` block is used) or a
    bare board block. Exactly one of ``spec``/``pcb`` must be given.
    """
    if (spec is None) == (pcb is None):
        raise ValueError("pass exactly one of spec= (dict) or pcb= (path)")
    overrides = overrides or {}
    if pcb is not None:
        return quote_spec_from_pcb(pcb, quantity,
                                   gerber_dir=gerber_dir, **overrides)
    from silkrein.core.authoring.board_spec import parse_board_spec

    board_raw = spec.get("board", spec) if isinstance(spec, dict) else spec
    if not isinstance(board_raw, dict):
        raise ValueError("spec must be a dict (circuit spec or board block)")
    board = parse_board_spec(board_raw, validate_fab=False)
    return quote_spec_from_board_spec(board, quantity, **overrides)
