#!/usr/bin/env python3
"""Measure ``chip_element``'s model against the efficiency vendors publish (#1086).

Each vendor board of ``chip_element_rigs.json`` is solved with EMerge, one to three minutes
each, and read over the bands that vendor gives a figure for.

    chip_element_bench.py run --out rows.json [--only 2450,0830] [--threads 2]
    chip_element_bench.py report --out rows.json [--write]
    chip_element_bench.py place --out place.json
    chip_element_bench.py cable --out cable.json
    chip_element_bench.py starts --out rows.json

``run`` keeps the solved impedances and skips a board it already has, so two of them with
different ``--only`` and ``--out`` may run side by side; ``report`` takes several files.
``--write`` puts the rows into the data file the tool reads its error from.

``place`` moves one part along a short and a long edge; ``cable`` hangs a feed cable on the
ground of boards the model reads too low and of one it does not; ``starts`` asks whether one
board's matching network foretells another's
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
        if rig["id"] == "johanson-0868at43a0020001e" or rig.get("variant", "").startswith(
                ("40 x 20", "CE1")):
            band = [1e6 * v for v in rig["cases"][0]["band_mhz"]]
            for length in (100, 300):
                model = with_cable(ce.rig_model(rig), length, rig["ground_mm"][1])
                jobs[f"{rig['id']} cable {length} mm"] = (model, band)
    _each(out, jobs, None, threads)


def width(case: dict, sweep: dict) -> dict:
    """How wide the model holds the vendor's bar, beside the vendor: read off the vendor's
    plot where the rig has that, else a floor, the band itself. Both with the band's middle
    at their middle."""
    band = case["band_mhz"]
    read = case.get("holds")
    bar, (lo, hi) = (read["bar_db"], read["mhz"]) if read else (case["s11_max_db"], band)
    if bar is None:
        return {"vendor_width_mhz": None, "width_is": None, "model_width_mhz": None,
                "width_ratio": None, "width_bar_db": None}
    mid = sum(band) / 2
    said = 2 * min(mid - lo, hi - mid)
    got = ce.bandwidth_hz(sweep, [1e6 * v for v in band], bar) / 1e6
    return {"vendor_width_mhz": round(said, 1), "width_is": "plot" if read else "floor",
            "model_width_mhz": round(got, 1), "width_ratio": round(got / said, 2),
            "width_bar_db": bar}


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
                "z_mid_ohm": fig["z_mid_ohm"], **width(case, sweep),
                "reference_only": bool(rig.get("reference_only"))})
    return out


def _network(text: str) -> tuple[tuple, tuple]:
    """A rig's ``match`` as the slots and parts :mod:`match_tuner` takes."""
    from silkrein.em.openems import match_tuner as mt
    from silkrein.em.openems.chip_matching import parse_evb_values
    els = parse_evb_values(text)
    return (tuple(f"{e['role']}_{i}" for i, e in enumerate(els)),
            tuple(mt.make_part(e["kind"], e["value_si"]) for e in els))


def starts(files: list[Path]) -> None:
    """What the part holds inside as one series inductance of quality 100, set from each
    vendor board's own network; then a part's second board in that band, foretold from the first."""
    import numpy as np
    from silkrein.em.openems import match_tuner as mt
    solved = _read(files)
    model = mt.Rig("typical_0402", pad_pf=0.04, via_nh=0.3)
    inside = np.linspace(0, 120e-9, 2401)
    boards: dict = {}

    def with_inside(f: np.ndarray, z: np.ndarray, henry: np.ndarray | float) -> np.ndarray:
        x = 2 * np.pi * f * np.asarray(henry)[..., None]
        return (z + x * (1 / ce.Q_PARTS + 1j)).reshape(*np.shape(henry), f.size)

    for rig in ce.load_rigs():
        for case in rig["cases"]:
            s = solved.get(f"{_key({**rig, 'id': rig.get('same_as') or rig['id']})}"
                           f"@{case['band_mhz'][0]:g}")
            if s is None or not case.get("match"):
                continue
            f = np.linspace(*(1e6 * v for v in case["band_mhz"]), 41)
            z = np.interp(f, s["freq_hz"], s["re"]) + 1j * np.interp(f, s["freq_hz"], s["im"])
            net, zs = _network(case["match"]), with_inside(f, z, inside)
            s11 = (mt.evaluate(f, zs, *net, model)["s11_db"] if net[0]
                   else 20 * np.log10(np.abs((zs - 50) / (zs + 50)))).max(axis=-1)
            k = int(np.argmin(s11))
            print(f"{rig['id']} {rig.get('variant', '')} {case['band_mhz']}: inside "
                  f"{1e9 * inside[k]:.1f} nH, {s11[k]:.1f} dB at worst, bar {case['s11_max_db']}")
            boards[rig["id"], case["band_mhz"][0], rig.get("variant", "vendor")] = (
                f, z, inside[k], net)
    stock, _ = mt.catalog_parts(960e6, model)
    for (id_, band, a), (_f, _z, guess, other) in boards.items():
        b = next((v for i, w, v in boards if (i, w) == (id_, band) and v != a), None)
        if b is None or not other[0]:   # one board only, or one without a part
            continue
        f, z, own, _net = boards[id_, band, b]
        design = mt.search(f, with_inside(f, z, guess),
                           [*mt.LAYOUTS["pi"], *mt.LAYOUTS["t"]], stock, model)[0][0]
        got = [mt.evaluate(f, with_inside(f, z, own), *n, model)["delivered_db"].min()
               for n in ((design["slots"], design["parts"]), other)]
        print(f"{id_} {band:g} MHz, {a} -> {b}: designed {got[0]:.1f} dB, its network unchanged "
              f"{got[1]:.1f}, gain {got[0] - got[1]:+.1f}")


def _read(files: list[Path]) -> dict:
    solved: dict = {}
    for f in files:
        solved |= json.loads(f.read_text())
    return solved


def report(files: list[Path], *, write: bool) -> None:
    solved = _read(files)
    table = rows(solved)
    print("| part | board | band, MHz | Q | published | model | error | S11 model / published "
          "| width model / vendor, MHz | ratio |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in table:
        said = "—" if r["published_pct"] is None else f"{r['published_pct']:g} %"
        err = "—" if r["error_db"] is None else f"{r['error_db']:+.1f} dB"
        s11 = "—" if r["s11_published_db"] is None else f"{r['s11_published_db']:g} dB"
        lo, hi = r["band_mhz"]
        wide = "— | —" if r["width_ratio"] is None else (
            f"{r['model_width_mhz']:g} / {'≥ ' if r['width_is'] == 'floor' else ''}"
            f"{r['vendor_width_mhz']:g} at {r['width_bar_db']:g} dB | {r['width_ratio']:g}")
        print(f"| {r['id']} | {r['variant'] or 'vendor'} | {lo:g}-{hi:g} | {r['q']:g} | {said} "
              f"| {r['model_pct']:g} % | {err} | {r['s11_model_db']:g} / {s11} | {wide} |")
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
    d = sub.add_parser("starts")
    d.add_argument("--out", type=Path, nargs="+", required=True)
    ns = p.parse_args()
    if ns.do in ("place", "cable"):
        {"place": place, "cable": cable}[ns.do](ns.out, ns.threads)
    elif ns.do == "starts":
        starts(ns.out)
    elif ns.do == "run":
        run(ns.out, [o for o in ns.only.split(",") if o], ns.threads)
    else:
        report(ns.out, write=ns.write)


if __name__ == "__main__":
    main()
