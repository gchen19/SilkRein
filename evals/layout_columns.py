#!/usr/bin/env python
"""Board placement / routing columns for the scenario scorecard (SR-3257).

The scorecard graded a delivered board on DRC, the scenario's constraints and
its SI / mech checks; nothing recorded placement or routing craft. This puts the
SR-2546 layout rulers (``experiments/authoring_ab_1792/harness/layout_rulers.py``,
the instrument ``kicad_mcp/scripts/layout_ruler_guard.py`` reads) into every
scorecard whose run delivered a board, as ``card["layout"]``.

**Recorded, never gating.** The section carries ``"gate": false`` and sits
beside ``harness``, outside ``card["layers"]``, so ``card["pass"]``, the trend's
per-layer verdicts and the floors ratchet cannot see it. SR-2546 lined every
ruler up against the blind panel and none tracks it: the columns describe a
board, they do not rank two.

What runs, on a refilled COPY of the board (the delivered file is never
written), with its ``.kicad_pro`` / ``.kicad_dru`` beside it:

* ``veto``       kicad-cli DRC after a refill: errors, unconnected items
* ``placement``  ``check_placement``: courtyard overlaps, pad conflicts, parts
                 off the outline, ratsnest crossings
* ``craft``      ``report_board_craft``: decoupler presence and distance, track
                 angles and corners, vias (and vias under parts), track length
* ``fill``       this file's own: the parts' courtyard area over the board area,
                 and the share of the board the parts' bounding box spans
* ``plane`` / ``ampacity`` / ``dft``   the harness rulers that need only net
                 roles, read here from the BOARD's net names (GND*, +3V3, ...)

What does not run: ``recipes``, ``fab`` and ``marks`` take the build spec, and
a run directory does not keep one (a seeded-repair run never had one).

A ruler that raises is recorded as ``{"error": ...}`` under its own key and
listed in ``errors``; the others still run and the grade is untouched.

    # the table for run trees on disk (measures boards that have no section yet;
    # never writes into a run directory)
    kicad_mcp/.venv/bin/python evals/layout_columns.py RUNS_ROOT [RUNS_ROOT ...] --md
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVALS_DIR.parent
HARNESS = REPO_ROOT / "experiments" / "authoring_ab_1792" / "harness"

SOURCE = "SR-2546 layout rulers (experiments/authoring_ab_1792/harness/layout_rulers.py)"
#: Files that travel with a board: DRC refuses a board with no project beside it
#: (SR-2410), and a ``.kicad_dru`` carries the project's custom rules.
SIBLINGS = (".kicad_pro", ".kicad_dru")
NOT_MEASURED = {
    "recipes": "needs the build spec's parts; a run directory keeps no spec",
    "fab": "needs the build spec's board config; L6_fab grades the profile a scenario names",
    "marks": "needs the build spec",
}

#: The printed columns: (header, "ruler.key", what it is). Everything else a
#: ruler returned stays in the section.
COLUMNS = (
    ("unconn", "veto.unconnected", "unconnected items, KiCad DRC after a refill"),
    ("drc", "veto.drc_errors", "DRC errors under the board's own project rules"),
    ("crtyd", "placement.courtyard_overlaps", "courtyard overlaps"),
    ("padx", "placement.pad_conflicts", "pads of different nets overlapping or under clearance"),
    ("nocap", "craft.power_pins_without_cap", "IC power pins with no decoupler found"),
    ("dcap_med", "craft.decap_dist_mm_median", "median power pin to nearest decoupler, mm"),
    ("dcap_max", "craft.decap_dist_mm_max", "worst power pin to nearest decoupler, mm"),
    ("offang", "craft.off_angle_segments", "track segments not at 0 / 45 / 90 degrees"),
    ("c90", "craft.corners_90", "right-angle track corners"),
    ("acute", "craft.corners_acute", "acute track corners"),
    ("vias", "craft.vias", "vias"),
    ("via_u", "craft.vias_under_parts", "vias inside a part's courtyard"),
    ("via_f", "craft.vias_foreign_under_parts", "of those, vias of a net the part is not on"),
    ("trk_mm", "craft.track_mm", "total track length, mm"),
    ("area", "fill.board_area_mm2", "board area, mm2"),
    ("fill", "fill.courtyard_fill", "courtyard area over board area"),
    ("span", "fill.parts_span_fill", "share of the board the parts' bounding box covers"),
)


def _err(exc: BaseException) -> dict:
    return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _rulers():
    """The SR-2546 harness module, imported off its directory (not a package)."""
    for p in (str(REPO_ROOT / "kicad_mcp"), str(HARNESS)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import layout_rulers  # noqa: PLC0415 - heavy, and absent outside a checkout

    return layout_rulers


def _area(poly) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1], strict=True))) / 2.0


def _fill(pcb: Path) -> dict:
    """How much of the board the parts take. Courtyards on both sides are summed
    over one board area, so a two-sided board can read above 1."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board  # noqa: PLC0415

    board = read_placed_board(pcb)
    if board.outline is None:
        raise RuntimeError("no Edge.Cuts outline")  # noqa: TRY003
    x0, y0, x1, y1 = board.outline
    box = (x1 - x0) * (y1 - y0)
    area = _area(list(board.outline_polygon)) if board.outline_polygon else box
    if area <= 0:
        raise RuntimeError("the outline encloses no area")  # noqa: TRY003
    parts = list(board.parts.values())
    crt = sum(_area(list(piece)) for p in parts for piece in p.courtyard_pieces)
    rects = [p.courtyard_rect for p in parts]
    span = ((max(r[2] for r in rects) - min(r[0] for r in rects))
            * (max(r[3] for r in rects) - min(r[1] for r in rects))) if rects else 0.0
    return {"parts": len(parts), "board_area_mm2": round(area, 1), "outline_bbox_mm2": round(box, 1),
            "courtyard_mm2": round(crt, 1), "courtyard_fill": round(crt / area, 3),
            "parts_span_fill": round(span / box, 3) if box > 0 else None}


def _board_nets(pcb: Path) -> dict:
    """{net: net} for every net on a pad: the harness maps spec names to board
    names, and with no spec the board's own names stand for themselves."""
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board  # noqa: PLC0415

    return {p.net: p.net for part in read_placed_board(pcb).parts.values() for p in part.pads if p.net}


def measure(pcb: Path | str) -> dict:
    """The ``layout`` section for one delivered board. Never raises on a ruler's
    account, never writes beside ``pcb``."""
    pcb = Path(pcb).resolve()
    out: dict = {"gate": False, "source": SOURCE, "board": pcb.name, "not_measured": dict(NOT_MEASURED)}
    lr = _rulers()
    tmp = Path(tempfile.mkdtemp(prefix="layout_cols_"))
    try:
        src, refill = tmp / "src", tmp / "refill"
        for d in (src, refill):
            d.mkdir()
            for f in [pcb] + [pcb.with_suffix(s) for s in SIBLINGS]:
                if f.is_file():
                    shutil.copy(f, d / f.name)
        try:
            copy, out["veto"] = lr.refilled_copy(src / pcb.name, refill)
        except Exception as exc:  # noqa: BLE001 - recorded; the rest read the unrefilled copy
            copy, out["veto"] = src / pcb.name, _err(exc)
        out["refilled_copy"] = copy.parent == refill
        try:
            nets = _board_nets(copy)
        except Exception as exc:  # noqa: BLE001
            nets, out["nets_error"] = {}, _err(exc)["error"]
        for name, fn in (("placement", lambda: lr._placement(copy, None)),
                         ("craft", lambda: lr._craft(copy)),
                         ("fill", lambda: _fill(copy)),
                         ("plane", lambda: lr._plane(copy, nets)),
                         ("ampacity", lambda: lr._ampacity(copy, nets)),
                         ("dft", lambda: lr._dft(copy))):
            try:
                out[name] = fn()
            except Exception as exc:  # noqa: BLE001 - a ruler must not take the grade down
                out[name] = _err(exc)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    craft = out.get("craft") or {}
    out["routed"] = bool(craft.get("segments")) if "error" not in craft else None
    out["errors"] = {k: v["error"] for k, v in out.items() if isinstance(v, dict) and "error" in v}
    return out


def attach(card: dict) -> dict:
    """Add ``card["layout"]`` when the run delivered a board. Called after
    ``card["pass"]`` is decided, and nothing here can change it."""
    pcb = ((card.get("layers") or {}).get("artifacts") or {}).get("pcb")
    if pcb:
        try:
            card["layout"] = measure(pcb)
        except Exception as exc:  # noqa: BLE001 - e.g. the harness is not in this checkout
            card["layout"] = {"gate": False, "source": SOURCE, **_err(exc), "errors": {"layout": _err(exc)["error"]}}
    return card


# --- reading a section (stdlib only: paid_report.py runs with no KiCad) -------
def cells(section: dict | None) -> dict:
    """``{header: value}`` for the printed columns; a ruler that raised reads
    ``"err"``, a column it did not produce ``None``."""
    out = {}
    for head, path, _ in COLUMNS:
        ruler, key = path.split(".")
        block = (section or {}).get(ruler)
        out[head] = None if not isinstance(block, dict) else ("err" if "error" in block else block.get(key))
    return out


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.2f}" if abs(v) < 10 else f"{v:.0f}"
    return str(v)


def table(rows: list[tuple[str, dict | None]], md: bool = False) -> str:
    """``rows``: (label, layout section). A text or markdown table of ``COLUMNS``."""
    heads = [h for h, _, _ in COLUMNS]
    body = [[label] + [_fmt(cells(sec)[h]) for h in heads] if sec else [label] + ["-"] * len(heads)
            for label, sec in rows]
    if md:
        lines = ["| run | " + " | ".join(heads) + " |", "|---|" + "---:|" * len(heads)]
        return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in body])
    w0 = max([len(r[0]) for r in body] + [3])
    ws = [max(len(h), *(len(r[i + 1]) for r in body)) if body else len(h) for i, h in enumerate(heads)]
    lines = [f"{'run':{w0}s}  " + " ".join(f"{h:>{w}s}" for h, w in zip(heads, ws, strict=True))]
    return "\n".join(lines + [f"{r[0]:{w0}s}  " + " ".join(f"{c:>{w}s}" for c, w in zip(r[1:], ws, strict=True))
                              for r in body])


def spread(sections: list[dict]) -> dict:
    """Which printed columns separate these boards: ``{"varies": {header:
    [min, max, distinct]}, "constant": {header: value}, "errors": {header: n}}``."""
    out: dict = {"varies": {}, "constant": {}, "errors": {}}
    for head, _, _ in COLUMNS:
        vals = [cells(s)[head] for s in sections]
        bad = sum(1 for v in vals if v == "err")
        if bad:
            out["errors"][head] = bad
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(set(nums)) > 1:
            out["varies"][head] = [min(nums), max(nums), len(set(nums))]
        elif nums:
            out["constant"][head] = nums[0]
    return out


def legend() -> str:
    return "\n".join(f"  {h:9s} {what}" for h, _, what in COLUMNS)


# --- back-fill over run trees --------------------------------------------------
def delivered_board(run_dir: Path, card: dict) -> Path | None:
    """The board the scorecard graded, found under THIS run directory: a tree
    copied from a CI runner records the runner's absolute path."""
    pcb = ((card.get("layers") or {}).get("artifacts") or {}).get("pcb")
    if not pcb:
        return None
    here = run_dir / "workdir" / pcb.split("/workdir/", 1)[-1]
    if here.is_file():
        return here
    return Path(pcb) if Path(pcb).is_file() else None


def backfill(roots: list[Path], remeasure: bool = False) -> list[dict]:
    """One row per ``scorecard.json`` under ``roots``: its recorded section, or
    one measured now from the delivered board. Run directories are only read."""
    rows = []
    for card_path in sorted(p for root in roots for p in root.rglob("scorecard.json")):
        card = json.loads(card_path.read_text())
        row = {"run_dir": str(card_path.parent), "scenario": card.get("scenario") or card_path.parent.parent.name,
               "pass": bool(card.get("pass")), "layout": card.get("layout"), "measured_now": False}
        if remeasure or not row["layout"]:
            pcb = delivered_board(card_path.parent, card)
            if pcb is not None:
                row["layout"], row["measured_now"] = attach({"layers": {"artifacts": {"pcb": str(pcb)}}})["layout"], True
        rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("roots", type=Path, nargs="+", help="directories holding run trees (scorecard.json)")
    ap.add_argument("--md", action="store_true", help="markdown table")
    ap.add_argument("--remeasure", action="store_true", help="measure even where a section is recorded")
    ap.add_argument("--json", type=Path, default=None, help="also write every row's full section here")
    a = ap.parse_args(argv)
    rows = backfill(a.roots, remeasure=a.remeasure)
    if a.json:
        a.json.write_text(json.dumps(rows, indent=1, default=str))
    labelled = [(f"{r['scenario']} ({'PASS' if r['pass'] else 'FAIL'})", r["layout"]) for r in rows]
    print(table(labelled, md=a.md))
    print("\n" + legend())
    print("\n" + json.dumps(spread([r["layout"] for r in rows if r["layout"]])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
