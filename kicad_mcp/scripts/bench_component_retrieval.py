"""Cross-backend component-retrieval coverage bench.

Runs a curated set of MPNs (spanning categories) through each retrieval
backend and reports a coverage matrix: for each (part, backend), did it
retrieve, with a symbol / footprint / 3D model, did the footprint validate,
how long it took, and from what source.

This is the "full evaluation" the retrieval-coverage review called for — it
measures what each of kicad_builtin / lcsc / digikey / ultralibrarian / snapeda
can actually return for real parts, instead of trusting per-backend mocks.

Safe by default
---------------
Only ``kicad_builtin`` (free, local, offline) runs unless you pass ``--live``,
which adds every *available* network backend (LCSC needs ``easyeda2kicad`` +
network; DigiKey/SnapEDA need keys; UL needs ``--ul-dir`` or a DigiKey key).
Unavailable backends are recorded as such, never errored.

Usage
-----
    .venv/bin/python scripts/bench_component_retrieval.py            # offline (kicad_builtin)
    .venv/bin/python scripts/bench_component_retrieval.py --live     # + available network backends
    .venv/bin/python scripts/bench_component_retrieval.py --live --backends kicad_builtin,lcsc,digikey
    .venv/bin/python scripts/bench_component_retrieval.py --live --ul-dir ~/ul_exports
    # writes <out>/component_retrieval_report.{json,md}  (out defaults to ./component_retrieval_report/)
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from kicad_mcp.footprints import FootprintQuery, registry, validate_footprint


# (mpn, manufacturer, category) — spans the categories that exercise different
# backends' strengths. Manufacturer helps DigiKey/LCSC ranking.
CORPUS: list[tuple[str, Optional[str], str]] = [
    # jellybean passives / discretes (LCSC's home turf)
    ("MMBT3904", "onsemi", "transistor"),
    ("1N4148W", "Diodes", "diode"),
    # op-amps / common analog (KiCad symbols, generic footprints)
    ("LM358DR", "Texas Instruments", "opamp"),
    ("TL072CDR", "Texas Instruments", "opamp"),
    # regulators (KiCad often has complete sym+fp)
    ("AMS1117-3.3", "Advanced Monolithic", "ldo"),
    ("NCP1117ST33T3G", "onsemi", "ldo"),
    # timers / logic
    ("NE555P", "Texas Instruments", "timer"),
    ("SN74LVC1G14DBVR", "Texas Instruments", "logic"),
    # MCUs
    ("ATMEGA328P-PU", "Microchip", "mcu"),
    ("STM32F103C8T6", "STMicroelectronics", "mcu"),
    # data converters
    ("ADS1115IDGSR", "Texas Instruments", "adc"),
    # specialty / power-management IC (KiCad miss; LCSC/DigiKey)
    ("BQ25622RYKR", "Texas Instruments", "charger_ic"),
    # RF
    ("CC1101RGPR", "Texas Instruments", "rf"),
    # connectors
    ("PJ-102AH", "CUI", "connector"),
    # FPGA BGA (the hard tail)
    ("XC7A35T-1FTG256C", "AMD", "fpga_bga"),
]


@dataclass
class Cell:
    backend: str
    available: bool
    reason: str = ""
    retrieved: bool = False
    has_symbol: bool = False
    has_footprint: bool = False
    has_3d: bool = False
    fp_valid: Optional[bool] = None       # None when no footprint to validate
    fp_issues: int = 0
    source: str = ""
    latency_ms: int = 0


@dataclass
class Row:
    mpn: str
    manufacturer: Optional[str]
    category: str
    cells: list[Cell] = field(default_factory=list)


def _validate(mod_path: Path) -> tuple[Optional[bool], int]:
    try:
        rep = validate_footprint(mod_path)
    except Exception:
        return (None, 0)
    if rep.parse_error:
        return (False, 1)
    errs = len(rep.errors())
    return (errs == 0, errs + len(rep.warnings()))


def _run_cell(name: str, mpn: str, mfg: Optional[str]) -> Cell:
    backend = registry.get_backend(name)
    avail, why = backend.available()
    if not avail:
        return Cell(backend=name, available=False, reason=why)
    with tempfile.TemporaryDirectory() as td:
        t0 = time.monotonic()
        try:
            art = backend.fetch(FootprintQuery(part_number=mpn, manufacturer=mfg), Path(td))
        except Exception as exc:  # a bench must never die on one backend
            return Cell(backend=name, available=True, reason=f"exception: {exc}",
                        latency_ms=int((time.monotonic() - t0) * 1000))
        latency = int((time.monotonic() - t0) * 1000)
        has_sym = bool(art.symbol_path and Path(art.symbol_path).is_file())
        has_fp = bool(art.kicad_mod_path and Path(art.kicad_mod_path).is_file())
        has_3d = bool(getattr(art, "step_path", None) and Path(art.step_path).is_file())
        fp_valid, fp_issues = (_validate(Path(art.kicad_mod_path)) if has_fp else (None, 0))
        return Cell(
            backend=name, available=True,
            reason=(art.reason or "")[:120],
            retrieved=bool(art.ok),
            has_symbol=has_sym, has_footprint=has_fp, has_3d=has_3d,
            fp_valid=fp_valid, fp_issues=fp_issues,
            source=art.source, latency_ms=latency,
        )


def _glyph(c: Cell) -> str:
    if not c.available:
        return "—"          # backend not usable (no key/libs)
    if not (c.has_symbol or c.has_footprint):
        return "✗"          # available but nothing came back
    s = "S" if c.has_symbol else "·"
    f = ("F" if c.fp_valid else "f") if c.has_footprint else "·"  # lower-f = invalid fp
    d = "3" if c.has_3d else "·"
    return f"{s}{f}{d}"


def _markdown(rows: list[Row], backends: list[str]) -> str:
    L = ["# Component-retrieval coverage", ""]
    L.append("Glyph: `SF3` = symbol / footprint / 3D present (`·` absent, "
             "lower-case `f` = footprint failed validation). `✗` = backend ran "
             "but returned nothing. `—` = backend unavailable.")
    L.append("")
    # matrix
    L.append("| MPN | category | " + " | ".join(backends) + " |")
    L.append("|---|---|" + "|".join(["---"] * len(backends)) + "|")
    by_backend_glyph = {b: [] for b in backends}
    for r in rows:
        cmap = {c.backend: c for c in r.cells}
        cells = []
        for b in backends:
            g = _glyph(cmap[b]) if b in cmap else "?"
            cells.append(g)
            by_backend_glyph[b].append(g)
        L.append(f"| `{r.mpn}` | {r.category} | " + " | ".join(cells) + " |")
    L.append("")
    # per-backend rollup
    L.append("## Per-backend rollup")
    L.append("")
    L.append("| backend | attempted | retrieved | complete (S+F) | symbol-only | avg ms |")
    L.append("|---|--:|--:|--:|--:|--:|")
    for b in backends:
        cells = [c for r in rows for c in r.cells if c.backend == b and c.available]
        if not cells:
            L.append(f"| {b} | 0 | — unavailable on this run — | | | |")
            continue
        retrieved = sum(1 for c in cells if c.retrieved)
        complete = sum(1 for c in cells if c.has_symbol and c.has_footprint)
        sym_only = sum(1 for c in cells if c.has_symbol and not c.has_footprint)
        avg = int(sum(c.latency_ms for c in cells) / len(cells))
        L.append(f"| {b} | {len(cells)} | {retrieved} | {complete} | {sym_only} | {avg} |")
    L.append("")
    # per-category rollup (any backend retrieved it?)
    L.append("## Per-category coverage (retrieved by ≥1 backend)")
    L.append("")
    cats: dict[str, list[bool]] = {}
    for r in rows:
        got = any(c.retrieved for c in r.cells)
        cats.setdefault(r.category, []).append(got)
    L.append("| category | parts | covered |")
    L.append("|---|--:|--:|")
    for cat, gots in sorted(cats.items()):
        L.append(f"| {cat} | {len(gots)} | {sum(gots)} |")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true",
                    help="include available network backends (else kicad_builtin only)")
    ap.add_argument("--backends", default="",
                    help="comma-separated subset to run (overrides default selection)")
    ap.add_argument("--ul-dir", default=None,
                    help="UL export folder (lets the ultralibrarian backend resolve)")
    ap.add_argument("--out", default="component_retrieval_report")
    args = ap.parse_args()

    import os
    if args.ul_dir:
        os.environ.setdefault("KICAD_MCP_UL_DIR", args.ul_dir)  # informational

    all_backends = registry.registered_backends()
    if args.backends:
        backends = [b.strip() for b in args.backends.split(",") if b.strip()]
    elif args.live:
        backends = all_backends
    else:
        backends = ["kicad_builtin"]

    print(f"backends: {backends}  ({'live' if args.live else 'offline'})")
    rows: list[Row] = []
    for mpn, mfg, cat in CORPUS:
        row = Row(mpn=mpn, manufacturer=mfg, category=cat)
        for b in backends:
            cell = _run_cell(b, mpn, mfg)
            row.cells.append(cell)
            print(f"  {mpn:18} {b:14} {_glyph(cell):4} {cell.source or cell.reason[:40]}")
        rows.append(row)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "component_retrieval_report.json").write_text(
        json.dumps({"backends": backends,
                    "rows": [asdict(r) for r in rows]}, indent=2)
    )
    (out / "component_retrieval_report.md").write_text(_markdown(rows, backends))
    print(f"\nwrote {out}/component_retrieval_report.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
