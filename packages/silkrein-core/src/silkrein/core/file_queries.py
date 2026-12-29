"""The board queries answered from a ``.kicad_pcb``, with no KiCad and no ``kipy`` (#873).

:mod:`silkrein.core.queries` calls these when it is given a ``pcb_path``. An entry has the
keys, units and layer names the live board's has; :mod:`silkrein.core.query_answers`
makes the answer of it in both modes. ``tests/test_file_queries_873.py`` compares them
with answers recorded from KiCad 10.0.9 with the same files open.

Where the file says more or less than the API:

* a dielectric row of the stackup carries its name in the file and its material, and the
  thickness of all its sublayers. The API names it ``undefined`` and gives the first
  sublayer's thickness;
* a board saved without a stackup has none here (``stackup_note`` says so). The API
  makes up KiCad's default one;
* ``describe_net`` lists a net's unfilled zones too. The API leaves them out.

``LIMITATIONS.md`` has the rest.
"""
from __future__ import annotations

import functools
import shutil
import tempfile
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from . import query_answers as answers
from . import region_geometry, sexpr
from .analysis.pdn_parse import _declared_nets, _net_name_of
from .arc_geometry import arc_circle
from .board_layers import LAYER_IDS, UNDEFINED_ID, api_name, in_kicads_order
from .cli import KiCadCli
from .copper_geometry import _expand_copper, _layers_of, _pts
from .drc import DRC_COULD_NOT_RUN, DesignRulesError
from .footprint_box import footprint_box, shape_points
from .kicad_files import KiCadFileError, load_board
from .net_copper import copper_pieces
from .pad_rect import file_pad_rect, parse_at
from .query_answers import FILE, FootprintFilter
from .run_report import no_report_reason, read_report

#: The format of KiCad 6.0. An older board writes its footprints, arcs and layer names in
#: another way, and read as a new one it would look empty.
_OLDEST_FORMAT = 20211014
_CHORD_MM = 0.002
_COPPER_KINDS = frozenset({"signal", "power", "mixed", "jumper"})
#: What ``kipy`` calls a copper drawing that is on a net, for ``other`` of ``describe_net``.
_DRAWING_TYPES = {"gr_line": "BoardSegment", "gr_arc": "BoardArc", "gr_circle": "BoardCircle",
                  "gr_rect": "BoardRectangle", "gr_poly": "BoardPolygon",
                  "gr_curve": "BoardBezier"}
#: suffix of a stackup layer's name -> (type id, type name) of the live answer
_STACKUP_TYPES = {"Cu": (1, "copper"), "SilkS": (3, "silkscreen"), "Mask": (4, "mask"),
                  "Paste": (5, "paste")}


def _nm(mm: Any) -> int:
    return round(float(mm) * 1e6)


def _mm(mm: Any) -> float:
    """Whole nanometres, as KiCad stores a length."""
    return _nm(mm) / 1e6


def _signed(angle: float) -> float:
    """An angle in (-180, 180], as the API gives it."""
    turned = angle % 360.0
    return turned - 360.0 if turned > 180.0 else turned


#: How many numbers a node of this tag starts with. The parsers this module shares read a
#: missing or misspelt one as 0, which here would be an answer.
_NUMBERS = {"at": 2, "xy": 2, "start": 2, "mid": 2, "end": 2, "center": 2, "width": 1, "size": 1,
            "offset": 2, "rect_delta": 2, "roundrect_rratio": 1}
#: What KiCad always writes in a node of this tag, for the same reason. ``arc`` has no width
#: here: a zone's outline holds arcs too.
_PARTS = {"footprint": ("layer", "at"), "pad": ("at", "size"), "via": ("at", "size"),
          "segment": ("start", "end", "width"), "arc": ("start", "mid", "end"),
          "polygon": ("pts",), "filled_polygon": ("pts",),
          **{f"{owner}_{shape}": parts for owner in ("gr", "fp") for shape, parts in (
              ("line", ("start", "end")), ("rect", ("start", "end")),
              ("arc", ("start", "mid", "end")), ("circle", ("center", "end")),
              ("poly", ("pts",)), ("curve", ("pts",)))}}


def _check_numbers(root: list) -> None:
    """Raise ``ValueError`` on a position or a size in ``root`` that is missing or not in
    numbers."""
    todo = [root]
    while todo:
        node = todo.pop()
        if sexpr.tag_of(node) in ("generated", "model"):     # not read, and written another way
            continue
        for part in _PARTS.get(sexpr.tag_of(node), ()):
            _wanted(node, part)
        if sexpr.tag_of(node) == "pad" and len(_wanted(node, "size")) < 3:
            msg = f"the pad {_id(node)} has a (size …) of one number, and needs two"
            raise ValueError(msg)
        need = _NUMBERS.get(sexpr.tag_of(node), 0)
        if need and (len(node) <= need
                     or not all(isinstance(v, (int, float)) for v in node[1:need + 1])):
            msg = f"({' '.join(str(sexpr._sym(v) or v) for v in node[:4])}) is not in numbers"
            raise ValueError(msg)
        todo.extend(c for c in node if isinstance(c, list))


def _wanted(node: list, tag: str) -> list:
    found = sexpr.first(node, tag)
    if found is None:
        msg = f"the {sexpr.tag_of(node)} {_id(node)} has no ({tag} …)"
        raise ValueError(msg)
    return found


def _point(node: list, tag: str) -> list[float]:
    _tag, x, y, *_rest = _wanted(node, tag)
    return [_mm(x), _mm(y)]


def _id(node: list) -> str | None:
    found = sexpr.value_of(node, "uuid") or sexpr.value_of(node, "tstamp")
    return None if found is None else str(sexpr._sym(found) or found)


class _BoardFile:
    """A parsed ``.kicad_pcb`` and its items as the entries of the live answers."""

    def __init__(self, path: Path, root: list | None = None):
        self.path = path
        self.root = load_board(path) if root is None else root
        version = sexpr.value_of(self.root, "version")
        if isinstance(version, int) and version < _OLDEST_FORMAT:
            msg = (f"{path.name} was saved by a KiCad older than 6.0 (format {version}): "
                   "open it in a current KiCad, save it, and pass the saved file")
            raise ValueError(msg)
        _check_numbers(self.root)
        self.names: dict[str, str] = {}          # F.SilkS -> the name the user sees
        self.copper: list[str] = []
        for row in (sexpr.first(self.root, "layers") or [])[1:]:
            name = str(row[1])
            self.names[name] = str(row[3]) if len(row) > 3 and isinstance(row[3], str) else name
            if sexpr._sym(row[2]) in _COPPER_KINDS:
                self.copper.append(name)
        self.copper.sort(key=lambda name: LAYER_IDS.get(api_name(name), 0))
        self._declared = _declared_nets(self.root)

    def items(self, *tags: str) -> Iterator[list]:
        """The board's own items: a footprint's zones and drawings are the footprint's."""
        return (c for c in self.root if isinstance(c, list) and sexpr.tag_of(c) in tags)

    def net_of(self, node: list) -> str:
        name = _net_name_of(node, self._declared)
        raw = sexpr.value_of(node, "net")
        # An id the board declares nowhere still tells two nets apart.
        return f"<id {raw}>" if not name and isinstance(raw, int) and raw else name

    def on_copper(self, node: list) -> bool:
        return bool(_expand_copper(_layers_of(node), self.copper))

    def zone_layers(self, zone: list) -> list[str]:
        """Copper or not, those this board has, ``*.Cu`` and ``F&B.Cu`` written out."""
        named: set[str] = set()
        for name in _layers_of(zone):
            if name.startswith("*."):
                named.update(n for n in self.names if n.endswith(name[1:]))
            else:
                named.update(("F" + name[3:], "B" + name[3:]) if name.startswith("F&B.") else [name])
        return in_kicads_order(api_name(n) for n in named if n in self.names)

    def zone_net(self, zone: list) -> str:
        """KiCad keeps no net on a zone that has no copper layer."""
        return self.net_of(zone) if self.on_copper(zone) else ""

    def nets(self) -> set[str]:
        """Every net by name, ``""`` (no net) among them as in KiCad."""
        found = {"", *self._declared.values()}
        found.update(self.net_of(n) for n in self.items("segment", "arc", "via", "zone",
                                                        *_DRAWING_TYPES))
        found.update(self.net_of(p) for fp in self.items("footprint") for p in _pads(fp))
        return found

    def tracks(self) -> Iterator[dict]:
        for node in self.items("segment", "arc"):
            layer = api_name(_layers_of(node)[0])
            entry = {
                "id": _id(node), "net": self.net_of(node),
                "layer": layer, "layer_id": LAYER_IDS.get(layer),
                "start_mm": _point(node, "start"), "end_mm": _point(node, "end"),
                "width_nm": _nm(_wanted(node, "width")[1]),
                "width_mm": _mm(_wanted(node, "width")[1]),
                "kind": "segment",
            }
            if sexpr.tag_of(node) == "arc":
                mid = _point(node, "mid")
                # Three points on one line are a straight track to KiCad too.
                if arc_circle(tuple(entry["start_mm"]), tuple(mid), tuple(entry["end_mm"])):
                    entry |= {"kind": "arc", "mid_mm": mid}
            yield entry

    def vias(self) -> Iterator[dict]:
        for node in self.items("via"):
            span = _layers_of(node) or ["F.Cu", "B.Cu"]
            drill = sexpr.value_of(node, "drill")     # KiCad leaves out one it has no size for
            yield {
                "id": _id(node), "net": self.net_of(node),
                "position_mm": _point(node, "at"),
                "diameter_nm": _nm(_wanted(node, "size")[1]),
                "drill_diameter_nm": None if drill is None else _nm(drill),
                "layer_from": api_name(span[0]), "layer_to": api_name(span[-1]),
            }

    def footprints(self) -> Iterator[tuple[list, dict]]:
        """``(node, entry)``; the entry has no ``bbox_mm`` yet."""
        for node in self.items("footprint"):
            x, y, angle = parse_at(node)
            layer = api_name(str(sexpr.value_of(node, "layer")))
            yield node, {
                "reference": _text_of(node, "Reference"), "value": _text_of(node, "Value"),
                "layer": layer, "layer_id": LAYER_IDS.get(layer),
                "x_nm": _nm(x), "y_nm": _nm(y), "x_mm": _mm(x), "y_mm": _mm(y),
                "rotation_deg": _signed(angle),
            }


def _pads(footprint: list) -> list[list]:
    return [c for c in footprint if isinstance(c, list) and sexpr.tag_of(c) == "pad"]


def _text_of(footprint: list, field: str) -> str:
    """A footprint's ``Reference`` / ``Value``: a property since KiCad 8, a text before."""
    for node in footprint:
        tag = sexpr.tag_of(node)
        if tag in ("property", "fp_text") and len(node) > 2:
            name = str(sexpr._sym(node[1]) or node[1])
            if name == (field if tag == "property" else field.lower()):
                return str(sexpr._sym(node[2]) or node[2])
    return ""


def _with_box(node: list, entry: dict) -> dict:
    x0, y0, x1, y1 = (_mm(v) for v in footprint_box(node))
    return {**entry, "bbox_mm": {"x": x0, "y": y0, "w": _mm(x1 - x0), "h": _mm(y1 - y0)}}


def _reads_board(query: Callable[..., dict]) -> Callable[..., dict]:
    """``query(board, …)`` called with a path; a file that cannot be read is refused."""
    @functools.wraps(query)
    def run(pcb_path: Path | str, *args: Any, **kwargs: Any) -> dict:
        path = Path(pcb_path)
        try:
            return query(_BoardFile(path), *args, **kwargs)
        except FileNotFoundError:
            return answers.refused(FILE, f"no such file: {path}")
        except KiCadFileError as exc:
            return answers.refused(FILE, str(exc), **exc.fields())
        except (OSError, ValueError, TypeError, IndexError) as exc:
            return answers.refused(FILE, f"{path.name} cannot be read as a board: {exc}")

    return run


@_reads_board
def find_footprints(board: _BoardFile, wanted: FootprintFilter) -> dict:
    if wanted.on_net is not None and wanted.on_net not in board.nets():
        return answers.no_such_net(FILE, wanted.on_net)
    found = []
    for node, entry in board.footprints():
        if not wanted.takes(entry["reference"], entry["value"], entry["layer_id"]):
            continue
        if wanted.on_net is not None and wanted.on_net not in map(board.net_of, _pads(node)):
            continue
        boxed = _with_box(node, entry)
        if wanted.reaches(boxed["bbox_mm"]):
            found.append(boxed)
    return answers.footprints_answer(FILE, found)


@_reads_board
def describe_net(board: _BoardFile, net_name: str) -> dict:
    if net_name not in board.nets():
        return answers.no_such_net(FILE, net_name)
    pads = []
    for node, entry in board.footprints():
        for pad in _pads(node):
            if board.net_of(pad) == net_name:
                at = file_pad_rect(parse_at(node), parse_at(pad), (0.0, 0.0))
                pads.append({"id": _id(pad), "footprint_ref": entry["reference"],
                             "pad_number": str(pad[1]),
                             "position_mm": [_mm(at.cx), _mm(at.cy)]})
    drawings = Counter(_DRAWING_TYPES[sexpr.tag_of(n)] for n in board.items(*_DRAWING_TYPES)
                       if board.on_copper(n) and board.net_of(n) == net_name)
    return answers.net_answer(
        FILE, net_name, pads=pads,
        tracks=[t for t in board.tracks() if t["net"] == net_name],
        vias=[v for v in board.vias() if v["net"] == net_name],
        zones=[{"id": _id(z), "layers": board.zone_layers(z),
                "name": str(sexpr.value_of(z, "name", ""))}
               for z in board.items("zone") if board.zone_net(z) == net_name],
        other=dict(drawings), copper_pieces=copper_pieces(board, net_name))


def pieces_in_text(text: str, net_name: str) -> dict:
    """The ``copper_pieces`` of a net of the board KiCad has open, from the text it gives of
    it: the same function as for a file, on the same tree."""
    return copper_pieces(_BoardFile(Path("the open board"), sexpr.loads(text)), net_name)


def _region_zone(board: _BoardFile, zone: list, rect: region_geometry.Rect) -> dict | None:
    # The first (polygon …) is the boundary and any other a hole in it.
    outline = [_pts(n, _CHORD_MM) for n in zone if sexpr.tag_of(n) == "polygon"]
    fills: dict[str, list[answers.Rings]] = {}
    for node in zone:
        if sexpr.tag_of(node) == "filled_polygon":
            fills.setdefault(api_name(_layers_of(node)[0]), []).append([_pts(node, _CHORD_MM)])
    rule_area = sexpr.first(zone, "keepout") is not None
    fills = {layer: fills[layer] for layer in in_kicads_order(fills)}
    return answers.zone_in_region({
        "id": _id(zone), "name": str(sexpr.value_of(zone, "name", "")),
        "net": None if rule_area else board.zone_net(zone),
        "layers": board.zone_layers(zone), "rule_area": rule_area}, outline, fills, rect)


@_reads_board
def describe_region(board: _BoardFile, rect: region_geometry.Rect) -> dict:
    boxed = (_with_box(node, entry) for node, entry in board.footprints())
    return answers.region_answer(
        FILE, rect,
        footprints=[fp for fp in boxed if answers.box_overlaps(fp["bbox_mm"], rect)],
        tracks=[t for e in board.tracks() if (t := answers.track_in_region(e, rect))],
        vias=[v for e in board.vias() if (v := answers.via_in_region(e, rect))],
        zones=[z for n in board.items("zone") if (z := _region_zone(board, n, rect))])


def _stackup_row(board: _BoardFile, node: list) -> dict:
    name = str(node[1])
    kind, kind_name = _STACKUP_TYPES.get(name.rpartition(".")[2], (0, "unknown"))
    if name.startswith("dielectric"):
        kind, kind_name = 2, "dielectric"
    # A dielectric's sublayers repeat (thickness …) and (material …) in the same row.
    parts = [c for c in node[2:] if sexpr.tag_of(c) in ("thickness", "material")]
    materials = dict.fromkeys(str(c[1]) for c in parts if sexpr.tag_of(c) == "material")
    shown = board.names.get(name, name)
    row = {"type": kind, "type_name": kind_name, "layer_name": shown,
           "layer_id": LAYER_IDS.get(api_name(name), UNDEFINED_ID),
           "enabled": name in board.names,
           "thickness": sum(_nm(c[1]) for c in parts if sexpr.tag_of(c) == "thickness")}
    if materials or kind_name == "copper":
        row["material_name"] = " + ".join(materials) or "copper"
    if name in board.names:
        row["user_name"] = shown
    return row


def _outline_box(board: _BoardFile) -> dict | None:
    points = [p for node in board.items(*_DRAWING_TYPES) if "Edge.Cuts" in _layers_of(node)
              for p in shape_points(node)]
    if not points:
        return None
    xs, ys = zip(*points, strict=True)
    return {"x_mm": _mm(min(xs)), "y_mm": _mm(min(ys)),
            "w_mm": _mm(max(xs) - min(xs)), "h_mm": _mm(max(ys) - min(ys))}


def _drc(pcb: Path) -> dict:
    """``drc_summary`` of a copy of the board under its own project's rules: nothing is
    written beside the user's file."""
    refill = b"(filled_polygon" in pcb.read_bytes()
    try:
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_summary_") as td:
            copy = Path(shutil.copy2(pcb, td))
            res = KiCadCli().drc(copy, report_path=Path(td) / "summary.drc.json",
                                 schematic_parity=False, rules_from=pcb, refill_zones=refill)
    except DRC_COULD_NOT_RUN as exc:
        fields = {"error": exc.code, "fix": exc.fix} if isinstance(exc, DesignRulesError) else {}
        return {**answers.drc_answer(None, str(exc), refilled=False), **fields}
    report, lost = read_report(res), no_report_reason(res)
    return answers.drc_answer(report, lost, refilled=refill and report is not None)


@_reads_board
def board_summary(board: _BoardFile, *, run_drc: bool) -> dict:
    footprints = list(board.items("footprint"))
    setup = sexpr.first(board.root, "setup")
    stackup = sexpr.first(setup, "stackup") if setup else None
    result: dict[str, Any] = {
        "ok": True,
        "source": FILE,
        "copper_layer_count": len(board.copper),
        "copper_layers": [{"id": LAYER_IDS.get(api_name(n)), "name": board.names[n]}
                          for n in board.copper],
        "outline_mm": _outline_box(board),
        "stackup": [_stackup_row(board, n) for n in stackup or [] if sexpr.tag_of(n) == "layer"],
        "counts": {
            "footprints": len(footprints),
            "tracks": sum(1 for _ in board.items("segment", "arc")),
            "vias": sum(1 for _ in board.items("via")),
            "zones": sum(1 for _ in board.items("zone")),
            "nets": len(board.nets()),
            "pads": sum(len(_pads(fp)) for fp in footprints),
        },
    }
    if not result["stackup"]:
        result["stackup_note"] = ("the file holds no stackup: KiCad shows its default one for "
                                  "such a board, which says nothing about the board to be made")
    if run_drc:
        result["drc_summary"] = _drc(board.path)
    return result
