"""Phase 5: one-call fabrication-package export.

``export_fab_package(project, out_dir)`` orchestrates every ``kicad-cli``
export subcommand we wrap in :mod:`kicad_mcp.cli`, stages the outputs into
a directory layout that matches what contract manufacturers expect, and
writes a ``manifest.json`` with per-file SHA-256 so reruns can be diffed.

The intent is "agent generates a board, calls one tool, hands the output
to a fab house." No agent intelligence here — just wrapping + manifesting.

Output layout::

    out_dir/
    ├── manifest.json
    ├── gerbers/               one file per fab layer + *-job.gbrjob (#708)
    ├── drill/                 *-PTH.drl + *-NPTH.drl, a PDF map of each, *-drill.rpt
    ├── pick_and_place.csv
    ├── pick_and_place.<v>.csv (jlcpcb, if in pos_variants)
    ├── bom.csv
    ├── bom.jlcpcb.csv         (if "jlcpcb" in bom_variants)
    ├── bom.lcsc.csv           (if "lcsc" in bom_variants)
    ├── bom.<v>.csv            (digikey / mouser / pcbway / generic, #470)
    ├── pcb.pdf
    ├── schematic.pdf
    └── board.step             (if include_3d)

BOM vendor variants are emitted via ``kicad-cli``'s own ``--fields`` /
``--labels`` / ``--group-by`` flags rather than post-processed — one less
moving part, and the output matches whatever KiCad's native export would
produce.
"""
from __future__ import annotations

import csv
import datetime as _dt
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

from silkrein.core.authoring.antenna_corners import required_by_project, unreadable
from silkrein.core.cli import CliResult, KiCadCli
from silkrein.core.fab_artifact import FabArtifact
from silkrein.core.fab_artifact import sha256_file as _sha256
from silkrein.core.kicad_files import KiCadFileError, has_footprint
from silkrein.core.legacy_schematic import is_legacy_schematic
from silkrein.core.schematic import origin_schematic, schematic_not_found
from silkrein.core.unrun_check import TOOL_FAILURES, check_error_warnings, mark, unrun
from silkrein.fab import fab_run_files

# --- BOM variant specs ------------------------------------------------------

# Fields + labels passed to ``kicad-cli sch export bom`` per variant. What each
# vendor layout was checked against: :mod:`silkrein.fab.fab_bom_formats`.

_BOM_VARIANT_SPECS: dict[str, dict] = {
    "raw": {
        # KiCad defaults — the human-readable BOM you'd review before ordering.
        "fields": "Reference,Value,Footprint,QUANTITY,DNP",
        "labels": "Refs,Value,Footprint,Qty,DNP",
        "group_by": "Value,Footprint",
        "exclude_dnp": False,
        "filename": "bom.csv",
    },
    "jlcpcb": {
        # JLCPCB SMT assembly expects: Comment, Designator, Footprint, LCSC Part #.
        # Our group-by merges identical parts so Designators collapse into a
        # comma-separated list (what JLCPCB ingests).
        # LCSC is in the group: a line carries ONE part number, so two parts of
        # one value with different codes, or one without, are separate lines (#470).
        "fields": "Reference,Value,Footprint,LCSC",
        "labels": "Designator,Comment,Footprint,LCSC Part #",
        "group_by": "Value,Footprint,LCSC",
        "required": ("Designator", "Comment", "Footprint", "LCSC Part #"),
        "exclude_dnp": True,
        "filename": "bom.jlcpcb.csv",
    },
    "lcsc": {
        # LCSC's order-upload template is richer — include manufacturer fields.
        "fields": "Reference,Value,Footprint,Manufacturer,MPN,LCSC,QUANTITY",
        "labels": "Reference,Value,Footprint,Manufacturer,Mfr Part Number,LCSC Part #,Quantity",
        "group_by": "Value,Footprint,Manufacturer,MPN,LCSC",
        "required": ("Reference", "Mfr Part Number", "LCSC Part #", "Quantity"),
        "exclude_dnp": True,
        "filename": "bom.lcsc.csv",
    },
}


def bom_variants_supported() -> list[str]:
    from silkrein.fab.fab_bom_vendor import VARIANTS
    return sorted({*_BOM_VARIANT_SPECS, *VARIANTS})


# --- dataclasses ------------------------------------------------------------


@dataclass
class FabPackage:
    """Outcome of :func:`export_fab_package`."""
    project_name: str
    out_dir: Path
    manifest_path: Path
    files: list[FabArtifact] = field(default_factory=list)
    zip_path: Optional[Path] = None
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # JLC assembly-catalog enrichment summary (opt-in via jlc_catalog=True):
    # {"summary": {...counts + fee exposure...}, "parts": {code: {...}}}
    jlc_catalog: Optional[dict] = None
    # Panelization result (opt-in via panel=; issue SR-759). The full
    # ``authoring.panelize.panelize`` dict — panel size, board origins, tabs,
    # mouse-bite count, tooling holes, fiducials, tab/pad conflicts.
    panel: dict | None = None
    # Safety-spacing evidence summary (issue SR-752). ``None`` for a board that
    # declares no isolation domains — which is every ordinary board, and the
    # reason this key is absent rather than empty.
    safety_spacing: dict | None = None
    # Antenna gate verdicts (issue SR-767). ``None`` for a board that declares
    # no antenna — same convention as ``safety_spacing``.
    antenna_gate: dict | None = None
    # SR-2288 — KiCad DRC of the exported board: error / unconnected / parity
    # counts and a ``verdict``. See :mod:`kicad_mcp.fab_drc`.
    drc: dict | None = None
    # What the plot-time zone refill changed versus the fill stored in the board
    # (SR-2309) — :func:`kicad_mcp.zone_refill.refill_delta`, or the reason it was
    # not measured. Always set by ``export_fab_package``. ``antennas`` (#84) is
    # there when a verdict sidecar sits beside the board: whose solve region the
    # refill moved copper in (:mod:`silkrein.fab.fab_antenna_refill`).
    zone_refill: dict | None = None
    # SR-2588 — per-kind file checks of the opt-in IPC-D-356 / IPC-2581 / ODB++
    # exports (:mod:`kicad_mcp.fab_interchange`). ``None`` unless asked for.
    interchange: dict | None = None
    # SR-2589 — what the opt-in assembly / fab drawings show and the checks on
    # them (:mod:`kicad_mcp.fab_drawings`). ``None`` unless asked for.
    drawings: dict | None = None
    # SR-2607 — how the pick-and-place file was made to name the same parts as
    # the BOMs (:mod:`kicad_mcp.fab_dnp`). Always set by ``export_fab_package``.
    dnp_reconcile: dict | None = None
    # SR-2555 — which published fab stackup the board is drawn on, whether it
    # must be selected at order time, and what the fab default would do to the
    # impedances (:mod:`kicad_mcp.fab_stackup`). Always set by
    # ``export_fab_package``; ``determined: False`` says the name is unknown.
    stackup: dict | None = None
    # SR-2789 — 3D export with on_escaping_models="strip": the (model …) nodes
    # left out of board.<fmt>. ``None`` = not asked (refuse) or no 3D export.
    stripped_models: list | None = None
    # #470 — per-variant report of every vendor and generic BOM
    # (:mod:`silkrein.fab.fab_bom_vendor`): rows, the lines with an empty
    # required column, what the format was checked against and what not.
    bom_reports: dict | None = None
    # #690 — what was already in ``out_dir`` and is not from this export
    # (:mod:`silkrein.fab.fab_run_files`). ``None`` when there is nothing.
    unlisted_files: list[str] | None = None
    # #707 — per vendor placement file: the rotation offsets applied and the
    # footprints without one (:mod:`silkrein.fab.fab_placement`).
    pos_reports: dict | None = None
    # #708 — fab layers plotted, layers the board uses that got no gerber, and
    # drawings on layers not plotted (:mod:`silkrein.fab.fab_gerber_layers`).
    # ``None`` when no gerbers were written.
    gerber_layers: dict | None = None

    @property
    def ok(self) -> bool:
        return not self.errors

    def file_by_category(self, category: str) -> list[FabArtifact]:
        return [f for f in self.files if f.category == category]

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "project_name": self.project_name,
            "out_dir": str(self.out_dir),
            "manifest_path": str(self.manifest_path),
            "files": [f.to_dict() for f in self.files],
            "zip_path": str(self.zip_path) if self.zip_path else None,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
            **({"jlc_catalog": self.jlc_catalog}
               if self.jlc_catalog is not None else {}),
            **({"panel": self.panel} if self.panel is not None else {}),
            **({"safety_spacing": self.safety_spacing}
               if self.safety_spacing is not None else {}),
            **({"antenna_gate": self.antenna_gate}
               if self.antenna_gate is not None else {}),
            **({"drc": self.drc} if self.drc is not None else {}),
            **({"zone_refill": self.zone_refill}
               if self.zone_refill is not None else {}),
            **({"dnp_reconcile": self.dnp_reconcile}
               if self.dnp_reconcile is not None else {}),
            **({"interchange": self.interchange}
               if self.interchange is not None else {}),
            **({"drawings": self.drawings}
               if self.drawings is not None else {}),
            **({"stackup": self.stackup} if self.stackup is not None else {}),
            **({"stripped_models": self.stripped_models}
               if self.stripped_models is not None else {}),
            **({"bom_reports": self.bom_reports}
               if self.bom_reports is not None else {}),
            **({"unlisted_files": self.unlisted_files}
               if self.unlisted_files else {}),
            **({"pos_reports": self.pos_reports}
               if self.pos_reports is not None else {}),
            **({"gerber_layers": self.gerber_layers}
               if self.gerber_layers is not None else {}),
        }


def _export_3d(pkg: FabPackage, cli: KiCadCli, pcb: Path, out: Path,
               fmt: str, on_escaping_models: str) -> None:
    """Export ``board.<fmt>``; record ``stripped_models`` under "strip" (SR-2789)."""
    three_d_file = out / f"board.{fmt}"
    try:
        res = cli.export_pcb_3d(pcb, three_d_file, fmt=fmt,
                                on_escaping_models=on_escaping_models)
    except ValueError as e:      # bad format / mode, or ModelPathRefused
        pkg.errors.append(f"export_pcb_3d: {e}")
        return
    pkg.stripped_models = res.stripped_models
    if res.stripped_models:
        pkg.warnings.append(
            f"export_pcb_3d: {len(res.stripped_models)} out-of-workspace 3D "
            f"model(s) left out of {three_d_file.name} (stripped_models)")
    if _expect_ok(res, pkg, f"export_pcb_3d[{fmt}]") and three_d_file.exists():
        _record(pkg, three_d_file, "3d")


def _check_zone_refill(pkg: FabPackage, cli: KiCadCli, pcb: Path,
                       gerber_dir: Path, refill_zones: bool) -> None:
    """Record what the plot-time refill changed (SR-2309). Never fails the export."""
    if not refill_zones:
        pkg.zone_refill = {"refill_zones": False, "checked": False,
                           "reason": "refill_zones=False: the stored fill was plotted as-is"}
        from silkrein.core.zone_fill_diff import unfilled_zones
        empty = unfilled_zones(pcb)
        if empty:
            pkg.zone_refill["unfilled_zones"] = empty
            shown = ", ".join(f"{z['net'] or '(no net)'} on {'/'.join(z['layers'])}"
                              for z in empty[:6])
            more = f" (+{len(empty) - 6} more)" if len(empty) > 6 else ""
            pkg.warnings.append(
                f"zones with no stored fill: {shown}{more}. refill_zones=False plots them as "
                "empty. Export with refill_zones=True, or fill the zones and save first")
        return
    from silkrein.core import zone_refill
    from silkrein.fab import gerber_inspect

    if not gerber_inspect.gerbonara_available():
        pkg.zone_refill = {"refill_zones": True, "checked": False,
                           "reason": "gerbonara is not installed"}
        return
    from silkrein.fab import fab_antenna_refill

    antennas = fab_antenna_refill.antenna_regions(pcb)   # #84: fresh verdicts beside the board
    regions = antennas["regions"]
    try:
        delta = zone_refill.refill_delta(
            cli, pcb, gerber_dir,
            regions={ref: r["bbox_mm"] for ref, r in regions.items()} or None)
    except Exception as exc:  # diagnostics never sink an export
        delta = unrun(exc, expected=TOOL_FAILURES, what="plot-time refill comparison",
                      limit=None, reason=f"refill comparison failed: {exc}")
        pkg.warnings += check_error_warnings(delta, "zone_refill")
    pkg.zone_refill = {"refill_zones": True, **delta}
    warning = zone_refill.refill_warning(delta, pcb.name)
    if warning:
        pkg.warnings.append(warning)
    if antennas["sidecar"]:
        found = fab_antenna_refill.antenna_refill_findings(delta, regions)
        pkg.zone_refill["antennas"] = {**antennas, "findings": found}
        pkg.warnings += [fab_antenna_refill.antenna_refill_warning(r, pcb.name) for r in found]


# --- project resolution -----------------------------------------------------


def _resolve_project(project: Path | str) -> tuple[Path, Path, Path]:
    """Return ``(project_dir, sch_path, pcb_path)`` from a flexible input.

    Accepts either a ``.kicad_pro`` file, a directory containing exactly one
    ``.kicad_pro``, or a ``.kicad_pcb`` / ``.kicad_sch`` (in which case the
    sibling with the same stem is assumed). The schematic is the one
    ``origin_schematic`` finds (#194): a routed ``<stem>.routed.kicad_pcb`` reads
    ``<stem>.kicad_sch``, a custom ``out_pcb`` its origin record; the board, and
    so every file the bundle names, keeps its own stem. Raises ``FileNotFoundError`` on
    a missing path, ``ValueError`` when a directory has zero / multiple pro
    files.
    """
    p = Path(project)
    if not p.exists():
        raise FileNotFoundError(f"project path does not exist: {p}")

    if p.is_dir():
        pros = sorted(p.glob("*.kicad_pro"))
        if not pros:
            raise ValueError(f"no .kicad_pro in {p}")
        if len(pros) > 1:
            raise ValueError(
                f"multiple .kicad_pro in {p}; pass one explicitly: "
                f"{[x.name for x in pros]}"
            )
        pro = pros[0]
    elif p.suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        pro = p.with_suffix(".kicad_pro")
    else:
        raise ValueError(
            f"unexpected project path {p}: want .kicad_pro / .kicad_sch / "
            f".kicad_pcb or a directory containing one"
        )

    stem = pro.stem
    proj_dir = pro.parent
    sch = origin_schematic(pro) or proj_dir / f"{stem}.kicad_sch"
    pcb = proj_dir / f"{stem}.kicad_pcb"
    legacy = proj_dir / f"{stem}.sch"
    if not sch.is_file() and pcb.is_file() and is_legacy_schematic(legacy):
        msg = (f"sch not found: {sch} — {legacy.name} beside it is a KiCad 5 legacy "
               "schematic, which kicad-cli 10 opens without linking any symbol (its BOM "
               "comes out header-only and its netlist empty). Open it in the "
               "KiCad 10 GUI and save it as .kicad_sch, then re-run.")
        raise FileNotFoundError(msg)
    missing = (f"sch not found: {sch} — {schematic_not_found(pro)}" if not sch.is_file()
               else None if pcb.is_file() else f"pcb not found: {pcb}")
    if missing:
        raise FileNotFoundError(missing)
    return proj_dir, sch, pcb


# --- SHA-256 + artifact recording ------------------------------------------


def _record(pkg: FabPackage, path: Path, category: str) -> None:
    """Index ``path`` into ``pkg.files`` with sha256 + size.

    ``pkg.out_dir`` is already ``.resolve()``-d; resolve ``path`` too so
    macOS's ``/tmp`` ↔ ``/private/tmp`` symlink aliasing doesn't break the
    ``relative_to`` check.
    """
    rel = path.resolve().relative_to(pkg.out_dir).as_posix()
    pkg.files.append(FabArtifact(
        path=rel,
        size_bytes=path.stat().st_size,
        sha256=_sha256(path),
        category=category,
    ))


def _record_all(pkg: FabPackage, paths: Iterable[Path], category: str) -> None:
    for path in paths:
        _record(pkg, path, category)


# --- per-stage helpers ------------------------------------------------------


def _expect_ok(res: CliResult, pkg: FabPackage, label: str) -> bool:
    if not res.ok:
        pkg.errors.append(
            f"{label} failed (rc={res.returncode}): {res.stderr.strip()[:400]}"
        )
        return False
    return True


def _export_panel(
    pkg: FabPackage, cli: KiCadCli, pcb: Path, out: Path,
    panel: dict, project_name: str, extra_layers: Iterable[str] = (),
) -> None:
    """Panelize ``pcb`` and stage the PANEL's gerbers/drill/P&P (issue SR-759).

    Lives under ``out/panel/`` alongside the single-board set, and every file
    lands in the same manifest with its own SHA-256 — the panel is the thing the
    assembly house actually runs, so it has to be hashed and shipped, not
    described. A panel-spec violation (sub-minimum rail and friends) raises out
    of ``panelize`` and is recorded as an export error rather than sinking the
    rest of the bundle: the single-board artifacts are still worth having.
    """
    from silkrein.core.board_load_check import with_board_load
    from silkrein.fab import fab_gerber_layers
    from silkrein.fab.authoring.panelize import panelize

    panel_dir = out / "panel"
    panel_dir.mkdir(exist_ok=True)
    panel_pcb = panel_dir / f"{project_name}-panel.kicad_pcb"
    try:
        pkg.panel = panelize(pcb, panel_pcb, panel)
    except (TypeError, ValueError, FileNotFoundError) as exc:
        pkg.errors.append(f"panelize: {exc}")
        return
    # #107: KiCad's own answer to loading the panel, as panelize_board gives it.
    with_board_load(pkg.panel, panel_pcb)
    load = pkg.panel["board_load"]
    if load.get("checked") and not load["ok"]:
        pkg.errors.append(f"panel: KiCad cannot load {panel_pcb.name} ({load['message']})")
    pkg.warnings.extend(f"panel: {w}" for w in pkg.panel.get("warnings", ()))
    _record(pkg, panel_pcb, "panel")

    # The V-score lines and their label are on Cmts.User: the fab scores by them.
    lines = pkg.panel.get("vscore_lines_mm") or {}
    layers = [*extra_layers, *(["Cmts.User"] if lines.get("x") or lines.get("y") else [])]
    res, files = fab_run_files.export_dir(
        panel_dir / "gerbers",
        lambda d: cli.export_gerbers(panel_pcb, d, extra_layers=layers),
        inspect=lambda d: fab_gerber_layers.add_to_package(
            pkg, panel_pcb, d, layers, panel=True))
    if _expect_ok(res, pkg, "export_gerbers[panel]"):
        _record_all(pkg, files, "panel_gerbers")

    res, files = fab_run_files.export_dir(
        panel_dir / "drill", lambda d: cli.export_drill(
            panel_pcb, d, generate_map=True, generate_report=True))
    if _expect_ok(res, pkg, "export_drill[panel]"):
        _record_all(pkg, files, "panel_drill")

    pos_file = panel_dir / "pick_and_place.csv"
    if _expect_ok(cli.export_pos(panel_pcb, pos_file), pkg,
                  "export_pos[panel]") and pos_file.exists():
        _record(pkg, pos_file, "panel_pos")


def _export_vendor_boms(pkg: FabPackage, cli: KiCadCli, sch: Path, out: Path,
                        variants: list[str], bom_columns, pcb: Path) -> None:
    """The #470 variants (:mod:`silkrein.fab.fab_bom_vendor`) into ``pkg``, and
    a report on every vendor BOM, the ``jlcpcb`` / ``lcsc`` ones included."""
    from silkrein.fab import fab_bom_vendor, fab_jlc_part_check

    reports: dict = {}
    exported = {f.path for f in pkg.file_by_category("bom")}
    for variant in dict.fromkeys(variants):
        spec = _BOM_VARIANT_SPECS.get(variant, {})
        if "required" in spec and spec["filename"] in exported:
            rep = fab_bom_vendor.report_written(out / spec["filename"], variant, spec["required"],
                                                spec["labels"].split(",")[0])
            reports[variant] = rep
            if rep["unfilled"]:
                pkg.warnings.append(fab_bom_vendor.unfilled_warning(variant, rep))
    res = fab_bom_vendor.export_variants(cli, sch, out, variants, bom_columns, pcb)
    pkg.warnings += res["warnings"]
    pkg.errors += res["errors"]
    reports.update(res["reports"])
    if reports:
        pkg.bom_reports = reports
        fab_jlc_part_check.add_to_package(pkg, cli, sch)
    for path in res["files"]:
        _record(pkg, path, "bom")


def _export_bom_variant(
    cli: KiCadCli, sch: Path, variant: str, out_dir: Path,
) -> CliResult:
    """Run ``kicad-cli sch export bom`` with per-variant column layout."""
    spec = _BOM_VARIANT_SPECS[variant]
    out_file = out_dir / spec["filename"]
    args = [
        "sch", "export", "bom", str(sch),
        "-o", str(out_file),
        "--fields", spec["fields"],
        "--labels", spec["labels"],
        "--group-by", spec["group_by"],
    ]
    if spec.get("exclude_dnp"):
        args.append("--exclude-dnp")
    res = cli._run(*args)
    if res.ok and out_file.exists():
        res.artifacts = [out_file]
    return res


# --- JLC assembly-catalog BOM enrichment -------------------------------------

_LCSC_CODE_RE = re.compile(r"^C\d+$", re.IGNORECASE)

# Columns appended to bom.jlcpcb.csv by _enrich_jlcpcb_bom. JLCPCB's upload
# parser ignores extra columns, so the enriched file stays upload-ready.
_JLC_BOM_COLUMNS = (
    "JLC Library Type", "JLC Preferred", "JLC Assembly Stock",
    "JLC Assembly MOQ",
)


def _enrich_jlcpcb_bom(
    csv_path: Path, lookup: Callable[[str], dict],
) -> dict:
    """Append per-part JLC assembly columns to an emitted ``bom.jlcpcb.csv``.

    Looks up each row's ``LCSC Part #`` (exact C-codes only, deduplicated)
    in the JLC assembly catalog and appends the ``_JLC_BOM_COLUMNS``:
    basic/extended library flag (+``preferred`` marker), JLC assembly stock
    and assembly MOQ. Rows without a valid C-code get honest placeholders
    (``no LCSC code`` / ``not in catalog`` / ``lookup failed``) rather than
    blanks.

    Returns ``{"summary": {...}, "parts": {code: lookup_result}}`` — the
    summary is :func:`~kicad_mcp.footprints.jlc_catalog.summarize_jlc_lookups`
    plus ``rows_total`` / ``rows_without_code``. Raises nothing on lookup
    failure (failures are per-row diagnostics); raises ``ValueError`` only
    when the CSV itself lacks the LCSC column (wrong file).
    """
    from silkrein.parts.footprints.jlc_catalog import summarize_jlc_lookups

    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise ValueError(f"empty BOM CSV: {csv_path}")
    header = rows[0]
    try:
        lcsc_col = header.index("LCSC Part #")
    except ValueError:
        raise ValueError(
            f"no 'LCSC Part #' column in {csv_path.name} (columns: {header})"
        ) from None

    # Deduplicated lookups (a BOM repeats codes across grouped rows rarely,
    # but never pay for a repeat network hit).
    results: dict[str, dict] = {}
    rows_without_code = 0
    for row in rows[1:]:
        code = (row[lcsc_col].strip().upper() if lcsc_col < len(row) else "")
        if not _LCSC_CODE_RE.match(code):
            rows_without_code += 1
            continue
        if code in results:
            continue
        try:
            results[code] = lookup(code)
        except Exception as exc:  # noqa: BLE001 — per-row diagnostic, not fatal
            results[code] = {"ok": False, "code": code, "found": False,
                             "part": None, "error": str(exc)}

    def _cells(code: str) -> list[str]:
        if not _LCSC_CODE_RE.match(code):
            return ["no LCSC code", "", "", ""]
        res = results[code]
        if not res.get("ok"):
            return ["lookup failed", "", "", ""]
        if not res.get("found"):
            return ["not in catalog", "", "", ""]
        part = res["part"]
        lib = part.get("library_type") or "unknown"
        return [
            lib,
            "yes" if part.get("preferred") else "",
            _fmt(part.get("assembly_stock")),
            _fmt(part.get("assembly_moq")),
        ]

    def _fmt(v) -> str:
        return "" if v is None else str(v)

    out_rows = [header + list(_JLC_BOM_COLUMNS)]
    for row in rows[1:]:
        code = (row[lcsc_col].strip().upper() if lcsc_col < len(row) else "")
        out_rows.append(list(row) + _cells(code))
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(out_rows)

    summary = summarize_jlc_lookups(results)
    summary["rows_total"] = len(rows) - 1
    summary["rows_without_code"] = rows_without_code
    return {"summary": summary, "parts": results}


def _apply_jlc_bom_enrichment(
    pkg: FabPackage, bom_file: Path,
    jlc_lookup: Optional[Callable[[str], dict]],
) -> None:
    """Best-effort wrapper: run :func:`_enrich_jlcpcb_bom`, degrade to a
    warning (never an error) when the catalog is unusable so the BOM still
    ships un-enriched."""
    try:
        if jlc_lookup is None:
            from silkrein.parts.footprints.jlc_catalog import JlcCatalog
            jlc_lookup = JlcCatalog().lookup
        pkg.jlc_catalog = _enrich_jlcpcb_bom(bom_file, jlc_lookup)
    except Exception as exc:  # noqa: BLE001 — enrichment must not sink the bundle
        pkg.warnings.append(
            f"jlc_catalog enrichment skipped ({exc}); "
            f"{bom_file.name} shipped without JLC columns"
        )
        # SR-3371: a catalog that is missing/offline (OSError), a raw BOM
        # (ValueError) or a bad C-code (JlcCatalogError, a RuntimeError) is the
        # warning above; anything else is a defect in the enrichment.
        pkg.warnings += mark({}, exc, expected=(*TOOL_FAILURES, ValueError, RuntimeError),
                             what="jlc_catalog enrichment")
        return
    summary = pkg.jlc_catalog["summary"]
    if summary["parts_total"] and \
            summary["lookup_errors"] == summary["parts_total"]:
        pkg.warnings.append(
            "jlc_catalog: every catalog lookup failed (offline?); "
            "JLC columns show 'lookup failed' — see manifest jlc_catalog "
            "block for per-part errors"
        )


def _sourcing_backend_warnings() -> list[str]:
    """The "no sourcing backend" warning for the bundle, or ``[]`` (SR-3371).

    A probe that could not run says so; one that raised something other than a
    missing module or tool also says the probe itself is broken."""
    try:
        from silkrein.parts.footprints.availability import no_sourcing_backend_warning
        no_backend = no_sourcing_backend_warning()
    except Exception as exc:  # noqa: BLE001 — diagnostics never sink an export
        return [f"sourcing-backend availability probe failed: {exc}",
                *mark({}, exc, expected=(ImportError, *TOOL_FAILURES),
                      what="sourcing-backend probe")]
    return [no_backend] if no_backend else []


# --- entry point ------------------------------------------------------------


def _export_spacing_evidence(
    pkg: FabPackage, cli: KiCadCli, pcb: Path, out: Path,
    *, isolation: dict | None = None,
) -> None:
    """Issue SR-752 — required vs measured creepage/clearance per domain pair.

    Silent for a board that declares no isolation domains: no files, no
    manifest key, no README section. That is every ordinary board, and adding
    an empty "no safety domains" artifact to each of them would be noise.

    For a board that DOES declare them, the report is not optional and its
    failures are not warnings. A bundle claiming 60601-class isolation whose
    evidence could not be measured — a creepage-blind ``kicad-cli`` (SR-769), a
    DRC that would not run, a ``.kicad_dru`` whose numbers no longer match the
    declared inputs — lands in ``pkg.errors`` and flips ``ok`` False. The
    files are still written: a report saying what could not be measured is
    the artifact, and silence is the failure mode this epic exists to prevent.
    """
    from silkrein.fab.authoring.spacing_evidence import (
        build_spacing_evidence,
        write_spacing_evidence,
    )

    try:
        evidence = build_spacing_evidence(pcb, cli=cli, isolation=isolation)
    except Exception as exc:   # reported in pkg.errors, never swallowed
        from silkrein.core.drc import DRC_COULD_NOT_RUN
        pkg.errors.append(
            f"safety_spacing_evidence: could not be produced "
            f"({type(exc).__name__}: {exc})")
        pkg.errors += mark({}, exc, expected=(*DRC_COULD_NOT_RUN, KiCadFileError),
                           what="safety_spacing_evidence")
        return
    if evidence is None:
        return
    for path in write_spacing_evidence(evidence, out):
        _record(pkg, path, "safety")
    pkg.safety_spacing = evidence.summary()
    pkg.warnings += [f"safety_spacing: {w}" for w in evidence.warnings]
    pkg.errors += [f"safety_spacing: {e}" for e in evidence.errors]
    violating = [f"{p.domain_a}<->{p.domain_b}" for p in evidence.pairs
                 if p.status == "violation"]
    if violating:
        pkg.errors.append(
            f"safety_spacing: {len(violating)} isolation domain pair(s) are "
            f"closer than the standard requires ({', '.join(violating)}) — "
            f"see safety_spacing.md")


def _export_antenna_evidence(
    pkg: FabPackage, pcb: Path, out: Path, *, antennas: list | None = None,
    checker: Callable[[Path, list], dict] | None = None,
) -> None:
    """Issue SR-767 — does every declared antenna carry a CURRENT openEMS PASS?

    Silent for a board that declares no antenna (every ordinary board), unless its project
    requires the antenna's tolerance corners (#968): then the recorded verdicts are checked
    without being told, and one that is not there is an error. A project file that cannot be
    read may ask for them, so it is an error as well (#981). For a
    board that does, the verdict recorded beside the board by
    :func:`~kicad_mcp.openems.antenna_gate.antenna_gate` is checked against
    the board's hash: a missing, stale or rules-only verdict is a **warning**
    (the bundle ships, saying what was not verified); a **REFUSED** verdict is
    an error — that is the SR-651 board, and refusing it at fab time is the
    whole point. The check is written into the bundle as ``antenna_gate.json``
    so the README's reader sees the same thing the tool did.

    ``checker`` is that check (``silkrein.em``'s ``check_antenna_verdicts``),
    passed in because fab does not import the EM package (SR-3092). Declared
    antennas with no checker are an **error**, not a skip: a bundle that
    cannot say whether its antennas passed must not read as clean.
    """
    if not antennas and not required_by_project(pcb):
        return
    antennas = antennas or []
    if checker is None:
        if unread := unreadable(pcb):
            pkg.errors.append(f"antenna_gate: {unread}")
            if not antennas:
                return
        pkg.errors.append(
            f"antenna_gate: {len(antennas) or 'the recorded'} antenna(s) declared but no "
            f"antenna_checker was passed to export_fab_package, so their "
            f"openEMS verdicts were not checked")
        return
    try:
        res = checker(pcb, antennas)
    except Exception as exc:   # reported in pkg.errors, never swallowed
        pkg.errors.append(
            f"antenna_gate: verdicts could not be checked "
            f"({type(exc).__name__}: {exc})")
        pkg.errors += mark({}, exc, expected=TOOL_FAILURES, what="antenna_gate")
        return
    path = out / "antenna_gate.json"
    path.write_text(json.dumps(res, indent=2, default=str) + "\n")
    _record(pkg, path, "rf")
    pkg.antenna_gate = {"ok": res["ok"],
                        "antennas": [{k: r.get(k) for k in
                                      ("ref", "f0_hz", "status", "detail")}
                                     for r in res["antennas"]]}
    pkg.warnings += [f"antenna_gate: {w}" for w in res["warnings"]]
    pkg.errors += [f"antenna_gate: {e}" for e in res["errors"]]


def _export_drc_record(pkg: FabPackage, cli: KiCadCli, pcb: Path, sch: Path,
                       out: Path, *, strict: bool, refill_zones: bool = True) -> None:
    """SR-2288 — KiCad DRC of the board being exported, into the bundle.

    Unconnected items, DRC errors and a board that is not its schematic WARN by default and are
    ERRORS under ``strict``. A DRC that could not run always warns: a missing
    verdict is not a failed one. But for a rules or a project file KiCad drops
    (#848, #1046), or a project file that is not there (#1293): a fault in the
    design's files, not a missing tool, so ``strict`` refuses it."""
    from silkrein.fab.fab_drc import board_drc_record, findings, waiver_notes

    report = out / "drc.json"
    pkg.drc, written = fab_run_files.export_file(
        report, lambda path: board_drc_record(
            cli, pcb, sch, path, refill_zones=refill_zones))
    if written:
        _record(pkg, report, "drc")
        pkg.drc["report"] = "drc.json"
    msgs = findings(pkg.drc)
    if strict and (pkg.drc.get("checked") or pkg.drc.get("error") in (
            "rules_file_not_loaded", "unreadable_project", "detached_board")):
        pkg.errors += [f"{m} (strict_drc=True)" for m in msgs]
    else:
        pkg.warnings += msgs
    pkg.warnings += waiver_notes(pkg.drc)
    if not has_footprint(pcb):      # #844: DRC of an empty board is a pass
        pkg.warnings.append(f"{pcb.name} has no footprint: nothing on this board was checked, "
                            "and nothing will be assembled")
    pkg.warnings += pkg.drc.get("rules_warnings", [])
    # #901: DRC says nothing about a fiducial, hole or test point off the board
    from silkrein.layout.authoring.pcb.feature_outline import feature_warnings, features_on_board
    pkg.warnings += feature_warnings(features_on_board(pcb))


def export_fab_package(
    project: Path | str,
    out_dir: Path | str,
    *,
    name: Optional[str] = None,
    include_3d: bool = True,
    three_d_format: str = "step",
    bom_variants: Iterable[str] = ("raw",),
    bom_columns: dict | list | None = None,
    pos_variants: Iterable[str] = (),
    zip_bundle: bool = False,
    jlc_catalog: bool = False,
    jlc_lookup: Optional[Callable[[str], dict]] = None,
    panel: dict | None = None,
    isolation: dict | None = None,
    antennas: list | None = None,
    antenna_checker: Callable[[Path, list], dict] | None = None,
    strict_drc: bool = False,
    refill_zones: bool = True,
    extra_gerber_layers: Iterable[str] = (),
    interchange: Iterable[str] = (),
    drawings: Iterable[str] = (),
    fab_profile: str | None = None,
    on_escaping_models: str = "refuse",
    cli: Optional[KiCadCli] = None,
) -> FabPackage:
    """Run every fab-relevant ``kicad-cli`` export and stage the outputs.

    ``project`` can be a ``.kicad_pro`` path, a project directory, or a
    ``.kicad_sch`` / ``.kicad_pcb`` (the sibling with the same stem is
    used for the other side). A routed board reads the schematic it was routed
    from (#194, ``origin_schematic``); the bundle is named for the board's own
    stem (``node.routed``), and ``manifest.json`` ``source.sch`` names the sheet.

    ``include_3d`` + ``three_d_format`` control whether a 3D model is
    emitted. Set ``three_d_format`` to any of the formats
    :attr:`KiCadCli._PCB_3D_FORMATS` supports (step, stl, glb, …).
    ``on_escaping_models`` is :meth:`KiCadCli.export_pcb_3d`'s (SR-2789):
    ``"strip"`` lists the dropped models in ``stripped_models``.

    ``bom_variants`` picks which BOM files to emit. ``"raw"`` is the
    human-readable KiCad default; ``"jlcpcb"`` and ``"lcsc"`` emit
    vendor-specific column layouts ready for upload. See
    :func:`bom_variants_supported` for the full list. ``"digikey"`` /
    ``"mouser"`` / ``"pcbway"`` (#470) add distributor and assembler layouts,
    and ``"generic"`` writes ``bom.generic.csv`` from ``bom_columns``
    (``{header: field}``, see :func:`silkrein.fab.fab_bom_vendor.parse_columns`).
    A vendor BOM's lines with an empty required column (no distributor number
    for an MPN) are listed in ``FabPackage.bom_reports`` and warned about; the
    report also says how far that vendor's format was checked.

    ``pos_variants=["jlcpcb"]`` (#707) adds ``pick_and_place.jlcpcb.csv`` (and
    the panel's) in JLCPCB's columns. ``FabPackage.pos_reports`` has the parts
    moved to their middle and the rotation offsets applied, and names footprints
    with none (KiCad's angle, with a warning). Gerbers, drill and placement are
    all on the page origin, whatever drill/place origin the board sets.

    The vendor variants' ``Manufacturer`` / ``Mfr Part Number`` / ``LCSC
    Part #`` columns are read from the schematic symbols' ``Manufacturer`` /
    ``MPN`` / ``LCSC`` properties, so they only fill if the project was built
    from a *sourced* circuit (issue SR-316). The intended flow is
    ``resolve_circuit_mpns`` (picks an MPN + manufacturer per part) →
    ``annotate_lcsc_part_numbers`` (stamps the LCSC C-code) → ``build_project``
    (writes those onto the symbols) → ``export_fab_package``. With
    ``keep_digikey_numbers=True`` the first step also gives the ``DigiKey``
    property; a Mouser number is never stored
    (:mod:`silkrein.parts.authoring.distributor_pn`). Building from a
    generic, un-sourced circuit still succeeds; those columns just ship blank.

    ``jlc_catalog=True`` (opt-in: needs network or an on-disk snapshot)
    enriches the ``jlcpcb`` BOM variant with per-part JLC assembly columns
    (basic/extended library flag, preferred marker, assembly stock, MOQ)
    looked up from the JLCPCB parts catalog, and attaches a summary
    (N basic / M extended / K not-in-catalog, extended-feeder-fee exposure)
    to the result + manifest. When the catalog is unreachable the BOM ships
    un-enriched with a warning — the export never fails on it.
    ``jlc_lookup`` overrides the lookup callable (tests / custom caching).

    ``panel`` (issue SR-759) turns on the panel mode: the dict is the
    :func:`~kicad_mcp.authoring.panelize.parse_panel_spec` declaration (rows,
    cols, rail width/sides, break method, tabs, tooling holes, fiducials). The
    board is panelized into ``out_dir/panel/<name>-panel.kicad_pcb`` and that
    panel's gerbers / drill / pick-and-place are exported into
    ``out_dir/panel/`` and hashed into the SAME ``manifest.json`` alongside the
    single-board set, under the ``panel``/``panel_gerbers``/``panel_drill``/
    ``panel_pos`` categories. The panelization report (panel size, board
    origins, tab list, mouse-bite count, tooling holes, fiducials, tab/pad
    conflicts) rides on ``FabPackage.panel`` and in the manifest. Per-fab
    minimums are enforced at panel-spec parse, so a sub-minimum rail lands in
    ``errors`` here instead of at the fab.

    ``zip_bundle=True`` adds a single ``<name>.zip`` alongside the manifest
    for drop-in shipping. The zip contains everything in ``out_dir`` except
    itself.

    ``isolation`` (issue SR-752) is the spec's ``isolation`` block (the SR-748
    domain-pair table). It is optional and affects only the **safety-spacing
    evidence report**: the emitted ``.kicad_dru`` does not preserve pollution
    degree, material group, altitude or working-voltage basis, so passing the
    block records those inputs in the evidence AND cross-checks that they
    still derive the distances the board is actually gated on. The report
    itself is produced from the bundle alone whenever the board declares
    isolation domains; a board that declares none produces no report at all.

    ``antennas`` (issue SR-767) is the spec's ``rf.antennas`` list
    (``ref``, ``f0_hz``, ``band_hz``, ``also_bands``), and
    ``antenna_checker`` the check that reads their recorded openEMS verdicts
    (``silkrein.em``'s ``check_antenna_verdicts``; the ``export_fab_package``
    tool passes it). Fab does not import the EM package (SR-3092), so declared
    antennas with no checker are an error in ``FabPackage.errors``.

    Every export first runs KiCad's DRC on the board (SR-2288) — ``kicad-cli pcb
    drc --schematic-parity --refill-zones``, zones refilled in memory (not
    with ``refill_zones=False``), the board file never saved — writes
    the report to ``drc.json`` and records the counts
    (errors, unconnected items + their nets, parity) and a ``verdict``
    (``pass`` | ``pass_with_waivers`` | ``fail`` | ``incomplete`` | ``unchecked``) as
    ``FabPackage.drc`` and the manifest's ``drc`` key. A board with unconnected
    items, DRC errors, a part or net that is not the schematic's, no schematic to compare
    with, or a check its project turned off or down (``incomplete``; see ``fab_drc``) gets a
    **warning** naming them;
    ``strict_drc=True`` makes the same findings **errors** (``ok`` False), as
    it does a board whose project file is missing or cannot be read —
    the bundle is still written, as with every other failed stage.
    ``refill_zones`` (SR-2309): by default the gerbers are plotted with
    ``--check-zones``, which refills every pour under the board's rules —
    needed for SilkRein-emitted boards, whose zones carry no stored fill, and
    for rerouted boards with stale fills. The copper is then plotted a second
    time from the STORED fill and compared layer by layer; the result rides on
    ``FabPackage.zone_refill`` and the manifest, and when a board's stored fill
    was changed by the refill, ``warnings`` says on which layers and by how
    much. ``refill_zones=False`` ships the stored fill as released — the right
    call for a board designed and filled elsewhere. The DRC then grades the stored
    fill too, and a warning names each zone that has none (#849).

    **Gerber layers and drill files (#708).** One gerber per copper, mask, paste,
    silkscreen and outline layer. ``extra_gerber_layers`` adds others by KiCad
    name (``["F.Fab", "Dwgs.User"]``; ``["all"]``: every layer the board
    declares), for the panel too, whose V-score lines (``Cmts.User``) are always
    plotted. ``FabPackage.gerber_layers`` and a warning name each layer the
    board uses that got no gerber, and each layer with board drawings that was
    not plotted. Plated and non-plated holes are in separate drill files.

    ``interchange`` (SR-2588, default none) adds CAM interchange files to the
    bundle: ``"ipcd356"`` (``board.d356``, the bare-board electrical-test
    netlist), ``"ipc2581"`` (``board.ipc2581.xml``) and ``"odb"``
    (``board.odb.zip``). Each is hashed into the manifest under a category of
    its own name and structurally checked (:mod:`kicad_mcp.fab_interchange`);
    the checks ride on ``FabPackage.interchange`` and the manifest. A
    malformed file is an error.

    ``drawings`` (SR-2589, default none) adds ``"assembly"``
    (``assembly_top.pdf`` / ``assembly_bottom.pdf``, one per populated side:
    Fab outlines, every reference, pad numbers, DNP parts crossed out, the
    bottom mirrored) and/or ``"fab"`` (``fab_drawing.pdf``: dimensioned
    outline, holes, drill table, stackup, finish and minimums). Both are
    plotted by KiCad from an annotated scratch copy of the board
    (:mod:`kicad_mcp.fab_drawings`), hashed under the ``drawings`` category,
    and their contents and checks ride on ``FabPackage.drawings`` and the
    manifest. A reference missing from its side's assembly drawing is an
    error; a board/schematic DNP disagreement is a warning. ``fab_profile``
    (a :func:`list_fab_profiles` key) puts that fab's floors on the fab
    drawing — the project does not record the profile it was built for.

    **Stackup (SR-2555).** ``FabPackage.stackup`` and the manifest's
    ``stackup`` key name the published fab stackup the board's ``(stackup)``
    equals (``determined``, ``name``, the catalog table, ``fab_default``,
    ``select_at_order``, ``impedance``), or say that it could not be
    determined and why; ``STACKUP_ORDER_NOTE.txt`` says the same to the
    person placing the order. A board on a stackup the fab does not build
    unasked gets a warning naming the one to select. ``fab_profile`` narrows
    the comparison to that profile's stackups (:mod:`kicad_mcp.fab_stackup`).

    **A folder that is not empty (#690).** Only files this run wrote are
    recorded and zipped. Anything else found in ``out_dir`` is left where it is
    and named in ``unlisted_files`` and a warning.

    Returns a :class:`FabPackage` whose ``files`` list is the manifest
    (relative path + size + SHA-256 + category). Any step that fails
    appears in ``errors`` and flips ``ok`` to ``False``, but other stages
    continue — partial bundles are still useful for debugging.

    When ZERO part-sourcing/CAD backends are configured (DigiKey/Mouser
    creds unset, ``easyeda2kicad`` not installed, no JLCPCB snapshot on
    disk), ``warnings`` carries an upfront notice naming the env vars /
    installs that would enable each backend — the exported BOM would
    otherwise silently ship manufacturer-less parts (issue SR-323).
    """
    cli = cli or KiCadCli()
    proj_dir, sch, pcb = _resolve_project(project)
    project_name = name or pcb.stem

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    pkg = FabPackage(
        project_name=project_name,
        out_dir=out.resolve(),
        manifest_path=(out / "manifest.json").resolve(),
    )

    # Heads-up when the bundle about to be written can only be *degraded*-
    # verified in this install (SR-317): inspect/diff fall back to header-only
    # parsing without gerbonara, and render_gerbers won't run at all.
    from silkrein.fab import gerber_inspect

    if not gerber_inspect.gerbonara_available():
        pkg.warnings.append(
            "gerbonara (optional 'gerber' extra) is not installed — "
            "inspect_gerbers / diff_gerbers_vs_pcb will run in degraded "
            "header-only mode (no aperture/copper-area deep-parse) and "
            "render_gerbers is unavailable. Install with "
            "`pip install gerbonara` for full gerber verification."
        )

    # --- sourcing-backend availability (issue SR-323) -------------------------
    # Loud upfront warning when ZERO part-sourcing/CAD backends are configured
    # (DigiKey/Mouser creds unset, easyeda2kicad not installed, no JLCPCB
    # snapshot): the BOM about to be exported ships whatever generic,
    # manufacturer-less parts the build fell back to, and nothing downstream
    # would say why. Never fails the export.
    pkg.warnings += _sourcing_backend_warnings()

    # --- DRC / completeness record (issue SR-2288) ----------------------------
    _export_drc_record(pkg, cli, pcb, sch, out, strict=strict_drc, refill_zones=refill_zones)

    # --- gerbers ------------------------------------------------------------
    extra_layers = list(extra_gerber_layers)

    def _inspect_gerbers(d: Path) -> None:
        from silkrein.fab import fab_gerber_layers
        _check_zone_refill(pkg, cli, pcb, d, refill_zones)
        fab_gerber_layers.add_to_package(pkg, pcb, d, extra_layers)

    res, files = fab_run_files.export_dir(
        out / "gerbers", lambda d: cli.export_gerbers(
            pcb, d, check_zones=refill_zones, extra_layers=extra_layers),
        inspect=_inspect_gerbers)
    if _expect_ok(res, pkg, "export_gerbers"):
        _record_all(pkg, files, "gerbers")

    # --- drill --------------------------------------------------------------
    # Request the hit-count report + PDF map alongside the Excellon files so
    # the `drill/` directory is self-describing for fab review — the report
    # is the standard "how many 0.3 mm PTH vias do you have" artifact every
    # CM asks for.
    res, files = fab_run_files.export_dir(
        out / "drill", lambda d: cli.export_drill(
            pcb, d, generate_map=True, generate_report=True))
    if _expect_ok(res, pkg, "export_drill"):
        _record_all(pkg, files, "drill")

    # --- pick-and-place: DNP / BOM flags follow the schematic (SR-2607) -------
    # ``asm_pcb`` is the board, or a staged copy whose footprint flags were
    # set from the symbols; the panel and the assembly drawing use it too.
    from silkrein.fab import fab_dnp
    asm_pcb, pkg.dnp_reconcile = fab_dnp.reconcile(cli, pcb, sch)
    pkg.warnings += fab_dnp.warnings(pkg.dnp_reconcile)
    pos_file = out / "pick_and_place.csv"
    res = cli.export_pos(asm_pcb, pos_file)
    if _expect_ok(res, pkg, "export_pos") and pos_file.exists():
        _record(pkg, pos_file, "pos")
        placed = fab_dnp.check_pos(pkg.dnp_reconcile, pos_file)
        if placed:
            pkg.errors.append("pick_and_place.csv places parts the BOM "
                              f"excludes: {', '.join(placed)}")

    # --- BOMs ---------------------------------------------------------------
    requested_variants = list(bom_variants)
    unknown = [v for v in requested_variants if v not in bom_variants_supported()]
    if unknown:
        pkg.warnings.append(
            f"unknown bom_variants {unknown}; supported: {bom_variants_supported()}"
        )
    if jlc_catalog and "jlcpcb" not in requested_variants:
        pkg.warnings.append(
            "jlc_catalog=True has no effect without the 'jlcpcb' BOM variant"
        )
    for variant in requested_variants:
        if variant not in _BOM_VARIANT_SPECS:
            continue
        res = _export_bom_variant(cli, sch, variant, out)
        if _expect_ok(res, pkg, f"export_bom[{variant}]"):
            spec_file = out / _BOM_VARIANT_SPECS[variant]["filename"]
            if spec_file.exists():
                if variant == "jlcpcb" and jlc_catalog:
                    _apply_jlc_bom_enrichment(pkg, spec_file, jlc_lookup)
                _record(pkg, spec_file, "bom")
    _export_vendor_boms(pkg, cli, sch, out, requested_variants, bom_columns, pcb)

    # --- PDF fab drawings ---------------------------------------------------
    pcb_pdf = out / "pcb.pdf"
    res = cli.export_pcb_pdf(pcb, pcb_pdf)
    if _expect_ok(res, pkg, "export_pcb_pdf") and pcb_pdf.exists():
        _record(pkg, pcb_pdf, "pdf")

    sch_pdf = out / "schematic.pdf"
    res = cli.export_sch_pdf(sch, sch_pdf)
    if _expect_ok(res, pkg, "export_sch_pdf") and sch_pdf.exists():
        _record(pkg, sch_pdf, "pdf")

    # --- 3D model -----------------------------------------------------------
    if include_3d:
        _export_3d(pkg, cli, pcb, out, three_d_format, on_escaping_models)

    # --- IPC-D-356 / IPC-2581 / ODB++ (issue SR-2588, opt-in) ------------------
    if interchange:
        from silkrein.fab.fab_interchange import add_to_package
        add_to_package(pkg, cli, pcb, out, interchange)

    # --- assembly / fab drawings (issue SR-2589, opt-in) -----------------------
    if drawings:
        from silkrein.fab.fab_drawings import add_to_package as add_drawings
        add_drawings(pkg, cli, asm_pcb, sch, out, drawings, name=project_name,
                     fab_profile=fab_profile)

    # --- panel (issue SR-759) -------------------------------------------------
    if panel is not None:
        _export_panel(pkg, cli, asm_pcb, out, panel, project_name, extra_layers)
    if pos_variants:
        from silkrein.fab.fab_placement import add_to_package as add_placement
        add_placement(pkg, asm_pcb, out, pos_variants)
    fab_dnp.cleanup(asm_pcb, pcb)

    # --- safety-spacing evidence (issue SR-752) -------------------------------
    _export_spacing_evidence(pkg, cli, pcb, out, isolation=isolation)

    # --- antenna gate verdicts (issue SR-767) --------------------------------
    _export_antenna_evidence(pkg, pcb, out, antennas=antennas,
                             checker=antenna_checker)

    # --- fab stackup + order note (issue SR-2555) -----------------------------
    from silkrein.fab import fab_stackup
    note = fab_stackup.add_to_package(pkg, pcb, out, fab_profile=fab_profile,
                                      project_name=project_name)
    if note is not None:
        _record(pkg, note, "stackup")

    # --- files in out_dir that this run did not write (#690) ------------------
    zip_path = out / f"{project_name}.zip" if zip_bundle else None
    fab_run_files.note_unlisted(pkg, zip_path)

    # --- manifest -----------------------------------------------------------
    manifest = _build_manifest(pkg, cli, project_name, sch, pcb)
    pkg.manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    # Manifest itself: append after writing so its own sha256 isn't the
    # hash-of-a-file-referencing-its-own-hash paradox.
    _record(pkg, pkg.manifest_path, "meta")

    # --- human-readable README ---------------------------------------------
    readme_path = out / "README.md"
    readme_path.write_text(_render_readme(pkg, manifest, project_name))
    _record(pkg, readme_path, "meta")

    # --- optional zip -------------------------------------------------------
    if zip_path is not None:
        pkg.zip_path = fab_run_files.write_zip(pkg, zip_path)

    return pkg


# Category → one-line human description. Appears in the emitted README so
# a reviewer opening the zip without context knows what each directory /
# file is for. Order matches the typical fab submission checklist.
_CATEGORY_DESCRIPTIONS: dict[str, str] = {
    "gerbers": (
        "Copper / soldermask / paste / silkscreen / Edge.Cuts layers in Gerber "
        "RS-274X format, one file per layer, plus any layer the export was asked "
        "to add. manifest.json's `gerber_layers` lists them, and names a layer "
        "the board uses that has no file here."
    ),
    "drill": (
        "Excellon drill files: `-PTH.drl` has the plated holes, `-NPTH.drl` the "
        "non-plated ones (written even when the board has none). Send both. The "
        "PDF maps and the hit-count report (`.rpt`) are for people."
    ),
    "pos": (
        "Pick-and-place CSV with X/Y/rotation/layer per component. "
        "mm units, page origin like the gerbers and drill files. "
        "pick_and_place.<vendor>.csv is the same parts in that vendor's "
        "columns, with X/Y at the middle of a through-hole part's pads; "
        "manifest.json's `pos_reports` names the parts moved there and the "
        "footprints whose rotation has no sourced offset. Parts the schematic marks DNP or "
        "excludes from the BOM are excluded — the same parts the vendor BOMs "
        "leave out; manifest.json's `dnp_reconcile` names any "
        "the board's own footprint flags disagreed on."
    ),
    "bom": (
        "Bill of materials. Vendor variants (jlcpcb / lcsc / digikey / mouser "
        "/ pcbway) follow each vendor's upload column layout; generic.csv "
        "uses the caller's column map; raw.csv is the KiCad default. DNP "
        "parts are left out of every vendor variant."
    ),
    "pdf": (
        "Schematic + PCB drawing PDFs for human review. PCB pages include "
        "Edge.Cuts on every layer for context."
    ),
    "3d": (
        "Board-level 3D model (STEP / STL / GLB depending on export format). "
        "Useful for mechanical enclosure interference checks."
    ),
    "ipcd356": (
        "IPC-D-356 bare-board electrical-test netlist: one "
        "record per pad and via with its net — what the fab's flying-probe "
        "test is programmed from. Net names are cut to the format's 14 "
        "characters (KiCad keeps the tail)."
    ),
    "ipc2581": (
        "IPC-2581 (revision C) XML: copper, stackup, drill, netlist and BOM "
        "in one file, for CAM systems that take it instead of Gerber."
    ),
    "odb": (
        "ODB++ job archive: the same board as a zipped ODB++ directory tree."
    ),
    "drawings": (
        "Assembly drawing — one PDF per populated side, the "
        "bottom seen from the bottom: component outlines, reference "
        "designators, pad numbers, do-not-populate parts crossed out — and "
        "the fabrication drawing: dimensioned outline, holes at true size, "
        "drill table, stackup, finish. Plotted by KiCad; not to scale."
    ),
    "panel": (
        "The panelized board: the N x M array with rails, break "
        "tabs and tooling/fiducial features — what the assembly line actually "
        "runs. Open it in KiCad to review the depanel geometry."
    ),
    "panel_gerbers": (
        "Gerbers of the PANEL, not the single board. One board image per "
        "copy plus the rails; the Edge.Cuts layer carries the routed streets "
        "and the tabs that interrupt them; V-score lines are in the "
        "User_Comments file."
    ),
    "panel_drill": (
        "Excellon drill for the panel, `-PTH.drl` and `-NPTH.drl`: the board's "
        "own holes replicated per copy, plus the mouse-bite perforations and the "
        "rail tooling holes."
    ),
    "panel_pos": (
        "Pick-and-place for the PANEL — one row per component per copy, with "
        "the per-copy refdes suffix. This is the file the assembly house "
        "programs against."
    ),
    "safety": (
        "Electrical-safety spacing evidence: required vs "
        "MEASURED minimum creepage and clearance per isolation domain pair, "
        "with the board location of each minimum and the table-engine inputs "
        "behind the requirement. Measured by KiCad's own DRC engine in report "
        "mode, so it cannot disagree with the DRC gate. Only present when the "
        "board declares isolation domains. READ THE PROVENANCE NOTE — the "
        "required column is secondary-sourced, not read from the IEC document."
    ),
    "stackup": (
        "Stackup order note: which published fab stackup the "
        "board is drawn on, whether it has to be SELECTED when ordering, and "
        "what the fab's default laminate would do to the impedances. "
        "manifest.json's `stackup` key carries the same record."
    ),
    "drc": (
        "KiCad's DRC report of the exported board, from "
        "`kicad-cli pcb drc --schematic-parity --refill-zones`. "
        "manifest.json's `drc` key carries the counts and the verdict: "
        "`pass` means zero DRC errors, zero unconnected items and a board that matches its "
        "schematic (a net that only has another name on the board is counted, not failed), "
        "`incomplete` the same with a check or rule set below KiCad's default severity, "
        "`pass_with_waivers` that with each one accepted by name in `waived_checks`."
    ),
    "meta": (
        "Bundle metadata: manifest.json carries a per-file SHA-256 so "
        "reruns can be byte-diffed (modulo KiCad's embedded timestamps). "
        "README.md is this file."
    ),
}


def _fab_stackup_readme(pkg: FabPackage) -> list[str]:
    from silkrein.fab.fab_stackup import readme_lines
    return readme_lines(pkg.stackup)


def _render_readme(pkg: FabPackage, manifest: dict, project_name: str) -> str:
    """Render a Markdown summary of the fab bundle for human reviewers.

    Groups files by category, lists each with its size, and appends the
    warnings / errors the export surfaced. Paired with the manifest's
    machine-readable JSON so humans and agents read the same bundle.
    """
    by_category: dict[str, list[FabArtifact]] = {}
    for f in pkg.files:
        by_category.setdefault(f.category, []).append(f)

    lines: list[str] = [
        f"# {project_name} fab bundle",
        "",
        f"Generated at **{manifest['generated_at']}** by "
        f"{manifest['kicad_version']} via `kicad_mcp.manufacturing."
        f"export_fab_package`.",
        "",
        "## Source files",
        "",
        f"- Schematic: `{manifest['source']['sch']}`",
        f"- PCB: `{manifest['source']['pcb']}`",
        "",
        *_fab_stackup_readme(pkg),
        "## Contents",
        "",
    ]

    # Iterate in the conventional submission order, then any remaining
    # categories in alphabetical order (future-proofing).
    ordered = [c for c in _CATEGORY_DESCRIPTIONS if c in by_category]
    ordered += sorted(set(by_category) - set(ordered))

    for category in ordered:
        files = sorted(by_category[category], key=lambda f: f.path)
        lines.append(f"### `{category}` — {len(files)} file{'s' if len(files) != 1 else ''}")
        lines.append("")
        lines.append(_CATEGORY_DESCRIPTIONS.get(category, "_(no description)_"))
        lines.append("")
        for f in files:
            size_kb = f.size_bytes / 1024
            lines.append(f"- `{f.path}` ({size_kb:.1f} KB)")
        lines.append("")

    if pkg.drc is not None:
        d = pkg.drc
        lines.append("## DRC verdict")
        lines.append("")
        if d.get("checked"):
            lines.append(
                f"**{d['verdict'].upper()}** — {d['error_count']} DRC error(s), "
                f"{d['unconnected_count']} unconnected item(s), "
                + ("not compared with a schematic." if d.get("parity_skipped") else
                   f"{d['parity_count']} schematic-parity item(s) "
                   f"({d['parity_finding_count']} to correct, "
                   f"{d['parity_renamed_count']} only another net name)."))
            if d["unconnected_nets"]:
                lines.append("")
                lines.append("Open nets: " + ", ".join(
                    f"`{n}`" for n in d["unconnected_nets"]))
        else:
            lines.append(f"**UNCHECKED** — {d.get('reason')}")
        lines.append("")

    if pkg.warnings:
        lines.append("## Warnings")
        lines.append("")
        for w in pkg.warnings:
            lines.append(f"- {w}")
        lines.append("")

    if pkg.errors:
        lines.append("## Errors")
        lines.append("")
        for e in pkg.errors:
            lines.append(f"- {e}")
        lines.append("")

    lines.append(
        "_See `manifest.json` for machine-readable per-file SHA-256 hashes._"
    )
    return "\n".join(lines) + "\n"


def _build_manifest(
    pkg: FabPackage,
    cli: KiCadCli,
    project_name: str,
    sch: Path,
    pcb: Path,
) -> dict:
    """Assemble the JSON manifest describing the bundle."""
    return {
        "project_name": project_name,
        "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "kicad_version": cli.version(),
        "source": {
            "sch": str(Path(sch).resolve()),
            "pcb": str(Path(pcb).resolve()),
            "pcb_sha256": _sha256(Path(pcb)),   # #858: is the package this board's?
        },
        "files": [f.to_dict() for f in pkg.files],
        "warnings": list(pkg.warnings),
        "errors": list(pkg.errors),
        **({"jlc_catalog": pkg.jlc_catalog}
           if pkg.jlc_catalog is not None else {}),
        **({"panel": pkg.panel} if pkg.panel is not None else {}),
        # SR-752 — the summary only. The full evidence lives in
        # safety_spacing.json, which the ``files`` list above hashes.
        **({"safety_spacing": pkg.safety_spacing}
           if pkg.safety_spacing is not None else {}),
        # SR-767 — per-antenna gate status; the full check is antenna_gate.json.
        **({"antenna_gate": pkg.antenna_gate}
           if pkg.antenna_gate is not None else {}),
        # SR-2288 — KiCad DRC of the exported board; full report is drc.json.
        **({"drc": pkg.drc} if pkg.drc is not None else {}),
        # SR-2309 — did the shipped copper come from the stored fill or a refill?
        **({"zone_refill": pkg.zone_refill}
           if pkg.zone_refill is not None else {}),
        # SR-2607 — what the pick-and-place file was reconciled against.
        **({"dnp_reconcile": pkg.dnp_reconcile}
           if pkg.dnp_reconcile is not None else {}),
        # SR-2555 — the fab stackup by name, or that it could not be determined.
        **({"stackup": pkg.stackup} if pkg.stackup is not None else {}),
        # #708 — which layers have a gerber, and which the board uses without one.
        **({"gerber_layers": pkg.gerber_layers}
           if pkg.gerber_layers is not None else {}),
        # SR-2588 — file checks of the opt-in interchange exports.
        **({"interchange": pkg.interchange}
           if pkg.interchange is not None else {}),
        # SR-2589 — what the opt-in drawings show and their checks.
        **({"drawings": pkg.drawings} if pkg.drawings is not None else {}),
        # SR-2789 — 3D models left out of the hashed board.<fmt> ("strip").
        **({"stripped_models": pkg.stripped_models}
           if pkg.stripped_models is not None else {}),
        # #470 — digikey / mouser / pcbway / generic BOM reports.
        **({"bom_reports": pkg.bom_reports}
           if pkg.bom_reports is not None else {}),
        # #690 — found in the folder, not written by this export.
        **({"unlisted_files": pkg.unlisted_files}
           if pkg.unlisted_files else {}),
        # #707 — vendor placement files: offsets applied, footprints without one.
        **({"pos_reports": pkg.pos_reports}
           if pkg.pos_reports is not None else {}),
    }
