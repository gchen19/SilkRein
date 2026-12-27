"""#858 — do the package's BOMs and placement file hold the parts of THIS design?

``pnp_vs_bom`` compares two files of the package with each other, so a part missing from
both, a value changed after the export or a wrong quantity passed. Two checks here export
the same lists again from the current design into a temporary folder:

* ``placement_complete`` — every part KiCad places on this board has a row in the
  placement file. The board's flags follow the schematic as in the export
  (:mod:`.fab_dnp`), so a DNP or excluded part is not asked for.
* ``bom_vs_schematic`` — every ``bom*.csv`` has the schematic's parts, each once, with the
  schematic's value and footprint, and a quantity that is the number of its references.
  A vendor BOM leaves DNP parts out; the raw one marks them.

References are compared as written: ``r7`` is not ``R7`` to an assembler. Part numbers are
not compared: they are often filled in by hand after the export.
"""
from __future__ import annotations

import csv
import json
import tempfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

NOT_COMPARED = {"what": "part numbers in the BOMs",
                "why": "they are often filled in by hand after the export"}
#: findings listed per check
_LIST_CAP = 8
_NO = ("", "0", "no", "false")
#: column names of a BOM that is not one of ours
_GUESS = {
    "refs": ("refs", "reference", "references", "designator", "designators", "ref",
             "reference designator"),
    "value": ("value", "comment"), "footprint": (), "qty": ("qty", "quantity"),
    "dnp": ("dnp",),
}
_FIELDS = {"Reference": "refs", "Value": "value", "Footprint": "footprint",
           "QUANTITY": "qty", "Quantity": "qty", "DNP": "dnp"}


@dataclass(frozen=True)
class Part:
    value: str
    footprint: str
    dnp: bool
    count: int = 1


@dataclass(frozen=True)
class Line:
    """One BOM line; ``None``: the file has no such column."""
    refs: tuple[str, ...]
    value: str | None = None
    footprint: str | None = None
    qty: str | None = None
    dnp: bool | None = None


def _columns(name: str, head: list[str], generic: list[dict]) -> dict[str, int]:
    """Which column of ``name`` has what: from the layout that wrote it, else by name."""
    from silkrein.fab.fab_bom_vendor import VARIANTS
    from silkrein.fab.manufacturing import _BOM_VARIANT_SPECS
    known: dict[str, str] = {}
    for spec in _BOM_VARIANT_SPECS.values():
        if spec["filename"] == name:
            known = dict(zip(spec["labels"].split(","), spec["fields"].split(","), strict=True))
    for spec in VARIANTS.values():
        if spec["filename"] == name:
            known = dict(spec["columns"] or [(c["header"], c["field"]) for c in generic])
    out = {_FIELDS[f]: head.index(h) for h, f in known.items() if f in _FIELDS and h in head}
    low = [h.strip().lower() for h in head]
    for what, names in _GUESS.items():
        at = next((low.index(n) for n in names if n in low), None)
        if at is not None and not known:
            out[what] = at
    return out


def read_bom(path: Path, generic: list[dict] | None = None) -> list[Line] | None:
    """The lines of a BOM CSV; ``None`` when it has no reference column. ``generic``:
    the ``{header, field}`` columns the manifest records for ``bom.generic.csv``."""
    from silkrein.fab.fab_completeness import _expand_refs
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    at = _columns(path.name, rows[0] if rows else [], generic or [])
    if "refs" not in at:
        return None

    def cell(row: list[str], what: str) -> str | None:
        return row[at[what]].strip() if what in at and at[what] < len(row) else None

    out = []
    for row in rows[1:]:
        dnp = cell(row, "dnp")
        if refs := _expand_refs(cell(row, "refs") or ""):
            out.append(Line(tuple(refs), cell(row, "value"), cell(row, "footprint"),
                            cell(row, "qty"), None if dnp is None else dnp.lower() not in _NO))
    return out


def schematic_parts(cli, sch: Path) -> dict[str, Part]:
    """Reference -> :class:`Part` of the schematic as it is now, through the export the
    raw BOM is written with. ``RuntimeError`` when kicad-cli cannot write it."""
    from silkrein.fab.manufacturing import _export_bom_variant
    with tempfile.TemporaryDirectory(prefix="bom_again_") as tmp:
        res = _export_bom_variant(cli, sch, "raw", Path(tmp))
        path = Path(tmp) / "bom.csv"
        if not res.ok or not path.is_file():
            msg = f"kicad-cli sch export bom failed: {(res.stderr or res.stdout or '').strip()}"
            raise RuntimeError(msg[:300])
        lines = read_bom(path) or []
    counts = Counter(r for line in lines for r in line.refs)
    return {r: Part(line.value or "", line.footprint or "", bool(line.dnp), counts[r])
            for line in lines for r in line.refs}


def _line_findings(line: Line, want: dict[str, Part]) -> Iterator[dict]:
    """A repeated reference within the line, a quantity that is not its parts."""
    refs = Counter(line.refs)
    for ref, n in refs.items():
        if n > (want[ref].count if ref in want else 1):
            yield {"ref": ref, "problem": f"listed {n} times in one line"}
    if line.qty is not None:
        n = sum(min(c, want[r].count) if r in want else 1 for r, c in refs.items())
        if line.qty != str(n):
            yield {"ref": line.refs[0], "problem": (
                f"quantity {line.qty or 'empty'} for {n} part(s): {','.join(refs)[:60]}")}


def bom_findings(lines: list[Line], want: dict[str, Part], *, vendor: bool,
                 source: str = "the schematic") -> list[dict]:
    """``[{ref, problem}]``: where the BOM is not ``want``."""
    out: list[dict] = []
    in_lines: Counter = Counter()
    for line in lines:
        out += _line_findings(line, want)
        for ref in dict.fromkeys(line.refs):
            in_lines[ref] += 1
            part = want.get(ref)
            if part is None:
                out.append({"ref": ref, "problem": f"in the BOM and not in {source}"})
                continue
            if line.dnp is not None and line.dnp != part.dnp:
                out.append({"ref": ref, "problem": "marked DNP, fitted in " + source
                            if line.dnp else f"DNP in {source} and not marked"})
            if vendor and part.dnp:
                out.append({"ref": ref, "problem": f"DNP in {source} and in a vendor BOM"})
            if line.value is not None and line.value != part.value:
                out.append({"ref": ref, "problem": (
                    f"{line.value or 'no value'} in the BOM, {part.value} in {source}")})
            # an assembler's layout has the footprint without its library
            if line.footprint is not None and line.footprint not in (
                    part.footprint, part.footprint.rpartition(":")[2]):
                out.append({"ref": ref, "problem": (
                    f"footprint {line.footprint or 'empty'} in the BOM, "
                    f"{part.footprint} in {source}")})
    out += [{"ref": r, "problem": f"on {n} lines"} for r, n in in_lines.items()
            if n > 1 and (r not in want or n > want[r].count)]
    out += [{"ref": r, "problem": f"in {source} and not in the BOM"}
            for r, p in want.items() if r not in in_lines and not (vendor and p.dnp)]
    return out


def _generic_columns(fab_dir: Path) -> list[dict]:
    try:
        data = json.loads((fab_dir / "manifest.json").read_text())
        return data["bom_reports"]["generic"]["columns"]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _row(name: str, findings: list[dict], **more) -> dict:
    out = {"name": name, "ok": not findings, "checked": True, **more}
    if findings:
        out.update(findings=findings[:_LIST_CAP], findings_count=len(findings))
    return out


def _unchecked(name: str, reason: str) -> dict:
    return {"name": name, "ok": False, "checked": False, "reason": reason}


def bom_check(fab_dir: Path, cli, sch: Path | None) -> tuple[dict, list[dict]]:
    """``bom_vs_schematic`` and the BOM files it could not read. With no schematic the
    vendor BOMs are still held to the raw one, and the check is not a pass."""
    name = "bom_vs_schematic"
    files = sorted(fab_dir.glob("bom*.csv"))
    if not files:
        return _unchecked(name, "no BOM CSV in the package"), []
    generic, skipped, read = _generic_columns(fab_dir), [], {}
    for path in files:
        lines = read_bom(path, generic)
        if lines is None:
            skipped.append({"what": path.name, "why": "no reference column"})
        else:
            read[path.name] = lines
    reason, source = None, "the schematic"
    want: dict[str, Part] = {}
    if sch is None:
        reason = "no schematic found for the board"
    else:
        try:
            want = schematic_parts(cli, sch)
        except RuntimeError as exc:
            reason = str(exc)
    if reason is None and not read:
        reason = "no BOM in the package has a reference column"
    if reason is not None:
        source = "bom.csv"
        want = {r: Part(li.value or "", li.footprint or "", bool(li.dnp))
                for li in read.pop(source, []) for r in li.refs}
    found = [{"file": f, **row} for f, lines in read.items() if want or reason is None
             for row in bom_findings(lines, want, vendor=f != "bom.csv", source=source)]
    if reason is None:
        return _row(name, found, files=sorted(read), parts=len(want)), skipped
    return {**_row(name, found), **_unchecked(name, reason)}, skipped


def placement_check(pcb: Path, sch: Path | None, pos: Path | None, cli) -> dict:
    """``placement_complete``: the parts a fresh placement file of ``pcb`` has and
    ``pos`` lacks. ``excluded``: the parts the design keeps out of placement files."""
    from silkrein.fab import fab_dnp
    name = "placement_complete"
    if pos is None:
        return _unchecked(name, "no pick-and-place CSV in the package")
    board, rec = fab_dnp.reconcile(cli, pcb, sch)
    try:
        with tempfile.TemporaryDirectory(prefix="pos_again_") as tmp:
            again = Path(tmp) / "pos.csv"
            res = cli.export_pos(board, again)
            if not res.ok or not again.is_file():
                why = (res.stderr or res.stdout or "").strip()[-300:]
                return _unchecked(name, f"kicad-cli pcb export pos failed: {why}")
            want = Counter(fab_dnp.pos_refs(again))
    finally:
        fab_dnp.cleanup(board, pcb)
    missing = want - Counter(fab_dnp.pos_refs(pos))
    excluded = sorted({r for side in ("board", "schematic")
                       for r in rec.get(side, {}).get("exclude_from_pos_files", ())})
    source = {"excluded": excluded} if excluded else {}
    if not rec["checked"]:
        source["flags_from"] = "the board: no schematic was read"
    return _row(name, [{"ref": r, "problem": "on the board and not in the placement file"}
                       for r in missing], placed_on_board=want.total(), **source)


def package_checks(pcb: Path, fab_dir: Path, pos: Path | None,
                   sch: Path | None) -> tuple[list[dict], list[dict]]:
    """Both checks, and what they did not compare."""
    from silkrein.core.cli import KiCadCli
    from silkrein.core.schematic import origin_schematic
    try:
        cli = KiCadCli()
    except FileNotFoundError as exc:
        why = f"the parts could not be exported again: {exc}"
        return [_unchecked("placement_complete", why), _unchecked("bom_vs_schematic", why)], []
    sch = sch or origin_schematic(pcb)
    bom, skipped = bom_check(fab_dir, cli, sch)
    return [placement_check(pcb, sch, pos, cli), bom], [*skipped, NOT_COMPARED]


__all__ = ["Line", "Part", "bom_check", "bom_findings", "package_checks", "placement_check",
           "read_bom", "schematic_parts"]
