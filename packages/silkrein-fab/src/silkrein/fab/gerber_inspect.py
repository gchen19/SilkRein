"""Gerber/Excellon **inspection** — the read side of the fab pipeline.

``manufacturing.export_fab_package`` writes a fab bundle (gerbers + drill +
P&P + BOM + ``manifest.json``); this module reads one back:

* :func:`inspect_gerbers` — parse an exported gerber folder (RS-274X layers +
  Excellon drill) into a structured summary an agent can reason about: copper
  layer count, board-outline bbox, per-layer aperture list + object counts +
  approximate copper area, and a drill hit/size histogram.
* :func:`render_gerbers` — rasterize per-layer + composite PNGs into
  ``renders/gerber/<date>/<label>/`` beside the fab package, mirroring
  ``scripts/review_board.py`` for fab output.
* :func:`diff_gerbers_vs_pcb` — sanity-diff the exported copper against the
  routed ``.kicad_pcb`` (layer set, board outline, drill count) plus an optional
  ``manifest.json`` SHA-256 cross-check, so a bundle can be verified before it
  ships.

Parsing uses **gerbonara** (pure-Python RS-274X + Excellon), pulled in via the
optional ``gerber`` extra and imported lazily so the rest of the server runs
without it. Rendering additionally needs ``matplotlib`` (the ``dev`` extra);
``inspect_gerbers`` itself needs neither matplotlib nor a board file.

When gerbonara is **not** installed, :func:`inspect_gerbers` and
:func:`diff_gerbers_vs_pcb` degrade gracefully instead of raising (SR-317): a
stdlib text parse of the RS-274X ``%TF.FileFunction`` headers + Excellon drill
bodies still yields the layer set, board-outline extent (coordinate scan of the
profile layer), and drill histogram — enough for the layer-set / outline /
drill-count / manifest-SHA checks. The result carries ``degraded: true`` plus a
warning listing what was skipped (aperture list, object counts, copper-area
deep-parse). Only :func:`render_gerbers` hard-requires gerbonara.
"""

from __future__ import annotations

import math
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkrein.core.gerber_text import drop_undefined_attribute_deletes
from silkrein.core.unrun_check import mark

#: What gerbonara raises for data it cannot make sense of (SR-3371). Anything
#: else from walking a loaded layer is a defect in the inspection.
_GERBER_DATA_ERRORS: tuple[type[BaseException], ...] = (ValueError, OSError)

# --------------------------------------------------------------------------- #
# Optional-dependency plumbing
# --------------------------------------------------------------------------- #

_GERBONARA_HINT = (
    "gerber inspection needs the 'gerber' extra — install with "
    "`pip install gerbonara`."
)
_RENDER_HINT = (
    "render_gerbers needs the 'gerber' extra (gerbonara) — rendering has no "
    "degraded fallback (inspect_gerbers / diff_gerbers_vs_pcb do). Install "
    "with `pip install gerbonara`; PNG output also needs matplotlib "
    "(`pip install matplotlib`)."
)
_MATPLOTLIB_HINT = (
    "gerber rendering needs matplotlib — install with "
    "`pip install matplotlib`."
)

# What the degraded (no-gerbonara) path cannot provide. Surfaced verbatim in
# the result's warnings so an agent knows exactly which signals are missing.
_DEGRADED_SKIPPED = (
    "aperture list + per-aperture usage counts",
    "object counts (flash/line/arc/region)",
    "approximate copper area (copper_area_mm2_approx)",
    "per-layer bounding boxes (board outline comes from a coordinate scan "
    "of the profile layer only)",
)


def gerbonara_available() -> bool:
    """True when the optional ``gerber`` extra (gerbonara) is importable.

    Single choke point for the degraded-mode decision — tests monkeypatch this
    to simulate a default install, and ``manufacturing.export_fab_package``
    consults it to warn when a fresh bundle can only be verified degraded.
    """
    try:
        import gerbonara  # noqa: F401
    except ImportError:
        return False
    return True


def _require_gerbonara():
    try:
        import gerbonara  # noqa: F401
    except ImportError as exc:  # pragma: no cover - exercised via skip
        raise RuntimeError(_GERBONARA_HINT) from exc
    return gerbonara


import re as _re

# Gerber + Excellon file extensions KiCad emits (inner copper is .g1/.g2/…).
_FAB_EXT_RE = _re.compile(
    r"\.(gbr|gtl|gbl|gto|gbo|gts|gbs|gtp|gbp|gm\d+|gko|g\d+|drl|xln|nc|ncd)$",
    _re.IGNORECASE,
)


def _gather_fab_files(d: Path) -> list[Path]:
    """Collect gerber/drill files from ``d`` and, when the bundle splits them
    (``export_fab_package`` writes ``gerbers/`` + ``drill/`` subdirs), from those
    siblings too — so a flat folder *or* a bundle root *or* the ``gerbers/`` dir
    all resolve to the same file set."""
    search = [d]
    for sub in ("gerbers", "drill"):
        if (d / sub).is_dir():
            search.append(d / sub)
    if d.name == "gerbers" and (d.parent / "drill").is_dir():
        search.append(d.parent / "drill")
    seen: dict[Path, None] = {}
    for folder in search:
        for p in sorted(folder.iterdir()):
            if p.is_file() and _FAB_EXT_RE.search(p.name):
                seen.setdefault(p.resolve(), None)
    return list(seen)


def _open_stack(d: Path):
    """Open a gerbonara ``LayerStack`` over the fab files reachable from ``d``.

    KiCad's Excellon output places ``G90`` after the header, which gerbonara
    flags with a (harmless) ``SyntaxWarning`` on every parse — suppressed here so
    callers aren't spammed.
    """
    import warnings

    from gerbonara import LayerStack

    files = _gather_fab_files(d)
    if not files:
        raise FileNotFoundError(f"no gerber/drill files under {d}")
    with tempfile.TemporaryDirectory(prefix="gerber_text_") as tmp, \
            warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=SyntaxWarning, module="gerbonara")
        # gerbonara warns before it gives up on a small stack; the fallback says more.
        warnings.filterwarnings("ignore", message="Ambiguous gerber filenames")
        moved = _sanitized_copies(files, Path(tmp))
        paths = [moved.get(p, p) for p in files]
        try:
            stack = LayerStack.from_files(paths)
        except (ValueError, SystemError) as exc:
            stack = _open_stack_from_kicad_attributes(LayerStack, paths, exc)
    _restore_original_paths(stack, {v: k for k, v in moved.items()})
    return stack


#: The key gerbonara's ``from_files`` reads for a drill, by KiCad's Excellon
#: ``; #@! TF.FileFunction,<Plated|NonPlated|MixedPlating>,…`` attribute.
_DRILL_KEYS = {"plated": "drill plated", "nonplated": "drill nonplated"}
_EXCELLON_FUNCTION_RE = _re.compile(r"#@!\s*TF\.FileFunction,([A-Za-z]+)")


def _kicad_layer_key(path: Path) -> str | None:
    """gerbonara's ``"<side> <use>"`` filemap key for one KiCad fab file, from the
    ``%TF.FileFunction`` attribute KiCad writes in every gerber (and its Excellon
    comment twin), else KiCad's file naming. ``None``: not a board layer."""
    try:
        with open(path, errors="replace") as f:
            head = f.read(16384)
    except OSError:
        return None
    if "M48" in head:  # Excellon (gerbonara's own test)
        m = _EXCELLON_FUNCTION_RE.search(head)
        fn = m.group(1).lower() if m else ""
        if not fn:
            name = path.name.upper()
            fn = ("nonplated" if "-NPTH." in name
                  else "plated" if "-PTH." in name else "")
        return _DRILL_KEYS.get(fn, "drill unknown")
    if path.suffix.lower() not in _EXCELLON_SUFFIXES and "FSLA" in head:
        cls = _classify_gerber_text(path.name, head)
        if cls is not None:
            return " ".join(cls)
    return None


def _open_stack_from_kicad_attributes(layer_stack, paths: list[Path], exc: Exception):
    """Open the stack with each file's layer taken from KiCad's own attributes (SR-3466).

    gerbonara identifies layers from filenames and needs at least six of them —
    an antenna board plots F.Cu, B.Cu and Edge.Cuts, so it refuses. KiCad states
    each file's function in the file itself; when every board layer carries one,
    that is the map. Files that are not board layers (courtyards, margin, drill
    maps) are left out and listed on ``stack.silkrein_skipped_files``. A stack
    with no KiCad-identified file re-raises gerbonara's refusal unchanged."""
    keys = {p: _kicad_layer_key(p) for p in paths}
    mapped = {p: k for p, k in keys.items() if k is not None}
    if not mapped or len({p.name for p in mapped}) != len(mapped):
        raise exc
    overrides = {_re.escape(p.name): k for p, k in mapped.items()}
    stack = layer_stack.from_files(list(mapped), autoguess=False, overrides=overrides)
    stack.silkrein_layer_map = "kicad_file_function"
    stack.silkrein_skipped_files = sorted(p.name for p in paths if p not in mapped)
    return stack


def _layer_map_notes(stack) -> list[str]:
    """One warning when the layer map came from KiCad's attributes, not gerbonara."""
    if getattr(stack, "silkrein_layer_map", None) != "kicad_file_function":
        return []
    skipped = getattr(stack, "silkrein_skipped_files", [])
    note = ("layers identified from KiCad's %TF.FileFunction attributes "
            "(gerbonara could not map the file names)")
    if skipped:
        note += "; not board layers, skipped: " + ", ".join(skipped)
    return [note]


def _cut_short_notes(d: Path) -> list[str]:
    """A warning per gerber with no end-of-file command: part of it is missing (#858)."""
    return [f"{p.name}: the file is cut short: it has no M02 at its end"
            for p in _gather_fab_files(d) if not _is_excellon(p)
            and not _re.search(r"M0[02]\*\s*$", p.read_text(errors="replace")[-200:])]


def _sanitized_copies(files: list[Path], tmp: Path) -> dict[Path, Path]:
    """``{original: copy}`` for each gerber that KiCad wrote with a ``TD.<name>`` of an
    attribute a bare ``TD`` already deleted (SR-3403) — gerbonara refuses those, so the
    stack reads a same-named copy with them dropped. Every other file is read in place."""
    moved: dict[Path, Path] = {}
    for p in files:
        try:
            text = p.read_text()
        except (OSError, UnicodeDecodeError):
            continue  # not text: gerbonara reports it, as before
        fixed, dropped = drop_undefined_attribute_deletes(text)
        if dropped:
            sub = tmp / str(len(moved))  # one dir each: two folders may share a name
            sub.mkdir()
            (sub / p.name).write_text(fixed)
            moved[p] = sub / p.name
    return moved


def _restore_original_paths(stack, back: dict[Path, Path]) -> None:
    """Point each layer read from a sanitized copy back at the file it came from."""
    if not back:
        return
    layers = [*stack.graphic_layers.values(), stack.drill_pth, stack.drill_npth,
              *getattr(stack, "_drill_layers", [])]
    for layer in layers:
        orig = back.get(Path(getattr(layer, "original_path", "") or ""))
        if orig is not None:
            layer.original_path = orig


def _require_matplotlib():
    try:
        import matplotlib
    except ImportError as exc:  # pragma: no cover - exercised via skip
        raise RuntimeError(_MATPLOTLIB_HINT) from exc
    matplotlib.use("Agg")
    return matplotlib


# --------------------------------------------------------------------------- #
# Layer naming — map gerbonara (side, use) tuples to KiCad layer names
# --------------------------------------------------------------------------- #

_USE_SUFFIX = {
    "copper": "Cu",
    "mask": "Mask",
    "silk": "SilkS",
    "paste": "Paste",
    "outline": "Edge.Cuts",
    "drill": "Drill",
}


def _kicad_layer_name(side: str, use: str) -> str:
    """``('top','copper') -> 'F.Cu'``, ``('inner_2','copper') -> 'In2.Cu'``,
    ``('mechanical','outline') -> 'Edge.Cuts'``. Falls back to ``side.use`` for
    anything gerbonara classifies outside the common KiCad set."""
    suffix = _USE_SUFFIX.get(use)
    if use == "outline" or side == "mechanical":
        return "Edge.Cuts"
    if suffix is None:
        return f"{side}.{use}"
    if side == "top":
        prefix = "F"
    elif side == "bottom":
        prefix = "B"
    elif side.startswith("inner_"):
        prefix = "In" + side.split("_", 1)[1]
    else:
        prefix = side
    return f"{prefix}.{suffix}"


def _png_layer_token(name: str) -> str:
    """``F.Cu -> F_Cu`` — matches ``rendering.render_pcb`` per-layer file token."""
    return name.replace(".", "_")


# --------------------------------------------------------------------------- #
# Geometry helpers (approximate primitive areas — no matplotlib needed)
# --------------------------------------------------------------------------- #


def _aperture_shape(ap) -> tuple[str, dict]:
    """``(shape, params)`` for one aperture, e.g. ``('circle', {'diameter': 0.6})``."""
    cls = type(ap).__name__
    if cls == "CircleAperture":
        return "circle", {"diameter": round(float(ap.diameter), 6)}
    if cls == "RectangleAperture":
        return "rectangle", {"w": round(float(ap.w), 6), "h": round(float(ap.h), 6)}
    if cls == "ObroundAperture":
        return "obround", {"w": round(float(ap.w), 6), "h": round(float(ap.h), 6)}
    if cls == "PolygonAperture":
        return "polygon", {
            "diameter": round(float(ap.diameter), 6),
            "n_vertices": int(getattr(ap, "n_vertices", 0)),
        }
    if cls == "ApertureMacroInstance":
        return "macro", {"name": str(getattr(getattr(ap, "macro", None), "name", "?"))}
    return cls.lower(), {}


def _aperture_width(ap) -> float:
    """Stroke width to use when an aperture sweeps a line (trace width)."""
    cls = type(ap).__name__
    if cls == "CircleAperture":
        return float(ap.diameter)
    if cls in ("RectangleAperture", "ObroundAperture"):
        return float(min(ap.w, ap.h))
    if cls == "PolygonAperture":
        return float(ap.diameter)
    try:
        return float(ap.equivalent_width())
    except Exception:
        return 0.0


def _aperture_area(ap) -> float:
    shape, p = _aperture_shape(ap)
    if shape == "circle":
        return math.pi * (p["diameter"] / 2.0) ** 2
    if shape == "rectangle":
        return p["w"] * p["h"]
    if shape == "obround":
        w, h = p["w"], p["h"]
        lo, hi = min(w, h), max(w, h)
        return (hi - lo) * lo + math.pi * (lo / 2.0) ** 2
    if shape == "polygon":
        n = p["n_vertices"] or 3
        r = p["diameter"] / 2.0
        return 0.5 * n * r * r * math.sin(2 * math.pi / n)
    # macro / unknown — fall back to bounding-box area
    try:
        (x0, y0), (x1, y1) = ap.bounding_box()
        return abs((x1 - x0) * (y1 - y0))
    except Exception:
        return 0.0


def _polygon_area(points) -> float:
    """Shoelace area of a closed polygon given ``[(x, y), ...]``."""
    pts = list(points)
    if len(pts) < 3:
        return 0.0
    acc = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        acc += x0 * y1 - x1 * y0
    return abs(acc) / 2.0


def _object_area(obj) -> float:
    """Approximate copper area of one graphic object (ignores overlap)."""
    cls = type(obj).__name__
    if cls == "Flash":
        return _aperture_area(obj.aperture)
    if cls == "Line":
        w = _aperture_width(obj.aperture)
        length = math.hypot(obj.x2 - obj.x1, obj.y2 - obj.y1)
        return w * length + math.pi * (w / 2.0) ** 2  # body + round caps
    if cls == "Arc":
        w = _aperture_width(obj.aperture)
        try:
            length = float(obj.curve_length())
        except Exception:
            length = math.hypot(obj.x2 - obj.x1, obj.y2 - obj.y1)
        return w * length
    if cls == "Region":
        try:
            return _polygon_area(list(obj.outline))
        except Exception:
            return 0.0
    return 0.0


# --------------------------------------------------------------------------- #
# Result dataclasses
# --------------------------------------------------------------------------- #


@dataclass
class GerberInspection:
    """Structured summary of an exported gerber folder."""

    gerber_dir: str
    board_outline: Optional[dict]
    copper_layer_count: int
    layers: list[dict]
    drills: list[dict]
    drill_summary: dict
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    degraded: bool = False
    #: Files gerbonara loaded but the inspection could not walk (SR-3397):
    #: ``{"kind": "layer"|"drill", "name": …, "use": …}``. They are also named
    #: in ``errors`` — a summary missing a file is not a clean inspection.
    uninspected: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "degraded": self.degraded,
            "gerber_dir": self.gerber_dir,
            "board_outline": self.board_outline,
            "copper_layer_count": self.copper_layer_count,
            "layers": self.layers,
            "drills": self.drills,
            "drill_summary": self.drill_summary,
            "warnings": self.warnings,
            "errors": self.errors,
            "uninspected": self.uninspected,
        }


def _bbox_dict(bbox) -> Optional[dict]:
    if not bbox:
        return None
    (x0, y0), (x1, y1) = bbox
    return {
        "min_mm": [round(x0, 4), round(y0, 4)],
        "max_mm": [round(x1, 4), round(y1, 4)],
        "size_mm": [round(x1 - x0, 4), round(y1 - y0, 4)],
    }


# --------------------------------------------------------------------------- #
# Degraded (no-gerbonara) parsing — stdlib text parse of RS-274X / Excellon
# --------------------------------------------------------------------------- #

_FILE_FUNCTION_RE = _re.compile(r"%TF\.FileFunction,([^*%]+)\*%")
_EXCELLON_SUFFIXES = (".drl", ".xln", ".nc", ".ncd")

# Filename fallback for gerbers without X2 %TF.FileFunction headers: bare
# Protel-style extensions. Inner copper (.g1/.g2/…) and mechanical (.gm1/.gko)
# are handled by pattern in _classify_gerber_text.
_EXT_CLASSIFY = {
    ".gtl": ("top", "copper"),
    ".gbl": ("bottom", "copper"),
    ".gts": ("top", "mask"),
    ".gbs": ("bottom", "mask"),
    ".gto": ("top", "silk"),
    ".gbo": ("bottom", "silk"),
    ".gtp": ("top", "paste"),
    ".gbp": ("bottom", "paste"),
    ".gko": ("mechanical", "outline"),
}


def _classify_gerber_text(filename: str, head: str):
    """``(side, use)`` for one gerber layer file, or ``None`` if it isn't a
    board layer (drill maps, drawings). Mirrors gerbonara's classification
    closely enough that :func:`_kicad_layer_name` yields the same names.

    Prefers the X2 ``%TF.FileFunction`` header (always present in KiCad
    output); falls back to filename conventions.
    """
    m = _FILE_FUNCTION_RE.search(head)
    if m:
        parts = [p.strip() for p in m.group(1).split(",")]
        fn = parts[0].lower()
        if fn == "copper" and len(parts) >= 3:
            pos = parts[2].lower()
            if pos == "top":
                return "top", "copper"
            if pos == "bot":
                return "bottom", "copper"
            # `Copper,L<n>,Inr` — KiCad numbers inner copper In<n-1>.Cu.
            try:
                lnum = int(parts[1].lstrip("Ll"))
            except ValueError:
                lnum = 2
            return f"inner_{max(lnum - 1, 1)}", "copper"
        side = "bottom" if (len(parts) >= 2 and parts[1].lower().startswith("bot")) else "top"
        if fn == "soldermask":
            return side, "mask"
        if fn == "legend":
            return side, "silk"
        if fn == "paste":
            return side, "paste"
        if fn == "profile":
            return "mechanical", "outline"
        return None  # Drillmap, drawings, anything else
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in _EXT_CLASSIFY:
        return _EXT_CLASSIFY[ext]
    im = _re.fullmatch(r"\.g(\d+)", ext)
    if im:
        return f"inner_{im.group(1)}", "copper"
    if _re.fullmatch(r"\.gm\d+", ext):
        return "mechanical", "outline"
    return _classify_kicad_layer_filename(filename)


# KiCad's plot file naming without Protel extensions: ``<board>-<Layer_Name>.gbr``.
_KICAD_NAME_RE = _re.compile(
    r"-(F|B|In(\d+))_(Cu|Mask|Silkscreen|SilkS|Paste)\.gbr$|-Edge_Cuts\.gbr$",
    _re.IGNORECASE,
)
_KICAD_NAME_USE = {"cu": "copper", "mask": "mask", "silkscreen": "silk",
                   "silks": "silk", "paste": "paste"}


def _classify_kicad_layer_filename(filename: str):
    """``(side, use)`` from KiCad's ``<board>-F_Cu.gbr`` naming, or ``None``."""
    m = _KICAD_NAME_RE.search(filename)
    if not m:
        return None
    if m.group(1) is None:
        return "mechanical", "outline"
    use = _KICAD_NAME_USE[m.group(3).lower()]
    if m.group(2) is not None:
        return (f"inner_{int(m.group(2))}", use) if use == "copper" else None
    return ("top" if m.group(1).upper() == "F" else "bottom"), use


def _gerber_bbox_scan(txt: str):
    """Approximate bbox ``((x0, y0), (x1, y1))`` in mm from the D01/D02/D03
    coordinates of one RS-274X file (modal X/Y handled; arc bulges ignored —
    endpoints only). ``None`` when no coordinates are found."""
    m = _re.search(r"%FSLAX(\d)(\d)Y(\d)(\d)\*%", txt)
    xdiv = 10 ** int(m.group(2)) if m else 10**6
    ydiv = 10 ** int(m.group(4)) if m else 10**6
    scale = 25.4 if "%MOIN*%" in txt else 1.0
    xs: list[float] = []
    ys: list[float] = []
    cx = cy = None
    for mo in _re.finditer(
        r"(?:X(-?\d+))?(?:Y(-?\d+))?(?:I-?\d+)?(?:J-?\d+)?D0[123]\*", txt
    ):
        if mo.group(1) is not None:
            cx = int(mo.group(1)) / xdiv * scale
        if mo.group(2) is not None:
            cy = int(mo.group(2)) / ydiv * scale
        if cx is not None and cy is not None:
            xs.append(cx)
            ys.append(cy)
    if not xs:
        return None
    return (min(xs), min(ys)), (max(xs), max(ys))


def _is_excellon(path: Path) -> bool:
    """A drill file by suffix or, like gerbonara, by its ``M48`` header."""
    with open(path, errors="replace") as f:
        return path.suffix.lower() in _EXCELLON_SUFFIXES or "M48" in f.read(4096)


def _parse_excellon_text(path: Path) -> dict:
    """Drill histogram for one Excellon file via plain text parsing: tool
    diameters from ``T<n>C<dia>`` defs, one hit per coordinate line under the
    currently selected tool. Same result shape as the gerbonara drill entry
    (``bbox`` stays ``None`` — no geometry parse)."""
    txt = path.read_text(errors="replace")
    scale = 25.4 if _re.search(r"^INCH\b", txt, _re.M) else 1.0
    tools = {
        m.group(1): float(m.group(2)) * scale
        for m in _re.finditer(r"^T(\d+)C([\d.]+)", txt, _re.M)
    }
    per_size: dict[str, int] = {}
    hits = 0
    cur: Optional[str] = None
    for line in txt.splitlines():
        line = line.strip()
        sel = _re.fullmatch(r"T(\d+)", line)
        if sel:
            cur = sel.group(1)
            continue
        if _re.match(r"^(?:[XY]-?[\d.]|G00X)", line):
            dia = tools.get(cur or "")
            key = f"{round(dia, 4):g}mm" if dia is not None else "unknown"
            per_size[key] = per_size.get(key, 0) + 1
            hits += 1
    return {
        "file": path.name,
        "hits": hits,
        "by_size": dict(sorted(per_size.items())),
        **_plating(path),
        "bbox": None,
    }


def _plating(path: Path) -> dict:
    """Plated / non-plated hits of one Excellon file from its per-tool X2
    attributes — a merged ``MixedPlating`` file names plating only per tool."""
    from silkrein.fab.drill_census import excellon_plating

    pl = excellon_plating(path)
    return {"plated_hits": pl["plated_hits"], "nonplated_hits": pl["nonplated_hits"]}


def _inspect_gerbers_degraded(d: Path) -> GerberInspection:
    """Header-only inspection used when gerbonara is missing — enough signal
    for the layer-set / outline / drill-count checks, explicitly ``degraded``."""
    warnings = [
        "gerbonara not installed — degraded header-only inspection "
        "(install the 'gerber' extra: `pip install gerbonara`). "
        "Skipped: " + "; ".join(_DEGRADED_SKIPPED)
    ]
    errors: list[str] = []
    if not d.is_dir():
        errors.append(f"not a directory: {d}")
    files = _gather_fab_files(d) if not errors else []
    if not errors and not files:
        errors.append(f"no gerber/drill files under {d}")
    if errors:
        return GerberInspection(
            gerber_dir=str(d), board_outline=None, copper_layer_count=0,
            layers=[], drills=[], drill_summary={}, warnings=warnings,
            errors=errors, degraded=True,
        )

    warnings += _cut_short_notes(d)
    layers: list[dict] = []
    drills: list[dict] = []
    merged_hist: dict[str, int] = {}
    total_hits = 0
    copper_count = 0
    outline_bbox = None
    unclassified: list[str] = []
    for p in files:
        try:
            txt = p.read_text(errors="replace")
        except OSError as exc:
            warnings.append(f"{p.name}: unreadable ({exc!r})")
            continue
        if p.suffix.lower() in _EXCELLON_SUFFIXES or txt.lstrip().startswith("M48"):
            entry = _parse_excellon_text(p)
            drills.append(entry)
            total_hits += entry["hits"]
            for key, n in entry["by_size"].items():
                merged_hist[key] = merged_hist.get(key, 0) + n
            continue
        cls = _classify_gerber_text(p.name, txt[:4096])
        if cls is None:
            unclassified.append(p.name)
            continue
        side, use = cls
        name = _kicad_layer_name(side, use)
        info = {
            "name": name,
            "side": side,
            "use": use,
            "file": p.name,
            "bbox": None,
            "object_counts": None,
            "aperture_count": None,
            "apertures": None,
        }
        if use == "copper":
            copper_count += 1
        if use == "outline":
            bb = _gerber_bbox_scan(txt)
            if bb is not None:
                info["bbox"] = _bbox_dict(bb)
                if outline_bbox is None:
                    outline_bbox = info["bbox"]
        layers.append(info)
    layers.sort(key=lambda li: (li["use"] != "copper", li["name"]))
    if unclassified:
        warnings.append(
            "unclassified files skipped (no FileFunction / known extension): "
            + ", ".join(sorted(unclassified))
        )

    drill_summary = {
        "files": len(drills),
        "total_hits": total_hits,
        "distinct_sizes": len(merged_hist),
        "by_size": dict(sorted(merged_hist.items())),
    }
    return GerberInspection(
        gerber_dir=str(d),
        board_outline=outline_bbox,
        copper_layer_count=copper_count,
        layers=layers,
        drills=drills,
        drill_summary=drill_summary,
        warnings=warnings,
        errors=errors,
        degraded=True,
    )


# --------------------------------------------------------------------------- #
# inspect_gerbers
# --------------------------------------------------------------------------- #


def _layer_info(name: str, side: str, use: str, gfile, path: Optional[str]) -> dict:
    from collections import Counter

    objs = list(gfile.objects)
    counts = Counter(type(o).__name__ for o in objs)
    # aperture list with per-aperture usage count (group by shape+params)
    ap_groups: dict[tuple, int] = {}
    for ap in gfile.apertures():
        shape, params = _aperture_shape(ap)
        key = (shape, tuple(sorted(params.items())))
        ap_groups.setdefault(key, 0)
    for o in objs:
        ap = getattr(o, "aperture", None)
        if ap is None:
            continue
        shape, params = _aperture_shape(ap)
        key = (shape, tuple(sorted(params.items())))
        ap_groups[key] = ap_groups.get(key, 0) + 1
    apertures = [
        {"shape": shape, "params": dict(params), "count": n}
        for (shape, params), n in sorted(
            ap_groups.items(), key=lambda kv: (-kv[1], kv[0][0])
        )
    ]
    info = {
        "name": name,
        "side": side,
        "use": use,
        "file": Path(path).name if path else None,
        "bbox": _bbox_dict(gfile.bounding_box()),
        "object_counts": {
            "flash": counts.get("Flash", 0),
            "line": counts.get("Line", 0),
            "arc": counts.get("Arc", 0),
            "region": counts.get("Region", 0),
        },
        "aperture_count": len(list(gfile.apertures())),
        "apertures": apertures,
    }
    if use == "copper":
        info["copper_area_mm2_approx"] = round(sum(_object_area(o) for o in objs), 4)
    return info


def inspect_gerbers(directory: str | Path) -> GerberInspection:
    """Parse an exported gerber/drill folder into a structured summary.

    ``directory`` is a fab-output folder (the ``gerbers/`` produced by
    ``export_fab_package`` — note its drill files live in a sibling ``drill/``;
    pass whichever folder holds the gerbers, drill files in the *same* folder are
    auto-detected). Layers are auto-classified by gerbonara from their filenames;
    a set gerbonara cannot map (fewer than six identified layers, e.g. an antenna
    board's F.Cu/B.Cu/Edge.Cuts) is mapped from KiCad's ``%TF.FileFunction``
    attributes instead, with a warning saying so (SR-3466).

    Without gerbonara (the optional ``gerber`` extra) the inspection **degrades
    instead of raising**: layer names come from the ``%TF.FileFunction``
    headers, the outline from a coordinate scan, drills from a plain Excellon
    text parse. The result then has ``degraded=True`` and a warning listing the
    skipped deep-parse fields (apertures, object counts, copper area).
    """
    if not gerbonara_available():
        return _inspect_gerbers_degraded(Path(directory))

    d = Path(directory)
    warnings: list[str] = []
    errors: list[str] = []
    if not d.is_dir():
        return GerberInspection(
            gerber_dir=str(d),
            board_outline=None,
            copper_layer_count=0,
            layers=[],
            drills=[],
            drill_summary={},
            errors=[f"not a directory: {d}"],
        )

    from gerbonara.utils import MM

    try:
        stack = _open_stack(d)
    except Exception as exc:
        return GerberInspection(
            gerber_dir=str(d),
            board_outline=None,
            copper_layer_count=0,
            layers=[],
            drills=[],
            drill_summary={},
            errors=[f"could not open layer stack: {exc!r}"],
        )
    warnings.extend(_layer_map_notes(stack) + _cut_short_notes(d))

    layers: list[dict] = []
    copper_count = 0
    for (side, use), gfile in stack.graphic_layers.items():
        name = _kicad_layer_name(side, use)
        path = str(getattr(gfile, "original_path", "") or "") or None
        try:
            info = _layer_info(name, side, use, gfile, path)
        except Exception as exc:
            warnings.append(f"layer {name}: inspect failed ({exc!r})")
            # SR-3371: a layer gerbonara loaded but we could not walk is dropped
            # from ``layers`` (and the copper count); a defect says so.
            warnings.extend(mark({}, exc, expected=_GERBER_DATA_ERRORS,
                                 what=f"gerber layer {name} inspection"))
            continue
        if use == "copper":
            copper_count += 1
        layers.append(info)
    layers.sort(key=lambda li: (li["use"] != "copper", li["name"]))
    uninspected = _uninspected_layers(stack, layers)
    # A copper layer that could not be walked still exists: count it (SR-3397).
    copper_count += sum(1 for u in uninspected if u["use"] == "copper")

    # Board outline: prefer the Edge.Cuts layer's bbox, else the whole-stack bounds.
    outline = None
    if stack.outline is not None:
        outline = _bbox_dict(stack.outline.bounding_box())
    if outline is None:
        try:
            outline = _bbox_dict(stack.board_bounds())
        except Exception:
            outline = None

    # Drills — merged histogram across all drill files + per-file detail.
    drills: list[dict] = []
    merged_hist: dict[str, int] = {}
    total_hits = 0
    for exc_file in _drill_files(stack):
        try:
            hit_count = exc_file.hit_count()  # Counter keyed by ExcellonTool
        except Exception as e:
            warnings.append(f"drill file: hit_count failed ({e!r})")
            warnings.extend(mark({}, e, expected=_GERBER_DATA_ERRORS,
                                 what="gerber drill hit count"))
            continue
        per_size: dict[str, int] = {}
        plated_hits = nonplated_hits = 0
        for tool, n in hit_count.items():
            # An inch file's tools are in inches (#282).
            dia = round(float(MM.convert_from(getattr(tool, "unit", None), tool.diameter)), 4)
            key = f"{dia:g}mm"
            per_size[key] = per_size.get(key, 0) + n
            merged_hist[key] = merged_hist.get(key, 0) + n
            total_hits += n
            if tool.plated is True:
                plated_hits += n
            elif tool.plated is False:
                nonplated_hits += n
        path = str(getattr(exc_file, "original_path", "") or "") or None
        if path and plated_hits + nonplated_hits < sum(per_size.values()):
            pl = _plating(Path(path))   # gerbonara left tool.plated None (#253)
            plated_hits, nonplated_hits = pl["plated_hits"], pl["nonplated_hits"]
        drills.append(
            {
                "file": Path(path).name if path else None,
                "hits": sum(per_size.values()),
                "by_size": dict(sorted(per_size.items())),
                "plated_hits": plated_hits,
                "nonplated_hits": nonplated_hits,
                "bbox": _bbox_dict(exc_file.bounding_box()),
            }
        )

    drill_summary = {
        "files": len(drills),
        "total_hits": total_hits,
        "distinct_sizes": len(merged_hist),
        "by_size": dict(sorted(merged_hist.items())),
    }
    uninspected += _uninspected_drills(stack, drills)
    errors.extend(_uninspected_errors(uninspected))
    if any(u["kind"] == "drill" for u in uninspected):
        drill_summary["incomplete"] = True

    return GerberInspection(
        gerber_dir=str(d),
        board_outline=outline,
        copper_layer_count=copper_count,
        layers=layers,
        drills=drills,
        drill_summary=drill_summary,
        warnings=warnings,
        errors=errors,
        uninspected=uninspected,
    )


def _uninspected_layers(stack, layers: list[dict]) -> list[dict]:
    """The graphic layers gerbonara loaded that ``_layer_info`` did not walk (SR-3397)."""
    walked = {li["name"] for li in layers}
    names = ((_kicad_layer_name(side, use), use) for side, use in stack.graphic_layers)
    return [{"kind": "layer", "name": name, "use": use}
            for name, use in names if name not in walked]


def _drill_files(stack) -> list:
    """Every drill file of the stack. gerbonara's ``drill_layers`` tests its plated
    and non-plated file for truth, which leaves out one with no hits: KiCad writes
    ``-NPTH.drl`` for every board, holes or not (#708)."""
    files = list(stack.drill_layers)
    own = (getattr(stack, "drill_pth", None), getattr(stack, "drill_npth", None))
    return files + [f for f in own if f is not None and not any(f is g for g in files)]


def _uninspected_drills(stack, drills: list[dict]) -> list[dict]:
    """The drill files whose ``hit_count()`` failed (SR-3397) — absent from ``drills``,
    so ``drill_summary.total_hits`` is short by whatever they hold."""
    counted = [dr["file"] for dr in drills]
    out = []
    for exc_file in _drill_files(stack):
        path = str(getattr(exc_file, "original_path", "") or "") or None
        name = Path(path).name if path else None
        if name in counted:
            counted.remove(name)
        else:
            out.append({"kind": "drill", "name": name, "use": "drill"})
    return out


def _uninspected_errors(uninspected: list[dict]) -> list[str]:
    """One ``errors`` line per kind: the counts above are partial."""
    msgs = []
    layers = [u["name"] for u in uninspected if u["kind"] == "layer"]
    if layers:
        msgs.append(
            f"{len(layers)} layer(s) loaded but could not be inspected: "
            f"{', '.join(layers)} — absent from `layers` (a copper one is still "
            "counted in copper_layer_count); see warnings")
    drills = [u["name"] or "<unnamed>" for u in uninspected if u["kind"] == "drill"]
    if drills:
        msgs.append(
            f"{len(drills)} drill file(s) could not be counted: {', '.join(drills)} "
            "— drill_summary.total_hits is SHORT by their hits; see warnings")
    return msgs


# --------------------------------------------------------------------------- #
# render_gerbers
# --------------------------------------------------------------------------- #

# Per-use fill colors for the eyeball render (dark background).
_LAYER_COLORS = {
    "copper": "#c8801a",
    "silk": "#f0f0f0",
    "mask": "#2f8f4f",
    "paste": "#9a9a9a",
    "outline": "#e8d000",
}
_BG = "#0d0d0d"
_DRILL_COLOR = "#101010"


def _line_patches(plt_patches, obj, color, alpha):
    """Append capsule patches (body rect + round end caps) for a swept line."""
    from matplotlib.patches import Circle, Polygon

    x1, y1, x2, y2 = obj.x1, obj.y1, obj.x2, obj.y2
    w = _aperture_width(obj.aperture)
    r = w / 2.0
    out = []
    length = math.hypot(x2 - x1, y2 - y1)
    if length > 1e-9 and r > 0:
        nx, ny = -(y2 - y1) / length * r, (x2 - x1) / length * r
        corners = [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                   (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]
        out.append(Polygon(corners, closed=True, facecolor=color,
                            edgecolor="none", alpha=alpha))
    if r > 0:
        out.append(Circle((x1, y1), r, facecolor=color, edgecolor="none", alpha=alpha))
        out.append(Circle((x2, y2), r, facecolor=color, edgecolor="none", alpha=alpha))
    plt_patches.extend(out)


def _flash_patches(plt_patches, obj, color, alpha):
    from matplotlib.patches import Circle, Polygon, Rectangle, RegularPolygon

    ap = obj.aperture
    x, y = obj.x, obj.y
    shape, p = _aperture_shape(ap)
    if shape == "circle":
        plt_patches.append(Circle((x, y), p["diameter"] / 2.0,
                                  facecolor=color, edgecolor="none", alpha=alpha))
    elif shape == "rectangle":
        plt_patches.append(Rectangle((x - p["w"] / 2, y - p["h"] / 2), p["w"], p["h"],
                                     facecolor=color, edgecolor="none", alpha=alpha))
    elif shape == "obround":
        w, h, r = p["w"], p["h"], min(p["w"], p["h"]) / 2.0
        plt_patches.append(Rectangle((x - w / 2, y - h / 2), w, h,
                                     facecolor=color, edgecolor="none", alpha=alpha))
        if w >= h:
            for dx in (-(w - h) / 2, (w - h) / 2):
                plt_patches.append(Circle((x + dx, y), r, facecolor=color,
                                          edgecolor="none", alpha=alpha))
        else:
            for dy in (-(h - w) / 2, (h - w) / 2):
                plt_patches.append(Circle((x, y + dy), r, facecolor=color,
                                          edgecolor="none", alpha=alpha))
    elif shape == "polygon":
        n = p["n_vertices"] or 3
        plt_patches.append(RegularPolygon((x, y), n, radius=p["diameter"] / 2.0,
                                          facecolor=color, edgecolor="none", alpha=alpha))
    else:  # macro / unknown — bounding-box fallback
        try:
            (bx0, by0), (bx1, by1) = ap.bounding_box()
            plt_patches.append(Rectangle((x + bx0, y + by0), bx1 - bx0, by1 - by0,
                                         facecolor=color, edgecolor="none", alpha=alpha))
        except Exception:
            pass


def _add_gerber_patches(ax, gfile, color, alpha=1.0):
    from matplotlib.patches import Polygon

    patches: list = []
    for obj in gfile.objects:
        cls = type(obj).__name__
        if cls == "Flash":
            _flash_patches(patches, obj, color, alpha)
        elif cls in ("Line", "Arc"):
            _line_patches(patches, obj, color, alpha)
        elif cls == "Region":
            try:
                pts = list(obj.outline)
                if len(pts) >= 3:
                    patches.append(Polygon(pts, closed=True, facecolor=color,
                                           edgecolor="none", alpha=alpha))
            except Exception:
                continue
    for pa in patches:
        ax.add_patch(pa)
    return len(patches)


def _add_drill_patches(ax, exc_file, color):
    from matplotlib.patches import Circle

    n = 0
    for obj in exc_file.objects:
        dia = float(getattr(obj.tool, "diameter", 0.0) or 0.0)
        x = getattr(obj, "x", None)
        if x is None:  # slot (Line) — use midpoint
            x = (obj.x1 + obj.x2) / 2.0
            y = (obj.y1 + obj.y2) / 2.0
        else:
            y = obj.y
        ax.add_patch(Circle((x, y), max(dia, 0.05) / 2.0,
                            facecolor=color, edgecolor="#d04020", linewidth=0.3))
        n += 1
    return n


def _new_axes(bbox, *, dpi, max_px=2000):
    """A figure+axes sized to ``bbox`` (mm) at a pixel budget. Returns
    ``(fig, ax)`` with equal aspect and the data limits set."""
    from matplotlib.figure import Figure

    (x0, y0), (x1, y1) = bbox
    w_mm = max(x1 - x0, 1e-3)
    h_mm = max(y1 - y0, 1e-3)
    margin = 0.04 * max(w_mm, h_mm)
    scale = min(max_px / w_mm, max_px / h_mm)
    fig = Figure(figsize=(w_mm * scale / dpi, h_mm * scale / dpi), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(x0 - margin, x1 + margin)
    ax.set_ylim(y0 - margin, y1 + margin)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.patch.set_facecolor(_BG)
    ax.set_facecolor(_BG)
    return fig, ax


@dataclass
class GerberRender:
    out_dir: str
    composite: Optional[str]
    layers: dict
    drills: dict
    index: Optional[str]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and self.composite is not None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "out_dir": self.out_dir,
            "composite": self.composite,
            "layers": self.layers,
            "drills": self.drills,
            "index": self.index,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def _render_root(d: Path) -> Path:
    """The folder whose ``renders/`` takes the pictures of the gerbers in ``d``: the one
    the fab package lies in, so that nothing is added to the package itself, nor to the
    installed tool (#844). Under a workspace root, the nearest one that is inside it."""
    from silkrein.core.workspace import workspace_root

    d = d.resolve()
    in_package = d.name == "gerbers" and ((d.parent / "drill").is_dir()
                                          or (d.parent / "manifest.json").is_file())
    limit = workspace_root()
    return next((root for root in ((d.parent.parent, d.parent) if in_package else (d.parent,))
                 if limit is None or root.is_relative_to(limit)), d)


def render_gerbers(
    directory: str | Path,
    label: Optional[str] = None,
    *,
    dpi: int = 150,
    root: Optional[Path] = None,
) -> GerberRender:
    """Rasterize per-layer + composite PNGs of an exported gerber folder.

    Writes to ``<root>/renders/gerber/<YYYY-MM-DD>/<label>/`` with an ``INDEX.md``
    embedding every image; ``root`` defaults to the folder the fab package lies in
    (:func:`_render_root`). ``label`` defaults to
    the folder name. Mirrors ``scripts/review_board.py`` but renders straight
    from gerbers (no ``.kicad_pcb`` needed), so an exported bundle can be
    eyeballed on its own.

    Unlike ``inspect_gerbers`` / ``diff_gerbers_vs_pcb`` there is **no degraded
    fallback** — rasterizing needs the full gerbonara geometry parse — so this
    raises ``RuntimeError`` with an install hint when the ``gerber`` extra is
    missing.
    """
    if not gerbonara_available():
        raise RuntimeError(_RENDER_HINT)
    _require_matplotlib()
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from silkrein.core.render_dir import category_render_dir

    d = Path(directory)
    label = label or d.name
    warnings: list[str] = []
    errors: list[str] = []
    if not d.is_dir():
        return GerberRender(out_dir="", composite=None, layers={}, drills={},
                            index=None, errors=[f"not a directory: {d}"])

    stack = _open_stack(d)
    warnings.extend(_layer_map_notes(stack))
    out_dir = category_render_dir("gerber", label, root=root or _render_root(d))
    stem = label

    def _save(fig, name) -> str:
        FigureCanvasAgg(fig)
        path = out_dir / name
        fig.savefig(path, dpi=dpi, facecolor=_BG)
        return str(path)

    # Whole-board extent for consistent framing across layers.
    try:
        board_bbox = stack.board_bounds()
    except Exception:
        board_bbox = None

    layer_pngs: dict = {}
    for (side, use), gfile in stack.graphic_layers.items():
        name = _kicad_layer_name(side, use)
        color = _LAYER_COLORS.get(use, "#8080ff")
        bbox = board_bbox or gfile.bounding_box()
        if not bbox:
            warnings.append(f"layer {name}: empty, skipped")
            continue
        try:
            fig, ax = _new_axes(bbox, dpi=dpi)
            _add_gerber_patches(ax, gfile, color)
            layer_pngs[name] = _save(fig, f"{stem}_{_png_layer_token(name)}.png")
        except Exception as exc:
            warnings.append(f"layer {name}: render failed ({exc!r})")

    drill_pngs: dict = {}
    for i, exc_file in enumerate(stack.drill_layers):
        bbox = board_bbox or exc_file.bounding_box()
        if not bbox:
            continue
        try:
            fig, ax = _new_axes(bbox, dpi=dpi)
            _add_drill_patches(ax, exc_file, "#e0e0e0")
            drill_pngs[f"drill_{i}"] = _save(fig, f"{stem}_drill_{i}.png")
        except Exception as exc:
            warnings.append(f"drill {i}: render failed ({exc!r})")

    # Composite: all copper layers (semi-transparent) + outline + drills.
    composite = None
    if board_bbox:
        try:
            fig, ax = _new_axes(board_bbox, dpi=dpi)
            for (side, use), gfile in stack.graphic_layers.items():
                if use == "copper":
                    _add_gerber_patches(ax, gfile, _LAYER_COLORS["copper"], alpha=0.55)
            if stack.outline is not None:
                _add_gerber_patches(ax, stack.outline, _LAYER_COLORS["outline"])
            for exc_file in _drill_files(stack):
                _add_drill_patches(ax, exc_file, _DRILL_COLOR)
            composite = _save(fig, f"{stem}_composite.png")
        except Exception as exc:
            errors.append(f"composite render failed ({exc!r})")
    else:
        errors.append("no board outline — cannot frame composite")

    index_path = _write_render_index(out_dir, stem, composite, layer_pngs, drill_pngs)

    return GerberRender(
        out_dir=str(out_dir),
        composite=composite,
        layers=layer_pngs,
        drills=drill_pngs,
        index=index_path,
        warnings=warnings,
        errors=errors,
    )


def _write_render_index(out_dir, stem, composite, layer_pngs, drill_pngs) -> str:
    lines = [f"# Gerber render — {stem}", ""]
    if composite:
        lines += ["## Composite (copper + outline + drills)", "",
                  f"![composite]({Path(composite).name})", ""]
    if layer_pngs:
        lines += ["## Per-layer", ""]
        for name, png in sorted(layer_pngs.items()):
            lines += [f"### {name}", "", f"![{name}]({Path(png).name})", ""]
    if drill_pngs:
        lines += ["## Drill", ""]
        for name, png in sorted(drill_pngs.items()):
            lines += [f"### {name}", "", f"![{name}]({Path(png).name})", ""]
    path = Path(out_dir) / "INDEX.md"
    path.write_text("\n".join(lines))
    return str(path)


# --------------------------------------------------------------------------- #
# diff_gerbers_vs_pcb
# --------------------------------------------------------------------------- #


def _pcb_board_bbox(pcb: Path) -> Optional[dict]:
    """Bounding box of the board outline from ``Edge.Cuts`` graphics in a
    ``.kicad_pcb`` (gr_line / gr_rect / gr_arc / gr_circle start/end points)."""
    import re

    txt = Path(pcb).read_text()
    xs: list[float] = []
    ys: list[float] = []
    # Capture each board graphic up to its own (layer "...") line — the nested
    # (stroke ...) block means a plain non-greedy ")" terminator stops too early.
    for body, layer in re.findall(
        r"\(gr_(?:line|rect|arc|circle|poly)\b(.*?)\(layer \"([^\"]+)\"\)",
        txt, re.DOTALL,
    ):
        if layer != "Edge.Cuts":
            continue
        for xm, ym in re.findall(r"\((?:start|end|center|mid|xy) "
                                 r"(-?[\d.]+) (-?[\d.]+)\)", body):
            xs.append(float(xm))
            ys.append(float(ym))
    if not xs:
        return None
    return {
        "min_mm": [round(min(xs), 4), round(min(ys), 4)],
        "max_mm": [round(max(xs), 4), round(max(ys), 4)],
        "size_mm": [round(max(xs) - min(xs), 4), round(max(ys) - min(ys), 4)],
    }


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class GerberDiff:
    gerber_dir: str
    pcb: str
    checks: list[dict]
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    degraded: bool = False
    #: ``[{what, why}]``: what no check here looked at (#858)
    not_compared: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and all(c["ok"] for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "degraded": self.degraded,
            "gerber_dir": self.gerber_dir,
            "pcb": self.pcb,
            "checks": self.checks,
            "not_compared": self.not_compared,
            "warnings": self.warnings,
            "errors": self.errors,
        }


def diff_gerbers_vs_pcb(
    directory: str | Path,
    pcb: str | Path,
    *,
    manifest: Optional[str | Path] = None,
    size_tol_mm: float = 0.5,
) -> GerberDiff:
    """Sanity-diff an exported gerber folder against its routed ``.kicad_pcb``.

    Runs a set of named checks — does the gerber **copper-layer set** match the
    board's enabled copper layers, does the gerber **board outline** match the
    board's Edge.Cuts extent (within ``size_tol_mm``; an outline missing on
    either side fails, and a bundle with no Edge.Cuts gerber says so), do the
    **drill hits** equal the board's holes per plating kind and per size (vias +
    PTH pads vs plated hits, NPTH pads vs non-plated hits, a slot once; a board
    with holes and no drill file fails, #253), does each board hole have its own
    hit at its position, size and layer pair (``drill_positions``; a wrong origin
    or a mirror is named, #282), does each layer DRAW what the board does
    (``layer_content``: the board is plotted again and compared,
    :mod:`.gerber_content`, #858) — plus, if ``manifest`` is given, a
    ``manifest.json`` SHA-256 cross-check (every recorded gerber/drill file still
    hashes to its manifest entry; a manifest listing none fails). Each check is
    ``{name, ok, detail}``; ``ok`` is the AND of all.

    Runs even without gerbonara: every named check above works from the
    degraded (header-only) inspection, so a default install can still gate a
    bundle. The result then carries ``degraded=True`` plus a warning that the
    aperture/copper-area deep-parse was skipped.
    """
    from silkrein.core.cli import KiCadCli

    d = Path(directory)
    pcb = Path(pcb)
    warnings: list[str] = []
    errors: list[str] = []
    checks: list[dict] = []
    if not pcb.is_file():
        errors.append(f"no such pcb: {pcb}")
        return GerberDiff(str(d), str(pcb), checks, warnings, errors)

    insp = inspect_gerbers(d)
    if insp.degraded:
        warnings.append(
            "gerbonara not installed — diff ran in degraded (header-only) "
            "mode; skipped: " + "; ".join(_DEGRADED_SKIPPED) + ". Install the "
            "'gerber' extra (`pip install gerbonara`) for the full "
            "deep-parse."
        )
    if insp.errors:
        errors.extend(insp.errors)
        return GerberDiff(str(d), str(pcb), checks, warnings, errors,
                          degraded=insp.degraded)

    # 1. Copper layer set
    pcb_copper = list(KiCadCli.pcb_copper_layers(pcb))
    gerber_copper = sorted(li["name"] for li in insp.layers if li["use"] == "copper")
    checks.append({
        "name": "copper_layer_set",
        "ok": sorted(pcb_copper) == gerber_copper,
        "detail": {"pcb": pcb_copper, "gerber": gerber_copper},
    })

    # 2. Board outline extent
    pcb_bbox = _pcb_board_bbox(pcb)
    has_outline = any(li["use"] == "outline" for li in insp.layers)
    if not has_outline:
        # #282: gerbonara's bounds fall back to the copper extent, so without
        # this the check compared the copper's size with the board's.
        checks.append({
            "name": "board_outline_size", "ok": False,
            "detail": {"checked": False, "pcb_size_mm": (pcb_bbox or {}).get("size_mm"),
                       "gerber_size_mm": None,
                       "error": "outline missing: the bundle has no Edge.Cuts gerber"},
        })
    elif pcb_bbox and insp.board_outline:
        gw, gh = insp.board_outline["size_mm"]
        pw, ph = pcb_bbox["size_mm"]
        within = abs(gw - pw) <= size_tol_mm and abs(gh - ph) <= size_tol_mm
        checks.append({
            "name": "board_outline_size",
            "ok": within,
            "detail": {"pcb_size_mm": [pw, ph], "gerber_size_mm": [gw, gh],
                       "tol_mm": size_tol_mm},
        })
    else:
        # #253: an outline missing on either side is a failed check, not a pass.
        checks.append({
            "name": "board_outline_size", "ok": False,
            "detail": {"checked": False, "pcb_size_mm": (pcb_bbox or {}).get("size_mm"),
                       "gerber_size_mm": (insp.board_outline or {}).get("size_mm"),
                       "error": "board outline unavailable on one side"},
        })

    # 3. Drill count: per plating kind and per size, EQUAL to the board's holes
    # (vias + PTH pads, NPTH pads, slots once) — #253 — and 4. each hole's own
    # hit where the board has it — #282.
    from silkrein.fab.drill_census import drill_check, pcb_hole_census
    from silkrein.fab.drill_positions import (
        drill_position_check,
        read_drill_file,
        size_tolerance_mm,
    )

    drill_files = [read_drill_file(p) for p in _gather_fab_files(d) if _is_excellon(p)]
    checks.append(drill_check(pcb_hole_census(pcb), insp.drills, insp.drill_summary,
                              size_tolerance_mm(drill_files)))
    checks.append(drill_position_check(
        pcb, drill_files, pcb_bbox, insp.board_outline if has_outline else None))
    content, not_compared = _content_check(d, pcb, manifest, checks[-1]["detail"])
    checks.append(content)

    # 5. Manifest SHA-256 cross-check
    if manifest is not None:
        checks.append(_manifest_check(Path(manifest), warnings))

    return GerberDiff(str(d), str(pcb), checks, warnings, errors,
                      degraded=insp.degraded, not_compared=not_compared)


def _content_check(d: Path, pcb: Path, manifest, drill_detail: dict) -> tuple[dict, list[dict]]:
    """:func:`.gerber_content.content_check` on the origin the gerbers were found on."""
    from silkrein.core import sexpr
    from silkrein.fab.drill_positions import drill_origin
    from silkrein.fab.gerber_content import content_check

    shift = (0.0, 0.0)
    if drill_detail.get("gerber_origin") == "drill/place origin":
        x, y = drill_origin(sexpr.load(pcb))
        shift = (x, -y)
    return content_check(d, pcb, manifest=Path(manifest) if manifest else None, shift_mm=shift)


def _pcb_hole_count(pcb: Path) -> int:
    """Drilled holes on ``pcb``: vias + plated and non-plated pad drills."""
    from silkrein.fab.drill_census import pcb_hole_census

    return pcb_hole_census(pcb)["total"]


def _manifest_check(manifest_path: Path, warnings: list[str]) -> dict:
    import json

    if not manifest_path.is_file():
        return {"name": "manifest_sha256", "ok": False,
                "detail": {"error": f"no such manifest: {manifest_path}"}}
    try:
        data = json.loads(manifest_path.read_text())
    except Exception as exc:
        return {"name": "manifest_sha256", "ok": False,
                "detail": {"error": f"unreadable manifest: {exc!r}"}}
    base = manifest_path.parent
    checked = 0
    mismatched: list[str] = []
    missing: list[str] = []
    for entry in data.get("files", []):
        cat = entry.get("category")
        if cat not in ("gerbers", "drill"):
            continue
        rel = entry.get("path", "")
        fp = base / rel
        if not fp.is_file():
            missing.append(rel)
            continue
        checked += 1
        if _sha256(fp) != entry.get("sha256"):
            mismatched.append(rel)
    return {
        "name": "manifest_sha256",
        # #253: a manifest listing no gerber/drill file verified nothing.
        "ok": checked > 0 and not mismatched and not missing,
        "detail": {"checked": checked, "mismatched": mismatched, "missing": missing},
    }
