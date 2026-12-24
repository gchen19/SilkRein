"""Distributor / assembler BOM variants and a column-map BOM (issue #470).

``export_fab_package(bom_variants=[...])`` writes the ``raw`` / ``jlcpcb`` /
``lcsc`` BOMs straight from ``kicad-cli sch export bom``. The variants here
need more than a column rename — a quantity per line, a distributor part
number read from one of several property spellings, a report of the cells
that came out empty — so they are written from ONE wide kicad-cli export
(same ``--exclude-dnp`` as the existing vendor variants, so the same parts
are left out) and re-shaped in Python:

- ``digikey`` → ``bom.digikey.csv`` (DigiKey BOM Manager upload)
- ``mouser``  → ``bom.mouser.csv``  (Mouser BOM tool upload)
- ``pcbway``  → ``bom.pcbway.csv``  (PCBWay assembly BOM)
- ``generic`` → ``bom.generic.csv``, columns from the caller's ``bom_columns``

**Formats.** :mod:`silkrein.fab.fab_bom_formats` records, per variant, which
page the columns were read on, on what day, and what could not be opened. Every
report carries it (``format_checked`` / ``format_note`` / ``format_basis``).
``generic`` covers a template that disagrees without a code change.

**Unfilled cells.** Each variant names its ``required`` columns; a row with
one of them empty is listed in the report (``unfilled``: refs, MPN, missing
headers) and summarised in a warning, never written silently. For ``digikey``
and ``mouser`` that includes the distributor's own number, so an MPN without
one is named even where the vendor would match on the MPN. A column empty on every
line is listed in ``empty_columns`` and warned about too. ``generic``'s
sources are resolved against the schematic's fields, any case, and one that
matches none is refused (:mod:`silkrein.fab.fab_bom_columns`).

**Distributor numbers** are read from symbol properties, in the spellings of
:data:`silkrein.parts.authoring.distributor_pn.PROPERTY_ALIASES`. A build writes
``DigiKey`` for a spec that has the numbers, which
``resolve_circuit_mpns(keep_digikey_numbers=True)`` puts there. Nothing writes ``Mouser``: the
Mouser API's terms forbid storing what it returns, so that column holds only
what a person typed, and the ``mouser`` report says so (``number_source``).

**Minimum orders.** A DigiKey number whose minimum order is above the quantity in
the BOM is listed in the report (``below_minimum_order``) and warned about. The
quantity is one board's. The minimum is the symbol's ``DigiKey_MOQ``
property, which a build writes beside the number; a number typed by hand has none.

**Mount_Type** (``pcbway``) is ``smt`` / ``tht`` from the board's footprint
``(attr …)``; it is empty when no board was given or the footprint says neither.
"""
from __future__ import annotations

import csv
import tempfile
from pathlib import Path

from silkrein.core.cli import KiCadCli
from silkrein.fab import fab_bom_columns, fab_bom_formats
from silkrein.layout.authoring.pcb import footprint_attrs
from silkrein.parts.authoring import distributor_pn

# Logical source field → the symbol properties read for it, first non-empty wins.
_ALIASES: dict[str, tuple[str, ...]] = {
    "Reference": ("Reference",),
    "Value": ("Value",),
    "Footprint": ("Footprint",),
    "Manufacturer": ("Manufacturer",),
    "MPN": ("MPN",),
    "LCSC": ("LCSC",),
    "Description": ("Description",),
    "Datasheet": ("Datasheet",),
    **distributor_pn.PROPERTY_ALIASES,
}
# Fields computed per BOM line rather than read from a property.
_DERIVED = ("Quantity", "Item", "Package", "Mount_Type")
# Always exported: kicad-cli groups only on exported fields, and these are
# what makes two symbols the same BOM line.
_BASE = ("Reference", "Value", "Footprint", "MPN")

# Where a variant's distributor number can come from (#470).
_NUMBER_SOURCE = {
    "digikey": "the symbol's DigiKey property: typed by hand, or written by a build whose parts "
               "came from resolve_circuit_mpns(keep_digikey_numbers=True). DigiKey's API "
               "agreement (3.2 iv) forbids passing numbers from its API to third parties",
    "mouser": "only what a person typed into the symbol's Mouser property: Mouser's API terms "
              "(section 4) forbid storing what the API returns, so no build step writes it",
}

VARIANTS: dict[str, dict] = {
    "digikey": {
        "filename": "bom.digikey.csv",
        "columns": (
            # DigiKey's own names: its upload has every column picked by hand (#660)
            ("Quantity 1", "Quantity"),
            ("DigiKey Part Number", "DigiKey"),
            ("Manufacturer Part Number", "MPN"),
            ("Manufacturer Name", "Manufacturer"),
            ("Reference Designator", "Reference"),
            ("Customer Reference", "Value"),
        ),
        "required": ("Quantity 1", "DigiKey Part Number", "Manufacturer Part Number"),
        # What the upload does (#660): it cuts a longer cell without a message, a list made
        # without signing in takes 300 lines, and a line with no part number is looked up
        # by its Customer Reference.
        "max_length": {"Reference Designator": 255, "Customer Reference": 48},
        "max_lines": 300,
        "looked_up_by": ("DigiKey Part Number", "Manufacturer Part Number"),
    },
    "mouser": {
        "filename": "bom.mouser.csv",
        "columns": (
            # Mouser's own names: its upload does not recognise "Quantity" (#470)
            ("Mouser Part Number", "Mouser"),
            ("Mfr Part Number", "MPN"),
            ("Mfr Name", "Manufacturer"),
            ("Quantity 1", "Quantity"),
            ("Reference Designator", "Reference"),
            ("Description", "Value"),
        ),
        "required": ("Mouser Part Number", "Mfr Part Number", "Quantity 1"),
    },
    "pcbway": {
        "filename": "bom.pcbway.csv",
        "columns": (
            ("Designator", "Reference"),
            ("Quantity", "Quantity"),
            ("Value", "Value"),
            ("Footprint", "Package"),
            ("MPN", "MPN"),
            ("Manufacturer", "Manufacturer"),
            ("Mount_Type", "Mount_Type"),
        ),
        "required": ("Designator", "Quantity", "Footprint", "MPN"),
    },
    "generic": {
        "filename": "bom.generic.csv",
        "columns": None,            # from the call's ``bom_columns``
        "required": None,           # every mapped column
    },
}


def parse_columns(bom_columns) -> list[tuple[str, str]]:
    """``{"Header": "field", ...}`` or ``[["Header", "field"], ...]`` → pairs.

    ``field`` is a logical field (``Reference``, ``Quantity``, ``Item``,
    ``Value``, ``Footprint``, ``Package``, ``Mount_Type``, ``Manufacturer``,
    ``MPN``, ``LCSC``, ``DigiKey``, ``Mouser``, ``Description``, ``Datasheet``) or any
    other symbol property name. Sources are resolved later, against the
    schematic (:func:`silkrein.fab.fab_bom_columns.resolve_columns`). Raises ``ValueError`` on an
    empty map, a non-string entry or a repeated header.
    """
    if isinstance(bom_columns, dict):
        pairs = list(bom_columns.items())
    elif isinstance(bom_columns, (list, tuple)):
        pairs = [tuple(p) if isinstance(p, (list, tuple)) else (p,) for p in bom_columns]
    else:
        msg = "bom_columns must be a {header: field} dict or a list of [header, field] pairs"
        raise TypeError(msg)
    if not pairs:
        msg = "bom_columns is empty"
        raise ValueError(msg)
    out: list[tuple[str, str]] = []
    for p in pairs:
        if len(p) != 2 or not all(isinstance(x, str) and x.strip() for x in p):
            msg = f"bom_columns entry {p!r} is not a [header, field] pair of non-empty strings"
            raise ValueError(msg)
        out.append((p[0], p[1].strip()))
    headers = [h for h, _ in out]
    if len(set(headers)) != len(headers):
        msg = f"bom_columns repeats a header: {headers}"
        raise ValueError(msg)
    return out


def _source_props(columns: list[tuple[str, str]]) -> list[str]:
    """Every symbol property the wide export must carry for ``columns``."""
    props: list[str] = list(_BASE)
    for _, field in columns:
        if field in _DERIVED:
            names = _ALIASES["Footprint"] if field in ("Package", "Mount_Type") else ()
        else:
            names = _ALIASES.get(field, (field,))
        if field == "DigiKey":
            names = (*names, distributor_pn.MOQ_PROPERTY)
        props += [n for n in names if n not in props]
    return props


def _wide_rows(cli: KiCadCli, sch: Path, props: list[str]) -> list[dict]:
    """One kicad-cli BOM export with every needed property, DNP left out.

    Symbols are grouped on EVERY exported property but the reference, so a
    line never hides two parts whose distributor numbers differ."""
    with tempfile.TemporaryDirectory(prefix="silkrein_bom_") as tmp:
        wide = Path(tmp) / "wide.csv"
        res = cli._run(
            "sch", "export", "bom", str(sch), "-o", str(wide),
            "--fields", ",".join(props), "--labels", ",".join(props),
            "--group-by", ",".join(p for p in props if p != "Reference"),
            "--exclude-dnp",
            "--ref-range-delimiter", "",
        )
        if not res.ok or not wide.is_file():
            msg = f"kicad-cli sch export bom failed: {(res.stderr or res.stdout or '').strip()}"
            raise RuntimeError(msg)
        with wide.open(newline="", encoding="utf-8-sig") as fh:
            return list(csv.DictReader(fh))


def _cell(row: dict, field: str, item: int) -> str:
    refs = [r.strip() for r in (row.get("Reference") or "").split(",") if r.strip()]
    if field == "Quantity":
        return str(len(refs))
    if field == "Item":
        return str(item)
    if field == "Reference":
        return ",".join(refs)
    if field == "Package":
        return (row.get("Footprint") or "").split(":")[-1].strip()
    for name in _ALIASES.get(field, (field,)):
        val = (row.get(name) or "").strip()
        if val:
            return val
    return ""


def _mount(refs: list[str], mounts: dict[str, str]) -> str:
    """``smt`` / ``tht`` for a line; both, ``/``-joined, when its parts differ."""
    return "/".join(sorted({mounts[r] for r in refs if mounts.get(r)}))


def _below_minimum(rows: list[dict]) -> list[dict]:
    """The DigiKey numbers whose minimum order is above what the whole BOM uses
    of them, which may be more than one line."""
    use: dict[tuple[str, int], dict] = {}
    for i, row in enumerate(rows, start=1):
        pn = _cell(row, "DigiKey", i)
        minimum = distributor_pn.minimum_order(row, pn)
        if minimum:
            entry = use.setdefault((pn, minimum), {
                "refs": [], "mpn": _cell(row, "MPN", i) or None, "number": pn})
            entry["refs"] += _cell(row, "Reference", i).split(",")
    return [{**e, "quantity": len(e["refs"]), "minimum": minimum}
            for (_, minimum), e in use.items() if len(e["refs"]) < minimum]


def minimum_warning(rep: dict) -> str:
    """The one-line warning for ``rep``'s numbers below their minimum order."""
    low = rep["below_minimum_order"]
    shown = "; ".join(f"{','.join(u['refs'])}: {u['number']} needs {u['minimum']}, one board "
                      f"uses {u['quantity']}" for u in low[:6])
    more = f"; +{len(low) - 6} more" if len(low) > 6 else ""
    return (f"{rep['file']}: {len(low)} DigiKey number(s) with a minimum order above the "
            f"quantity ({shown}{more})")


def _too_long(spec: dict, headers: list[str], written: list[list[str]]) -> dict:
    """The cells longer than the vendor's field (``max_length`` of the variant)."""
    limits = spec.get("max_length")
    if not limits:
        return {}
    return {"too_long": [
        {"line": n, "header": h, "length": len(c), "limit": limits[h]}
        for n, cells in enumerate(written, start=1)
        for h, c in zip(headers, cells, strict=True) if len(c) > limits.get(h, len(c))]}


def too_long_warning(rep: dict) -> str:
    """The one-line warning for ``rep``'s cells the vendor would cut."""
    cut = rep["too_long"]
    shown = "; ".join(f"part line {u['line']}, {u['header']}: {u['length']} characters, "
                      f"the field takes {u['limit']}" for u in cut[:6])
    more = f"; +{len(cut) - 6} more" if len(cut) > 6 else ""
    return (f"{rep['file']}: {len(cut)} cell(s) longer than the vendor's field ({shown}{more}); "
            f"the file has the full text and the quantities are not affected")


def _no_part_number(spec: dict, headers: list[str], written: list[list[str]]) -> dict:
    """The part lines with none of the variant's ``looked_up_by`` cells filled."""
    keys = spec.get("looked_up_by")
    if not keys:
        return {}
    at = [headers.index(k) for k in keys]
    return {"no_part_number": [n for n, cells in enumerate(written, start=1)
                               if not any(cells[i] for i in at)]}


def upload_warnings(variant: str, rep: dict) -> list[str]:
    """What the vendor's upload would do with ``rep``'s file and not say."""
    out: list[str] = []
    if rep.get("too_long"):
        out.append(too_long_warning(rep))
    if rep.get("no_part_number"):
        lines = rep["no_part_number"]
        shown = ", ".join(map(str, lines[:6])) + (f"; +{len(lines) - 6} more"
                                                  if len(lines) > 6 else "")
        out.append(f"{rep['file']}: part line(s) {shown} have no part number: the upload looks "
                   f"such a line up by its Customer Reference (the value) and can pick a "
                   f"wrong part; leave them out or fill them in")
    limit = VARIANTS[variant].get("max_lines")
    if limit and rep["rows"] > limit:
        out.append(f"{rep['file']}: {rep['rows']} part lines; a list made without signing in "
                   f"takes {limit}")
    return out


def _format_report(variant: str) -> dict:
    """How far ``variant``'s format was checked; ``generic``'s is the caller's own."""
    if variant == "generic":
        return {"format_checked": None, "format_note": "columns from the bom_columns argument"}
    source = _NUMBER_SOURCE.get(variant)
    return {**fab_bom_formats.stamp(variant), **({"number_source": source} if source else {})}


def report_written(path: Path, variant: str, required: tuple[str, ...], refs: str) -> dict:
    """The report of a BOM kicad-cli wrote itself (``jlcpcb`` / ``lcsc``), read
    back from ``path``; ``refs`` is the header of its designator column."""
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    unfilled = []
    for row in rows:
        missing = [h for h in required if not (row.get(h) or "").strip()]
        if missing:
            unfilled.append({
                "refs": [r.strip() for r in (row.get(refs) or "").split(",") if r.strip()],
                "missing": missing})
    return {"file": path.name, "rows": len(rows), "required": list(required),
            "unfilled": unfilled, **_format_report(variant)}


def write_variant(rows: list[dict], variant: str, out_dir: Path,
                  columns: list[tuple[str, str]] | None = None,
                  mounts: dict[str, str] | None = None) -> dict:
    """Write one variant's CSV from the wide rows; return its report."""
    spec = VARIANTS[variant]
    cols = list(spec["columns"] or columns or ())
    required = spec["required"] or tuple(h for h, _ in cols)
    path = Path(out_dir) / spec["filename"]
    unfilled: list[dict] = []
    written: list[list[str]] = []
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([h for h, _ in cols])
        for i, row in enumerate(rows, start=1):
            refs = _cell(row, "Reference", i).split(",")
            cells = [_mount(refs, mounts or {}) if f == "Mount_Type" else _cell(row, f, i)
                     for _, f in cols]
            w.writerow(cells)
            written.append(cells)
            missing = [h for (h, _), c in zip(cols, cells, strict=True)
                       if h in required and not c]
            if missing:
                unfilled.append({"refs": refs,
                                 "mpn": _cell(row, "MPN", i) or None,
                                 "missing": missing})
    return {
        "file": spec["filename"], "rows": len(rows),
        "columns": [{"header": h, "field": f} for h, f in cols],
        "required": list(required), "unfilled": unfilled,
        "empty_columns": fab_bom_columns.empty_columns([h for h, _ in cols], written),
        **({"below_minimum_order": _below_minimum(rows)}
           if any(f == "DigiKey" for _, f in cols) else {}),
        **_too_long(spec, [h for h, _ in cols], written),
        **_no_part_number(spec, [h for h, _ in cols], written),
        **_format_report(variant),
    }


def unfilled_warning(variant: str, rep: dict) -> str:
    """The one-line warning for ``rep``'s unfilled rows."""
    shown = "; ".join(f"{','.join(u['refs'])}: {', '.join(u['missing'])}"
                      for u in rep["unfilled"][:6])
    more = f"; +{len(rep['unfilled']) - 6} more" if len(rep["unfilled"]) > 6 else ""
    return (f"{rep['file']}: {len(rep['unfilled'])} of {rep['rows']} line(s) have an "
            f"empty required column ({shown}{more}) — see bom_reports[{variant!r}]")


def _generic_columns(bom_columns, sch: Path) -> list[tuple[str, str]]:
    """``bom_columns`` parsed, each source resolved against ``sch``'s fields
    (:mod:`silkrein.fab.fab_bom_columns`)."""
    logical = [*_ALIASES, *_DERIVED]
    fields = fab_bom_columns.schematic_fields(sch)
    return fab_bom_columns.resolve_columns(parse_columns(bom_columns), logical, fields)


def export_variants(cli: KiCadCli, sch: Path, out_dir: Path, variants: list[str],
                    bom_columns=None, pcb: Path | None = None) -> dict:
    """Write each requested variant of :data:`VARIANTS` into ``out_dir``.
    ``pcb`` is the board ``Mount_Type`` is read from.

    Returns ``{"files": [Path], "reports": {variant: report}, "warnings": [...],
    "errors": [...]}``. A bad ``bom_columns`` or a failed kicad-cli run is an
    error and writes nothing; empty required cells are warnings.
    """
    out: dict = {"files": [], "reports": {}, "warnings": [], "errors": []}
    wanted = [v for v in dict.fromkeys(variants) if v in VARIANTS]
    columns = None
    if "generic" in wanted:
        if bom_columns is None:
            out["errors"].append("bom_variants 'generic' needs bom_columns "
                                 "({header: field}); bom.generic.csv not written")
            wanted.remove("generic")
        else:
            try:
                columns = _generic_columns(bom_columns, sch)
            except (TypeError, ValueError) as exc:
                out["errors"].append(f"bom_columns: {exc}; bom.generic.csv not written")
                wanted.remove("generic")
    elif bom_columns is not None:
        out["warnings"].append("bom_columns has no effect without the 'generic' BOM variant")
    if not wanted:
        return out
    every = [c for v in wanted for c in (VARIANTS[v]["columns"] or columns)]
    try:
        rows = _wide_rows(cli, sch, _source_props(every))
    except RuntimeError as exc:
        out["errors"].append(f"export_bom[{','.join(wanted)}]: {exc}")
        return out
    mounts = (footprint_attrs.mount_types(Path(pcb).read_text(encoding="utf-8"))
              if pcb is not None and Path(pcb).is_file() else {})
    for v in wanted:
        rep = write_variant(rows, v, out_dir, columns, mounts)
        out["reports"][v] = rep
        out["files"].append(Path(out_dir) / rep["file"])
        if rep["unfilled"]:
            out["warnings"].append(unfilled_warning(v, rep))
        if rep.get("below_minimum_order"):
            out["warnings"].append(minimum_warning(rep))
        out["warnings"] += upload_warnings(v, rep)
        if rep["empty_columns"]:
            out["warnings"].append(f"{rep['file']}: column(s) empty on every line: "
                                   f"{', '.join(rep['empty_columns'])}")
    return out
