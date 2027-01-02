"""Render KiCad schematics and PCBs to PNG for visual inspection.

Pipeline: ``kicad-cli {sch,pcb} export pdf`` → ``pdftoppm`` → PNG. ``pdftoppm``
ships with poppler (``brew install poppler`` on macOS); where it is missing,
``pdf_png`` does the same with PDFium. Rendering is the main loop for iterating on schematic
aesthetics — emit, render, inspect, adjust, repeat.

MCP tools ``render_schematic`` and ``render_pcb`` wrap this so agents can
close the loop without shell scripting.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import pdf_png
from .cli import KiCadCli

# Wall-clock ceiling for a single render/crop helper subprocess (pdftoppm /
# sips), in seconds. 180s bounds a wedged rasterizer so it can't freeze the
# single stdio MCP server, while staying well above a normal high-DPI page
# rasterization. Rendering is the inner eyeball loop — a hang here is a real
# stall, not a slow-but-progressing job.
_RENDER_TIMEOUT_S = 180.0

#: ``silkrein`` brings Pillow (#1295). For this package alone it is an extra, and the
#: ``plot`` extra of ``silkrein`` brings it too (#1004).
_NEEDS_PILLOW = 'requires Pillow (pip install "silkrein[plot]")'
_NO_PILLOW = f"crop {_NEEDS_PILLOW}"


def _refused(pour_alpha: float | None, **options: bool) -> str:
    """Why ``render_pcb`` cannot do what was asked, else ``""``: an opacity that is none, or
    the first option that needs Pillow where there is no Pillow (#1051)."""
    if pour_alpha is not None and not 0.0 <= float(pour_alpha) <= 1.0:
        return f"pour_alpha must be in [0, 1], got {pour_alpha!r}"
    options = {"pour_alpha": pour_alpha is not None, **options}
    asked = next((name for name, on in options.items() if on), None)
    if asked is None:
        return ""
    try:
        import PIL  # noqa: F401
    except ImportError:
        return f"{asked} {_NEEDS_PILLOW}"
    return ""


def _decode_stream(x: object) -> str:
    """Decode a subprocess stream that may be ``bytes`` even under ``text=True``.

    ``subprocess.TimeoutExpired.stdout`` / ``.stderr`` come back as ``bytes``
    even when the process was launched with ``text=True`` (documented Python
    quirk). Decode defensively before formatting a ``reason`` string, or a
    ``TypeError`` masks the real timeout.
    """
    if x is None:
        return ""
    if isinstance(x, bytes):
        return x.decode("utf-8", errors="replace")
    return str(x)


class RenderError(RuntimeError):
    pass


def _require_pdftoppm() -> list[str]:
    """``pdftoppm``, or our own stand-in with the same arguments (``pdf_png``)."""
    found = pdf_png.command()
    if found is None:
        raise RenderError(
            "no PDF renderer: pdftoppm is not on PATH (`brew install poppler` on macOS) "
            "and the pypdfium2 package is not installed."
        )
    return found


def render_schematic(
    sch_path: Path | str,
    out_png: Optional[Path | str] = None,
    *,
    dpi: int = 150,
    crop: bool = False,
    crop_bbox: Optional[tuple[int, int, int, int]] = None,
) -> dict:
    """Render a ``.kicad_sch`` to PNG at ``dpi`` resolution.

    If ``out_png`` is ``None``, writes ``<sch_stem>.sch.png`` next to the sch file
    (``render_pcb`` writes ``<pcb_stem>.pcb.png``: a project's sheet and board share
    a stem, so one name for both would replace the first picture).

    ``crop=True`` exports without the drawing sheet and auto-trims to the
    circuit ink, so a small circuit is centered and fills the frame instead
    of drifting on an empty A4 page — mirrors ``render_pcb``'s ``crop``.
    Note the title block is part of the drawing sheet, so it is excluded by
    construction; on-sheet text annotations survive the crop.

    ``crop_bbox`` is ``(x, y, w, h)`` in pixels — a manual window for zooming
    into one region of a dense sheet. Applied after ``crop``'s autocrop if
    both are given, so the pixel frame is whichever image ``crop`` produced.

    A hierarchical design exports as a multi-page PDF — the root page is just
    sheet boxes; the circuitry lives on the sub-sheet pages (SR-972). Every page
    is rendered: page 1 to ``out_png``, page N≥2 to a ``<stem>_p<N>.png``
    sibling. ``crop`` / ``crop_bbox`` apply to every page.

    Returns ``{ok, png_path, pages, page_count, width_px, height_px, dpi}``
    where ``pages`` lists all page paths in page order (``pages[0]`` is
    ``png_path``) and ``width_px``/``height_px`` are page 1's dimensions.
    """
    sch = Path(sch_path).resolve()
    if not sch.is_file():
        return {"ok": False, "reason": f"schematic not found: {sch}"}

    out = Path(out_png).resolve() if out_png else sch.with_suffix(".sch.png")
    pdftoppm = _require_pdftoppm()
    cli = KiCadCli()

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_render_") as td:
        workdir = Path(td)
        pdf_path = workdir / f"{sch.stem}.pdf"
        r = cli.export_sch_pdf(sch, pdf_path, include_border=not crop)
        if not r.ok or not pdf_path.exists():
            return {"ok": False, "reason": f"kicad-cli sch export pdf failed: {r.stderr}"}

        # pdftoppm writes <prefix>-1.png (or -N.png for multi-page)
        prefix = workdir / sch.stem
        try:
            pp = subprocess.run(
                [*pdftoppm, "-r", str(dpi), "-png", str(pdf_path), str(prefix)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=_RENDER_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "reason": (
                    f"{pdf_png.engine(pdftoppm)} timed out after {_RENDER_TIMEOUT_S:g}s: "
                    f"{_decode_stream(exc.stderr)}"
                ),
            }
        if pp.returncode != 0:
            return {"ok": False, "reason": f"{pdf_png.engine(pdftoppm)} failed: {pp.stderr}"}
        # pdftoppm suffixes are zero-padded once the page count hits double
        # digits, so a lexicographic sort would put -10 before -2: sort by the
        # numeric page suffix.
        png_candidates = sorted(
            workdir.glob(f"{sch.stem}-*.png"),
            key=lambda p: int(p.stem.rsplit("-", 1)[1]),
        )
        if not png_candidates:
            return {"ok": False, "reason": f"no PNG produced by {pdf_png.engine(pdftoppm)}"}

        out.parent.mkdir(parents=True, exist_ok=True)
        pages: list[str] = []
        for page_no, page_png in enumerate(png_candidates, start=1):
            img = page_png
            if crop:
                autocropped = workdir / f"autocropped-{page_no}.png"
                # bg_color="auto": the schematic theme paints a cream page, not
                # the white the PCB path can assume. See _autocrop_png.
                ac = _autocrop_png(img, autocropped, bg_color="auto")
                if not ac["ok"]:
                    return ac
                img = autocropped

            if crop_bbox is not None:
                cropped = workdir / f"cropped-{page_no}.png"
                cr = _crop_png(img, cropped, crop_bbox)
                if not cr["ok"]:
                    return cr
                img = cropped

            dst = out if page_no == 1 else out.with_name(
                f"{out.stem}_p{page_no}{out.suffix}")
            shutil.copy(img, dst)
            pages.append(str(dst))

    w, h = _read_png_dims(out)
    return {
        "ok": True,
        "png_path": str(out),
        "pages": pages,
        "page_count": len(pages),
        "width_px": w,
        "height_px": h,
        "dpi": dpi,
        "pdf_engine": pdf_png.engine(pdftoppm),
    }


def _read_png_dims(path: Path) -> tuple[Optional[int], Optional[int]]:
    """Parse width / height from a PNG file's IHDR chunk. Pure stdlib —
    no Pillow / sips / ImageMagick dependency. Returns ``(None, None)``
    when the file isn't a valid PNG."""
    import struct

    try:
        with open(path, "rb") as f:
            head = f.read(24)
    except OSError:
        return (None, None)
    if len(head) < 24 or head[:8] != b"\x89PNG\r\n\x1a\n":
        return (None, None)
    # IHDR layout: 4B length, 4B "IHDR", 4B width, 4B height, ...
    if head[12:16] != b"IHDR":
        return (None, None)
    w, h = struct.unpack(">II", head[16:24])
    return (w, h)


def _crop_png(src: Path, dst: Path, bbox: tuple[int, int, int, int]) -> dict:
    """Crop ``src`` to ``bbox = (x, y, w, h)`` writing to ``dst``.

    Prefers Pillow when available (cross-platform, pure Python). Falls
    back to ``sips`` (macOS) when Pillow isn't installed. Surfaces a
    clean error when neither works.
    """
    try:
        from PIL import Image
    except ImportError:
        Image = None        # noqa: N806

    x, y, w, h = bbox
    if Image is not None:
        try:
            with Image.open(src) as im:
                im.crop((x, y, x + w, y + h)).save(dst)
            return {"ok": True}
        except Exception as exc:    # noqa: BLE001 — PIL surfaces many error kinds
            return {"ok": False, "reason": f"PIL crop failed: {exc}"}

    sips_path = shutil.which("sips")
    if sips_path is None:
        return {
            "ok": False,
            "reason": f"{_NO_PILLOW} or sips (macOS)",
        }
    # sips takes: -c <h> <w>  --cropOffset <y> <x>
    try:
        cr = subprocess.run(
            [sips_path, "-c", str(h), str(w),
             "--cropOffset", str(y), str(x),
             str(src), "-o", str(dst)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=_RENDER_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "reason": (
                f"sips crop timed out after {_RENDER_TIMEOUT_S:g}s: "
                f"{_decode_stream(exc.stderr)}"
            ),
        }
    if cr.returncode != 0:
        return {"ok": False, "reason": f"sips crop failed: {cr.stderr}"}
    return {"ok": True}


def _autocrop_png(src: Path, dst: Path, *, pad_px: int = 12, thresh: int = 16,
                  bg_color: tuple[int, int, int] | str = (255, 255, 255)) -> dict:
    """Auto-trim ``src`` to its non-background content (the board), writing ``dst``.

    For a PCB plotted without the sheet frame this is the ``Edge.Cuts`` outline,
    so the board ends up centered and filling the frame regardless of where it
    sat on the page. ``thresh`` ignores near-background anti-aliasing; ``pad_px``
    is the margin kept around the content. Requires Pillow (Pillow is already
    used by ``_crop_png``); returns a clean error otherwise. A blank layer (no
    ink) is copied through unchanged.

    ``bg_color`` is what counts as empty. The default assumes a white page,
    which is right for PCB plots. ``"auto"`` samples the top-left pixel instead,
    which the schematic path needs: KiCad's default schematic theme paints a
    *cream* page (245, 244, 239) — 11 luminance units off white against
    ``thresh=16``. That clears today by 5 units, so a hardcoded white reference
    happens to work, but any theme a shade darker would read as all-ink,
    ``getbbox()`` would return the whole page, and the crop would silently
    become a no-op. Once the drawing sheet is excluded the page corner is
    background by construction, so sampling it is safe.
    """
    try:
        from PIL import Image, ImageChops
    except ImportError:
        return {"ok": False, "reason": _NO_PILLOW}
    try:
        with Image.open(src) as im:
            rgb = im.convert("RGB")
            ref = rgb.getpixel((0, 0)) if bg_color == "auto" else bg_color
            bg = Image.new("RGB", rgb.size, ref)
            mask = ImageChops.difference(rgb, bg).convert("L").point(
                lambda p: 255 if p > thresh else 0)
            bbox = mask.getbbox()
            if bbox is None:                       # blank (e.g. an empty layer)
                rgb.save(dst)
                return {"ok": True, "blank": True}
            x0, y0, x1, y1 = bbox
            w, h = rgb.size
            box = (max(0, x0 - pad_px), max(0, y0 - pad_px),
                   min(w, x1 + pad_px), min(h, y1 + pad_px))
            rgb.crop(box).save(dst)
        return {"ok": True}
    except Exception as exc:    # noqa: BLE001 — PIL surfaces many error kinds
        return {"ok": False, "reason": f"PIL autocrop failed: {exc}"}


# ---------------------------------------------------------------------------
# SR-2146 — pours that hide tracks.
#
# KiCad's PDF plot draws a filled zone as opaque copper. In a composite plot the
# layers stack, so a B.Cu ground pour paints over every F.Cu track under it and
# a fab-clean routed board reads as "largely unrouted" (the round-5 judges, all
# three of them, both orientations). kicad-cli has no translucent-zone or
# zone-fill-off switch, so the board is plotted twice — once as-is and once
# from a copy with every ``filled_polygon`` removed — and the two rasters are
# alpha-blended: ``pour_alpha`` of the as-built plot over the no-fill plot.
# Pixels a zone does not touch are identical in both plots, so silk, pads,
# tracks outside pours and the outline come through unchanged; inside a pour
# the fill becomes a tint and the tracks under it (on any layer, including the
# pour's own net) stay drawn.
# ---------------------------------------------------------------------------
_SEXPR_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')
_SEXPR_HEAD = re.compile(r"\(\s*([A-Za-z_][\w.]*)")


_FP_OWN_LAYER = re.compile(r'\(layer\s+"([^"]+)"\)')


def _is_back_footprint(text: str, start: int) -> bool:
    """True when the ``(footprint …`` opening at ``start`` is mounted on the
    back: its own ``(layer "B.Cu")`` is the first layer token after the head
    (pads and graphics, which carry their own, come later in the item)."""
    m = _FP_OWN_LAYER.search(text, start)
    return bool(m) and m.group(1) == "B.Cu"


def _strip_pcb_items(text: str, *, zone_fills: bool = False,
                     tracks: bool = False, back_footprints: bool = False) -> str:
    """Return ``text`` (a ``.kicad_pcb``) with items removed.

    ``zone_fills`` drops every ``(filled_polygon …)`` (the zone outline and its
    settings stay, so the board is otherwise the same board); ``tracks`` drops
    the top-level ``(segment …)`` / ``(arc …)`` track items (``gr_arc`` and
    footprint graphics are different heads and are kept; vias are kept).
    ``back_footprints`` (SR-2544) drops every top-level ``(footprint …)`` mounted
    on ``B.Cu`` — pads, silk, fab and courtyard together.
    String-aware so a ``(`` inside a quoted property cannot desync the depth.
    """
    drop_any = {"filled_polygon"} if zone_fills else set()
    drop_top = {"segment", "arc"} if tracks else set()
    if not drop_any and not drop_top and not back_footprints:
        return text
    spans: list[tuple[int, int]] = []
    stack: list[tuple[int, bool]] = []      # (start offset, dropping?)
    for m in _SEXPR_TOKEN.finditer(text):
        tok = m.group(0)
        if tok == "(":
            hm = _SEXPR_HEAD.match(text, m.start())
            head = hm.group(1) if hm else ""
            depth = len(stack)
            drop = head in drop_any or (depth == 1 and head in drop_top) or (
                back_footprints and depth == 1 and head == "footprint"
                and _is_back_footprint(text, m.start()))
            stack.append((m.start(), drop))
        elif tok == ")":
            if not stack:
                continue
            start, drop = stack.pop()
            if drop and not any(d for _, d in stack):
                spans.append((start, m.end()))
    if not spans:
        return text
    out, prev = [], 0
    for a, b in spans:
        out.append(text[prev:a])
        prev = b
    out.append(text[prev:])
    return "".join(out)


def _pcb_variant(pcb: Path, workdir: Path, tag: str, *, zone_fills: bool,
                 tracks: bool, back_footprints: bool = False) -> Path:
    """Write a stripped copy of ``pcb`` (same file name, own subdir, with the
    project file next to it so plot settings resolve the same way)."""
    d = workdir / tag
    d.mkdir(parents=True, exist_ok=True)
    dst = d / pcb.name
    dst.write_text(_strip_pcb_items(pcb.read_text(encoding="utf-8"),
                                    zone_fills=zone_fills, tracks=tracks,
                                    back_footprints=back_footprints),
                   encoding="utf-8")
    pro = pcb.with_suffix(".kicad_pro")
    if pro.is_file():
        shutil.copy(pro, d / pro.name)
    return dst


def _content_box(rgb, *, pad_px: int = 12, thresh: int = 16):
    """The ``_autocrop_png`` box (non-white content + margin), or None."""
    from PIL import Image, ImageChops
    bg = Image.new("RGB", rgb.size, (255, 255, 255))
    mask = ImageChops.difference(rgb, bg).convert("L").point(
        lambda p: 255 if p > thresh else 0)
    bbox = mask.getbbox()
    if bbox is None:
        return None
    x0, y0, x1, y1 = bbox
    w, h = rgb.size
    return (max(0, x0 - pad_px), max(0, y0 - pad_px),
            min(w, x1 + pad_px), min(h, y1 + pad_px))


def _changed_px(a, b, thresh: int = 32) -> int:
    """Pixels whose largest channel difference between ``a`` and ``b`` exceeds
    ``thresh`` (images of equal size)."""
    from PIL import ImageChops
    diff = ImageChops.difference(a, b)
    r, g, bl = diff.split()
    mx = ImageChops.lighter(ImageChops.lighter(r, g), bl)
    return sum(mx.point(lambda p: 255 if p > thresh else 0).histogram()[255:])


# ---------------------------------------------------------------------------
# SR-2544 — back-side parts drawn over front-side parts.
#
# The composite plot stacks every layer as seen from the top, so a decoupling
# cap on B.Cu under a QFN is drawn — pads, silk, fab outline, reference — on
# top of the QFN, and a legal two-sided placement reads as parts piled on each
# other. ``front_only`` plots the composite from a copy of the board without
# its back-side footprints and without the back silk and fab layers (copper
# on every layer stays); the back-side parts are drawn on the ``B.Cu`` panel
# instead. ``side_check`` counts what the image would otherwise conflate.
# ---------------------------------------------------------------------------
_FRONT_NONCU_LAYERS = "F.SilkS,F.Mask,B.Mask,F.Fab,Edge.Cuts"
_BACK_PART_LAYERS = "B.SilkS,B.CrtYd"
_INVALID_LAYER = re.compile(r"Invalid layer name '([^']*)'")
_NUM = r"(-?\d+(?:\.\d+)?)"
_FP_AT = re.compile(r"\(at\s+" + _NUM + r"\s+" + _NUM + r"(?:\s+" + _NUM + r")?\)")
_FP_REF = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_FP_PT = re.compile(r"\((?:start|end|xy|center|mid)\s+" + _NUM + r"\s+" + _NUM + r"\)")
_FP_SIZE = re.compile(r"\(size\s+" + _NUM + r"\s+" + _NUM + r"\)")


def _sexpr_children(text: str, start: int, end: int):
    """``(head, start, end)`` of each direct child list of the list that opens
    at ``start`` (string-aware, like ``_strip_pcb_items``)."""
    stack: list[int] = []
    for m in _SEXPR_TOKEN.finditer(text, start, end):
        tok = m.group(0)
        if tok == "(":
            stack.append(m.start())
        elif tok == ")" and stack:
            s0 = stack.pop()
            if len(stack) == 1:
                hm = _SEXPR_HEAD.match(text, s0)
                yield (hm.group(1) if hm else ""), s0, m.end()


def _footprint_boxes(text: str) -> list[dict]:
    """``[{ref, side, box}]`` per footprint of a ``.kicad_pcb``: ``side`` is
    ``"F"`` / ``"B"`` and ``box`` the board-frame bounding box (mm) of its
    courtyard, or of its pads when it draws no courtyard."""
    import math
    out = []
    for head, a, b in _sexpr_children(text, text.index("("), len(text)):
        if head != "footprint":
            continue
        at = _FP_AT.search(text, a, b)
        if not at:
            continue
        fx, fy, rot = float(at.group(1)), float(at.group(2)), float(at.group(3) or 0)
        crt, pads = [], []
        for h, c, d in _sexpr_children(text, a, b):
            item = text[c:d]
            if h.startswith("fp_") and ".CrtYd" in item:
                crt += [(float(x), float(y)) for x, y in _FP_PT.findall(item)]
            elif h == "pad":
                pa, sz = _FP_AT.search(item), _FP_SIZE.search(item)
                if pa and sz:
                    px, py = float(pa.group(1)), float(pa.group(2))
                    r = max(float(sz.group(1)), float(sz.group(2))) / 2
                    pads += [(px - r, py - r), (px + r, py + r)]
        pts = crt or pads
        if not pts:
            continue
        co, si = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        xs = [fx + x * co + y * si for x, y in pts]
        ys = [fy - x * si + y * co for x, y in pts]
        ref = _FP_REF.search(text, a, b)
        out.append({"ref": ref.group(1) if ref else "?",
                    "side": "B" if _is_back_footprint(text, a) else "F",
                    "box": (min(xs), min(ys), max(xs), max(ys))})
    return out


def _front_back_overlaps(text: str) -> dict:
    """Back-side footprints, and the (front, back) pairs whose courtyards
    overlap in plan view — legal on the board, a pile-up in a one-panel plot."""
    fps = _footprint_boxes(text)
    front = [f for f in fps if f["side"] == "F"]
    back = [f for f in fps if f["side"] == "B"]
    pairs = [[f["ref"], k["ref"]] for f in front for k in back
             if f["box"][0] < k["box"][2] and k["box"][0] < f["box"][2]
             and f["box"][1] < k["box"][3] and k["box"][1] < f["box"][3]]
    return {"back_footprints": len(back), "front_back_overlaps": len(pairs),
            "pairs": sorted(pairs)[:20]}


class _PcbPlotter:
    """One ``render_pcb`` call's plotting state: ``kicad-cli pcb export pdf`` →
    ``pdftoppm`` in a scratch dir, plus the stripped board copies SR-2146 needs."""

    def __init__(self, pcb: Path, workdir: Path, *, dpi: int, crop: bool,
                 pour_alpha: float | None, track_check: bool) -> None:
        self.pcb, self.workdir, self.dpi, self.crop = pcb, workdir, dpi, crop
        self.pour_alpha, self.track_check = pour_alpha, track_check
        self.cli = KiCadCli()
        self.pdftoppm = _require_pdftoppm()
        self._n = 0
        self._variants: dict[str, Path] = {}

    def plot(self, src: Path, layers: str | None, *, border: bool) -> dict:
        """``src`` → PDF → first-page PNG in the scratch dir; ``{ok, png}``."""
        self._n += 1
        pdf_path = self.workdir / f"view{self._n}.pdf"
        if layers is None:
            r = self.cli.export_pcb_pdf(src, pdf_path, include_border=border)
        else:
            r = self.cli.export_pcb_pdf(src, pdf_path, layers=layers,
                                        mode="single", include_border=border)
        if not r.ok or not pdf_path.exists():
            return {"ok": False, "reason": f"kicad-cli pcb export pdf failed: {r.stderr}"}
        if layers is not None and (unknown := _INVALID_LAYER.findall(f"{r.stdout}\n{r.stderr}")):
            # KiCad plots the layers it knows and exits 0
            return {"ok": False, "reason": f"not a layer of KiCad: {', '.join(unknown)}"}
        prefix = self.workdir / f"page{self._n}"
        try:
            pp = subprocess.run(
                [*self.pdftoppm, "-r", str(self.dpi), "-png", str(pdf_path), str(prefix)],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=_RENDER_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "ok": False,
                "reason": (
                    f"{pdf_png.engine(self.pdftoppm)} timed out after {_RENDER_TIMEOUT_S:g}s: "
                    f"{_decode_stream(exc.stderr)}"
                ),
            }
        if pp.returncode != 0:
            return {"ok": False, "reason": f"{pdf_png.engine(self.pdftoppm)} failed: {pp.stderr}"}
        pages = sorted(self.workdir.glob(f"page{self._n}-*.png"))
        if not pages:
            return {"ok": False, "reason": "no PNG produced"}
        for p in pages[1:]:
            p.unlink(missing_ok=True)
        return {"ok": True, "png": pages[0]}

    def emit(self, layers: str | None, dst: Path, *, border: bool) -> dict:
        """Historical path: export ``layers`` (None ⇒ the default full layer
        set) → PDF → PNG → optional autocrop, copied to ``dst``."""
        pl = self.plot(self.pcb, layers, border=border)
        if not pl["ok"]:
            return pl
        raw = pl["png"]
        if self.crop:
            cropped = self.workdir / "crop.png"
            cr = _autocrop_png(raw, cropped)
            if not cr["ok"]:
                return cr
            raw = cropped
        shutil.copy(raw, dst)
        return {"ok": True}

    def _variant(self, *, zone_fills: bool, tracks: bool, back: bool = False) -> Path:
        if not (zone_fills or tracks or back):
            return self.pcb
        tag = f"v_fill{int(not zone_fills)}_trk{int(not tracks)}" + ("_front" if back else "")
        if tag not in self._variants:
            self._variants[tag] = _pcb_variant(self.pcb, self.workdir, tag,
                                               zone_fills=zone_fills, tracks=tracks,
                                               back_footprints=back)
        return self._variants[tag]

    def _load(self, src: Path, layers: str | None, *, border: bool) -> dict:
        from PIL import Image
        pl = self.plot(src, layers, border=border)
        if not pl["ok"]:
            return pl
        with Image.open(pl["png"]) as im:
            return {"ok": True, "img": im.convert("RGB")}

    def view(self, layers: str | None, *, border: bool, tracks: bool = True,
             box=None, front: bool = False) -> dict:
        """The shown image for ``layers`` (blended when ``pour_alpha`` is set)
        plus the no-pour reference plot and the crop box, as PIL images.
        ``front`` plots the board without its back-side footprints (SR-2544)."""
        from PIL import Image
        f = self._load(self._variant(zone_fills=False, tracks=not tracks, back=front),
                       layers, border=border)
        if not f["ok"]:
            return f
        full, nofill = f["img"], None
        if self.pour_alpha is not None or self.track_check:
            n = self._load(self._variant(zone_fills=True, tracks=not tracks, back=front),
                           layers, border=border)
            if not n["ok"]:
                return n
            nofill = n["img"]
        if self.crop:
            box = box or _content_box(full)
            if box is not None:
                full = full.crop(box)
                nofill = nofill.crop(box) if nofill is not None else None
        if nofill is not None and nofill.size != full.size:
            nofill = nofill.resize(full.size)
        shown = full
        if self.pour_alpha is not None:
            shown = Image.blend(nofill, full, float(self.pour_alpha))
        return {"ok": True, "shown": shown, "nofill": nofill, "box": box}

    def track_visibility(self, v: dict, *, border: bool, layers: str | None = None,
                         front: bool = False) -> dict:
        """Pixels the tracks change in the shown composite ``v`` over the same
        count on the no-pour plot (see ``render_pcb``'s ``track_check``)."""
        bare = self.view(layers, border=border, tracks=False, box=v["box"], front=front)
        if not bare["ok"]:
            return bare
        b_shown = bare["shown"].resize(v["shown"].size)
        b_ref = bare["nofill"].resize(v["nofill"].size)
        vis = _changed_px(v["shown"], b_shown)
        ref_px = _changed_px(v["nofill"], b_ref)
        return {"ok": True, "visible_px": vis, "reference_px": ref_px,
                "fraction": round(vis / ref_px, 3) if ref_px else None}


def render_pcb(
    pcb_path: Path | str,
    out_png: Path | str | None = None,
    *,
    dpi: int = 150,
    crop: bool = False,
    per_layer: bool = False,
    pour_alpha: float | None = None,
    track_check: bool = False,
    front_only: bool = False,
    side_check: bool = False,
    layers: str | None = None,
) -> dict:
    """Render a ``.kicad_pcb`` to PNG at ``dpi`` resolution.

    If ``out_png`` is ``None``, writes ``<pcb_stem>.pcb.png`` next to the pcb file.

    By default renders the composite board on the sheet (frame + title block),
    exactly as before. Options focus the view:

    * ``crop=True`` — plot the board *without* the sheet frame and auto-trim to
      the ``Edge.Cuts`` outline, so the board is **centered and fills the frame**
      (no A4 whitespace, no top-left corner placement) regardless of where it
      sits on the page. Small boards: bump ``dpi`` for detail.
    * ``per_layer=True`` — additionally emit **one PNG per copper layer**
      (``F.Cu`` / ``In*.Cu`` / ``B.Cu``), each a board checkplot with the
      outline, written next to ``out_png`` as ``<stem>_<Layer>.png``. Pair with
      ``crop=True`` to trim each to the board. (Makes the via story explicit — a
      net routed entirely on top leaves the ``B.Cu`` image empty.)
    * ``pour_alpha=0.35`` (SR-2146) — draw filled zones (pours) at that opacity
      instead of solid, so tracks under a pour stay visible on **every** copper
      layer. KiCad plots a pour as opaque copper and stacks layers, so without
      this a B.Cu ground pour paints over every F.Cu track and a fully routed
      board looks unrouted. Applies to the composite and the per-layer PNGs.
      ``None`` (default) is the historical solid plot.
    * ``track_check=True`` (SR-2146) — measure how much of the routing the
      composite actually shows: ``track_visibility = {visible_px, reference_px,
      fraction}``, where ``visible_px`` counts pixels that change when the
      tracks are deleted from the board and ``reference_px`` counts the same on
      a plot with every pour removed (nothing can hide a track there).
      ``fraction`` near 1 ⇒ the image shows the routing; a solid pour hiding
      the other side's tracks drives it toward 0. ``None`` when the board has
      no tracks.
    * ``front_only=True`` (SR-2544) — the composite is the board **seen from the
      front**: every copper layer, but only the front side's footprints, silk
      and fab. Back-side footprints (pads and graphics) are left out of
      it, and with ``per_layer`` they are drawn on the ``B.Cu`` PNG with their
      silk and courtyard outline instead (as seen from the top, so not mirrored: a
      back-side reference reads reversed). Without it a cap on ``B.Cu`` under
      an IC is plotted on top of the IC and reads as two parts in one place.
    * ``side_check=True`` (SR-2544) — ``side_overlap = {back_footprints,
      front_back_overlaps, pairs, back_px}``: the back-side footprints, the
      (front ref, back ref) pairs whose courtyards overlap in plan view, and
      ``back_px`` — the pixels the back-side footprints change in the
      composite as shown (0 with ``front_only``, which does not plot them).
      ``front_back_overlaps > 0`` with ``back_px > 0`` ⇒ the image draws parts
      from both sides over each other.
    * ``layers="F.Cu,F.Mask,F.SilkS,Edge.Cuts"`` (#1180) — the layers of the
      composite, a later one drawn over an earlier one. By default ``F.Fab`` lies
      over ``F.SilkS``, so part values cross the references; this set leaves them
      out. Every other option works on the chosen layers (with ``front_only`` they
      replace its own list); the ``per_layer`` PNGs are what they are without it. A
      name KiCad does not know is refused.

    Returns ``{ok, png_path, dpi}`` (default) plus ``layers: {layer: path}``
    when ``per_layer``, ``track_visibility`` when ``track_check`` and
    ``side_overlap`` when ``side_check``. With every option off the output is
    byte-identical to the historical render.
    """
    pcb = Path(pcb_path).resolve()
    if not pcb.is_file():
        return {"ok": False, "reason": f"PCB not found: {pcb}"}
    if why := _refused(pour_alpha, track_check=track_check, front_only=front_only,
                       side_check=side_check):
        return {"ok": False, "reason": why}

    out = Path(out_png).resolve() if out_png else pcb.with_suffix(".pcb.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    legacy = pour_alpha is None and not (track_check or front_only or side_check)

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_render_") as td:
        pl = _PcbPlotter(pcb, Path(td), dpi=dpi, crop=crop,
                         pour_alpha=pour_alpha, track_check=track_check)
        # Main composite. With every option off this takes the historical
        # default path (full layer set + sheet frame) ⇒ byte-identical output.
        comp_layers = layers or None
        if front_only and not layers:
            comp_layers = ",".join(pl.cli.pcb_copper_layers(pcb)) + "," + _FRONT_NONCU_LAYERS
        if legacy:
            m = pl.emit(comp_layers, out, border=not crop)
        else:
            m = pl.view(comp_layers, border=not crop, front=front_only)
            if m["ok"]:
                m["shown"].save(out)
        if not m["ok"]:
            return m
        result = {"ok": True, "png_path": str(out), "dpi": dpi}
        if pour_alpha is not None:
            result["pour_alpha"] = float(pour_alpha)
        if front_only:
            result["front_only"] = True
        if track_check:
            tv = pl.track_visibility(m, border=not crop, layers=comp_layers,
                                     front=front_only)
            if not tv.pop("ok"):
                return {"ok": False, **tv}
            result["track_visibility"] = tv
        sides = _front_back_overlaps(pcb.read_text(encoding="utf-8")) \
            if (side_check or front_only) else {}
        if side_check:
            back_px = 0
            if not front_only and sides["back_footprints"]:
                fr = pl.view(comp_layers, border=not crop, front=True, box=m["box"])
                if not fr["ok"]:
                    return fr
                back_px = _changed_px(m["shown"], fr["shown"].resize(m["shown"].size))
            result["side_overlap"] = {**sides, "back_px": back_px}

        if per_layer:
            layer_paths: dict[str, str] = {}
            for layer in pl.cli.pcb_copper_layers(pcb):
                dst = out.with_name(f"{out.stem}_{layer.replace('.', '_')}.png")
                # per-layer checkplots are always board views (no sheet frame)
                extra = _BACK_PART_LAYERS + "," if (
                    front_only and layer == "B.Cu" and sides["back_footprints"]) else ""
                if pour_alpha is None:
                    ok = pl.emit(f"{layer},{extra}Edge.Cuts", dst, border=False)["ok"]
                else:
                    lv = pl.view(f"{layer},{extra}Edge.Cuts", border=False)
                    ok = lv["ok"]
                    if ok:
                        lv["shown"].save(dst)
                if ok:
                    layer_paths[layer] = str(dst)
            result["layers"] = layer_paths

    return result
