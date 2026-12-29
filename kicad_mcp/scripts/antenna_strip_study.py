#!/usr/bin/env python3
"""Solve the boards behind ``antenna_strip.strip_band`` and measure its error (#1085).

    antenna_strip_study.py run --out a.json --part 0/2 [--threads 2]
    antenna_strip_study.py fit --out a.json b.json [--write]

``run`` tunes an inverted-F on every second board of the design, a few solves of a minute or
two each, and keeps what it has;
``fit`` leaves out each board in turn, and holds the result against the inverted-Fs openEMS
tuned in this repository, which no part of it has seen.
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
from itertools import product
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the packages on the path)
import numpy as np
from silkrein.em.openems import antenna_strip as st
from silkrein.em.openems.antenna_estimate import board_model, emerge_solve
from silkrein.em.openems.antenna_kit_board import write_kit_board
from silkrein.em.openems.antenna_kit_geometry import draw, tunable
from silkrein.em.openems.antenna_kit_starters import starter
from silkrein.em.openems.antenna_kit_tune import SolveFailedError, tune
from silkrein.em.openems.dual_band_tune import Band

_C_MM = 299_792_458e3
#: Ground length, ground width and strip depth over the wavelength, and the frequency.
LO, HI = (0.13, 0.1, 0.03, 0.85e9), (1.0, 0.65, 0.12, 5.8e9)
N = 40
#: Most solves a board.
SOLVES = 5
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
#: Inverted-Fs tuned with openEMS, with a fine sweep, one a board.
TRACES = ("openems_2442/ble_ifa", "openems_2759/wifi5_ifa", "openems_114/lte_mid_r9",
          "openems_2762/lte_mid_ifa", "openems_2775/lora_r7", "openems_2775/lte_low_r7")


def design() -> list[tuple[list[float], float, float]]:
    """``(board_mm, depth_mm, f0_hz)``: a Halton spread, logarithmic in each quantity."""
    def halton(i: int, base: int) -> float:
        f, r = 1.0, 0.0
        while i:
            f /= base
            r += f * (i % base)
            i //= base
        return r
    out = []
    for i in range(1, N + 1):
        long, wide, deep, f0 = (lo * (hi / lo) ** halton(i, b)
                                for lo, hi, b in zip(LO, HI, (2, 3, 5, 7), strict=True))
        lam = _C_MM / f0
        depth = round(max(3.0, deep * lam), 1)
        out.append(([round(max(10.0, wide * lam), 1), round(long * lam + depth, 1)], depth,
                    round(f0, -6)))
    return out


def run(out: Path, part: str, threads: int | None, seeds: list[Path]) -> None:
    done, first = (json.loads(out.read_text()) if out.is_file() else {}), {}
    for f in seeds:
        first |= json.loads(f.read_text())
    k, n = map(int, part.split("/"))
    for board, depth, f0 in design()[k::n]:
        key = f"{board[0]}x{board[1]}/{depth}@{f0 / 1e6:.0f}"
        if key in done:
            continue
        try:
            done[key] = _tuned(board, depth, f0, first.get(key), threads)
        except (ValueError, SolveFailedError) as exc:
            print(key, "no:", exc, flush=True)
            continue
        out.write_text(json.dumps(done))
        print(key, done[key]["solves"], "solves", st.held(*_sweep(done[key]), -10.0), flush=True)


def _tuned(board: list, depth: float, f0: float, first: dict | None, threads: int | None) -> dict:
    """The starter of this board turned until it is matched at its own resonance: off it, a band
    is short for want of a tap, not of room. Where that lies does not matter, since the board is
    then counted in the wavelengths there. ``first`` is its start, solved before."""
    spec, kept = starter("ifa", board, depth, f0), {}
    free = tunable(spec)
    start = {k: p["value"] for k, p in spec["params"].items() if k in free}

    def solve(values: dict) -> dict:
        got = first if first and values == start else None
        if got is None:
            with tempfile.TemporaryDirectory() as tmp:
                pcb = Path(tmp) / "a.kicad_pcb"
                port = write_kit_board(draw(spec, f0, values), f0, pcb)["port"]
                got = emerge_solve(board_model(pcb, port, f0_hz=f0), f0_hz=f0, threads=threads,
                                   points_hz=[round(f0 * v) for v in np.linspace(0.72, 1.44, 13)])
            if not got.get("ok"):
                return got
            got["efficiency"] = got["efficiency"]["radiation_efficiency"]
        f, z = _sweep(got)
        kept[tuple(values.values())] = got
        return {"ok": True, "freq_hz": f, "s11": (z - 50) / (z + 50)}

    f, s = (got := solve(start)).get("freq_hz"), got.get("s11")
    if f is None:
        raise SolveFailedError(got.get("error"))
    at = min(max(float(f[np.argmin(np.abs(s))]), 0.85 * f0), 1.2 * f0)
    first = first or kept[tuple(start.values())]
    t = tune([Band(0.985 * at, 1.015 * at, -14.0)], free, start, solve,
             lambda v: draw(spec, f0, v), max_solves=SOLVES)
    got = kept[tuple(t["best"]["values"].values())]
    return {"board": board, "depth": depth, "f0_hz": f0, "solves": len(t["rows"]),
            "matched_db": round(t["best"]["bands"][0]["worst_db"], 1),
            **{m: got[m] for m in ("freq_hz", "re", "im", "efficiency", "engine_version")}}


def _sweep(r: dict) -> tuple[np.ndarray, np.ndarray]:
    f, re, im = (np.array(r[k]) for k in ("freq_hz", "re", "im"))
    g = np.linspace(f[0], f[-1], 241)
    return g, np.interp(g, f, re) + 1j * np.interp(g, f, im)


def _point(ground: list, depth: float, f: np.ndarray, z: np.ndarray) -> tuple[np.ndarray, list]:
    """Where the board lies, at its own resonance, and ln of the bandwidths it holds."""
    ten, six = st.held(f, z, -10.0), st.held(f, z, -6.0)
    at = st.in_wavelengths(ground, depth, ten["at_hz"])
    return at, [math.log(v) for v in (ten["alone"], ten["with_parts"], six["alone"],
                                      six["with_parts"])]


def reference() -> list[dict]:
    rows = []
    for name in TRACES:
        best = json.loads((FIXTURES / f"{name}.ifa_result.json").read_text())["result"]["best"]
        lay, t = best["layout"], best["resonance"]["band_trace"]
        f, z = _sweep({"freq_hz": t["f_hz"], "re": t["re_z_ohm"], "im": t["im_z_ohm"]})
        ground = [lay["y_gnd_mm"], lay["board_l_mm"]]
        at, y = _point(ground, lay["board_w_mm"] - lay["y_gnd_mm"], f, z)
        rows.append({"board": name.split("/")[1], "at": at, "y": y})
    return rows


#: The scales tried for each length, in its logarithm.
SCALES = ((0.3, 0.5, 0.8, 1.5), (0.5, 1.0, 2.0), (0.8, 1.5, 3.0))
#: How firmly the plane is held level.
FLAT = (0.0, 3.0, 30.0)


def _left_out(x: np.ndarray, y: np.ndarray, scale: tuple, flat: float) -> np.ndarray:
    """What each board misses with that board left out."""
    keep = ~np.eye(len(x), dtype=bool)
    return np.array([y[i] - st.Kriging(x[k], y[k], scale, flat)(x[i:i + 1])[0]
                     for i, k in enumerate(keep)])


def _factors(miss: np.ndarray) -> dict[str, float]:
    a = np.abs(miss)
    return {"rms": round(math.exp(np.sqrt(np.mean(a ** 2))), 2),
            "p90": round(math.exp(np.percentile(a, 90)), 2), "worst": round(math.exp(a.max()), 2)}


def fit(files: list[Path], *, write: bool) -> None:
    rows: dict = {}
    for f in files:
        rows |= json.loads(f.read_text())
    # one that could not be matched says nothing of its board
    missed = [k for k, r in rows.items() if not st.held(*_sweep(r), -10.0)["alone"]]
    rows = {k: r for k, r in rows.items() if k not in missed}
    print(f"{len(missed)} left out, not matched anywhere in the sweep: {missed}")
    got = [_point([r["board"][1] - r["depth"], r["board"][0]], r["depth"], *_sweep(r))
           for r in rows.values()]
    x, y = np.vstack([p[0] for p in got]), np.array([p[1] for p in got])
    miss = {(s, k): _left_out(x, y, s, k) for s in product(*SCALES) for k in FLAT}
    scale, level = min(miss, key=lambda s: float(np.mean(miss[s] ** 2)))
    apart = miss[scale, level]
    keep = ~np.eye(len(x), dtype=bool)
    # how far each board is from its nearest other: the reach the error speaks for
    reach = float(np.percentile([st.Kriging(x[k], y[k], scale, level).distance(x[i:i + 1])
                                 for i, k in enumerate(keep)], 90))
    cut = sum(st.held(*_sweep(r), -10.0)["cut"] for r in rows.values())
    print(f"{cut} boards hold -10 dB with parts up to an end of their sweep: a lower bound there")
    mean = (y - y.mean(axis=0)) * len(y) / (len(y) - 1)          # of the others
    print(f"{len(x)} boards, scales {scale}, flat {level}, reach {reach:.2f}; left out "
          f"{_factors(apart)}; the mean of the others instead {_factors(mean)}")
    for i, what in enumerate(("-10 dB alone", "-10 dB with parts", "-6 dB alone",
                              "-6 dB with parts")):
        print(what, _factors(apart[:, i]), "mean:", _factors(mean[:, i]))
    solved, ref = st.Kriging(x, y, scale, level), reference()
    for r in ref:
        r["miss"] = np.array(r["y"]) - solved(r["at"])[0]
        print(r["board"], "distance", round(solved.distance(r["at"]), 2), "holds %",
              np.round(100 * np.exp(r["y"]), 1), "over the fit", np.round(np.exp(r["miss"]), 2))
    seen = _factors(np.array([r["miss"] for r in ref]))
    print("openEMS's own:", seen)
    eta = [r["efficiency"] for r in rows.values()]
    print("radiation efficiency", round(min(eta), 2), "to", round(max(eta), 2))
    if write:
        x = np.vstack([x, *(r["at"] for r in ref)])       # judged above without them, used with
        y = np.vstack([y, *(r["y"] for r in ref)])
        head = {
            "schema": "silkrein.antenna_strip_band/1",
            "about": "Inverted-Fs solved on boards of many shapes: ln of ground length, ground "
                     "width and strip depth over the wavelength at the resonance, then ln of the "
                     "fractional bandwidth held at -10 dB alone and with one more resonance from "
                     "parts, and the same at -6 dB. FR4 1.53 mm, EMerge "
                     f"{next(iter(rows.values()))['engine_version']}, "
                     "scripts/antenna_strip_study.py.",
            "boards": len(x), "of_them_openems": len(ref), "unmatched_left_out": len(missed), "cut_boards": cut, "scale": list(scale), "flat": level,
            "reach": round(reach, 3),
            "left_out_factor": _factors(apart),
            "openems_boards_factor": {**seen, "n": len(ref)},
            "efficiency_range": [round(min(eta), 2), round(max(eta), 2)]}
        points = ",\n".join("  " + json.dumps([round(float(v), 4) for v in (*a, *b)])
                            for a, b in zip(x, y, strict=True))
        st._DATA.write_text(json.dumps(head, indent=1)[:-2] + ',\n "points": [\n' + points
                            + "\n ]\n}\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="do", required=True)
    a = sub.add_parser("run")
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--part", default="0/1")
    a.add_argument("--threads", type=int)
    a.add_argument("--first", type=Path, nargs="*", default=[], help="starts solved before")
    b = sub.add_parser("fit")
    b.add_argument("--out", type=Path, nargs="+", required=True)
    b.add_argument("--write", action="store_true")
    ns = p.parse_args()
    if ns.do == "run":
        run(ns.out, ns.part, ns.threads, ns.first)
    else:
        fit(ns.out, write=ns.write)


if __name__ == "__main__":
    main()
