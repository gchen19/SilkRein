"""#858 — is what each gerber DRAWS this board's?

``diff_gerbers_vs_pcb`` compared layer names, the outline size and the holes, so an
empty, cut-off, swapped or out-of-date copper or mask file passed. Here the board is
plotted again into a temporary folder and every fab layer is compared object by object:
flashes and draws exactly (aperture, position, polarity), filled regions by the area that
differs, and the net each pad carries. Dates, software names and comments are not compared.

* **Fill.** ``manifest.json`` says whether the package was plotted with the zones
  refilled; without it the fill stored in the board and the refilled one are both tried,
  and ``fill`` names the one that fits better.
* **Another KiCad version** (or number format) may draw one shape with other objects.
  Then the drawn areas are compared, which needs gerbonara; without it the layer is
  ``not_judged``.
* **No plot** (no ``kicad-cli``). The package still stands when its manifest has this
  board's SHA-256 and the hash of every file; otherwise the check is not a pass.
"""
from __future__ import annotations

import json
import math
import re
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.fab_artifact import sha256_file
from silkrein.core.zone_refill import AREA_TOL_MM2, AREA_TOL_REL

NAME = "layer_content"
CUT_SHORT = "the file is cut short: it has no M02 at its end"
FIX = "Export the package again from the current board."
#: never looked at here, whatever the package holds
STANDING = {"what": "gerber job file, drill maps, PDFs, 3D model",
            "why": "only gerber and drill files are compared with the board"}
#: rows and pads listed
_LIST_CAP = 6
_CELL_MM = 0.05
#: keeps pixel centres off the round millimetres that edges sit on
_PHASE_MM = 0.0137
_MAX_PIXELS = 2e7
#: a gerber coordinate is counted in 1e-6 mm
_UNIT = 1e-6

_COORD = re.compile(r"^(?:G0?([123]))?(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?"
                    r"(?:D0?([123]))?\*$")
_FORMAT = re.compile(r"^%FSLAX\d(\d)Y\d\d\*%$")
_NAMED = re.compile(r"-(?:(F|B|In\d+)_(Cu|Mask|Silkscreen|SilkS|Paste)|Edge_Cuts)\.[^.]+$",
                    re.IGNORECASE)
#: text that a second plot may draw differently: a date, a version, a font of the computer
_VARIES = re.compile(r"\$\{(?:CURRENT_DATE|VCS[A-Z]+|KICAD_VERSION)\}|\(face \"[^\"]*\"\)")


@dataclass
class Drawn:
    """What one gerber draws, in 1e-6 mm."""

    #: flashes and draws
    objects: Counter = field(default_factory=Counter)
    #: ``(dark, contour, has arcs)`` of the filled regions
    regions: Counter = field(default_factory=Counter)
    #: ``"U1,3"`` -> net
    pins: dict[str, str] = field(default_factory=dict)
    ended: bool = False
    #: number format, units and writing software: equal means one plotter
    dialect: tuple = ()

    @property
    def count(self) -> int:
        return self.objects.total() + self.regions.total()


def _apertures(lines: list[str]) -> dict[str, str]:
    """D-code -> what it draws; a macro's name is replaced by its body."""
    macros: dict[str, str] = {}
    out: dict[str, str] = {}
    name = None
    for line in lines:
        if line.startswith("%AM"):
            name = line[3:].split("*", 1)[0]
            macros[name] = line.partition("*")[2]
        elif name is not None:
            macros[name] += line
        elif line.startswith("%ADD") and (m := re.match(r"%ADD(\d+)([^,*]+)([^*]*)", line)):
            out[m[1]] = macros.get(m[2], m[2]) + m[3]
        if name is not None and line.endswith("%"):
            name = None
    return out


class _Plotter:
    """The state an RS-274X file is drawn with; :meth:`line` takes one line."""

    def __init__(self, lines: list[str], shift: tuple[int, int]):
        self.out = Drawn()
        self.apertures, self.shift = _apertures(lines), shift
        self.form, self.unit, self.scale = "", "MM", 1
        self.attrs: dict[str, str] = {}
        self.aperture, self.dark, self.mode, self.op = "", True, "1", "2"
        self.x = self.y = 0
        self.contour: list | None = None         # inside G36 … G37

    def line(self, line: str) -> None:
        if line != "*" and (m := _COORD.match(line)):
            self._move(m)
        elif m := re.fullmatch(r"(?:G54)?D(\d\d+)\*", line):
            self.aperture = self.apertures.get(m[1], f"D{m[1]}")
        elif line == "G36*":
            self.contour = []
        elif line == "G37*":
            self._close()
            self.contour = None
        elif line.startswith("%"):
            self._extended(line)

    def _extended(self, line: str) -> None:
        if line.startswith("%LP"):
            self.dark = line[3:4] != "C"
        elif line.startswith("%TO."):
            key, _, value = line[4:].rstrip("*%").partition(",")
            self.attrs[key] = value
        elif line.startswith("%TD"):
            key = line[3:].strip(".*%")
            self.attrs = {k: v for k, v in self.attrs.items() if key and k != key}
        elif m := _FORMAT.match(line):
            self.form, self.scale = line, 10 ** (6 - int(m[1]))
        elif line.startswith("%MO"):
            self.unit = line[3:5]
        elif re.match(r"%(?:L[MRS]|SR)", line):
            self.out.objects[("command", line, True)] += 1

    def _move(self, m: re.Match) -> None:
        self.mode = m[1] or self.mode
        self.op = m[6] or self.op
        x = int(m[2]) * self.scale + self.shift[0] if m[2] else self.x
        y = int(m[3]) * self.scale + self.shift[1] if m[3] else self.y
        bend = ((int(m[4] or 0) * self.scale, int(m[5] or 0) * self.scale)
                if self.mode != "1" else (0, 0))
        if m[2] or m[3] or m[6]:
            self._operate(x, y, bend)
        self.x, self.y = x, y

    def _operate(self, x: int, y: int, bend: tuple[int, int]) -> None:
        if self.contour is not None:
            if self.op == "2":
                self._close()
                self.contour = []
            self.contour.append((x, y, self.mode if self.op == "1" else "1", *bend))
        elif self.op == "1":
            self.out.objects[("draw", self.aperture, self.dark, self.mode, self.x, self.y,
                              x, y, *bend)] += 1
        elif self.op == "3":
            self.out.objects[("flash", self.aperture, self.dark, x, y)] += 1
            self._pin()

    def _close(self) -> None:
        if self.contour and len(self.contour) > 2:
            arcs = any(p[2] != "1" for p in self.contour)
            self.out.regions[(self.dark, tuple(self.contour), arcs)] += 1
            self._pin()

    def _pin(self) -> None:
        if "P" in self.attrs and "N" in self.attrs:
            self.out.pins[",".join(self.attrs["P"].split(",")[:2])] = self.attrs["N"]


def read_drawn(path: Path, shift: tuple[int, int] = (0, 0)) -> Drawn:
    """Parse one RS-274X file; ``shift`` is added to every coordinate."""
    lines = [x.strip() for x in path.read_text(errors="replace").splitlines()]
    plotter = _Plotter(lines, shift)
    for line in lines:
        plotter.line(line)
    software = re.search(r"%TF\.GenerationSoftware,([^*]*)", "\n".join(lines[:40]))
    writer = software[1] if software else None
    version = re.search(r"\d+\.\d+\.\d+", writer or "")      # not the package's build suffix
    out = plotter.out
    out.ended = any(x in ("M02*", "M00*") for x in lines[-5:])
    out.dialect = (plotter.form, plotter.unit,
                   f"{writer.split(',')[0]} {version[0]}" if version else writer)
    return out


# --- one layer --------------------------------------------------------------------

def _raster_over(points: list[tuple[float, float]]):
    from silkrein.core.copper_raster import Raster
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, y0 = min(xs) - _PHASE_MM, min(ys) - _PHASE_MM
    w, h = max(xs) - x0 + _CELL_MM, max(ys) - y0 + _CELL_MM
    return Raster(x0, y0, w, h, max(_CELL_MM, math.sqrt(w * h / _MAX_PIXELS)))


def _tolerance(mm2: float) -> float:
    """KiCad's filler does not repeat to the last bit (SR-873)."""
    return max(AREA_TOL_MM2, AREA_TOL_REL * mm2)


def _regions_differ_mm2(file: Drawn, board: Drawn) -> float:
    """Area covered by one side's filled regions and not by the other's; 0.0 within
    what a second fill of the same board moves. Regions both have are left out."""
    only = [list((a - b).elements()) for a, b in ((file.regions, board.regions),
                                                  (board.regions, file.regions))]
    if not any(only):
        return 0.0
    every = [(p[0] * _UNIT, p[1] * _UNIT) for side in only for r in side for p in r[1]]
    raster = _raster_over(every)
    masks = []
    for side in only:
        mask = raster.new()
        for _dark, contour, _arcs in side:
            raster.polygon(mask, [(p[0] * _UNIT, p[1] * _UNIT) for p in contour])
        masks.append(mask)
    moved = float((masks[0] ^ masks[1]).sum()) * raster.pixel_area
    # an arc is read as its chord, and polarity not at all: there only equal is equal
    exact = any(arcs or not dark for side in only for dark, _c, arcs in side)
    whole = float(masks[1].sum()) * raster.pixel_area
    return max(moved, AREA_TOL_MM2) if exact or moved > _tolerance(whole) else 0.0


def _areas_differ(file: Path, board: Path, shift: tuple[int, int]) -> dict | None:
    """``{file_mm2, board_mm2, differs_mm2}`` of everything two gerbers draw;
    ``None`` when they cannot be drawn (no gerbonara, a file it cannot read)."""
    from silkrein.fab.copper_balance import GerberPrimitiveError, _gerber_layer_mask
    try:
        from silkrein.core.gerber_text import open_gerber
        boxes = [open_gerber(p).bounding_box(unit="mm", default=None) for p in (file, board)]
        sx, sy = shift[0] * _UNIT, shift[1] * _UNIT
        moved = [None if b is None else [(x + dx, -(y + dy)) for x, y in b]
                 for b, (dx, dy) in zip(boxes, ((sx, sy), (0.0, 0.0)), strict=True)]
        points = [p for b in moved if b for p in b]
        if not points:
            return {"file_mm2": 0.0, "board_mm2": 0.0, "differs_mm2": 0.0}
        raster = _raster_over(points)
        there = _raster_over(points)
        there.x0, there.y0 = there.x0 - sx, there.y0 + sy
        a, b = _gerber_layer_mask(file, there), _gerber_layer_mask(board, raster)
    except (ImportError, OSError, SyntaxError, ValueError, GerberPrimitiveError):
        return None
    cell = raster.pixel_area
    return {"file_mm2": round(float(a.sum()) * cell, 2),
            "board_mm2": round(float(b.sum()) * cell, 2),
            "differs_mm2": round(float((a ^ b).sum()) * cell, 2)}


def _net_row(file: Drawn, board: Drawn) -> dict | None:
    """The pads that carry another net in the file, when both name nets."""
    bad = [{"pad": p.replace(",", "."), "file": file.pins[p], "board": board.pins[p]}
           for p in sorted(file.pins.keys() & board.pins.keys())
           if file.pins[p] != board.pins[p]]
    if not bad:
        return None
    shown = "; ".join(f"{b['pad']} is on {b['file']} in the file and {b['board']} on the board"
                      for b in bad[:2])
    return {"problem": f"{len(bad)} pad(s) carry another net: {shown}",
            "pads": bad[:_LIST_CAP], "pads_count": len(bad)}


def _same_silk(file: Drawn, board: Drawn) -> bool:
    """Silkscreen plotted with the solder-mask openings cut out has the board's own
    objects and clear ones besides."""
    if board.objects - file.objects or board.regions - file.regions:
        return False
    return not any(k[2] for k in file.objects - board.objects) and not any(
        k[0] for k in file.regions - board.regions)


def _drawn_apart(path: Path, plotted: Path, shift: tuple[int, int], file: Drawn,
                 board: Drawn) -> dict:
    """What differs in what is drawn: ``{}``, a ``problem`` or ``not_judged``."""
    new, gone = file.objects - board.objects, board.objects - file.objects
    apart = bool(new or gone)
    moved = 0.0 if apart else _regions_differ_mm2(file, board)
    if not apart and not moved:
        return {}
    if file.dialect == board.dialect:
        return {"problem": f"the file lacks {gone.total()} of the board's {board.count} "
                           f"object(s) and has {new.total()} that are not on the board"
                } if apart else {"problem": f"the filled areas differ by {moved:.2f} mm2",
                                 "differs_mm2": round(moved, 2)}
    areas = _areas_differ(path, plotted, shift)
    if areas is None:
        return {"not_judged": "plotted by another KiCad version or with another number format, "
                              "and the drawn areas could not be compared (gerbonara: "
                              "pip install gerbonara)"}
    if areas["differs_mm2"] <= _tolerance(areas["board_mm2"]):
        return {}
    return {"problem": f"{areas['differs_mm2']} mm2 differ ({areas['file_mm2']} mm2 in the "
                       f"file, {areas['board_mm2']} mm2 on the board)", **areas}


def compare_layer(layer: str, path: Path, plotted: Path, shift: tuple[int, int]) -> dict:
    """``{}`` when ``path`` draws what ``plotted`` does, ``{"problem": …, …}`` when it
    does not, ``{"not_judged": why}`` when that cannot be told."""
    file, board = read_drawn(path, shift), read_drawn(plotted)
    if not file.ended:
        row = {"problem": CUT_SHORT}
    elif not file.count and board.count:
        row = {"problem": f"the file draws nothing; the board has {board.count} object(s) "
                          "on this layer"}
    elif layer.endswith(".SilkS") and _same_silk(file, board):
        row = {}
    else:
        row = (_drawn_apart(path, plotted, shift, file, board)
               or _net_row(file, board) or {})
    if "problem" in row:
        row["objects"] = {"file": file.count, "board": board.count}
    return row


# --- the package ------------------------------------------------------------------

def gerber_files(directory: Path) -> tuple[list[tuple[str, Path]], list[dict]]:
    """``([(layer, file)], others)``: the gerbers of the fab layers by their own
    ``FileFunction``, and the files that are something else."""
    from silkrein.fab import gerber_inspect as gi
    layers, others = [], []
    for path in gi._gather_fab_files(directory):
        if gi._is_excellon(path):
            continue
        head = path.read_text(errors="replace")[:16384]
        got = gi._classify_gerber_text(path.name, head)
        if got is not None:
            layers.append((gi._kicad_layer_name(*got), path))
        elif "Drillmap" not in head:
            others.append({"what": path.name, "why": "not a layer the board is made from"})
    return layers, others


def _name_says(path: Path) -> str | None:
    """The layer a file NAME stands for: KiCad's own names, else Protel's extensions.
    Not ``.g1`` / ``.g2``, which vendors number differently."""
    from silkrein.fab import gerber_inspect as gi
    if m := _NAMED.search(path.name):
        use = "SilkS" if (m[2] or "").lower().startswith("silk") else (m[2] or "").capitalize()
        return f"{m[1]}.{use}" if m[1] else "Edge.Cuts"
    got = gi._EXT_CLASSIFY.get(path.suffix.lower())
    return gi._kicad_layer_name(*got) if got else None


def _manifest_of(directory: Path, manifest: Path | None) -> tuple[Path | None, dict]:
    for path in (manifest, directory / "manifest.json", directory.parent / "manifest.json"):
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text())
            except ValueError:
                continue
            if isinstance(data, dict) and "files" in data:
                return path, data
    return None, {}


def _vouched(path: Path | None, data: dict, pcb: Path) -> bool:
    """The manifest names this very board file and every gerber still has its hash."""
    from silkrein.fab.gerber_inspect import _manifest_check
    return (path is not None
            and (data.get("source") or {}).get("pcb_sha256") == sha256_file(pcb)
            and _manifest_check(path, [])["ok"])


def _compare_all(files, plot_dir: Path, shift, text: str) -> dict:
    """Every gerber against the plot in ``plot_dir``: ``{compared, differs, gaps}``."""
    plotted = dict(gerber_files(plot_dir)[0])
    out: dict = {"compared": [], "differs": [], "gaps": []}
    for layer, path in files:
        if layer not in plotted:
            if n := read_drawn(path).count:
                out["differs"].append({"layer": layer, "file": path.name, "problem": (
                    f"the file draws {n} object(s) and the board plots no {layer}")})
            continue
        row = compare_layer(layer, path, plotted[layer], shift)
        varies = _VARIES.search(text) if layer.endswith(".SilkS") else None
        if row.get("objects", {}).get("file") and varies and row.get("problem") != CUT_SHORT:
            row = {"not_judged": f"the plot differs, and the board's text has {varies[0]}, "
                                 "which another day or computer draws differently"}
        if "not_judged" in row:
            out["gaps"].append({"what": layer, "why": row["not_judged"]})
            continue
        out["compared"].append(layer)
        if row:
            out["differs"].append({"layer": layer, "file": path.name, **row})
    have = {layer for layer, _ in files}
    for layer in sorted(plotted.keys() - have):
        if n := read_drawn(plotted[layer]).count:
            out["differs"].append({"layer": layer, "file": None, "problem": (
                f"no gerber in the package; the board has {n} object(s) on this layer")})
    return out


def _against_plots(pcb: Path, files, refill: bool | None, shift) -> dict:
    """:func:`_compare_all` against the board plotted as the package was. ``refill``
    ``None``: not recorded, so as stored (when the board has a fill), then refilled."""
    from silkrein.core.cli import KiCadCli
    try:
        cli = KiCadCli()
    except FileNotFoundError as exc:
        return {"reason": f"the board could not be plotted again: {exc}"}
    text = pcb.read_text(errors="replace")
    best: dict = {}
    fills = [False, True] if "(filled_polygon" in text else [True]
    for fill in ([refill] if refill is not None else fills):
        with tempfile.TemporaryDirectory(prefix="gerber_content_") as tmp:
            res = cli.export_gerbers(pcb, Path(tmp), check_zones=fill)
            if not res.ok:
                return {"reason": "the board could not be plotted again: "
                                  f"{(res.stderr or res.stdout or '').strip()[-300:]}"}
            got = {"fill": "refilled" if fill else "stored",
                   **_compare_all(files, Path(tmp), shift, text)}
        if not best or len(got["differs"]) < len(best["differs"]):
            best = got
        if not best["differs"]:
            break
    return best


def _bare_faults(files) -> list[dict]:
    """What a file shows by itself, for when there is nothing to compare it with."""
    return [{"layer": layer, "file": path.name,
             "problem": CUT_SHORT}
            for layer, path in files if not read_drawn(path).ended]


def content_check(directory: Path, pcb: Path, *, manifest: Path | None = None,
                  shift_mm: tuple[float, float] = (0.0, 0.0)) -> tuple[dict, list[dict]]:
    """The ``layer_content`` check and the list of what was not compared.

    ``shift_mm``: where the package's origin is in the gerbers' own frame (Y up), for a
    package plotted from the drill/place origin."""
    files, others = gerber_files(directory)
    where, data = _manifest_of(directory, manifest)
    refill = (data.get("zone_refill") or {}).get("refill_zones")
    shift = tuple(round(v / _UNIT) for v in shift_mm)
    got = _against_plots(pcb, files, refill, shift)
    gaps = got.get("gaps", [])
    detail: dict = {}
    if recorded := (data.get("source") or {}).get("pcb_sha256"):
        detail["board_changed_since_export"] = recorded != sha256_file(pcb)
    if "reason" in got:
        differs = _bare_faults(files)
        checked = _vouched(where, data, pcb)
        detail["compared_by"] = "manifest hashes" if checked else None
        detail["reason"] = got["reason"]
        if not checked:
            gaps = [{"what": "what the gerbers draw", "why": got["reason"]}]
    else:
        differs, checked = got["differs"], bool(got["compared"])
        detail.update(compared_by="plotting the board again", fill=got["fill"],
                      compared=sorted(set(got["compared"])))
    for _layer, path in files:
        said = _name_says(path)
        if said and said != _layer:
            differs.append({"layer": said, "file": path.name, "problem": (
                f"the file is named for {said} and holds {_layer}")})
    if differs:
        detail.update(differs=differs, fix=FIX)
    if (directory / "panel").is_dir():
        gaps = [*gaps, {"what": "panel/", "why": "the panel's own gerbers are not compared"}]
    if gaps:
        detail["not_compared"] = gaps
    # a layer nobody could judge is no pass. The panel is another board, and a printed
    # date never repeats: those are only named
    judged = checked and all(g["what"] == "panel/" or g["what"].endswith(".SilkS")
                             for g in gaps)
    check = {"name": NAME, "ok": judged and not differs, "detail": detail}
    if not judged:
        detail["checked"] = False
    return check, [*gaps, *others, STANDING]


__all__ = ["FIX", "NAME", "Drawn", "compare_layer", "content_check", "gerber_files",
           "read_drawn"]
