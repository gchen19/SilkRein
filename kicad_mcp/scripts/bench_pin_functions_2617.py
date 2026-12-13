#!/usr/bin/env python
"""SR-2617 — run the datasheet pin-function extraction LIVE and score it
against ST's STM32_open_pin_data.

    kicad_mcp/.venv/bin/python kicad_mcp/scripts/bench_pin_functions_2617.py \
        --key-file ~/.secrets/anthropic_key --max-usd 5 [--part F407] [--score-only]

Each live run writes a sanitised recording (the parsed extraction, the pages
sent, token counts and cost — no response ids, no headers, no key) to
``tests/datasets/pin_function_bench_2617/recorded/<part>.json``; that is what
``tests/test_pin_function_bench_2617.py`` replays in CI with no API call.
``--score-only`` re-scores the recordings. The key is read per process from
``--key-file`` and never exported or printed. The running cost is printed
after every call and kept in ``recorded/ledger.json``; a part whose
worst-case cost (input counted, output at ``max_tokens``) would cross
``--max-usd`` is not run. ``--max-usd`` gates the LEDGER total (every run
ever recorded); ``--run-max-usd`` gates this invocation's own spend, and
``--rec-dir`` writes the live recordings somewhere other than the committed
ones (SR-2685: a re-run that must not move the replayed numbers).

SR-2685: each part is also scored with the device-feature counts applied —
the recording's own ``peripheral_counts`` when the model read them, else
the hand transcription in ``feature_counts_2685.json`` — with the per-kind
``count_findings`` printed.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG))

from kicad_mcp.extraction import pin_function_extractor as X  # noqa: E402
from kicad_mcp.extraction.feature_counts import check_counts, counts_from_rows  # noqa: E402
from kicad_mcp.extraction.package_instances import drop_absent_instances  # noqa: E402
from kicad_mcp.extraction.pin_function_bench import score_extraction  # noqa: E402

DATA = PKG / "tests" / "datasets" / "pin_function_bench_2617"
REC = DATA / "recorded"
PARTS = {
    "F407": {"part": "STM32F407VET6", "package": "LQFP100",
             "pdf": PKG / "tests/datasets/phase_10b/tier2_smt_jellybean/STM32F407VET6_LQFP100/datasheet.pdf",
             "xml": DATA / "STM32F407V(E-G)Tx.xml"},
    "L431": {"part": "STM32L431CC", "package": "LQFP48",
             "pdf": PKG.parent / "solar_charger/Components/stm32l431cc.pdf",
             "xml": DATA / "STM32L431C(B-C)Tx.xml"},
    "L412": {"part": "STM32L412T8", "package": "WLCSP36",
             "pdf": PKG / "tests/datasets/phase_10b/tier3_bga/STM32L412_WLCSP36/datasheet.pdf",
             "xml": DATA / "STM32L412T8Yx.xml"},
}
# $/MTok for the extraction model (claude-opus-4-8): input, output, cache write, cache read
PRICE = {"in": 5.0, "out": 25.0, "cw": 6.25, "cr": 0.50}


def _cost(u: dict) -> float:
    return (u.get("input_tokens", 0) * PRICE["in"] + u.get("output_tokens", 0) * PRICE["out"]
            + u.get("cache_creation_input_tokens", 0) * PRICE["cw"]
            + u.get("cache_read_input_tokens", 0) * PRICE["cr"]) / 1e6


class _Recorder:
    """Wraps the client so the final message's full usage is kept."""

    def __init__(self, client):
        self._c, self.usage, self.stop_reason = client, {}, None
        self.messages = self

    def stream(self, **kw):
        rec = self

        class _Ctx:
            def __enter__(self):
                self._cm = rec._c.messages.stream(**kw)
                s = self._cm.__enter__()
                orig = s.get_final_message

                def final():
                    m = orig()
                    u = m.usage
                    rec.usage = {k: getattr(u, k, 0) or 0 for k in (
                        "input_tokens", "output_tokens", "cache_creation_input_tokens",
                        "cache_read_input_tokens")}
                    rec.stop_reason = m.stop_reason
                    return m
                s.get_final_message = final
                return s

            def __exit__(self, *a):
                return self._cm.__exit__(*a)
        return _Ctx()


def _sliced_text(pdf: Path, pages: list[int]) -> str:
    from pypdf import PdfReader
    r = PdfReader(str(pdf))
    return "\n".join((r.pages[i].extract_text() or "") for i in pages)


def run_live(key: str, spec: dict, ledger: dict, max_usd: float,
             run: dict | None = None) -> dict | None:
    import anthropic
    client = anthropic.Anthropic(api_key=key)
    pages = X.find_pin_function_pages(spec["pdf"])
    from kicad_mcp.extraction.pdf_slicer import slice_to_pages
    pdf_bytes = slice_to_pages(spec["pdf"], pages)
    n_in = client.messages.count_tokens(
        model=X.DEFAULT_EXTRACTION_MODEL, system=X.SYSTEM_PROMPT,
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.standard_b64encode(pdf_bytes).decode()}},
            {"type": "text", "text": "x"}]}]).input_tokens
    worst = (n_in * PRICE["cw"] + X.DEFAULT_MAX_TOKENS * PRICE["out"]) / 1e6
    spent = ledger["total_usd"]
    print(f"  {spec['part']}: {len(pages)} pages, {n_in} input tokens; worst case "
          f"${worst:.3f}; spent so far ${spent:.3f}", flush=True)
    if spent + worst > max_usd:
        print(f"  SKIPPED: ${spent:.3f} + ${worst:.3f} would cross the ${max_usd} cap")
        return None
    if run is not None and run["spent"] + worst > run["cap"]:
        print(f"  SKIPPED: this run's ${run['spent']:.3f} + ${worst:.3f} would cross "
              f"its ${run['cap']} cap")
        return None
    rec = _Recorder(client)
    t0 = time.monotonic()
    res = X.extract_pin_functions(spec["pdf"], client=rec, part_number_hint=spec["part"],
                                  package_hint=spec["package"])
    cost = _cost(rec.usage)
    ledger["total_usd"] = round(spent + cost, 4)
    if run is not None:
        run["spent"] = round(run["spent"] + cost, 4)
    ledger["calls"].append({"part": spec["part"], "usd": round(cost, 4), "usage": rec.usage,
                            "ok": res.get("ok"), "error": res.get("error")})
    print(f"  {spec['part']}: ok={res.get('ok')} {time.monotonic() - t0:.0f}s "
          f"usage={rec.usage} cost ${cost:.3f}; RUNNING TOTAL ${ledger['total_usd']:.3f}",
          flush=True)
    if not res.get("ok"):
        print("  error:", res.get("error"))
        return None
    ex = res["extraction"]
    return {"format": "kicad_mcp.pin_function_bench_2617/1", "part": spec["part"],
            "package": spec["package"], "pdf": spec["pdf"].name, "xml": spec["xml"].name,
            "model": res["model"], "sliced_pages": res["sliced_pages"],
            "wall_seconds": res["wall_seconds"], "stop_reason": rec.stop_reason,
            "usage": rec.usage, "usd": round(cost, 4),
            "extraction": ex.model_dump()}


def summarise(name: str, recording: dict, spec: dict) -> dict:
    pages0 = [p - 1 for p in recording["sliced_pages"]]
    text = _sliced_text(spec["pdf"], pages0) if spec["pdf"].exists() else None
    s = score_extraction(recording["extraction"]["pins"], spec["xml"], sliced_text=text)
    # SR-2668: the shipped table is the extraction minus the instances the
    # package lacks — scored too, beside the raw model output
    kept, dropped = drop_absent_instances(recording["extraction"]["pins"])
    after = score_extraction(kept, spec["xml"], sliced_text=text)
    print(f"\n== {name} {recording['part']} ({recording['package']}) — "
          f"{recording['model']}, {len(pages0)} pages, {recording['wall_seconds']}s, "
          f"${recording['usd']}")
    p = s["pins"]
    print(f"  pins: coverage {p['covered']}/{p['xml_pads_with_functions']} = {p['coverage']}; "
          f"extracted pads {p['extracted_pads']}; not in package {p['pads_not_in_package']}; "
          f"wrong number {len(p['wrong_number'])} {p['wrong_number'][:5]}")
    for vocab in ("serial", "all"):
        v = s[vocab]
        print(f"  {vocab:6s}: P={v['precision']} R={v['recall']} "
              f"(tp {v['true_pos']} fp {v['false_pos']} fn {v['false_neg']}) {v['error_counts']}")
        for k, items in v["errors"].items():
            if items and vocab == "serial" or (items and k in ("invented", "wrong_pin")):
                print(f"     {k}: {items[:12]}{' …' if len(items) > 12 else ''}")
    print(f"  SR-2668 dropped: {[(d['instance'], d['evidence'], d['functions']) for d in dropped]}")
    for vocab in ("serial", "all"):
        v = after[vocab]
        print(f"  {vocab:6s} after drop: P={v['precision']} R={v['recall']} "
              f"(tp {v['true_pos']} fp {v['false_pos']} fn {v['false_neg']}) "
              f"{ {k: c for k, c in v['error_counts'].items() if c} }")
    counts, source = _counts_for(name, recording)
    kept2, dropped2 = drop_absent_instances(recording["extraction"]["pins"], counts=counts)
    findings = check_counts(kept2, counts)
    after2 = score_extraction(kept2, spec["xml"], sliced_text=text)
    print(f"  SR-2685 counts ({source}): {counts}")
    print(f"  SR-2685 dropped: {[(d['instance'], d['evidence']) for d in dropped2]}")
    print(f"  SR-2685 findings: {[(f['kind'], f['verdict']) for f in findings]}")
    for vocab in ("serial", "all"):
        v = after2[vocab]
        print(f"  {vocab:6s} after counts: P={v['precision']} R={v['recall']} "
              f"(tp {v['true_pos']} fp {v['false_pos']} fn {v['false_neg']}) "
              f"{ {k: c for k, c in v['error_counts'].items() if c} }")
    return {**s, "after_2668": {"dropped_instances": dropped,
                                "serial": after["serial"], "all": after["all"]},
            "after_2685": {"counts": counts, "counts_source": source,
                           "dropped_instances": dropped2, "count_findings": findings,
                           "serial": after2["serial"], "all": after2["all"]}}


def _counts_for(name: str, recording: dict) -> tuple[dict, str]:
    rows = recording["extraction"].get("peripheral_counts") or []
    if rows:
        return counts_from_rows(rows)[0], "read by the model"
    hand = json.loads((DATA / "feature_counts_2685.json").read_text())["parts"]
    return dict(hand[name]["counts"]), "hand transcription"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-file", type=Path)
    ap.add_argument("--max-usd", type=float, default=5.0)
    ap.add_argument("--part", action="append", choices=sorted(PARTS))
    ap.add_argument("--score-only", action="store_true")
    ap.add_argument("--run-max-usd", type=float, default=None,
                    help="cap on THIS invocation's spend (the ledger total is --max-usd)")
    ap.add_argument("--rec-dir", type=Path, default=REC,
                    help="where live recordings and scores go (default: the committed ones)")
    a = ap.parse_args()
    rec_dir = a.rec_dir
    rec_dir.mkdir(parents=True, exist_ok=True)
    ledger_p = REC / "ledger.json"
    ledger = (json.loads(ledger_p.read_text()) if ledger_p.exists()
              else {"cap_usd": a.max_usd, "total_usd": 0.0, "calls": []})
    names = a.part or sorted(PARTS)
    if not a.score_only:
        if a.key_file is None:
            ap.error("--key-file is required for a live run")
        key = a.key_file.expanduser().read_text().strip()
        run = None if a.run_max_usd is None else {"cap": a.run_max_usd, "spent": 0.0}
        for n in names:
            out = run_live(key, PARTS[n], ledger, a.max_usd, run)
            ledger_p.write_text(json.dumps(ledger, indent=2) + "\n")
            if out is not None:
                (rec_dir / f"{n}.json").write_text(json.dumps(out, indent=1) + "\n")
    scores = {}
    for n in names:
        f = rec_dir / f"{n}.json"
        if f.exists():
            scores[n] = summarise(n, json.loads(f.read_text()), PARTS[n])
    print(f"\nAPI spend recorded: ${ledger['total_usd']:.3f} of ${ledger['cap_usd']}")
    (rec_dir / "scores.json").write_text(json.dumps(scores, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
