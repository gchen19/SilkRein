"""FootprintExtraction → ``.kicad_mod``, plus the review sheet (Phase 10b, #573).

:func:`build_footprint_from_extraction` has three sources of copper, and says which
one it used in ``BuildResult.copper_source``:

* ``extracted`` — ``pads[]`` lists every pad. Exactly those are placed
  (:mod:`.explicit_land`), for any package family.
* ``calculated`` — the datasheet prints a package drawing but no land pattern;
  :mod:`.land_pattern_calc` works the lands out per IPC-7351 and a parametric
  generator draws them.
* ``parametric`` — one representative side was extracted (or a ball grid): the
  rest follows from the package's symmetry, with a warning.

Anything else is refused with ``BuildResult(ok=False, ...)``: pads missing from the
list, or an extraction that contradicts itself (:mod:`.consistency`). Lands are
never made up. After writing, the copper in the file is compared with the
extraction.

Frame: mm, top view, +Y down. A dual-row package's rows lie on -X and +X with pin 1
at the top left; ``body_mm.length`` is the longer side of the body, whichever way it
lies.

The review-sheet helpers render the emitted footprint to SVG via
``kicad-cli fp export svg`` and rasterize the source-page of the datasheet
to PNG via ``pdftoppm``, then lay them side-by-side in a tiny static HTML
so a human reviewer can eyeball the extraction against the land-pattern
figure without a KiCad install.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkrein.core.unrun_check import TOOL_FAILURES, mark
from silkrein.parts.extraction import families as fam_rules
from silkrein.parts.extraction.consistency import (
    Issue,
    check_extraction_consistency,
    compare_built_to_extraction,
)
from silkrein.parts.extraction.explicit_land import (
    add_board_features,
    ball_axes,
    build_land,
    plan_land,
)
from silkrein.parts.extraction.exposed_pad import exposed_pad_number
from silkrein.parts.extraction.families import family_prefix as _family_prefix
from silkrein.parts.extraction.families import normalize_family as _normalize_family
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_set import classify, complete_from_row, prepare_pads
from silkrein.parts.footprints import (
    bga,
    dip,
    lqfp,
    qfn,
    save_to_pretty,
    soic,
    sot23,
    twopad,
)

# --- BuildResult ------------------------------------------------------------


@dataclass
class BuildResult:
    """Outcome of :func:`build_footprint_from_extraction`.

    ``ok`` is True iff a ``.kicad_mod`` was written and its copper is the
    extraction's. Otherwise ``error`` carries a short diagnostic and ``path``
    stays ``None``.

    ``warnings`` collects what does not stop the build but a reviewer should
    see: what was assumed, repaired or simplified, odd values, and what the pad
    overlap check and KiCad's DRC found in the file. ``issues`` has the same
    findings of the consistency checks as ``{kind, severity, detail}``.
    """
    ok: bool
    path: Optional[Path] = None
    family_matched: Optional[str] = None
    family_canonical: Optional[str] = None
    kicad_mod_bytes: Optional[bytes] = None
    error: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    # Set when the lands were calculated from a package drawing (issue #463):
    # :func:`.land_pattern_calc.apply_package_drawing`'s report.
    land_pattern: dict | None = None
    # "extracted" | "calculated" | "parametric"; None when nothing was built (#573).
    copper_source: str | None = None
    issues: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "land_pattern": self.land_pattern,
            "copper_source": self.copper_source,
            "warnings": list(self.warnings),
            "issues": list(self.issues),
            "path": str(self.path) if self.path else None,
            "family_matched": self.family_matched,
            "family_canonical": self.family_canonical,
            "error": self.error,
        }


class _DispatchError(ValueError):
    """The extraction does not hold what its family's generator needs —
    surfaced as a ``BuildResult(ok=False, ...)`` to the caller."""


# --- entry point ------------------------------------------------------------


def build_footprint_from_extraction(
    extraction: FootprintExtraction,
    out_path: Path | str,
    *,
    namespace: str = "kicad_mcp_extracted",  # noqa: ARG001  (reserved for future library tagging)
    run_kicad_drc: bool = True,
) -> BuildResult:
    """Emit a ``.kicad_mod`` from ``extraction`` at ``out_path``, or beside it when a file
    that is not ours to replace is there (``result.path`` and a warning say so, #59).

    ``out_path`` is the destination ``.kicad_mod`` file (its parent is
    created if missing; passing a ``.pretty`` directory as parent is
    recommended so ``kicad-cli`` can load the library directly).

    A complete ``pads[]`` is placed as it is for every package family; a family
    name no rule knows only earns a warning. Calculated lands, one representative
    side and ball grids go through the parametric generators, so they need a family
    that has one: chips, SOT-23, the SO, DIP, SON/DFN, QFN/LGA and QFP families and
    BGAs. See the module docstring for what is refused.
    """
    fam = _normalize_family(extraction.package_family)
    result = BuildResult(ok=False, family_canonical=fam)
    from silkrein.parts.extraction import land_pattern_calc as lpc
    try:
        extraction, result.land_pattern = lpc.apply_package_drawing(extraction, fam)
    except lpc.LandPatternError as exc:
        result.error = f"land-pattern calculation failed: {exc}"
        return result
    result.family_matched = fam_rules.matched_label(fam)

    issues = check_extraction_consistency(extraction)
    try:
        _refuse_empty(extraction, fam)
        errors = [i.detail for i in issues if i.severity == "error"]
        if errors:
            raise _DispatchError("; ".join(errors))
        fp, complete, result.copper_source, notes = _make_footprint(
            extraction, fam, result.land_pattern)
    except ValueError as exc:       # a generator's refusal is the caller's answer, not a crash
        result.error = str(exc)
        result.copper_source = None
        return _with_issues(result, issues)
    issues += [Issue(kind, "warning", text) for kind, text in notes]

    out_path = Path(out_path)
    parent = out_path.parent
    stem = out_path.stem or _footprint_name(extraction, fam)
    parent.mkdir(parents=True, exist_ok=True)
    kept: list[str] = []
    written = save_to_pretty(
        fp, parent, filename=stem, part=extraction.part_number, notes=kept)

    built = compare_built_to_extraction(written, complete)
    issues += [i for i in built if i not in issues]
    wrong = [i.detail for i in built if i.severity == "error"]
    if wrong:
        written.unlink()            # nobody should pick up copper known to be wrong
        result.error = "; ".join(wrong)
        result.copper_source = None
        return _with_issues(result, issues)

    result = _with_issues(result, issues)
    result.warnings += kept + _check_written(written, run_kicad_drc=run_kicad_drc)
    result.ok = True
    result.path = written
    result.kicad_mod_bytes = written.read_bytes()
    return result


def _with_issues(result: BuildResult, issues: list[Issue]) -> BuildResult:
    result.issues = [i.to_dict() for i in issues]
    result.warnings = list(dict.fromkeys(i.detail for i in issues if i.severity == "warning"))
    return result


def _is_bare_grid(e: FootprintExtraction, fam: str) -> bool:
    """A ball grid that says every place by itself, whatever the maker calls the package.
    Not under the name of a package with rows of leads: one of the two is misread."""
    prefix = _family_prefix(fam)
    grid = prefix in fam_rules.BGA_PREFIXES or prefix.endswith("LGA")
    return not e.pads and e.ball_grid is not None and (
        grid or not (fam_rules.is_known(fam) or fam_rules.is_coded(fam)))


def _refuse_empty(e: FootprintExtraction, fam: str) -> None:
    """An extraction without pads has nothing to place; say what is missing."""
    if e.pads or _is_bare_grid(e, fam):
        return
    if _family_prefix(fam) in fam_rules.BGA_PREFIXES:
        msg = ("BGA dispatch requires extraction.ball_grid (rows/cols/pitch/"
               "ball_diameter_mm) or every ball in pads[]")
        raise _DispatchError(msg)
    if not fam_rules.is_known(fam):
        msg = f"unsupported family: {e.package_family} (and the extraction lists no pads)"
        raise _DispatchError(msg)
    msg = f"extraction has empty pads[]; the lead pads of {fam} are not made up"
    raise _DispatchError(msg)


def _make_footprint(
    e: FootprintExtraction, fam: str, report: dict | None,
) -> tuple[Any, FootprintExtraction, str, list[tuple[str, str]]]:
    """``(footprint, the extraction with every pad it was built from, copper
    source, notes)``. ``report`` is the land calculation's, if there was one."""
    prepared = prepare_pads(e).extraction
    sides = fam_rules.sides(fam)
    status = classify(prepared, sides=sides)
    notes: list[tuple[str, str]] = []
    if not fam_rules.is_known(fam):
        notes.append(("unknown_family", (f"no rule knows the package family {e.package_family!r}; "
                                        f"the extracted pads were placed as they are")))
    if _is_bare_grid(e, fam) or (
            _family_prefix(fam) in fam_rules.BGA_PREFIXES and status.status != "complete"):
        fp = _dispatch_bga(e, fam)
        return (fp, e.model_copy(update={"pads": []}), "parametric",
                notes + add_board_features(fp, e))

    if status.status == "representative":
        prepared = complete_from_row(prepared, sides=sides)
        notes.append(("continued", (f"{status.reason}; the rest was continued by symmetry, check "
                                   f"it against the datasheet's land pattern")))
    land = plan_land(prepared, fam)
    notes += land.notes
    source = ("calculated" if report is not None
              else "extracted" if status.status == "complete" else "parametric")
    dispatch = _generator_for(fam)
    if source == "extracted" or dispatch is None or e.mechanical_holes:
        fp, more = build_land(land, name=_footprint_name(e, fam),
                              description=f"Extracted {e.part_number} ({fam})",
                              tags=f"{fam} extracted")
        return fp, prepared, source, notes + more
    fp = dispatch(land.extraction, fam, _land_style(land.extraction, report))
    notes += [("thermal_vias", note) for note in fp.notes]
    if report is not None and sides == 4 and land.body[2] != land.body[3]:
        notes.append(("equal_split", ("the pins of this rectangular package were split evenly over "
                                     "its four sides; check that against the drawing")))
    return fp, prepared, source, notes + add_board_features(fp, land.extraction)


def _check_written(written: Path, *, run_kicad_drc: bool) -> list[str]:
    """Two checks of the file, both reported and neither fatal: pad overlap
    (fast, always) and ``kicad-cli pcb drc`` on a one-net-per-pad board (about a
    second; clearance, layers and exact shapes). ``run_kicad_drc=False`` skips
    the second, for tests and bulk runs."""
    from silkrein.parts.footprints import check_kicad_mod
    warnings: list[str] = []
    try:
        warnings += [f"pad overlap (bbox): {ov.short_str()} (would short "
                     f"different nets if pads belong to different signals)"
                     for ov in check_kicad_mod(written)]
    except Exception as e:
        warnings.append(f"pad-overlap validator failed to parse output: {e}")
        warnings += mark({}, e, expected=(OSError, ValueError), what="pad-overlap validator")

    if run_kicad_drc:
        from silkrein.parts.footprints import run_drc
        try:
            drc_res = run_drc(written)
            if not drc_res.checked:
                warnings.append(f"kicad-cli pcb drc did not check this footprint: "
                                f"{drc_res.error}")
            else:
                warnings += [f"kicad-cli pcb drc [{v.kind}]: {v.description}"
                             for v in drc_res.hard_violations()]
        except FileNotFoundError:
            # kicad-cli isn't on PATH at all. Skip silently.
            pass
        except Exception as e:
            warnings.append(
                f"kicad-cli DRC wrapper failed: {type(e).__name__}: {e}"
            )
            warnings += mark({}, e, expected=(*TOOL_FAILURES, ValueError),
                             what="generated-footprint DRC")
    return warnings


# --- parametric generators --------------------------------------------------
#
# Each takes a complete extraction in the usual pose (calculated lands, or one side
# continued by complete_from_row) and reads its generator's dimensions off the pads.


def _generator_for(fam: str) -> Callable[[FootprintExtraction, str, dict], Any] | None:
    prefix = _family_prefix(fam)
    if fam in fam_rules.TWOPAD_FAMILIES:
        return _dispatch_twopad
    if fam in fam_rules.SOT23_FAMILIES:
        return _dispatch_sot23
    if prefix in fam_rules.SOIC_PREFIXES | fam_rules.DUAL_NO_LEAD_PREFIXES:
        return _dispatch_soic
    if prefix in fam_rules.DIP_PREFIXES:
        return _dispatch_dip
    if prefix in fam_rules.LQFP_PREFIXES | fam_rules.QFN_PREFIXES:
        return _dispatch_quad
    return None


def _body_sides(e: FootprintExtraction, fam: str) -> tuple[float, float]:
    """The body's extent along X and Y."""
    from silkrein.parts.extraction.explicit_land import body_box
    x0, y0, x1, y1 = body_box(e, fam)[0]
    return round(x1 - x0, 6), round(y1 - y0, 6)


def _common(e: FootprintExtraction, fam: str) -> dict[str, Any]:
    return {
        "name": _footprint_name(e, fam),
        "description": f"Extracted {e.part_number} ({fam})",
        "tags": f"{fam} extracted",
    }


def _land_style(e: FootprintExtraction, report: dict | None) -> dict[str, Any]:
    """Pad shape and courtyard of an SMD land; a calculated one brings the
    courtyard excess of its density level."""
    from silkrein.parts.footprints.writer import Pad
    shapes = {"roundrect": Pad.SHAPE_ROUNDRECT, "oval": Pad.SHAPE_OVAL}
    out: dict[str, Any] = {"pad_shape": shapes.get(e.pads[0].shape.lower(), Pad.SHAPE_RECT)}
    if report is not None:
        out["courtyard_clearance_mm"] = report["axes"]["x"]["courtyard_excess_mm"]
    return out


def _exposed_pad(e: FootprintExtraction) -> dict[str, Any]:
    ep = e.exposed_pad
    if ep is None:
        return {}
    return {
        "ep_size_mm": float(ep.size_mm[0]), "ep_size_y_mm": float(ep.size_mm[1]),
        "ep_offset_mm": (float(ep.position_mm[0]), float(ep.position_mm[1])),
        "ep_number": exposed_pad_number(e), "ep_mask_mm": ep.mask_opening_mm,
        "thermal_vias": bool(ep.thermal_via_recommended),
    }


def _pitch(e: FootprintExtraction) -> float:
    if e.pitch_mm is None:
        msg = f"{e.package_family}: a land that is not fully listed needs pitch_mm"
        raise _DispatchError(msg)
    return float(e.pitch_mm)


def _dispatch_twopad(e: FootprintExtraction, fam: str, style: dict[str, Any]) -> Any:
    left = min(e.pads, key=lambda p: p.position_mm[0])
    body_x, body_y = _body_sides(e, fam)
    return twopad(
        body_length_mm=body_x, body_width_mm=body_y,
        pad_length_mm=left.size_mm[0], pad_width_mm=left.size_mm[1],
        pad_pitch_mm=-2.0 * left.position_mm[0], **_common(e, fam), **style)


def _dispatch_sot23(e: FootprintExtraction, fam: str, style: dict[str, Any]) -> Any:
    one, two, three = (next(p for p in e.pads if p.number == n) for n in "123")
    body_x, body_y = _body_sides(e, fam)
    return sot23(
        pin12_span_mm=two.position_mm[1] - one.position_mm[1],
        row_span_mm=three.position_mm[0] - one.position_mm[0],
        pad_length_mm=one.size_mm[0], pad_width_mm=one.size_mm[1],
        body_length_mm=body_y, body_width_mm=body_x, **_common(e, fam), **style)


def _dispatch_soic(e: FootprintExtraction, fam: str, style: dict[str, Any]) -> Any:
    first = next(p for p in e.pads if p.number == "1")
    body_x, body_y = _body_sides(e, fam)
    return soic(
        pincount=len(e.pads), pitch_mm=_pitch(e),
        pad_length_mm=first.size_mm[0], pad_width_mm=first.size_mm[1],
        pad_span_mm=-2.0 * first.position_mm[0],
        body_length_mm=body_x, body_width_mm=body_y,
        **_exposed_pad(e), **_common(e, fam), **style)


def _dispatch_dip(e: FootprintExtraction, fam: str, style: dict[str, Any]) -> Any:  # noqa: ARG001
    first = next(p for p in e.pads if p.number == "1")
    if first.size_mm[0] != first.size_mm[1]:
        msg = f"one row of {fam} was extracted with oval pads; every pad is needed to place them"
        raise _DispatchError(msg)
    body_x, body_y = _body_sides(e, fam)
    return dip(
        pincount=len(e.pads), pitch_mm=_pitch(e), row_spacing_mm=-2.0 * first.position_mm[0],
        pad_diameter_mm=first.size_mm[0], drill_diameter_mm=float(first.drill_mm or 0.0),
        body_length_mm=body_y, body_width_mm=body_x, **_common(e, fam))


def _dispatch_quad(e: FootprintExtraction, fam: str, style: dict[str, Any]) -> Any:
    by_number = {p.number: p for p in e.pads}
    first, below = by_number["1"], by_number[str(len(e.pads) // 4 + 1)]
    body_x, body_y = _body_sides(e, fam)
    make = lqfp if _family_prefix(fam) in fam_rules.LQFP_PREFIXES else qfn
    return make(
        pincount=len(e.pads), pitch_mm=_pitch(e),
        pad_length_mm=first.size_mm[0], pad_width_mm=first.size_mm[1],
        pad_span_mm=-2.0 * first.position_mm[0], pad_span_y_mm=2.0 * below.position_mm[1],
        body_size_mm=body_x, body_width_mm=body_y,
        **_exposed_pad(e), **_common(e, fam), **style)


def _dispatch_bga(e: FootprintExtraction, fam: str) -> Any:
    bg = e.ball_grid
    if bg is None:
        msg = ("BGA dispatch requires extraction.ball_grid (rows/cols/pitch/ball_diameter_mm): "
               "pads[] does not list every ball")
        raise _DispatchError(msg)
    letters, cols = ball_axes(e)
    grid_x, grid_y = (len(cols) - 1) * bg.pitch_mm, (len(letters) - 1) * bg.pitch_mm
    b = e.body_mm
    known = sorted(float(v) for v in ((b.length, b.width) if b else ()) if v)
    # body_mm only says which side is longer; the grid says which way that lies.
    body_x, body_y = None, None
    if known:
        short, long = known[0], known[-1]
        body_x, body_y = (short, long) if grid_y > grid_x else (long, short)
    try:
        return bga(
            rows=len(letters), cols=len(cols), first_row=letters[0], first_col=cols[0],
            pitch_mm=float(bg.pitch_mm), ball_diameter_mm=float(bg.ball_diameter_mm),
            # A land size the datasheet gives for one ball holds for all of them.
            pad_diameter_mm=float(e.pads[0].size_mm[0]) if e.pads else None,
            body_length_mm=body_x, body_width_mm=body_y,
            depopulated_balls=list(bg.depopulated_balls or []),
            # Signal names from the pinout pass, so the pads carry them (issue SR-255).
            signal_map={str(p.number): p.name for p in e.pins if p.number and p.name} or None,
            **_common(e, fam))
    except ValueError as exc:
        raise _DispatchError(str(exc)) from exc


def _footprint_name(e: FootprintExtraction, fam_canon: str) -> str:
    safe_pn = re.sub(r"[^A-Za-z0-9]+", "_", e.part_number).strip("_") or "PART"
    safe_fam = re.sub(r"[^A-Za-z0-9\-]+", "_", fam_canon)
    return f"{safe_pn}_{safe_fam}"


# --- SVG render -------------------------------------------------------------


def _kicad_cli() -> str:
    """Resolve a kicad-cli path. Delegates to the shared
    :func:`kicad_mcp.cli.find_kicad_cli` helper — PATH-first, with a
    macOS-default-location fallback."""
    from silkrein.core.cli import find_kicad_cli
    return find_kicad_cli()


def render_footprint_to_svg(kicad_mod_path: Path | str, out_svg: Path | str) -> Path:
    """Render a ``.kicad_mod`` to SVG via ``kicad-cli fp export svg``.

    ``kicad-cli`` operates on a ``.pretty`` library directory, not a single
    file, and writes SVG output into a directory (one file per rendered
    footprint). We stage the ``.kicad_mod`` into a temporary ``.pretty``
    dir when the source isn't already one, export, and move the resulting
    SVG to ``out_svg``.
    """
    src = Path(kicad_mod_path)
    if not src.is_file():
        raise FileNotFoundError(f".kicad_mod not found: {src}")
    out_svg = Path(out_svg)
    out_svg.parent.mkdir(parents=True, exist_ok=True)

    fp_name = src.stem
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pretty_dir = src.parent
        if pretty_dir.suffix != ".pretty":
            # Stage into a tmp .pretty so kicad-cli is happy.
            staged = tmp_dir / "staged.pretty"
            staged.mkdir()
            staged_mod = staged / src.name
            shutil.copyfile(src, staged_mod)
            pretty_dir = staged
        svg_out_dir = tmp_dir / "svgs"
        svg_out_dir.mkdir()
        res = subprocess.run(
            [_kicad_cli(), "fp", "export", "svg",
             "--output", str(svg_out_dir),
             "--footprint", fp_name,
             str(pretty_dir)],
            capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL,    # SR-2258: WinError 6, see cli.KiCadCli._run
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"kicad-cli fp export svg failed (rc={res.returncode}):\n"
                f"{res.stderr or res.stdout}"
            )
        svgs = list(svg_out_dir.glob("*.svg"))
        if not svgs:
            raise RuntimeError(
                "kicad-cli exited 0 but produced no SVG — "
                f"footprint name '{fp_name}' may not have matched anything"
            )
        shutil.copyfile(svgs[0], out_svg)
    return out_svg


# --- PDF-page rasterization -------------------------------------------------


def _render_pdf_page_to_png(
    pdf_path: Path, page: int, out_png: Path, *, dpi: int = 150,
) -> Path:
    """Rasterize page ``page`` (1-indexed) of ``pdf_path`` to ``out_png``.

    Uses ``pdftoppm`` from poppler (commonly preinstalled via homebrew). If
    the tool isn't available, raises ``FileNotFoundError`` — review-sheet
    callers handle this by omitting the datasheet image.
    """
    if not shutil.which("pdftoppm"):
        raise FileNotFoundError(
            "pdftoppm not found — install poppler (brew install poppler) "
            "for datasheet page rendering"
        )
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        # pdftoppm writes `<prefix>-<page>.png`. We pin the prefix and
        # single-page range (-f / -l both = page) so exactly one PNG lands.
        prefix = str(Path(tmp) / "page")
        res = subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi),
             "-f", str(page), "-l", str(page),
             str(pdf_path), prefix],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"pdftoppm failed (rc={res.returncode}):\n{res.stderr or res.stdout}"
            )
        pngs = sorted(Path(tmp).glob("page-*.png"))
        if not pngs:
            raise RuntimeError(f"pdftoppm produced no PNG for page {page}")
        shutil.copyfile(pngs[0], out_png)
    return out_png


# --- Review sheet -----------------------------------------------------------


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Phase 10b extraction review — {part}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif;
         margin: 20px; color: #222; }}
  h1 {{ font-size: 20px; margin: 0 0 12px; }}
  .meta {{ font-size: 13px; color: #555; margin-bottom: 16px; }}
  .split {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px;
           align-items: start; }}
  .panel {{ border: 1px solid #ddd; border-radius: 6px; padding: 12px;
           background: #fafafa; }}
  .panel h2 {{ font-size: 14px; margin: 0 0 8px; color: #333; }}
  .panel img, .panel object {{ max-width: 100%; height: auto; display: block; }}
  table.dims {{ border-collapse: collapse; font-size: 13px; margin-top: 16px; }}
  table.dims td, table.dims th {{
    border: 1px solid #ccc; padding: 4px 10px; text-align: left;
  }}
  table.dims th {{ background: #eee; }}
  .notes {{ margin-top: 12px; font-size: 12px; color:#666;
           border-left: 3px solid #ddd; padding: 4px 10px; }}
</style>
</head>
<body>
<h1>{part} — {family}</h1>
<div class="meta">
  Extractor: source page {page} · overall confidence {confidence}
</div>
<div class="split">
  <div class="panel">
    <h2>Generated footprint (kicad-cli fp export svg)</h2>
    <object type="image/svg+xml" data="{svg_rel}">{svg_rel}</object>
  </div>
  <div class="panel">
    <h2>Datasheet land pattern (page {page})</h2>
    <img src="{png_rel}" alt="datasheet page {page}">
  </div>
</div>
<table class="dims">
  <tr><th>Field</th><th>Extracted value</th></tr>
  {rows}
</table>
{notes_html}
</body>
</html>
"""


def _dims_rows(extraction: FootprintExtraction) -> str:
    def cell(v: Any) -> str:
        if v is None:
            return "<em>null</em>"
        return html.escape(str(v))

    body = extraction.body_mm
    ep = extraction.exposed_pad
    first_pad = extraction.pads[0] if extraction.pads else None
    rows = [
        ("part_number", extraction.part_number),
        ("package_family", extraction.package_family),
        ("pin_count", extraction.pin_count),
        ("pitch_mm", extraction.pitch_mm),
        ("body_length_mm", body.length if body else None),
        ("body_width_mm", body.width if body else None),
        ("body_height_mm", body.height if body else None),
        ("pad_size_mm", (f"{first_pad.size_mm[0]}×{first_pad.size_mm[1]}"
                         if first_pad else None)),
        ("pad_shape", first_pad.shape if first_pad else None),
        ("exposed_pad", (f"{ep.size_mm[0]}×{ep.size_mm[1]} @ "
                         f"({ep.position_mm[0]}, {ep.position_mm[1]})"
                         if ep else None)),
        ("mask_opening", (" x ".join(map(str, ep.mask_opening_mm))
                          if ep and ep.mask_opening_mm else None)),
    ]
    return "\n  ".join(
        f"<tr><td>{html.escape(k)}</td><td>{cell(v)}</td></tr>" for k, v in rows
    )


def render_review_sheet(
    extraction: FootprintExtraction,
    pdf_path: Path | str,
    out_dir: Path | str,
) -> dict:
    """Build the side-by-side review artifact for one extraction.

    Produces three files in ``out_dir``:
      - ``extraction.svg`` — generated footprint (from ``.kicad_mod`` +
        ``kicad-cli fp export svg``).
      - ``datasheet_page.png`` — raster of the datasheet's
        ``extraction.source_page`` via ``pdftoppm``.
      - ``review.html`` — static page laying the two images side by side
        plus a small table of the key extracted dims.

    Returns a dict with the written paths or ``{"ok": False, "error": ...}``
    if the footprint couldn't be emitted. PDF / SVG rendering failures are
    surfaced via the corresponding path being ``None`` and an ``errors``
    list — the HTML still renders with the bits that worked.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    fam_canon = _normalize_family(extraction.package_family)
    slug = _footprint_name(extraction, fam_canon)

    pretty = out_dir / f"{slug}.pretty"
    mod_path = pretty / f"{slug}.kicad_mod"
    # Skip DRC here: the CLI's main build (or whatever upstream caller) has
    # already validated this extraction. Running DRC twice per generate
    # call would double the ~1 s wall cost for no new signal.
    build_res = build_footprint_from_extraction(
        extraction, mod_path, run_kicad_drc=False,
    )
    if not build_res.ok:
        return {
            "ok": False, "error": build_res.error,
            "family_canonical": build_res.family_canonical,
            "out_dir": str(out_dir),
        }

    errors: list[str] = []
    svg_path: Optional[Path] = out_dir / "extraction.svg"
    png_path: Optional[Path] = out_dir / "datasheet_page.png"

    try:
        render_footprint_to_svg(build_res.path, svg_path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"svg: {exc}")
        svg_path = None

    try:
        page = extraction.source_page or 1
        _render_pdf_page_to_png(Path(pdf_path), page, png_path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"png: {exc}")
        png_path = None

    html_path = out_dir / "review.html"
    notes_html = ""
    if extraction.notes:
        notes_html = (
            f'<div class="notes"><strong>Notes:</strong> '
            f"{html.escape(extraction.notes)}</div>"
        )
    if errors:
        notes_html += (
            '<div class="notes"><strong>Render warnings:</strong> '
            + html.escape("; ".join(errors))
            + "</div>"
        )

    html_path.write_text(_HTML_TEMPLATE.format(
        part=html.escape(extraction.part_number),
        family=html.escape(extraction.package_family),
        page=extraction.source_page or 1,
        confidence=html.escape(extraction.overall_confidence),
        svg_rel=svg_path.name if svg_path else "",
        png_rel=png_path.name if png_path else "",
        rows=_dims_rows(extraction),
        notes_html=notes_html,
    ))

    return {
        "ok": True,
        "html": str(html_path),
        "svg": str(svg_path) if svg_path else None,
        "png": str(png_path) if png_path else None,
        "kicad_mod": str(build_res.path),
        "family_canonical": build_res.family_canonical,
        "errors": errors,
    }


__all__ = [
    "BuildResult", "build_footprint_from_extraction",
    "render_footprint_to_svg", "render_review_sheet",
]
