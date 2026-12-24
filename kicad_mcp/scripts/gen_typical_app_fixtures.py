"""SR-3182 — datasheet Typical-Application circuits -> held-out authoring fixtures.

For each datasheet PDF:

    extract_circuit (11a)  +  extract_pinout_table (10b, for the pin-name map)
      -> circuit_to_spec (11b)            -> a Phase 4a CircuitSpec
      -> build_project into a scratch dir -> netlist_partition
      -> kicad-cli ERC + DRC

and keep the spec as a fixture ONLY when the pipeline's own gates accept it:
zero ERC errors, zero DRC errors, and a checked ``netlist_partition`` that is
``ok`` with nothing ``merged``. Survivors land in the held-out fixtures dir
with a provenance sidecar and ``render_checked: false``; every reject is
recorded with its stage and reason in the summary JSON.

Two model calls per datasheet: the circuit pass names IC pins the way the
figure does ("SW", "FB"), and 11b needs the name->number map, which only the
pinout pass gives for a datasheet with no hand-labeled ground truth.

Money: a live run needs ``--max-usd`` and refuses to start when the CEILING
estimate (every call spending its full ``max_tokens``) is above it; it also
stops before a datasheet whose ceiling would carry the actual spend past the
cap. ``--dry-run`` prints the estimate from page counts (the same page finder
the extractors slice with) and calls nothing. An unpriced model refuses before
any call. A live run also refuses up front when kicad-cli is missing, since
every gate needs it and a paid extraction nobody can gate is money wasted.

Usage (from kicad_mcp/):
  .venv/bin/python scripts/gen_typical_app_fixtures.py --dry-run --model claude-opus-5-5
  .venv/bin/python scripts/gen_typical_app_fixtures.py --max-usd 10 a.pdf some/dir/
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent            # kicad_mcp/
REPO = PKG.parent
DATASETS = PKG / "tests" / "datasets"
PHASE11 = DATASETS / "phase_11"
DEFAULT_FIXTURES = DATASETS / "typical_app_heldout"

# Estimate knobs. A PDF page reaches the model as text + a page image; ~3k
# tokens a page is the planning figure, 1.5x that the ceiling.
TOKENS_PER_PAGE = 3000
CEILING_PAGE_FACTOR = 1.5
PROMPT_OVERHEAD_TOKENS = 2500        # system prompt + user prompt, per call
EXPECTED_OUTPUT_TOKENS = 8000        # adaptive thinking at effort=high + JSON
MAX_TOKENS_PER_CALL = 16000          # both extractors' DEFAULT_MAX_TOKENS
DEFAULT_MAX_SLICE_PAGES = 40         # a slice bigger than this is not a power part
PASSES = ("circuit", "pinout")


_LEAVES: dict[str, object] = {}


# The extractors' own files; their old kicad_mcp paths are aliases since SR-3092,
# and an alias loaded by path hands back nothing.
EXTRACTION = "packages/silkrein-parts/src/silkrein/parts/extraction"


def _leaf(rel: str):
    """Load one dependency-light module by path, without its package
    ``__init__`` — so the dry run needs only pypdf, not KiCad's import tree."""
    if rel not in _LEAVES:
        name = "typical_app_" + re.sub(r"\W", "_", rel)
        spec = importlib.util.spec_from_file_location(name, REPO / rel)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod          # dataclasses look their module up here
        spec.loader.exec_module(mod)
        _LEAVES[rel] = mod
    return _LEAVES[rel]


def _claude_models():
    """The repo's dependency-free price table (``evals/paid/claude_models.py``)."""
    return _leaf("evals/paid/claude_models.py")


def default_model() -> str:
    """The extractors' own default (``extraction/model_config.py``)."""
    return _leaf(f"{EXTRACTION}/model_config.py").DEFAULT_EXTRACTION_MODEL


# --- inputs ------------------------------------------------------------------


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def phase11_gt_hashes(root: Path = PHASE11) -> set[str]:
    """sha256 of every phase_11 datasheet that already has hand ground truth."""
    return {sha256_of(p) for p in root.glob("*/*/datasheet.pdf")
            if (p.parent / "ground_truth.json").is_file()}


def _slug_for(pdf: Path) -> str:
    base = pdf.parent.name if pdf.stem == "datasheet" else pdf.stem
    return re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_") or "datasheet"


def _part_hint(pdf: Path) -> str | None:
    meta = pdf.parent / "meta.json"
    if pdf.stem == "datasheet" and meta.is_file():
        return json.loads(meta.read_text()).get("part_number")
    return None


@dataclass
class Datasheet:
    pdf: Path
    sha256: str
    slug: str
    part_hint: str | None = None
    pages: dict = field(default_factory=dict)   # pass -> 1-indexed page list


def collect_datasheets(inputs: list[Path], *, exclude: set[str] = frozenset()
                       ) -> tuple[list[Datasheet], list[dict]]:
    """PDF files / dirs (recursed) -> unique datasheets, plus skip records.

    Duplicates (same sha256) are dropped — the corpus carries several copies of
    one datasheet, and each would be paid for again."""
    pdfs: list[Path] = []
    for item in inputs:
        pdfs += sorted(item.rglob("*.pdf")) if item.is_dir() else [item]
    seen: dict[str, Path] = {}
    slugs: set[str] = set()
    out: list[Datasheet] = []
    skipped: list[dict] = []
    for pdf in pdfs:
        digest = sha256_of(pdf)
        if digest in exclude:
            skipped.append({"pdf": _rel(pdf), "stage": "select",
                            "reason": "phase_11 ground-truth part"})
            continue
        if digest in seen:
            skipped.append({"pdf": _rel(pdf), "stage": "select",
                            "reason": f"duplicate of {_rel(seen[digest])}"})
            continue
        seen[digest] = pdf
        slug = _slug_for(pdf)
        if slug in slugs:
            slug = f"{slug}_{digest[:8]}"
        slugs.add(slug)
        out.append(Datasheet(pdf, digest, slug, _part_hint(pdf)))
    return out, skipped


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(REPO))
    except ValueError:
        return str(path)


# --- cost --------------------------------------------------------------------


def slice_pages(pdf: Path) -> dict[str, list[int]]:
    """The 1-indexed pages each pass would send — the extractors' own finders,
    with their naive front+back fallback when a finder returns nothing."""
    import logging

    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)   # font-encoding chatter
    finder = _leaf(f"{EXTRACTION}/page_finder.py")
    slicer = _leaf(f"{EXTRACTION}/pdf_slicer.py")
    try:
        total = len(PdfReader(str(pdf)).pages)
    except Exception:
        total = 0
    fb_front, fb_back = slicer.DEFAULT_FRONT_PAGES, slicer.DEFAULT_BACK_PAGES
    fallback = (list(range(total)) if total <= fb_front + fb_back
                else list(range(fb_front)) + list(range(total - fb_back, total)))
    found = {"circuit": finder.find_application_pages(pdf),
             "pinout": finder.find_pinout_pages(pdf)}
    return {k: [p + 1 for p in (v if v is not None else fallback)] for k, v in found.items()}


def estimate_tokens(pages: dict[str, list[int]]) -> dict:
    """Per-datasheet token estimate: ``expected`` and ``ceiling`` usage dicts."""
    n = sum(len(pages[p]) for p in PASSES)
    calls = len(PASSES)
    expected_in = n * TOKENS_PER_PAGE + calls * PROMPT_OVERHEAD_TOKENS
    ceiling_in = int(n * TOKENS_PER_PAGE * CEILING_PAGE_FACTOR) + calls * PROMPT_OVERHEAD_TOKENS
    return {
        "pages": n,
        "expected": {"input_tokens": expected_in,
                     "output_tokens": calls * EXPECTED_OUTPUT_TOKENS},
        "ceiling": {"input_tokens": ceiling_in,
                    "output_tokens": calls * MAX_TOKENS_PER_CALL},
    }


def usd(usage: dict, model: str) -> float:
    return _claude_models().cost_of(usage, model)


def result_usage(res) -> dict:
    """An extractor result's token counters as a ``cost_of`` usage dict."""
    return {"input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
            "cache_read_input_tokens": res.cache_read_tokens,
            "cache_creation_input_tokens": res.cache_creation_tokens}


# --- pin map + spec ----------------------------------------------------------


_PAD_DESIGNATOR = re.compile(
    r"^(e?pad|ep|thermal\s*pad|power\s*pad|exposed\s*pad|tab|dap)$", re.IGNORECASE)


def pinmap_from_pinout(pins) -> dict[str, str]:
    """PinoutExtraction pins -> the 11b ``{name: "n" | "n,m" | "pad"}`` map.

    An exposed-pad designator (EP, PAD, PowerPAD, ...) becomes the thermal-pad
    number 11b uses (max numbered pin + 1); a name on the pad alone stays
    ``"pad"`` so the resolver computes the same number."""
    by_name: dict[str, list[str]] = {}
    for p in pins:
        if p.name:
            num = str(p.number).strip()
            by_name.setdefault(p.name.strip(), []).append(
                "pad" if _PAD_DESIGNATOR.match(num) else num)
    numeric = [int(t) for toks in by_name.values() for t in toks if t.isdigit()]
    pad_no = str(max(numeric) + 1) if numeric else None
    out: dict[str, str] = {}
    for name, toks in by_name.items():
        if toks == ["pad"] or pad_no is None:
            out[name] = ",".join(dict.fromkeys(toks))
        else:
            out[name] = ",".join(dict.fromkeys(pad_no if t == "pad" else t for t in toks))
    return out


def spec_from_extractions(circuit, pinout) -> tuple[dict, dict]:
    """11a circuit + 10b pinout -> (CircuitSpec dict, 11b resolution report)."""
    from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec

    circ = circuit.to_spec_dict()
    primary = circ.get("primary_part") or "U1"
    circ["primary_part"] = primary
    spec, report = circuit_to_spec(
        circ, {primary: pinmap_from_pinout(pinout.pins)},
        packages={primary: pinout.package_family},
        pin_counts={primary: pinout.pin_count or len(pinout.pins) or None},
    )
    return spec, report.to_dict()


# --- gates -------------------------------------------------------------------


def default_build(spec: dict, out_dir: Path, project_name: str) -> dict:
    from kicad_mcp.authoring import build_project
    return build_project(spec, out_dir, project_name=project_name, strict_footprints=True)


def default_erc(sch: Path, out_dir: Path) -> dict:
    from kicad_mcp.cli import KiCadCli
    from silkrein.core.run_report import read_report
    res = KiCadCli().erc(sch, report_path=out_dir / "erc.json")
    report = read_report(res)
    if report is None:
        return {"returncode": res.returncode, "errors": None, "error_types": [],
                "warnings": None, "report_ok": False}
    v = [x for s in report.get("sheets", []) for x in s.get("violations", [])]
    errors = [x for x in v if x.get("severity") == "error"]
    return {"returncode": res.returncode, "errors": len(errors),
            "error_types": sorted({x.get("type") for x in errors}),
            "warnings": len(v) - len(errors), "report_ok": True}


def default_drc(pcb: Path, out_dir: Path) -> dict:
    from kicad_mcp.cli import KiCadCli
    from silkrein.core.run_report import read_report
    res = KiCadCli().drc(pcb, report_path=out_dir / "drc.json",
                         schematic_parity=False, rules_from=pcb)
    report = read_report(res)
    if report is None:
        return {"returncode": res.returncode, "errors": None, "error_types": [],
                "warnings": None, "unconnected_items": None, "report_ok": False}
    v = report.get("violations", []) or []
    errors = [x for x in v if x.get("severity") == "error"]
    return {"returncode": res.returncode, "errors": len(errors),
            "error_types": sorted({x.get("type") for x in errors}),
            "warnings": len(v) - len(errors),
            "unconnected_items": len(report.get("unconnected_items", []) or []),
            "report_ok": True}


def default_preflight() -> str | None:
    """A reason no gate can run here, or None."""
    from kicad_mcp.cli import find_kicad_cli
    try:
        find_kicad_cli()
    except FileNotFoundError as e:
        return f"kicad-cli not found ({e}); every gate needs it"
    return None


def partition_verdict(part: dict | None) -> str | None:
    """Why a netlist_partition report fails the keep rule, or None."""
    if not part or not part.get("checked"):
        return f"netlist_partition not checked: {(part or {}).get('reason')}"
    if part.get("merged"):
        return f"netlist_partition merged {len(part['merged'])} net group(s)"
    if not part.get("ok"):
        return (f"netlist_partition not ok (split {len(part.get('split') or [])}, "
                f"renamed {len(part.get('renamed') or [])})")
    return None


def gate_verdict(erc: dict, drc: dict) -> str | None:
    if not erc.get("report_ok"):
        return "ERC produced no report"
    if erc["errors"]:
        return f"ERC {erc['errors']} error(s): {', '.join(erc['error_types'])}"
    if not drc.get("report_ok"):
        return "DRC produced no report"
    if drc["errors"]:
        return f"DRC {drc['errors']} error(s): {', '.join(drc['error_types'])}"
    return None


def _partition_summary(part: dict | None) -> dict:
    part = part or {}
    return {"checked": bool(part.get("checked")), "ok": part.get("ok"),
            "merged": len(part.get("merged") or []), "split": len(part.get("split") or []),
            "renamed": len(part.get("renamed") or []),
            "unverified_pins": part.get("unverified_pins")}


# --- one datasheet -----------------------------------------------------------


def _default_extract_circuit(pdf, part_number, **kw):
    from kicad_mcp.extraction.circuit_extractor import extract_circuit
    return extract_circuit(pdf, part_number, **kw)


def _default_extract_pinout(pdf, **kw):
    from kicad_mcp.extraction.pinout_extractor import extract_pinout_table
    return extract_pinout_table(pdf, **kw)


@dataclass
class Hooks:
    """Every side effect, injectable: the two paid calls, the build, the gates."""
    extract_circuit: Callable = _default_extract_circuit
    extract_pinout: Callable = _default_extract_pinout
    build: Callable = default_build
    erc: Callable = default_erc
    drc: Callable = default_drc
    preflight: Callable = default_preflight
    slice_pages: Callable = slice_pages
    to_spec: Callable = spec_from_extractions


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _reject(ds: Datasheet, stage: str, reason: str, **extra) -> dict:
    return {"slug": ds.slug, "pdf": _rel(ds.pdf), "sha256": ds.sha256,
            "stage": stage, "reason": reason, **extra}


def _extract(ds: Datasheet, hooks: Hooks, model_kw: dict, model: str):
    """Both paid passes -> (circuit result, pinout result, usd, reject or None)."""
    spent = 0.0
    c = hooks.extract_circuit(ds.pdf, ds.part_hint, **model_kw)
    spent += usd(result_usage(c), model)
    if not c.ok or c.extraction is None:
        return c, None, spent, _reject(ds, "extract_circuit", str(c.error))
    hint = ds.part_hint or c.extraction.part_number
    p = hooks.extract_pinout(ds.pdf, part_number_hint=hint, **model_kw)
    spent += usd(result_usage(p), model)
    if not p.ok or p.extraction is None:
        return c, p, spent, _reject(ds, "extract_pinout", str(p.error))
    return c, p, spent, None


def _gate(ds: Datasheet, spec: dict, hooks: Hooks, work_dir: Path) -> tuple[dict, str | None]:
    """build_project + netlist_partition + ERC + DRC -> (gate results, failing reason)."""
    out = work_dir / ds.slug
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    try:
        built = hooks.build(spec, out, ds.slug)
    except Exception as e:
        return {"build": {"ok": False, "error": f"{type(e).__name__}: {e}"}}, "build"
    sch, pcb = Path(built["files"]["sch"]), Path(built["files"]["pcb"])
    part = built.get("netlist_partition")
    gates = {"build": {"ok": True, "warnings": len(built.get("warnings") or [])},
             "netlist_partition": _partition_summary(part),
             "erc": hooks.erc(sch, out), "drc": hooks.drc(pcb, out)}
    reason = partition_verdict(part) or gate_verdict(gates["erc"], gates["drc"])
    return gates, reason


def process_one(ds: Datasheet, hooks: Hooks, *, model: str, model_kw: dict,
                work_dir: Path) -> tuple[dict, float, dict | None]:
    """-> (record, usd spent, fixture payload or None). Never raises on a
    datasheet's own failure — a bad datasheet is a reject, not a crash."""
    c, p, spent, rej = _extract(ds, hooks, model_kw, model)
    extracted_at = _now()
    if rej is not None:
        return {**rej, "cost_usd": round(spent, 4)}, spent, None
    spec, resolution = hooks.to_spec(c.extraction, p.extraction)
    if not resolution["ok"]:
        names = sorted({u["pin"] for u in resolution["unresolved"]})
        return ({**_reject(ds, "resolve", f"unresolved IC pin names: {', '.join(names)}"),
                 "cost_usd": round(spent, 4)}, spent, None)
    gates, reason = _gate(ds, spec, hooks, work_dir)
    if reason is not None:
        stage = "build" if reason == "build" else "gates"
        detail = gates["build"].get("error") if stage == "build" else reason
        return ({**_reject(ds, stage, str(detail)), "gates": gates,
                 "cost_usd": round(spent, 4)}, spent, None)
    usage = {"circuit": result_usage(c), "pinout": result_usage(p)}
    provenance = {
        "issue": 3182,
        "render_checked": False,
        "draft_notice": "agent draft from a datasheet Typical Application; "
                        "not a gate until a human sets render_checked",
        "datasheet": {"file": _rel(ds.pdf), "sha256": ds.sha256, "part_hint": ds.part_hint},
        "part_number": c.extraction.part_number,
        "topology": c.extraction.topology,
        "figure_pages": c.extraction.source_pages,
        "sliced_pages": {"circuit": c.sliced_pages, "pinout": p.sliced_pages},
        "model": c.model,
        "extracted_at": extracted_at,
        "gates": gates,
        "resolution": resolution,
        "usage": usage,
        "cost_usd": round(spent, 4),
    }
    payload = {"spec": spec, "provenance": provenance,
               "extraction": {"circuit": c.extraction.model_dump(),
                              "pinout": p.extraction.model_dump()}}
    record = {"slug": ds.slug, "pdf": _rel(ds.pdf), "sha256": ds.sha256,
              "part_number": c.extraction.part_number, "cost_usd": round(spent, 4)}
    return record, spent, payload


def write_fixture(fixtures_dir: Path, slug: str, payload: dict) -> Path:
    d = fixtures_dir / slug
    d.mkdir(parents=True, exist_ok=True)
    for name in ("spec", "extraction", "provenance"):
        (d / f"{name}.json").write_text(json.dumps(payload[name], indent=2) + "\n")
    return d


def existing_fixtures(fixtures_dir: Path) -> dict[str, dict]:
    """sha256 -> provenance of every fixture already on disk."""
    out: dict[str, dict] = {}
    for prov in fixtures_dir.glob("*/provenance.json"):
        data = json.loads(prov.read_text())
        out[data["datasheet"]["sha256"]] = {**data, "_dir": prov.parent.name}
    return out


# --- plan, run, CLI ----------------------------------------------------------


def plan(datasheets: list[Datasheet], hooks: Hooks, model: str, max_slice_pages: int
         ) -> tuple[list[dict], list[dict]]:
    """Page counts + USD estimate per datasheet; oversized slices are skipped."""
    rows: list[dict] = []
    skipped: list[dict] = []
    for ds in datasheets:
        ds.pages = hooks.slice_pages(ds.pdf)
        est = estimate_tokens(ds.pages)
        if any(len(ds.pages[p]) > max_slice_pages for p in PASSES):
            skipped.append(_reject(ds, "select", f"slice > {max_slice_pages} pages "
                                   f"({', '.join(f'{p} {len(ds.pages[p])}' for p in PASSES)})"))
            continue
        rows.append({"ds": ds, "pages": est["pages"],
                     "expected_usd": usd(est["expected"], model),
                     "ceiling_usd": usd(est["ceiling"], model)})
    return rows, skipped


def _print_plan(rows: list[dict], skipped: list[dict], model: str) -> tuple[float, float]:
    exp = sum(r["expected_usd"] for r in rows)
    ceil = sum(r["ceiling_usd"] for r in rows)
    print(f"model {model}: {len(rows)} datasheet(s), 2 calls each")
    print(f"{'slug':34} {'circ pg':>7} {'pin pg':>6} {'expected $':>10} {'ceiling $':>9}")
    for r in rows:
        ds = r["ds"]
        print(f"{ds.slug[:34]:34} {len(ds.pages['circuit']):>7} {len(ds.pages['pinout']):>6} "
              f"{r['expected_usd']:>10.3f} {r['ceiling_usd']:>9.3f}")
    for s in skipped:
        print(f"  skip {s['pdf']}: {s['reason']}")
    print(f"total: expected ${exp:.2f}, ceiling ${ceil:.2f} "
          f"(~{TOKENS_PER_PAGE} tok/page, {EXPECTED_OUTPUT_TOKENS} out/call expected, "
          f"{MAX_TOKENS_PER_CALL} ceiling)")
    return exp, ceil


def _refuse(msg: str) -> int:
    print(f"REFUSED: {msg}", file=sys.stderr)
    return 2


def _select(args, fixtures_dir: Path) -> tuple[list[Datasheet], list[dict]]:
    inputs = [Path(p) for p in args.inputs] or [DATASETS]
    exclude = set() if args.include_phase11_gt else phase11_gt_hashes()
    datasheets, skipped = collect_datasheets(inputs, exclude=exclude)
    have = existing_fixtures(fixtures_dir)
    # A fixture is written to <fixtures_dir>/<slug>, so a DIFFERENT datasheet with
    # the same slug (a second revision in a same-named folder) would replace it.
    # Match on the slug as well as the sha, before anything is paid for.
    by_slug = {prov["_dir"]: prov for prov in have.values()}
    keep: list[Datasheet] = []
    for ds in datasheets:
        prior = have.get(ds.sha256)
        other = by_slug.get(ds.slug)
        if prior and (prior.get("render_checked") or not args.overwrite):
            why = "human render-checked" if prior.get("render_checked") else "pass --overwrite"
            skipped.append(_reject(ds, "select", f"fixture {prior['_dir']} exists ({why})"))
        elif other and other is not prior and (other.get("render_checked")
                                                 or not args.overwrite):
            why = "human render-checked" if other.get("render_checked") else "pass --overwrite"
            skipped.append(_reject(ds, "select",
                                   f"fixture {other['_dir']} holds a different datasheet "
                                   f"({why})"))
        else:
            keep.append(ds)
    if args.limit:
        keep = keep[:args.limit]
    return keep, skipped


def _run_live(rows: list[dict], hooks: Hooks, args, model: str, fixtures_dir: Path,
              work_dir: Path) -> dict:
    model_kw = {"model": args.model} if args.model else {}
    spent = 0.0
    survivors: list[dict] = []
    rejects: list[dict] = []
    for r in rows:
        ds = r["ds"]
        if spent + r["ceiling_usd"] > args.max_usd:
            rejects.append(_reject(ds, "budget", f"ceiling ${r['ceiling_usd']:.3f} would pass "
                                   f"--max-usd {args.max_usd} (spent ${spent:.3f})"))
            continue
        record, cost, payload = process_one(ds, hooks, model=model, model_kw=model_kw,
                                            work_dir=work_dir)
        spent += cost
        if payload is None:
            rejects.append(record)
        else:
            record["fixture"] = _rel(write_fixture(fixtures_dir, ds.slug, payload))
            survivors.append(record)
    return {"survivors": survivors, "rejects": rejects, "spent_usd": round(spent, 4)}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("inputs", nargs="*", help="PDF files or dirs (default: tests/datasets)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the page-count cost estimate and call nothing")
    ap.add_argument("--max-usd", type=float, help="required for a live run")
    ap.add_argument("--model", help="extraction model (default: extraction/model_config)")
    ap.add_argument("--fixtures-dir", type=Path, default=DEFAULT_FIXTURES)
    ap.add_argument("--work-dir", type=Path, help="scratch build dir (default: a temp dir)")
    ap.add_argument("--summary", type=Path,
                    help="summary JSON (default: <fixtures-dir>/generation_summary.json)")
    ap.add_argument("--include-phase11-gt", action="store_true",
                    help="also run the phase_11 parts that already have ground truth")
    ap.add_argument("--max-slice-pages", type=int, default=DEFAULT_MAX_SLICE_PAGES)
    ap.add_argument("--overwrite", action="store_true",
                    help="redo a datasheet that already has an unchecked fixture")
    ap.add_argument("--limit", type=int, help="first N datasheets only")
    return ap


def main(argv: list[str] | None = None, *, hooks: Hooks | None = None) -> int:
    args = build_parser().parse_args(argv)
    hooks = hooks or Hooks()
    model = args.model or default_model()
    cm = _claude_models()
    if model not in cm.PRICING:
        return _refuse(f"no price for model {model!r} (known: {sorted(cm.PRICING)}); "
                       "pass --model")
    fixtures_dir = args.fixtures_dir
    datasheets, skipped = _select(args, fixtures_dir)
    rows, too_big = plan(datasheets, hooks, model, args.max_slice_pages)
    skipped += too_big
    _exp, ceiling = _print_plan(rows, skipped, model)
    if args.dry_run:
        print("dry run: no model call made")
        return 0
    if args.max_usd is None:
        return _refuse("a live run needs --max-usd")
    if ceiling > args.max_usd:
        return _refuse(f"ceiling estimate ${ceiling:.2f} is above --max-usd {args.max_usd}")
    why = hooks.preflight()
    if why:
        return _refuse(why)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="typical_app_") as tmp:
        work_dir = args.work_dir or Path(tmp)
        result = _run_live(rows, hooks, args, model, fixtures_dir, work_dir)
    summary = {
        "issue": 3182, "generated_at": _now(), "model": model,
        "datasheets": len(rows), "survivors_n": len(result["survivors"]),
        "rejects_n": len(result["rejects"]),
        "survivor_rate": round(len(result["survivors"]) / len(rows), 3) if rows else None,
        "max_usd": args.max_usd, "ceiling_usd": round(ceiling, 4), **result,
        "skipped": skipped,
    }
    out = args.summary or fixtures_dir / "generation_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"survivors {summary['survivors_n']}/{len(rows)}, spent ${result['spent_usd']:.2f}"
          f" -> {_rel(out)}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(PKG))
    sys.exit(main())
