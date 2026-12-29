#!/usr/bin/env python3
"""Solve the boards behind ``antenna_strip.strip_band`` and measure its error (#1085).

    antenna_strip_study.py run --out a.json --part 0/2 [--threads 2]
    antenna_strip_study.py fit --out a.json b.json [--write]

``run`` tunes an inverted-F on every second board of the design, a few solves of a minute or
two each, and keeps what it has;
``fit`` joins the inverted-Fs openEMS tuned in this repository and asks, with each board left out
in turn, how far the average of the others is off, and whether a line through the board's three
lengths does better.
"""
from __future__ import annotations

import argparse
import json
import math
import tempfile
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
        rows.append({"board": name.split("/")[1], "at": at, "y": y, "sweep": (f, z)})
    return rows


def _line(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """What a plane through the other boards misses each by, that board left out."""
    a = np.c_[np.ones(len(x)), x]
    h = np.linalg.pinv(a)
    return (y - a @ (h @ y)) / (1 - np.sum(a * h.T, axis=1))[:, None]


def _surely(better: np.ndarray, than: np.ndarray, n: int = 4000) -> float:
    """How often the first misses less than the second when the boards' misses are drawn again.
    The law is not fitted again in each draw, so it is a kind test."""
    gain, rng = ((than ** 2) - (better ** 2)).mean(axis=1), np.random.default_rng(0)
    return float(np.mean([gain[rng.integers(0, len(gain), len(gain))].mean() > 0
                          for _ in range(n)]))


def _factors(miss: np.ndarray) -> dict[str, float]:
    a = np.abs(miss)
    return {"rms": round(math.exp(np.sqrt(np.mean(a ** 2))), 2),
            "p90": round(math.exp(np.percentile(a, 90)), 2), "worst": round(math.exp(a.max()), 2)}


def fit(files: list[Path], *, write: bool) -> None:
    rows: dict = {}
    for f in files:
        rows |= json.loads(f.read_text())
    # a dip that no impedance level brings to -10 dB says nothing of its board
    missed = [k for k, r in rows.items() if not st.held(*_sweep(r), -10.0)["alone"]]
    rows = {k: r for k, r in rows.items() if k not in missed}
    print(f"{len(missed)} left out, no impedance level brings their dip to -10 dB: {missed}")
    got = [_point([r["board"][1] - r["depth"], r["board"][0]], r["depth"], *_sweep(r))
           for r in rows.values()]
    ref = reference()
    x = np.vstack([*(p[0] for p in got), *(r["at"] for r in ref)])
    y = np.array([*(p[1] for p in got), *(r["y"] for r in ref)])
    cut = {f"{b:g} dB": sum(st.held(*w, b)["cut"] for w in
                            [_sweep(r) for r in rows.values()] + [r["sweep"] for r in ref])
           for b in st.BARS}
    print(f"boards that hold it with parts up to an end of their sweep, a lower bound: {cut}")
    mean, line = (y - y.mean(axis=0)) * len(y) / (len(y) - 1), _line(x, y)     # of the others
    ways, sizes = {"alone": [0, 2], "with_parts": [1, 3]}, {}
    for way, cols in {**ways, "all": [0, 1, 2, 3]}.items():
        a, b = mean[:, cols], line[:, cols]
        sizes[way] = {"line": _factors(b), "average": _factors(a),
                      "better_in_share_of_redrawn_misses": round(_surely(b, a), 2)}
        print(f"{len(x)} boards, {way}: a board left out", sizes[way])
    what = ("-10 dB alone", "-10 dB with parts", "-6 dB alone", "-6 dB with parts")
    for i, name in enumerate(what):
        lo, mid, hi = 100 * np.exp(np.percentile(y[:, i], [10, 50, 90]))
        print(f"{name}: average {100 * math.exp(y[:, i].mean()):.1f} %, median {mid:.1f}, "
              f"10 to 90 % {lo:.1f} to {hi:.1f}; off by", _factors(mean[:, i]), "line",
              _factors(line[:, i]))
    print("size, over the wavelength:", np.exp(x.min(axis=0)).round(3), "to",
          np.exp(x.max(axis=0)).round(3))
    eta = [r["efficiency"] for r in rows.values()]
    print("radiation efficiency", round(min(eta), 2), "to", round(max(eta), 2))
    if write:
        head = {
            "schema": "silkrein.antenna_strip_band/2",
            "about": "Inverted-Fs tuned on boards of many shapes: ln of ground length, ground "
                     "width and strip depth over the wavelength at the resonance, then ln of the "
                     "fractional bandwidth held at -10 dB alone and with one more resonance from "
                     "parts, and the same at -6 dB. FR4 1.53 mm, "
                     f"{next(iter(rows.values()))['engine_version']}, the last ones openEMS, "
                     "scripts/antenna_strip_study.py. left_out_factor: how far the average of the "
                     "others was off.",
            "boards": len(x), "of_them_openems": len(ref), "unmatched_left_out": len(missed),
            "cut_boards": cut,
            "left_out_factor": {k: _factors(mean[:, v]) for k, v in ways.items()},
            "line_through_sizes": sizes,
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
