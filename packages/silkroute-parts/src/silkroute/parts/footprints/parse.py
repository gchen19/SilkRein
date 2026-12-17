"""Read a ``.kicad_mod`` S-expression into a structured dataclass.

Complements :mod:`kicad_mcp.footprints.generators` (which *writes* footprints
from parametric input). The parser is needed for:

* UltraLibrarian cross-reference in the Phase 10b corpus — we parse UL's
  shipped ``.kicad_mod`` and seed ``groundtruth.json[pads]`` with its
  authoritative pad coordinates.
* Comparison against extractor output once Phase 10b's LLM-driven extractor
  lands — the comparator accepts a ``Footprint`` either from a file or from
  an in-memory synthesis.

Only the pad-related subset is modelled today. Silkscreen lines, fab
outlines, and courtyards are preserved as raw S-expression nodes for
downstream tooling that cares (not covered yet by any consumer).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr
from silkroute.core.pad_rect import pad_rect_delta


@dataclass
class Pad:
    """One ``(pad …)`` entry. Units are millimeters throughout."""
    number: str
    pad_type: str          # "smd" | "thru_hole" | "np_thru_hole" | "connect"
    shape: str             # "rect" | "roundrect" | "oval" | "circle" | "custom"
    position_mm: tuple[float, float]
    rotation_deg: float
    size_mm: tuple[float, float]
    drill_mm: Optional[float]
    layers: list[str]
    uuid: Optional[str]
    # Pad-level solder mask / paste overrides (issue SR-86 stretch). ``None``
    # means "not specified" — KiCad then falls back to the footprint-level
    # value, then the board default. Margins are per-side, mm; the paste
    # ratio is a signed fraction of the pad size (KiCad stores -10% as -0.1).
    solder_mask_margin_mm: Optional[float] = None
    solder_paste_margin_mm: Optional[float] = None
    solder_paste_margin_ratio: Optional[float] = None
    # ``(roundrect_rratio R)`` of a ``roundrect`` pad (SR-2032): the corner radius
    # is ``R * min(w, h)``. ``None`` for every other shape / when absent.
    roundrect_rratio: float | None = None
    # ``(drill ... (offset X Y))`` (SR-2766): the copper shape sits this far from
    # ``position_mm`` (which is the hole), in the pad's own rotated frame.
    shape_offset_mm: tuple[float, float] = (0.0, 0.0)
    # ``(drill oval X Y)``: both sizes; ``drill_mm`` keeps the first. ``None`` = round.
    drill_slot_mm: tuple[float, float] | None = None
    # ``(rect_delta DX DY)`` of a ``trapezoid`` pad (SR-3531): one pair of sides
    # is that much longer than ``size_mm`` says. ``(0, 0)`` for any other shape.
    rect_delta_mm: tuple[float, float] = (0.0, 0.0)
    # A ``custom`` pad's ``(primitives …)`` and ``(options …)`` nodes, as parsed
    # (#183): ``size_mm`` is only the anchor, the land is the primitives' union.
    # ``None`` for every other shape / when absent.
    primitives: list | None = None
    pad_options: list | None = None

    def is_exposed_pad_like(self) -> bool:
        """Rough heuristic: pads at (0, 0) bigger than ~1.5mm often mean EP."""
        if self.pad_type != "smd":
            return False
        px, py = self.position_mm
        return abs(px) < 0.5 and abs(py) < 0.5 and min(self.size_mm) > 1.5


@dataclass
class Footprint:
    """Top-level ``.kicad_mod`` contents we care about."""
    name: str
    layer: str
    attr: Optional[str]
    pads: list[Pad] = field(default_factory=list)
    raw_body: list = field(default_factory=list)  # non-pad children, preserved verbatim
    # Footprint-level solder mask / paste defaults (issue SR-86 stretch).
    # Apply to every pad that doesn't carry its own override. Note the
    # footprint-level paste-ratio token is ``solder_paste_ratio`` in the
    # KiCad grammar (pad-level is ``solder_paste_margin_ratio``).
    solder_mask_margin_mm: Optional[float] = None
    solder_paste_margin_mm: Optional[float] = None
    solder_paste_ratio: Optional[float] = None

    def pad_by_number(self, number: str) -> Optional[Pad]:
        for p in self.pads:
            if p.number == number:
                return p
        return None

    @property
    def pin_count(self) -> int:
        """Distinct pad-numbers that aren't empty (some UL files emit blank-number pads for fiducials)."""
        return len({p.number for p in self.pads if p.number})


# --- S-expression helpers ---------------------------------------------------


def _num(node, default: Optional[float] = None) -> Optional[float]:
    if isinstance(node, (int, float)):
        return float(node)
    return default


def _str(node) -> Optional[str]:
    """Normalize an sexpdata token to a plain ``str``.

    ``sexpdata.Symbol`` subclasses ``str`` but overrides ``__eq__`` so
    ``Symbol('smd') == 'smd'`` is False. Callers downstream compare against
    plain strings, so we must flatten via ``str(node)`` (hits Symbol's
    ``__str__`` which returns the underlying value). Use this for every
    S-expression token that should end up as a plain string.
    """
    if node is None:
        return None
    # str() handles both plain strings and sexpdata.Symbol/String cleanly.
    return str(node)


def _parse_pad(pad_node: list) -> Pad:
    # Shape: (pad "NUM" TYPE SHAPE (at X Y [ROT]) (size W H) [(drill D|(drill D1 D2))] (layers "..." ...) ...)
    number = _str(pad_node[1]) or ""
    pad_type = _str(pad_node[2]) or "smd"
    shape = _str(pad_node[3]) or "rect"

    at = sexpr.first(pad_node, "at")
    px = _num(at[1]) if at else 0.0
    py = _num(at[2]) if at and len(at) >= 3 else 0.0
    rot = _num(at[3]) if at and len(at) >= 4 else 0.0

    size = sexpr.first(pad_node, "size")
    sw = _num(size[1]) if size else 0.0
    sh = _num(size[2]) if size and len(size) >= 3 else 0.0

    drill_node = sexpr.first(pad_node, "drill")
    if drill_node is not None:
        # (drill D) or (drill oval D1 D2) — take the first numeric child
        sizes = [n for n in map(_num, drill_node[1:]) if n is not None]
        drill = sizes[0] if sizes else None
        slot = (sizes[0], sizes[1]) if len(sizes) >= 2 else None
    else:
        drill = slot = None
    offset = sexpr.first(drill_node, "offset") if drill_node is not None else None
    ox = _num(offset[1]) if offset is not None and len(offset) >= 3 else None
    oy = _num(offset[2]) if offset is not None and len(offset) >= 3 else None

    layers_node = sexpr.first(pad_node, "layers")
    layers = [_str(x) for x in (layers_node[1:] if layers_node else []) if _str(x) is not None]

    uuid_node = sexpr.first(pad_node, "uuid")
    uuid = _str(uuid_node[1]) if uuid_node and len(uuid_node) >= 2 else None

    def _scalar(tag: str) -> Optional[float]:
        node = sexpr.first(pad_node, tag)
        return _num(node[1]) if node is not None and len(node) >= 2 else None

    return Pad(
        number=number,
        pad_type=pad_type,
        shape=shape,
        position_mm=(px or 0.0, py or 0.0),
        rotation_deg=rot or 0.0,
        size_mm=(sw or 0.0, sh or 0.0),
        drill_mm=drill,
        layers=layers,
        uuid=uuid,
        solder_mask_margin_mm=_scalar("solder_mask_margin"),
        solder_paste_margin_mm=_scalar("solder_paste_margin"),
        solder_paste_margin_ratio=_scalar("solder_paste_margin_ratio"),
        roundrect_rratio=_scalar("roundrect_rratio") if shape == "roundrect" else None,
        shape_offset_mm=(ox or 0.0, oy or 0.0),
        drill_slot_mm=slot,
        rect_delta_mm=pad_rect_delta(pad_node),
        primitives=sexpr.first(pad_node, "primitives") if shape == "custom" else None,
        pad_options=sexpr.first(pad_node, "options") if shape == "custom" else None,
    )


def parse_kicad_mod(path: Path | str, *, text: str | None = None) -> Footprint:
    """Load a ``.kicad_mod`` file and return a :class:`Footprint`.

    ``text`` is the file's content when the caller already read it (and must
    not see a second version of it, SR-3056); ``path`` then only names it.

    Raises ``ValueError`` if the file isn't a footprint S-expression.
    """
    root = sexpr.load(path) if text is None else sexpr.loads(text)
    root_tag = sexpr.tag_of(root)
    # Modern KiCad emits "(footprint ...)" but the KicadModTree library still
    # produces the older "(module ...)" wrapper. Accept both — pad / fp_line
    # children are identical between the two formats.
    if root_tag not in ("footprint", "module"):
        raise ValueError(
            f"not a .kicad_mod (expected leading 'footprint' or 'module', "
            f"got {root_tag!r}): {path}"
        )

    # First token after "footprint" is the name (quoted string).
    name = _str(root[1]) if len(root) >= 2 else ""

    layer_node = sexpr.first(root, "layer")
    layer = _str(layer_node[1]) if layer_node and len(layer_node) >= 2 else "F.Cu"

    attr_node = sexpr.first(root, "attr")
    attr = _str(attr_node[1]) if attr_node and len(attr_node) >= 2 else None

    def _root_scalar(tag: str) -> Optional[float]:
        node = sexpr.first(root, tag)
        return _num(node[1]) if node is not None and len(node) >= 2 else None

    pads: list[Pad] = []
    raw_body: list = []
    for child in root[1:]:
        if not isinstance(child, list):
            continue
        tag = sexpr.tag_of(child)
        if tag == "pad":
            pads.append(_parse_pad(child))
        elif tag in {"version", "generator", "generator_version", "layer",
                     "tags", "attr", "property", "embedded_fonts",
                     "descr", "autoplace_cost90", "autoplace_cost180",
                     "solder_mask_margin", "solder_paste_margin",
                     "solder_paste_margin_ratio", "solder_paste_ratio",
                     "clearance", "zone_connect",
                     "thermal_width", "thermal_gap"}:
            # Metadata / non-geometry; ignore.
            pass
        else:
            raw_body.append(child)

    return Footprint(
        name=name or "",
        layer=layer,
        attr=attr,
        pads=pads,
        raw_body=raw_body,
        solder_mask_margin_mm=_root_scalar("solder_mask_margin"),
        solder_paste_margin_mm=_root_scalar("solder_paste_margin"),
        solder_paste_ratio=_root_scalar("solder_paste_ratio"),
    )


def to_groundtruth_pads(footprint: Footprint) -> list[dict]:
    """Convert a parsed ``Footprint`` to the ``pads[]`` shape in groundtruth.json.

    Maps the parser's dataclass layout to the JSON schema:
    * ``position_mm`` / ``size_mm`` as ``[x, y]`` / ``[w, h]`` lists
    * ``shape`` passed through (parser uses the same vocabulary as the schema)
    * ``drill_mm`` omitted for SMD pads (set only when present)
    * ``layers`` preserved verbatim

    Numeric fields are normalized via :func:`round` to 4 decimals so the
    serialized JSON stays stable across machines with slightly different
    floating-point rounding.
    """
    def r(v: float) -> float:
        return round(float(v), 4)

    out: list[dict] = []
    for p in footprint.pads:
        entry: dict = {
            "number": p.number,
            "position_mm": [r(p.position_mm[0]), r(p.position_mm[1])],
            "size_mm": [r(p.size_mm[0]), r(p.size_mm[1])],
            "shape": p.shape,
        }
        if p.drill_mm is not None:
            entry["drill_mm"] = r(p.drill_mm)
        if p.layers:
            entry["layers"] = list(p.layers)
        out.append(entry)
    return out
