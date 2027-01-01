#!/usr/bin/env python3
"""Measure ``chip_element``'s model against the efficiency vendors publish (#1086).

Each vendor board of ``chip_element_rigs.json`` is solved with EMerge, one to three minutes
each, and read over the bands that vendor gives a figure for.

    chip_element_bench.py run --out rows.json [--only 2450,0830] [--threads 2]
    chip_element_bench.py report --out rows.json [--write]

``run`` keeps the solved impedances and skips a board it already has, so two of them with
different ``--only`` and ``--out`` may run side by side; ``report`` takes several files.
``--write`` puts the rows into the data file the tool reads its error from.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the packages on the path)
from silkrein.em.openems import chip_element as ce


def _key(rig: dict) -> str:
    return rig["id"] + "/" + rig.get("variant", "")


def run(out: Path, only: list[str], threads: int | None) -> None:
    done = json.loads(out.read_text()) if out.is_file() else {}
    for rig in ce.load_rigs(reference=True):
        key = _key(rig)
        if rig.get("same_as") or (only and not any(o in key for o in only)):
            continue
        for case in rig["cases"]:             # the efficiency is read at one frequency a solve
            band = [1e6 * v for v in case["band_mhz"]]
            name = f"{key}@{case['band_mhz'][0]:g}"
            if name in done:
                continue
            r = ce.solve_rig(rig, band, threads=threads)
            if not r.get("ok"):
                print(name, "FAILED", r.get("error"), flush=True)
                continue
            done[name] = {k: r[k] for k in ("freq_hz", "re", "im", "efficiency", "size",
                                            "engine_version")}
            out.write_text(json.dumps(done))
            print(name, ce.figures(r, band), flush=True)


def rows(solved: dict) -> list[dict]:
    out = []
    for rig in ce.load_rigs(reference=True):
        for case in rig["cases"]:
            sweep = solved.get(f"{_key(rig)}@{case['band_mhz'][0]:g}")
            if sweep is None:
                continue
            fig = ce.figures(sweep, [1e6 * v for v in case["band_mhz"]])
            said = case["efficiency_pct"]
            out.append({
                "id": rig["id"], "variant": rig.get("variant"), "band_mhz": case["band_mhz"],
                "published_pct": said, "model_pct": fig["efficiency_pct"],
                "error_db": round(10 * math.log10(fig["efficiency_pct"] / said), 2)
                if said else None,
                "q": fig["q"], "radiation_efficiency": fig["radiation_efficiency"],
                "s11_model_db": fig["s11_worst_db"], "s11_published_db": case["s11_max_db"],
                "z_mid_ohm": fig["z_mid_ohm"], "reference_only": bool(rig.get("reference_only"))})
    return out


def report(files: list[Path], *, write: bool) -> None:
    solved: dict = {}
    for f in files:
        solved |= json.loads(f.read_text())
    table = rows(solved)
    print("| part | board | band, MHz | Q | published | model | error | S11 model / published |")
    print("|---|---|---|---|---|---|---|---|")
    for r in table:
        said = "—" if r["published_pct"] is None else f"{r['published_pct']:g} %"
        err = "—" if r["error_db"] is None else f"{r['error_db']:+.1f} dB"
        s11 = "—" if r["s11_published_db"] is None else f"{r['s11_published_db']:g} dB"
        lo, hi = r["band_mhz"]
        print(f"| {r['id']} | {r['variant'] or 'vendor'} | {lo:g}-{hi:g} | {r['q']:g} | {said} "
              f"| {r['model_pct']:g} % | {err} | {r['s11_model_db']:g} / {s11} |")
    err = [r["error_db"] for r in table if r["error_db"] is not None]
    print(f"\n{len(err)} figures: rms {math.sqrt(sum(e * e for e in err) / len(err)):.2f} dB, "
          f"{sum(abs(e) <= 1 for e in err)} within 1 dB, worst {max(err, key=abs):+.1f} dB")
    if write:
        text = ce._DATA.read_text()
        head = text[:text.index(' "bench": ')]
        body = ",\n".join("  " + json.dumps(r) for r in table)
        engine = next(iter(solved.values()))["engine_version"]
        ce._DATA.write_text(f'{head} "bench": {{"engine": {json.dumps(engine)}, "q_parts": '
                            f'{ce.Q_PARTS:g}, "rows": [\n{body}\n ]}}\n}}\n')


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="do", required=True)
    a = sub.add_parser("run")
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--only", default="")
    a.add_argument("--threads", type=int)
    b = sub.add_parser("report")
    b.add_argument("--out", type=Path, nargs="+", required=True)
    b.add_argument("--write", action="store_true")
    ns = p.parse_args()
    if ns.do == "run":
        run(ns.out, [o for o in ns.only.split(",") if o], ns.threads)
    else:
        report(ns.out, write=ns.write)


if __name__ == "__main__":
    main()
