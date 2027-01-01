#!/usr/bin/env python3
"""Measure ``chip_element``'s model against the efficiency vendors publish (#1086).

Each vendor board of ``chip_element_rigs.json`` is solved with EMerge, one to three minutes
each, and read over the bands that vendor gives a figure for.

    chip_element_bench.py run --out rows.json [--only 2450,0830] [--threads 2]
    chip_element_bench.py report --out rows.json [--write]
    chip_element_bench.py place --out place.json
    chip_element_bench.py cable --out cable.json

``run`` keeps the solved impedances and skips a board it already has, so two of them with
different ``--only`` and ``--out`` may run side by side; ``report`` takes several files.
``--write`` puts the rows into the data file the tool reads its error from.

``place`` moves one part along a short and a long edge; ``cable`` hangs a feed cable on the
ground of a board the model reads too low and of one it does not
(``design/ceramic_antenna_match_1086_2027-01-01.md``).
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the packages on the path)
from silkrein.em.openems import chip_element as ce


_KEEP = ("freq_hz", "re", "im", "efficiency", "size", "engine_version")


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
            done[name] = {k: r[k] for k in _KEEP}
            out.write_text(json.dumps(done))
            print(name, ce.figures(r, band), flush=True)


def _each(out: Path, jobs: dict, f0_hz: float | None, threads: int | None) -> None:
    """Solve ``{name: (model, band)}``, skipping what ``out`` holds."""
    from silkrein.em.openems.antenna_estimate import emerge_solve
    done = json.loads(out.read_text()) if out.is_file() else {}
    for name, (model, band) in jobs.items():
        if name in done:
            continue
        r = emerge_solve(model, f0_hz=f0_hz or sum(band) / 2, threads=threads)
        if not r.get("ok"):
            print(name, "FAILED", r.get("error"), flush=True)
            continue
        done[name] = {k: r[k] for k in _KEEP}
        out.write_text(json.dumps(done))
        print(name, ce.figures(r, band), flush=True)


#: The board and the places of the sweep along an edge: ground [along, across], from the corner.
PLACES = {"short edge": ([44, 30], (0.5, 6, 12.5)), "long edge": ([24, 50], (0.5, 8, 16, 22.5))}


def place(out: Path, threads: int | None) -> None:
    jobs = {f"{edge} {at:g} mm": (ce.element_model(ground, 6, [5, 2, 2], at_mm=at),
                                  [2.4e9, 2.4835e9])
            for edge, (ground, places) in PLACES.items() for at in places}
    _each(out, jobs, None, threads)


def with_cable(model: dict, length_mm: float, width_mm: float) -> dict:
    """``model`` with a 2.2 mm metal rod from the far end of its ground outward."""
    if not length_mm:
        return model
    h = max(ly["z_mm"] for ly in model["layers"] if ly["name"] == "F.Cu")
    rod = {"shape": "box", "metal": True, "x_mm": [-length_mm, 3.0],
           "y_mm": [width_mm / 2 - 1.1, width_mm / 2 + 1.1], "z_mm": [h, h + 2.2]}
    return {**model, "bodies": [*model["bodies"], rod]}


def cable(out: Path, threads: int | None) -> None:
    jobs = {}
    for rig in ce.load_rigs(reference=True):
        if rig["id"] == "johanson-0868at43a0020001e" or rig.get("variant", "").startswith("40 x 20"):
            band = [1e6 * v for v in rig["cases"][0]["band_mhz"]]
            for length in (100, 300):
                model = with_cable(ce.rig_model(rig), length, rig["ground_mm"][1])
                jobs[f"{rig['id']} cable {length} mm"] = (model, band)
    _each(out, jobs, None, threads)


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
    for name in ("place", "cable"):
        c = sub.add_parser(name)
        c.add_argument("--out", type=Path, required=True)
        c.add_argument("--threads", type=int)
    ns = p.parse_args()
    if ns.do in ("place", "cable"):
        {"place": place, "cable": cable}[ns.do](ns.out, ns.threads)
    elif ns.do == "run":
        run(ns.out, [o for o in ns.only.split(",") if o], ns.threads)
    else:
        report(ns.out, write=ns.write)


if __name__ == "__main__":
    main()
