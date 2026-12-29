"""The placement file: is it the board's, and the assembler's own layout (#707).

* :func:`placement_checks` pairs every row of ``pick_and_place.csv`` with the
  board's footprint and compares X, Y, side and rotation, in the frame the
  gerbers are in. A placement file from the drill/place origin beside gerbers
  from the page origin puts every part off by that origin.
* :func:`add_to_package` writes ``pick_and_place.<vendor>.csv``. ``"jlcpcb"``:
  ``Designator, Mid X, Mid Y, Layer, Rotation``, millimetres, ``Top`` /
  ``Bottom``, rotation counter-clockwise (JLCPCB's help pages, below).

The vendor file's X / Y are the part's middle by one rule (#870,
:mod:`silkrein.fab.fab_placement_middle`), unmirrored on the bottom. KiCad's own
``pick_and_place.csv`` keeps the footprint's ANCHOR. Rotation offsets and
their source: :mod:`silkrein.fab.fab_placement_rotations`; a package without one
keeps KiCad's angle and is named in the report.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

from silkrein.fab import fab_placement_middle as middle
from silkrein.fab import fab_placement_rotations as rotations

POS_VARIANTS = ("jlcpcb",)
HEADER = ("Designator", "Mid X", "Mid Y", "Layer", "Rotation")
LAYOUT_BASIS = [
    {"url": "https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly",
     "access": "read", "date": "2026-12-29",
     "states": "Designator, Mid X, Mid Y (mm, 'the component centroid'; how that is "
               "found is not said), Layer (Top / Bottom), Rotation (degrees, "
               "counter-clockwise); nothing about the bottom or the origin"},
]
#: Not on a JLCPCB page: what three public exporters all do (the two in
#: ``fab_placement_rotations.SOURCES`` and Bouni/kicad-jlcpcb-tools).
BOTTOM_RULE = "bottom rotation = 180 - KiCad's angle + offset"

_COLUMNS = ("Ref", "PosX", "PosY", "Rot", "Side")
_PAGE = "page origin"
_AUX = "drill/place origin"
_TOL_MM = 0.001
_TOL_DEG = 0.01
#: rows and packages listed
_LIST_CAP = 8


def _turn(a: float, b: float) -> float:
    """Smallest angle between two rotations, degrees."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def read_pos(path: str | Path) -> list[dict] | None:
    """``[{ref, x, y, rot, side}]`` of a ``kicad-cli pcb export pos`` CSV;
    ``None`` when it is not one."""
    with Path(path).open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if any(c not in (reader.fieldnames or ()) for c in _COLUMNS):
            return None
        try:
            return [{"ref": r["Ref"], "x": float(r["PosX"]), "y": float(r["PosY"]),
                     "rot": float(r["Rot"]), "side": r["Side"].strip().lower()}
                    for r in reader]
        except (TypeError, ValueError, AttributeError):
            return None


def board_placements(root: list) -> list[dict]:
    """``[{ref, lib_id, x, y, rot, side, pads, smd, middle}]`` of a parsed board, in
    the board frame (Y down); ``pads`` are the footprint's own coordinates,
    ``middle`` the step from its anchor to the middle of its pads."""
    from silkrein.core import sexpr
    from silkrein.fab.drill_positions import _footprint_ref, _parse_at

    out = []
    for fp in sexpr.find_all(root, "footprint"):
        x, y, rot = _parse_at(fp)
        pads: dict[str, tuple[float, float]] = {}
        for pad in sexpr.find_all(fp, "pad"):
            pads.setdefault(str(pad[1]), _parse_at(pad)[:2])
        out.append({"ref": _footprint_ref(fp) or "", "lib_id": str(fp[1]), "x": x, "y": y,
                    "rot": rot, "pads": pads, "smd": middle.is_smd(fp),
                    "middle": middle.pads_middle(fp),
                    "side": "bottom" if sexpr.value_of(fp, "layer") == "B.Cu" else "top"})
    return out


def _pair(rows: list[dict], fps: list[dict], origin: tuple[float, float]) -> list[dict | None]:
    """The footprint of each row: same reference, the nearest one when a
    reference repeats, each used once."""
    left: dict[str, list[dict]] = {}
    for fp in fps:
        left.setdefault(fp["ref"], []).append(fp)
    out: list[dict | None] = []
    for r in rows:
        same = left.get(r["ref"])
        if not same:
            out.append(None)
            continue
        fp = min(same, key=lambda f: math.hypot(f["x"] - origin[0] - r["x"],
                                                origin[1] - f["y"] - r["y"]))
        same.remove(fp)
        out.append(fp)
    return out


def _compare(rows: list[dict], fps: list[dict], origin: tuple[float, float]) -> list[dict]:
    """The rows that do not agree with their footprint, each with what differs."""
    bad = []
    for r, fp in zip(rows, _pair(rows, fps, origin), strict=True):
        if fp is None:
            bad.append({"ref": r["ref"], "not_on_board": True})
            continue
        x, y = fp["x"] - origin[0], origin[1] - fp["y"]
        row: dict = {}
        if abs(r["x"] - x) > _TOL_MM or abs(r["y"] - y) > _TOL_MM:
            row["xy_mm"] = {"file": [r["x"], r["y"]], "board": [round(x, 4), round(y, 4)]}
        if _turn(r["rot"], fp["rot"]) > _TOL_DEG:
            row["rotation_deg"] = {"file": r["rot"], "board": fp["rot"]}
        if r["side"] != fp["side"]:
            row["side"] = {"file": r["side"], "board": fp["side"]}
        if row:
            bad.append({"ref": r["ref"], **row})
    return bad


def _gerber_frame(diff_checks: list[dict]) -> str | None:
    """The origin ``diff_gerbers_vs_pcb`` found the gerbers on, else the one the
    drill hits land on, else ``None``."""
    d = next((c.get("detail") or {} for c in diff_checks if c["name"] == "drill_positions"), {})
    if d.get("gerber_origin") in (_PAGE, _AUX):
        return d["gerber_origin"]
    return d.get("drill_origin_assumed") if d.get("matched") else None


def placement_checks(pcb: str | Path, pos: Path | None, diff_checks: list[dict]) -> list[dict]:
    """``pnp_vs_board``, and ``pnp_<vendor>_vs_board`` for each vendor file beside
    ``pos``: ``{name, ok, checked, rows, gerber_origin, mismatched, ...}``."""
    from silkrein.core import sexpr
    from silkrein.fab.drill_positions import drill_origin

    def unchecked(reason: str) -> list[dict]:
        return [{"name": "pnp_vs_board", "ok": False, "checked": False, "reason": reason}]

    if pos is None:
        return unchecked("no pick-and-place CSV in the package")
    rows = read_pos(pos)
    if rows is None:
        return unchecked(f"{pos.name} is not a KiCad position CSV ({', '.join(_COLUMNS)})")
    frame = _gerber_frame(diff_checks)
    if frame is None:
        return unchecked("the origin of the gerbers could not be determined")
    root = sexpr.load(Path(pcb))
    fps = board_placements(root)
    origins = {_PAGE: (0.0, 0.0), _AUX: drill_origin(root)}
    bad = _compare(rows, fps, origins[frame])
    out = {"name": "pnp_vs_board", "ok": not bad, "checked": True, "pos": pos.name,
           "rows": len(rows), "gerber_origin": frame}
    if bad:
        out.update(mismatched=bad[:_LIST_CAP], mismatched_count=len(bad))
        other = _AUX if frame == _PAGE else _PAGE
        if (origins[other] != origins[frame]
                and any("xy_mm" in b for b in bad)
                and not any("xy_mm" in b for b in _compare(rows, fps, origins[other]))):
            out["problem"] = (f"the placement file is on the {other} and the gerbers on the "
                              f"{frame}: every part is placed off by "
                              f"{math.hypot(*origins[_AUX]):.3f} mm")
    checks = [out]
    for vendor in POS_VARIANTS:
        path = vendor_path(pos, vendor)
        if path.is_file():
            want, _ = vendor_rows(rows, fps, origins[frame])
            with path.open(newline="", encoding="utf-8") as fh:
                got = [tuple(r) for r in csv.reader(fh)]
            diff = sorted({r[0] for r in set(got) ^ {HEADER, *want} if r})
            check = {"name": f"pnp_{vendor}_vs_board", "ok": out["ok"] and not diff,
                     "checked": True, "pos": path.name, "rows": max(0, len(got) - 1)}
            if diff:
                check.update(mismatched=diff[:_LIST_CAP], mismatched_count=len(diff))
            checks.append(check)
    return checks


# --- the vendor layout ------------------------------------------------------------

def vendor_path(pos: Path, vendor: str) -> Path:
    return pos.with_name(f"pick_and_place.{vendor}.csv")


def vendor_rows(rows: list[dict], fps: list[dict], origin: tuple[float, float] = (0.0, 0.0),
                ) -> tuple[list[tuple[str, ...]], dict]:
    """JLCPCB's rows and ``{corrected, unverified, moved_to_middle,
    kept_at_origin}``: each footprint with the rotation offset it got, or why it
    got none, and its references; then the parts whose KiCad origin is not the
    middle of their pads (:func:`.fab_placement_middle.place`)."""
    out = []
    corrected: dict[str, dict] = {}
    unverified: dict[str, dict] = {}
    positions: dict[str, list[dict]] = {"moved_to_middle": [], "kept_at_origin": []}
    for r, fp in zip(rows, _pair(rows, fps, origin), strict=True):
        bottom = r["side"] == "bottom"
        name = fp["lib_id"] if fp else "?"
        offset, why = (rotations.offset_for(name, fp["pads"], bottom) if fp
                       else (None, {"reason": "not on the board"}))
        if offset is None:
            row = unverified.setdefault(name, {"footprint": name, **why, "refs": []})
        else:
            row = corrected.setdefault(name, {"footprint": name, "offset_deg": offset,
                                              "refs": []})
        row["refs"].append(r["ref"])
        angle = ((180.0 - r["rot"] if bottom else r["rot"]) + (offset or 0)) % 360.0
        dx, dy = middle.place(r["ref"], fp, positions) if fp else (0.0, 0.0)
        out.append((r["ref"], f"{r['x'] + dx:.4f}", f"{r['y'] + dy:.4f}",
                    "Bottom" if bottom else "Top", f"{angle:.4f}"))
    return out, {"corrected": list(corrected.values()),
                 "unverified": list(unverified.values()), **positions}


def write_vendor(pcb: str | Path, pos: Path, vendor: str) -> tuple[Path, dict]:
    """Write ``pick_and_place.<vendor>.csv`` beside ``pos`` (KiCad's CSV of
    ``pcb`` on the page origin). ``(path, report)``."""
    from silkrein.core import sexpr

    rows = read_pos(pos)
    if rows is None:
        msg = f"{pos.name} is not a KiCad position CSV"
        raise ValueError(msg)
    table, found = vendor_rows(rows, board_placements(sexpr.load(Path(pcb))))
    path = vendor_path(pos, vendor)
    with path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerows([HEADER, *table])
    return path, {
        "rows": len(table), "origin": _PAGE, **found,
        "bottom": BOTTOM_RULE, "layout_basis": LAYOUT_BASIS,
        "position_rule": middle.RULE, "position_sources": middle.SOURCES,
        "rotation_sources": rotations.SOURCES,
        "not_checked": "no file was uploaded and no board assembled; the offsets are "
                       "other projects' tables, and so is the rule for X / Y",
    }


def _warning(path: str, vendor: str, report: dict) -> str:
    # a package known to need turning goes before one no table mentions
    worst_first = sorted(report["unverified"], key=lambda u: u["reason"] == "no entry")
    names = [f"{u['footprint']} ({u['reason']})" for u in worst_first]
    more = f" and {len(names) - _LIST_CAP} more" if len(names) > _LIST_CAP else ""
    return (f"{path}: rotation not verified for {len(names)} footprint(s), written with no "
            f"package offset: {', '.join(names[:_LIST_CAP])}{more}. Check every part's "
            f"rotation in {vendor}'s placement preview before ordering")


def add_to_package(pkg, pcb: Path, out: Path, variants) -> None:
    """The vendor placement files of ``out/pick_and_place.csv`` and, when there is
    a panel, of the panel's; reports in ``pkg.pos_reports``."""
    from silkrein.fab.manufacturing import _record

    variants = list(dict.fromkeys(variants))
    unknown = [v for v in variants if v not in POS_VARIANTS]
    if unknown:
        pkg.warnings.append(f"unknown pos_variants {unknown}; supported: {list(POS_VARIANTS)}")
    boards = [(pcb, out / "pick_and_place.csv", "pos")]
    boards += [(out / f.path, (out / f.path).with_name("pick_and_place.csv"), "panel_pos")
               for f in pkg.file_by_category("panel") if f.path.endswith(".kicad_pcb")]
    recorded = {f.path for f in pkg.files}
    reports: dict = {}
    for vendor in (v for v in variants if v in POS_VARIANTS):
        for board, pos, category in boards:
            # only a file this run exported; its failure is already an error
            if pos.relative_to(out).as_posix() not in recorded:
                continue
            try:
                path, report = write_vendor(board, pos, vendor)
            except ValueError as exc:
                pkg.errors.append(f"pos_variants {vendor}: {exc}")
                continue
            rel = path.relative_to(out).as_posix()
            _record(pkg, path, category)
            reports.setdefault(vendor, {})[rel] = report
            pkg.warnings += middle.warnings(rel, vendor, report)
            if report["unverified"]:
                pkg.warnings.append(_warning(rel, vendor, report))
    if reports:
        pkg.pos_reports = reports
