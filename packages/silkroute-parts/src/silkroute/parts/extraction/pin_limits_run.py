"""SR-3177 — extract per-pin voltage limits for a list of datasheets into a cache.

    python -m kicad_mcp.extraction.pin_limits_run --dry-run --corpus kicad_mcp/tests/datasets
    python -m kicad_mcp.extraction.pin_limits_run a.pdf b.pdf:TPS61235P \\
        --cache-dir ~/.cache/silkroute/pin_limits --max-usd 10 [--key-file F]

A PDF is named ``path`` or ``path:MPN``; without an MPN the label comes from
the file (``tps25810.pdf`` → ``TPS25810``) or, for a ``datasheet.pdf``, its
folder less a trailing package suffix (``tps61235p_qfn`` → ``TPS61235P``).
Identical PDFs (by SHA-256) are sent once. A part whose table is already in
the cache costs nothing and is not sent.

``--dry-run`` prints the plan and an estimate — pages chosen per PDF, input
tokens at :data:`TOKENS_PER_PAGE` a page, output at :data:`TYPICAL_OUTPUT`
(typical) and ``max_tokens`` (worst case), the standard price and the
Message Batches price (half) — and calls nothing. A live run refuses to start
when the typical estimate exceeds ``--max-usd``, and skips any part whose
worst case would take the running spend past it. Each call's measured cost
is appended to ``<cache-dir>/ledger.json``. A call that broke off before it told
its usage may have been billed: its ``usd`` is null there, ``usd_at_most`` is its
worst case, which counts against ``--max-usd``, and ``unknown_usd_at_most`` is the
sum of these, which ``total_usd`` leaves out. The key is read from
``--key-file`` per process (never exported or printed) or, without it, the
SDK's own credential lookup.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from pathlib import Path

from silkroute.core import pin_limits as PL
from silkroute.parts.extraction import bench_cost
from silkroute.parts.extraction import pin_limit_extractor as X
from silkroute.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL

# A PDF page sent as a document costs its text plus a page image; ~1.5k-3k
# tokens on vendor datasheets. The estimate takes the upper middle.
TOKENS_PER_PAGE = 2500
PROMPT_TOKENS = 1200
TYPICAL_OUTPUT = 6000
DEFAULT_CACHE_DIR = Path("~/.cache/silkroute/pin_limits")
# $/MTok for a cached prompt token, by model; the others are in bench_cost. A model not
# here pays the full input price: too much, never too little.
CACHE_READ = {
    "claude-opus-5-5": 0.20,
    "claude-sonnet-5-5": 0.10,
    "claude-haiku-5-5": 0.01,
    "claude-fable-5-2": 0.20,
    "claude-opus-4-8": 0.50,
}
#: Writing a prompt token to the five-minute cache, against the input price.
CACHE_WRITE_FACTOR = 1.25
_PKG_SUFFIX = re.compile(r"_[A-Za-z]*\d+[A-Za-z]*$|_(qfn|son|soic|sot|dip|bga|to)\w*$",
                         re.IGNORECASE)


def label_for(pdf: Path) -> str:
    """The MPN a PDF is cached under when the caller names none."""
    if pdf.stem.lower() == "datasheet":
        return _PKG_SUFFIX.sub("", pdf.parent.name).upper()
    return pdf.stem.split("-")[0].upper()


def plan(specs: list[str], corpus: list[Path], cache_dir: Path) -> list[dict]:
    """One job per distinct PDF: ``{pdf, mpn, sha256, also, cached}``.

    Named PDFs first, then the corpus's, ``datasheet.pdf`` folders before
    loose files, so a duplicate keeps the most descriptive label."""
    named = []
    for s in specs:
        path, _, mpn = s.partition(":") if not Path(s).is_file() else (s, "", "")
        named.append((Path(path), mpn or None))
    found = sorted({p for d in corpus for p in d.rglob("*") if p.suffix.lower() == ".pdf"},
                   key=lambda p: (p.name.lower() != "datasheet.pdf", str(p)))
    jobs: dict[str, dict] = {}
    for pdf, mpn in [*named, *((p, None) for p in found)]:
        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        if digest in jobs:
            jobs[digest]["also"].append(str(pdf))
            continue
        label = mpn or label_for(pdf)
        held = PL.find_cached(PL.cache_path(cache_dir, label), label)
        jobs[digest] = {"pdf": pdf, "mpn": label, "sha256": digest, "also": [],
                        "cached": held is not None}
    return list(jobs.values())


def prices(model: str) -> tuple[float, float, float, float]:
    """$/MTok: input, output, cache read, cache write. A model with no price on file is
    an error: the default model's price would say a dearer one is cheap."""
    known = bench_cost.PRICES_USD_PER_MTOK.get(model)
    if known is None:
        msg = f"no price on file for {model}"
        raise ValueError(msg)
    p_in, p_out = known
    return p_in, p_out, CACHE_READ.get(model, p_in), p_in * CACHE_WRITE_FACTOR


def estimate(job: dict, model: str, max_tokens: int) -> dict:
    """Pages and dollars for one job; nothing is called."""
    if job["cached"]:
        return {"pages": 0, "input_tokens": 0, "usd_typical": 0.0, "usd_worst": 0.0}
    pages = X.find_pin_limit_pages(job["pdf"])
    n = len(pages) if pages is not None else X.FALLBACK_FRONT_PAGES
    tin = n * TOKENS_PER_PAGE + PROMPT_TOKENS
    p_in, p_out, _, _ = prices(model)
    return {"pages": n, "input_tokens": tin,
            "usd_typical": round((tin * p_in + TYPICAL_OUTPUT * p_out) / 1e6, 4),
            "usd_worst": round((tin * p_in + max_tokens * p_out) / 1e6, 4)}


def measured_usd(res: dict, model: str) -> float:
    """What one extraction cost, from the usage it reported."""
    p_in, p_out, p_cr, p_cw = prices(model)
    return round((res.get("input_tokens", 0) * p_in + res.get("output_tokens", 0) * p_out
                  + res.get("cache_read_input_tokens", 0) * p_cr
                  + res.get("cache_creation_input_tokens", 0) * p_cw) / 1e6, 4)


def _print_plan(rows: list[tuple[dict, dict]], model: str) -> dict:
    total_t = sum(e["usd_typical"] for _, e in rows)
    total_w = sum(e["usd_worst"] for _, e in rows)
    todo = [j for j, _ in rows if not j["cached"]]
    for j, e in rows:
        state = "cached" if j["cached"] else f"{e['pages']:2d} pages ~{e['input_tokens']} in"
        dup = f" (+{len(j['also'])} duplicate)" if j["also"] else ""
        print(f"  {j['mpn']:<22} {state:<24} ${e['usd_typical']:.3f} "
              f"(worst ${e['usd_worst']:.3f})  {j['pdf']}{dup}")
    summary = {"model": model, "pdfs": len(rows), "to_extract": len(todo),
               "cached": len(rows) - len(todo),
               "duplicates_skipped": sum(len(j["also"]) for j, _ in rows),
               "usd_typical": round(total_t, 2), "usd_worst": round(total_w, 2),
               "usd_typical_batch": round(total_t / 2, 2)}
    print(f"\n{summary['pdfs']} distinct PDFs ({summary['duplicates_skipped']} duplicates "
          f"skipped), {summary['to_extract']} to extract, {summary['cached']} cached; "
          f"{model}: typical ${summary['usd_typical']:.2f}, worst case "
          f"${summary['usd_worst']:.2f}; Message Batches would halve it "
          f"(${summary['usd_typical_batch']:.2f} typical)")
    return summary


def _run(jobs: list[tuple[dict, dict]], a: argparse.Namespace, cache_dir: Path) -> int:
    client = None
    if a.key_file is not None:
        import anthropic
        client = anthropic.Anthropic(api_key=a.key_file.expanduser().read_text().strip())
    ledger_p = cache_dir / "ledger.json"
    ledger = (json.loads(ledger_p.read_text()) if ledger_p.is_file()
              else {"total_usd": 0.0, "calls": []})
    spent, failures = 0.0, 0
    for job, est in jobs:
        if job["cached"]:
            continue
        if not spent + est["usd_worst"] <= a.max_usd:       # so that a NaN is refused
            print(f"  {job['mpn']}: SKIPPED, ${spent:.3f} + worst ${est['usd_worst']:.3f} "
                  f"would cross --max-usd {a.max_usd}")
            continue
        seen: dict = {}

        def recording(pdf, _seen=seen, **kw):
            res = X.extract_pin_limits(pdf, client=client, model=a.model,
                                       max_tokens=a.max_tokens, **kw)
            _seen.update(res)
            return res
        table, err = X.datasheet_limits(job["pdf"], mpn=job["mpn"], cache_dir=cache_dir,
                                        extractor=recording)
        cost = {"usd": measured_usd(seen, a.model)}
        total, usd, shown = "total_usd", cost["usd"], f"${cost['usd']:.3f}"
        if seen.get("usage_unknown"):
            total, usd = "unknown_usd_at_most", est["usd_worst"]
            cost, shown = {"usd": None, "usd_at_most": usd}, f"cost unknown, at most ${usd:.3f}"
        spent += usd
        ledger[total] = round(ledger.get(total, 0.0) + usd, 4)
        ledger["calls"].append({"mpn": job["mpn"], "pdf": job["pdf"].name, **cost,
                                "model": a.model, "ok": table is not None, "error": err})
        ledger_p.write_text(json.dumps(ledger, indent=2) + "\n")
        failures += table is None
        print(f"  {job['mpn']}: {'ok, ' + str(len(table.pins)) + ' pins' if table else err} "
              f"{shown}; run total ${spent:.3f}", flush=True)
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m kicad_mcp.extraction.pin_limits_run",
                                 description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("pdfs", nargs="*", help="PDF or PDF:MPN")
    ap.add_argument("--corpus", type=Path, action="append", default=[],
                    help="every *.pdf under this directory")
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    ap.add_argument("--model", default=DEFAULT_EXTRACTION_MODEL)
    ap.add_argument("--max-tokens", type=int, default=X.DEFAULT_MAX_TOKENS)
    ap.add_argument("--max-usd", type=float, default=None,
                    help="refuse above this; required for a live run")
    ap.add_argument("--dry-run", action="store_true", help="estimate only; calls nothing")
    ap.add_argument("--key-file", type=Path)
    ap.add_argument("--json", action="store_true", help="print the dry-run summary as JSON")
    a = ap.parse_args(argv)
    logging.getLogger("pypdf").setLevel(logging.ERROR)  # font warnings drown the plan
    if not a.pdfs and not a.corpus:
        ap.error("name at least one PDF or --corpus directory")
    if a.model not in bench_cost.PRICES_USD_PER_MTOK:
        ap.error(f"no price on file for {a.model}, so its cost cannot be told")
    cache_dir = a.cache_dir.expanduser()
    rows = [(j, estimate(j, a.model, a.max_tokens))
            for j in plan(a.pdfs, a.corpus, cache_dir)]
    summary = _print_plan(rows, a.model)
    if a.dry_run:
        if a.json:
            print(json.dumps(summary, indent=2))
        return 0
    if a.max_usd is None:
        ap.error("a live run needs --max-usd (try --dry-run first)")
    if not summary["usd_typical"] <= a.max_usd:             # so that a NaN is refused
        print(f"REFUSED: the typical estimate ${summary['usd_typical']:.2f} exceeds "
              f"--max-usd {a.max_usd}", file=sys.stderr)
        return 2
    cache_dir.mkdir(parents=True, exist_ok=True)
    return _run(rows, a, cache_dir)


if __name__ == "__main__":
    raise SystemExit(main())
