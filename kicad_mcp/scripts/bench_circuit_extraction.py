"""Phase 11 M3 bench — run the circuit extractor over the corpus and score it.

For each part in tests/datasets/phase_11/ that has both a datasheet.pdf and a
hand-labeled ground_truth.json, run extract_circuit (real Anthropic API),
score the result against the ground truth with circuit_score.score_circuit,
and write a per-part + per-tier report (JSON + Markdown).

Modes:
  --self-score   Score each ground_truth against ITSELF — no API, no key.
                 Validates the scorer end-to-end and the report format. All
                 scores should be 1.0.
  (default)      Live extraction. Needs ANTHROPIC_API_KEY. Extractions are
                 cached to --checkpoint-dir so re-runs (e.g. tuning the
                 scorer) don't re-pay for tokens.

Usage (from kicad_mcp/):
  .venv/bin/python scripts/bench_circuit_extraction.py --self-score
  .venv/bin/python scripts/bench_circuit_extraction.py [--only SLUG] [--model M]
  .venv/bin/python scripts/bench_circuit_extraction.py --from-checkpoints

Date-stamp note: the report is written to --out (default
tests/datasets/phase_11/) as circuit_extraction_report.{json,md}; pass --out
with a dated dir if you want to keep historical snapshots.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

CORPUS_ROOT = Path(__file__).resolve().parent.parent / "tests" / "datasets" / "phase_11"


def _load_corpus(root: Path) -> list[dict]:
    index = json.loads((root / "corpus.json").read_text())
    return index.get("parts", [])


def _tier_of(path: str) -> str:
    return path.split("/", 1)[0] if "/" in path else "?"


def run(args: argparse.Namespace) -> int:
    root = Path(args.corpus_root) if args.corpus_root else CORPUS_ROOT
    out_dir = Path(args.out) if args.out else root
    ckpt_dir = Path(args.checkpoint_dir) if args.checkpoint_dir else (root / "extraction_checkpoints")

    from kicad_mcp.extraction.circuit_score import score_circuit

    parts = _load_corpus(root)
    rows: list[dict] = []
    total_in = total_out = total_cache_r = 0

    for p in parts:
        slug = p["slug"]
        if args.only and slug != args.only:
            continue
        part_dir = root / p["path"]
        gt_path = part_dir / "ground_truth.json"
        pdf_path = part_dir / "datasheet.pdf"
        if not gt_path.is_file():
            continue
        gt = json.loads(gt_path.read_text())

        extracted: dict | None = None
        err: str | None = None
        meta = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0,
                "wall_seconds": 0.0, "sliced_pages": None}

        if args.self_score:
            extracted = gt  # sanity: GT vs itself
        else:
            ckpt = ckpt_dir / f"{slug}.circuit.json"
            if args.from_checkpoints or (ckpt.is_file() and not args.overwrite):
                if ckpt.is_file():
                    saved = json.loads(ckpt.read_text())
                    extracted = saved.get("spec")
                    meta.update(saved.get("meta", {}))
                else:
                    err = "no checkpoint and --from-checkpoints set"
            if extracted is None and err is None:
                if not pdf_path.is_file():
                    err = "no datasheet.pdf"
                else:
                    from kicad_mcp.extraction import extract_circuit
                    res = extract_circuit(
                        pdf_path, p["part_number"],
                        model=args.model or "claude-opus-4-7",
                        application_hint=gt.get("application_variant"),
                        slice_pdf=not args.no_slice,
                    )
                    if not res.ok:
                        err = res.error
                    else:
                        extracted = res.extraction.to_spec_dict()
                        meta = {
                            "input_tokens": res.input_tokens,
                            "output_tokens": res.output_tokens,
                            "cache_read_tokens": res.cache_read_tokens,
                            "wall_seconds": res.wall_seconds,
                            "sliced_pages": res.sliced_pages,
                        }
                        ckpt_dir.mkdir(parents=True, exist_ok=True)
                        ckpt.write_text(json.dumps(
                            {"spec": extracted, "meta": meta}, indent=2) + "\n")

        if extracted is None:
            rows.append({"slug": slug, "tier": _tier_of(p["path"]),
                         "part_number": p["part_number"], "error": err, "score": None})
            continue

        sc = score_circuit(gt, extracted)
        total_in += meta["input_tokens"]
        total_out += meta["output_tokens"]
        total_cache_r += meta["cache_read_tokens"]
        rows.append({
            "slug": slug, "tier": _tier_of(p["path"]),
            "part_number": p["part_number"],
            "topology": gt.get("topology"),
            "score": sc["score"],
            "connectivity_f1": sc["connectivity"]["f1"],
            "connectivity_topology_f1": sc["connectivity_topology"]["f1"],
            "connectivity": sc["connectivity"],
            "connectivity_topology": sc["connectivity_topology"],
            "net_jaccard_mean": sc["nets"]["jaccard_mean"],
            "unmatched_gt_nets": sc["nets"]["unmatched_gt"],
            "extra_extracted_nets": sc["nets"]["extra_extracted"],
            "part_f1": sc["parts"]["f1"],
            "value_accuracy": sc["values"]["accuracy"],
            "tokens": {k: meta[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens")},
            "error": None,
        })

    # Aggregate per tier + overall.
    scored = [r for r in rows if r.get("score") is not None]
    def _mean(key):
        vals = [r[key] for r in scored if r.get(key) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None
    tiers: dict[str, list] = {}
    for r in scored:
        tiers.setdefault(r["tier"], []).append(r)
    tier_summary = {
        t: {
            "n": len(rs),
            "mean_score": round(sum(x["score"] for x in rs) / len(rs), 3),
            "mean_connectivity_f1": round(sum(x["connectivity_f1"] for x in rs) / len(rs), 3),
            "mean_connectivity_topology_f1": round(
                sum(x["connectivity_topology_f1"] for x in rs) / len(rs), 3),
        }
        for t, rs in tiers.items()
    }
    report = {
        "mode": "self_score" if args.self_score else "live",
        "n_parts": len(rows), "n_scored": len(scored),
        "overall": {
            "mean_score": _mean("score"),
            "mean_connectivity_f1": _mean("connectivity_f1"),
            "mean_connectivity_topology_f1": _mean("connectivity_topology_f1"),
            "mean_net_jaccard": _mean("net_jaccard_mean"),
            "mean_part_f1": _mean("part_f1"),
            "mean_value_accuracy": _mean("value_accuracy"),
        },
        "by_tier": tier_summary,
        "tokens": {"input": total_in, "output": total_out, "cache_read": total_cache_r},
        "parts": rows,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "circuit_extraction_report.json").write_text(json.dumps(report, indent=2) + "\n")
    (out_dir / "circuit_extraction_report.md").write_text(_render_md(report))

    # Console summary.
    print(f"mode={report['mode']}  scored {report['n_scored']}/{report['n_parts']}")
    o = report["overall"]
    print(f"overall: score={o['mean_score']}  conn_f1={o['mean_connectivity_f1']}  "
          f"conn_topo_f1={o['mean_connectivity_topology_f1']}  "
          f"net_jacc={o['mean_net_jaccard']}  part_f1={o['mean_part_f1']}  val={o['mean_value_accuracy']}")
    for t, s in sorted(tier_summary.items()):
        print(f"  {t:20} n={s['n']}  score={s['mean_score']}  conn_f1={s['mean_connectivity_f1']}"
              f"  conn_topo_f1={s['mean_connectivity_topology_f1']}")
    for r in rows:
        if r.get("error"):
            print(f"  ERROR {r['slug']}: {r['error']}")
    print(f"report -> {out_dir / 'circuit_extraction_report.md'}")
    return 0


def _render_md(report: dict) -> str:
    o = report["overall"]
    lines = [
        f"# Phase 11 circuit-extraction report ({report['mode']})",
        "",
        f"Scored {report['n_scored']}/{report['n_parts']} parts.",
        "",
        "## Overall",
        f"- mean score: **{o['mean_score']}**",
        f"- mean connectivity F1 (refdes-strict): **{o['mean_connectivity_f1']}**",
        f"- mean connectivity F1 (topology, refdes-agnostic): "
        f"**{o['mean_connectivity_topology_f1']}**",
        f"- mean net Jaccard: {o['mean_net_jaccard']}",
        f"- mean part-type F1: {o['mean_part_f1']}",
        f"- mean value accuracy: {o['mean_value_accuracy']}",
        f"- tokens: in {report['tokens']['input']:,} / out {report['tokens']['output']:,} "
        f"/ cache-read {report['tokens']['cache_read']:,}",
        "",
        "## By tier",
        "",
        "| tier | n | mean score | mean conn F1 | mean conn F1 (topo) |",
        "|------|---|-----------|--------------|---------------------|",
    ]
    for t, s in sorted(report["by_tier"].items()):
        lines.append(
            f"| {t} | {s['n']} | {s['mean_score']} | {s['mean_connectivity_f1']} | "
            f"{s['mean_connectivity_topology_f1']} |")
    lines += [
        "",
        "## Per part",
        "",
        "| part | tier | topology | score | conn F1 | conn F1 (topo) | net jacc | part F1 | value | unmatched GT nets |",
        "|------|------|----------|-------|---------|----------------|----------|---------|-------|-------------------|",
    ]
    for r in report["parts"]:
        if r.get("error"):
            lines.append(f"| {r['part_number']} | {r['tier']} | — | ERROR | | | | | | {r['error']} |")
            continue
        lines.append(
            f"| {r['part_number']} | {r['tier']} | {r.get('topology','')} | "
            f"{r['score']} | {r['connectivity_f1']} | {r['connectivity_topology_f1']} | "
            f"{r['net_jaccard_mean']} | "
            f"{r['part_f1']} | {r['value_accuracy']} | "
            f"{', '.join(r['unmatched_gt_nets']) or '—'} |"
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Phase 11 circuit-extraction bench")
    ap.add_argument("--self-score", action="store_true",
                    help="score each ground_truth against itself (no API)")
    ap.add_argument("--from-checkpoints", action="store_true",
                    help="score saved extraction checkpoints; never call the API")
    ap.add_argument("--overwrite", action="store_true",
                    help="re-run extraction even if a checkpoint exists")
    ap.add_argument("--only", help="restrict to one corpus slug")
    ap.add_argument("--model", help="override Claude model")
    ap.add_argument("--no-slice", action="store_true", help="send full PDF (no pre-slice)")
    ap.add_argument("--corpus-root", help="override corpus root")
    ap.add_argument("--checkpoint-dir", help="override checkpoint dir")
    ap.add_argument("--out", help="report output dir (default: corpus root)")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
