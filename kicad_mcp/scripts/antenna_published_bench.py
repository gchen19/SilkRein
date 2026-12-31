#!/usr/bin/env python3
"""Rebuild published antennas and compare what is predicted with what was measured (#1085).

``design/antenna_published_1085/`` holds each antenna's drawing, the figures its document
publishes and the rule they are judged by. ``solve`` writes a drawing with
``construct_antenna``, untuned, and solves that board; ``report`` sets the two side by side.

    antenna_published_bench.py solve --antenna dn023 --engine emerge
    antenna_published_bench.py solve --antenna dn023 --engine openems --cases L6=9
    antenna_published_bench.py solve --antenna dn023 --engine emerge --label eps4.2 --eps-r 4.2
    antenna_published_bench.py report

One solve at a time on a machine. The rule judges the gate's rows labelled ``baseline``: anything
that departs from it (another laminate, no mask, a cable, a shorter ring-down) needs its own label.
DN023 at 11 and 1 mm were stopped at -32 dB before that was asked for; the page says why they stand.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the silkrein packages on the path)
import numpy as np
from silkrein.em.openems.antenna_kit_tool import construct_antenna

HOME = Path(__file__).resolve().parents[2] / "design" / "antenna_published_1085"
BASELINE = "baseline"
JUDGED = "openems"                  # the engine the rule was written for
RING_DOWN_DB = -50.0                # the gate's own
CABLE_MM, SLEEVE_MM = 2.2, 12.0


def read_measured(home: Path = HOME) -> dict:
    return json.loads((home / "measured.json").read_text())


def drawing(entry: dict, case: dict, *, eps_r: float | None = None, mask: bool = True,
            home: Path = HOME) -> dict:
    """The published drawing with this case's lengths and, for a study, another laminate."""
    spec = json.loads((home / entry["drawing"]).read_text())
    for name, value in case["values"].items():
        spec["params"][name]["value"] = value
    if eps_r is not None:
        spec["substrate"]["eps_r"] = eps_r
    if not mask:
        spec["substrate"]["coverlay"] = None
    return spec


def crossing(f: np.ndarray, db: np.ndarray, level: float, at: int) -> list[float | None]:
    """Where the dip at index ``at`` leaves ``level``, below and above it."""
    out: list[float | None] = []
    for step in (-1, 1):
        i = at
        while 0 <= i + step < len(f) and db[i + step] <= level:
            i += step
        j = i + step
        if not 0 <= j < len(f) or db[at] > level:
            out.append(None)
            continue
        t = (level - db[i]) / (db[j] - db[i])
        out.append(round(float(f[i] + t * (f[j] - f[i])) / 1e6, 1))
    return out


def figures(freq_hz: list, s11: np.ndarray, levels: tuple = (-10.0, -6.0)) -> dict:
    """The dip and its edges of a sweep, read as they are read off a published plot. A coarse
    sweep is joined by a cubic through the complex S11, whose circle is smooth where its dB
    are not."""
    from scipy.interpolate import CubicSpline
    f = np.asarray(freq_hz, dtype=float)
    fine = np.linspace(f[0], f[-1], 4001)
    s = CubicSpline(f, np.asarray(s11))(fine)
    db = 20 * np.log10(np.maximum(np.abs(s), 1e-6))
    at = int(np.argmin(db))
    z = 50 * (1 + s[at]) / (1 - s[at])
    return {"dip_mhz": round(float(fine[at]) / 1e6, 1), "dip_db": round(float(db[at]), 1),
            "z_at_dip_ohm": [round(float(z.real), 1), round(float(z.imag), 1)],
            **{f"edges_{lv:g}_mhz": crossing(fine, db, lv, at) for lv in levels}}


def cable(entry: dict, port: dict, length_mm: float, loss: float = 0.0) -> list[dict] | None:
    """The shield of a measuring cable: 2.2 mm semi-rigid, joined to the ground at the feed and
    led ``length_mm`` past the board's edge. An open metal end resonates, which a cable to an
    analyser does not: ``loss``, a loss tangent, puts a lossy sleeve on it from 30 mm on."""
    if not length_mm:
        return None
    way = entry["cable"]
    x, y = way.get("from_mm") or port["at"]
    half, clear = CABLE_MM / 2, 30.0

    def bar(name: str, near: float, r: float, **what: object) -> dict:
        across = lambda c: [c - r, c + r]                                       # noqa: E731
        z = [-r + half, r + half] if way["side"] == "top" else [-r - half, r - half]
        along = [-length_mm, near]
        xy = (along, across(y)) if way["leaves"] == "-x" else (across(x), along)
        return {"name": name, "shape": "box", "z_ref": way["side"], "x_mm": xy[0],
                "y_mm": xy[1], "z_mm": z, **what}

    out = [bar("cable", x if way["leaves"] == "-x" else y, half, material="metal")]
    if loss:
        out.append(bar("sleeve", -clear, SLEEVE_MM / 2,
                       material={"eps_r": 2.0, "tan_delta": loss}))
    return out


def by_emerge(board: Path, port: dict, entry: dict, bodies: list | None = None) -> dict:
    from silkrein.em.openems.antenna_estimate import board_model, emerge_solve
    lo, hi = entry["sweep_hz"]
    mid = sum(entry["band_hz"]) / 2
    points = sorted({*np.linspace(lo, hi, 21).round().tolist(), round(mid)})
    model = board_model(board, port, f0_hz=mid, bodies=bodies)
    r = emerge_solve(model, f0_hz=mid, points_hz=points)
    if not r.get("ok"):
        return r
    z = np.array(r["re"]) + 1j * np.array(r["im"])
    return {"ok": True, "freq_hz": r["freq_hz"], "s11": (z - 50) / (z + 50),
            "solver": r["engine_version"], "size": r["size"], "efficiency": r["efficiency"]}


def by_openems(board: Path, entry: dict, work: str, **options: object) -> dict:
    from silkrein.em.openems.antenna_gate import load_zin_sweep
    from silkrein.em.openems.server import openems_antenna_gate
    r = openems_antenna_gate(str(board), "AE1", sum(entry["band_hz"]) / 2,
                             band_hz=entry["band_hz"], s11_max_db=-10.0, sim_dir=work,
                             **options)
    sweep = load_zin_sweep(board, "AE1")
    if not r.get("ok") or sweep is None or sweep["rig_reasons"]:
        why = (r.get("error") or (sweep or {}).get("rig_reasons") or r.get("reasons")
               or f"the gate recorded no impedance sweep: {r.get('warnings')}")
        return {"ok": False, "error": str(why)}
    z = sweep["z"]
    return {"ok": True, "freq_hz": sweep["freq_hz"], "s11": (z - 50) / (z + 50),
            "solver": "openEMS", "size": {"cells": (r.get("engine_health") or {}).get("engine_cells"),
                                          "cell_mm": (r.get("mesh_cell") or {}).get("cell_mm")},
            "mask": (r.get("solder_mask") or {}).get("modelled"),
            "health": {k: v for k, v in (r.get("engine_health") or {}).items()
                       if k in ("last_timestep", "final_energy_db", "verdict", "healthy")}}


def by_record(sim_dir: Path, entry: dict, ring_down_db: float = RING_DOWN_DB) -> dict:
    """A gate run that was stopped, read from the port signals it had written: the same sums
    openEMS makes of them. Like the gate it refuses a run whose log shows copper that was left
    out, a source still sending or an energy that does not fall, and a record that reflects more
    than it was sent, as one cut off while it still swings does."""
    from silkrein.em.openems.health import parse_engine_log
    from silkrein.em.openems.run_health import ONE_PORT_PASSIVITY_MAX_DB, engine_misses
    log = parse_engine_log((sim_dir / "openems_engine.log").read_text(),
                           end_criteria=10 ** (ring_down_db / 10))
    why = engine_misses(log, refuse_no_evidence=True)
    if log["dropped_primitives"]:
        why.append(f"openEMS left out {log['dropped_primitives']}")
    if why:
        return {"ok": False, "error": "; ".join(why)}
    f0 = sum(entry["band_hz"]) / 2
    f = np.linspace(0.55 * f0, 1.45 * f0, 701)

    def spectrum(name: str) -> np.ndarray:
        t, v = np.loadtxt(sim_dir / name, comments="%").T
        return np.exp(-2j * np.pi * np.outer(f, t)) @ v

    z = spectrum("port_ut_1") / spectrum("port_it_1")
    z = z if np.median(z.real) > 0 else -z          # the current probe may point the other way
    s11 = (z - 50) / (z + 50)
    if (top := 20 * np.log10(np.abs(s11).max())) > ONE_PORT_PASSIVITY_MAX_DB:
        return {"ok": False, "error": f"|S11| reaches {top:+.2f} dB on a passive port"}
    return {"ok": True, "freq_hz": f, "s11": s11, "solver": "openEMS",
            "health": {"stopped_at_step": log["last_timestep"],
                       **{k: log[k] for k in ("final_energy_db", "verdict", "healthy",
                                              "dropped_primitives")}}}


def by_quick(board: Path, entry: dict, bodies: list | None = None) -> dict:
    """openEMS on a coarser mesh and a shorter ring-down than the gate's."""
    from silkrein.em.openems.antenna_estimate import ENGINES, _request
    req = _request(board, "AE1", sum(entry["band_hz"]) / 2, entry["band_hz"], -10.0, None, 3600.0)
    r = ENGINES["openems_quick"][1]({**req, "bodies": bodies})
    if not r.get("ok"):
        return r
    z = np.array(r["re"]) + 1j * np.array(r["im"])
    return {"ok": True, "freq_hz": r["freq_hz"], "s11": (z - 50) / (z + 50),
            "solver": "openEMS, quick", "size": r["size"], "efficiency": r["efficiency"]}


def summary(got: dict) -> dict:
    """What a row keeps: the figures, and the sweep at 5 or so points a dip's width."""
    f, s = np.asarray(got["freq_hz"], dtype=float), np.asarray(got["s11"])
    z = 50 * (1 + s) / (1 - s)
    keep = np.unique(np.linspace(0, len(f) - 1, min(len(f), 61)).round().astype(int))
    return {**figures(f, s), **{k: got[k] for k in ("solver", "size", "mask", "efficiency",
                                                    "health") if got.get(k) is not None},
            "mhz_re_im_ohm": [[round(f[i] / 1e6, 1), round(float(z[i].real), 2),
                               round(float(z[i].imag), 2)] for i in keep]}


def sim_dir(args: argparse.Namespace, case: str, tmp: str) -> str:
    """Where the gate works. Never the board's own directory: the gate empties it first."""
    if args.keep is None:
        return str(Path(tmp) / "sim")
    return str(args.keep / re.sub(r"\W+", "_", f"{args.antenna}_{case}_{args.label}"))


def settings(args: argparse.Namespace) -> dict:
    """What this run changes from what the rule judges."""
    usual = {"eps_r": None, "bare": False, "cable_mm": 0.0, "cable_loss": 0.0,
             "ring_down_db": RING_DOWN_DB}
    return {k: getattr(args, k) for k, v in usual.items() if getattr(args, k) != v}


def note(work: str | Path) -> Path:
    """What a kept record is of. Beside its directory, which the gate empties."""
    return Path(f"{work}.run.json")


def refusal(args: argparse.Namespace, entry: dict, cases: list[str]) -> str | None:
    """Why not to start: a solve of two hours that could not be kept, or not be told apart."""
    if unknown := [c for c in cases if c not in entry["cases"]]:
        return f"{args.antenna} has no case {unknown}, but {list(entry['cases'])}"
    if (changed := settings(args)) and args.label == BASELINE:
        return f"give this run a --label: {changed} is not what the rule judges"
    if args.cable_mm and args.engine == JUDGED:
        return "the gate keeps no sweep of a board with a cable on it: use --engine emerge"
    if args.keep is not None and args.engine == JUDGED:
        old = [d for c in cases if (Path(d := sim_dir(args, c, "")) / "port_ut_1").exists()]
        if old:
            return f"the gate would empty {old}: `recover` it, move it, or give another --keep"
    return None


def solve(args: argparse.Namespace) -> int:
    entry = read_measured()["antennas"][args.antenna]
    cases = args.cases.split(",") if args.cases else list(entry["cases"])
    if why := refusal(args, entry, cases):
        print(why, file=sys.stderr)
        return 2
    args.rows.parent.mkdir(parents=True, exist_ok=True)
    args.rows.open("a").close()                     # it is written only after the solve
    failed = 0
    for name in cases:
        if args.keep is not None and args.engine == JUDGED:
            args.keep.mkdir(parents=True, exist_ok=True)
            note(sim_dir(args, name, "")).write_text(json.dumps({
                "antenna": args.antenna, "case": name, "label": args.label,
                "settings": settings(args)}) + "\n")
        with tempfile.TemporaryDirectory(prefix="published_") as tmp:
            board, started = Path(tmp) / f"{args.antenna}.kicad_pcb", time.monotonic()
            made = construct_antenna(
                str(board), [{"band_hz": entry["band_hz"], "s11_max_db": -10}], max_solves=0,
                drawing=drawing(entry, entry["cases"][name], eps_r=args.eps_r, mask=not args.bare))
            if made["ok"]:
                port = made["board"]["port"]
                bodies = cable(entry, port, args.cable_mm, args.cable_loss)
                got = (by_emerge(board, port, entry, bodies) if args.engine == "emerge" else
                       by_quick(board, entry, bodies) if args.engine == "openems_quick" else
                       by_openems(board, entry, sim_dir(args, name, tmp), bodies=bodies,
                                  end_criteria=10 ** (args.ring_down_db / 10)))
            else:
                got = made
            row = {"antenna": args.antenna, "case": name, "engine": args.engine,
                   "label": args.label, "seconds": round(time.monotonic() - started)}
            if changed := settings(args):
                row["settings"] = changed
            if got["ok"]:
                row |= summary(got)
            else:
                failed, row["error"] = failed + 1, got["error"]
        with args.rows.open("a") as out:
            out.write(json.dumps(row) + "\n")
        print(json.dumps({k: v for k, v in row.items() if k != "mhz_re_im_ohm"}), flush=True)
    return int(bool(failed))


def recover(args: argparse.Namespace) -> int:
    entry = read_measured()["antennas"][args.antenna]
    if args.case not in entry["cases"]:
        print(f"{args.antenna} has no case {args.case!r}, but {list(entry['cases'])}",
              file=sys.stderr)
        return 2
    ran, told = {}, note(args.sim_dir)
    if told.exists():
        ran = json.loads(told.read_text())
        if off := [k for k in ("antenna", "case", "label") if ran[k] != getattr(args, k)]:
            print(f"{told} says this record is of {ran}: {off} differ", file=sys.stderr)
            return 2
    else:
        print(f"no {told.name}: what the run was is taken from the command line", file=sys.stderr)
    got = by_record(args.sim_dir, entry,
                    (ran.get("settings") or {}).get("ring_down_db", RING_DOWN_DB))
    if not got["ok"]:
        print(got["error"], file=sys.stderr)
        return 1
    row = {"antenna": args.antenna, "case": args.case, "engine": JUDGED, "label": args.label,
           **({"settings": ran["settings"]} if ran.get("settings") else {}),
           **({} if ran else {"provenance": "command line"}), **summary(got)}
    with args.rows.open("a") as out:
        out.write(json.dumps(row) + "\n")
    print(json.dumps({k: v for k, v in row.items() if k != "mhz_re_im_ohm"}))
    return 0


def compare(measured: dict, predicted: dict, rule: dict) -> dict:
    """One case under the rule: the errors in percent and what the rule calls them."""
    pct = 100 * (predicted["dip_mhz"] / measured["dip_mhz"] - 1)
    bars = rule["dip_frequency_pct"]
    verdict = ("agrees" if abs(pct) <= bars["agrees"] else
               "close" if abs(pct) <= bars["close"] else "does not agree")
    lo, hi = measured["edges_-10_mhz"]
    edges = predicted["edges_-10_mhz"]
    wide = None if None in edges else edges[1] - edges[0]
    off = None if wide is None else 100 * (wide / (hi - lo) - 1)
    return {"dip_pct": round(pct, 1), "dip": verdict,
            "width_mhz": None if wide is None else round(wide, 1),
            "width_pct": None if off is None else round(off),
            "width_ok": off is not None and abs(off) <= rule["bandwidth_at_-10_db_pct"]}


def trend(pairs: list[tuple[float, float]]) -> float:
    """MHz per mm of the named length, by least squares."""
    x, y = zip(*pairs, strict=True)
    return float(np.polyfit(x, y, 1)[0])


def judged(row: dict, entry: dict) -> bool:
    """Whether the rule judges this row: the gate, on the bare board as first drawn."""
    return (row["engine"] == JUDGED and row["label"] == BASELINE
            and not entry.get("drawn_after_the_first_result", False))


def report(args: argparse.Namespace) -> int:
    """Every row beside its measurement, the refused ones too."""
    doc = read_measured()
    rows = [json.loads(line) for line in args.rows.read_text().splitlines()]
    for name, entry in doc["antennas"].items():
        mine = [r for r in rows if r["antenna"] == name and "error" not in r]
        late = entry.get("drawn_after_the_first_result", False)
        print(f"\n{name}: {entry['document']}"
              + ("; drawn after the first result was seen, so not judged" if late else ""))
        for r in mine:
            m = entry["cases"][r["case"]]
            c = compare(m, r, doc["rule"])
            wide = ("not both edges of -10 dB" if c["width_mhz"] is None else
                    f"{c['width_mhz']} MHz wide ({c['width_pct']:+d} %)")
            left = (r.get("health") or {}).get("final_energy_db")
            rung = "" if left is None else f", rung down to {left:.0f} dB"
            print(f"  {r['engine']:13} {r['label']:16} {r['case']:9} dip {r['dip_mhz']:7.1f} MHz "
                  f"(measured {m['dip_mhz']:.1f}, {c['dip_pct']:+.1f} %: {c['dip']}), "
                  f"{r['dip_db']:.1f} dB, {wide}{rung}{', JUDGED' if judged(r, entry) else ''}")
        for r in rows:
            if r["antenna"] == name and "error" in r:
                print(f"  {r['engine']:13} {r['label']:16} {r['case']:9} REFUSED: {r['error']}")
        for key in dict.fromkeys((r["engine"], r["label"]) for r in mine):
            got = {r["case"]: r["dip_mhz"] for r in mine if (r["engine"], r["label"]) == key}
            if len(got) < 3:
                continue
            at = [next(iter(entry["cases"][c]["values"].values())) for c in got]
            a = trend(list(zip(at, got.values(), strict=True)))
            b = trend([(x, entry["cases"][c]["dip_mhz"]) for x, c in zip(at, got, strict=True)])
            print(f"  {' '.join(key)}: {a:.2f} MHz a mm, measured {b:.2f} ({100 * (a / b - 1):+.0f} %)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--rows", type=Path, default=HOME / "predicted.jsonl")
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("solve")
    s.add_argument("--antenna", required=True, choices=sorted(read_measured()["antennas"]))
    s.add_argument("--engine", required=True, choices=("emerge", "openems_quick", "openems"))
    s.add_argument("--cases", help="comma separated; default all")
    s.add_argument("--label", default=BASELINE)
    s.add_argument("--eps-r", type=float)
    s.add_argument("--bare", action="store_true", help="without a solder mask")
    s.add_argument("--cable-mm", type=float, default=0.0,
                   help="a measuring cable's shield, this far past the board's end")
    s.add_argument("--cable-loss", type=float, default=0.0,
                   help="loss tangent of a sleeve on the cable, from 30 mm past the board on")
    s.add_argument("--ring-down-db", type=float, default=RING_DOWN_DB,
                   help="energy at which the gate stops; its own default is -50")
    s.add_argument("--keep", type=Path,
                   help="keep the gate's simulation directories here, for `recover`; one that "
                        "holds a record already is not overwritten")
    k = sub.add_parser("recover", help="keep a stopped gate run, from its simulation directory")
    k.add_argument("--antenna", required=True, choices=sorted(read_measured()["antennas"]))
    k.add_argument("--case", required=True)
    k.add_argument("--sim-dir", required=True, type=Path)
    k.add_argument("--label", required=True, help="the label the stopped run had")
    sub.add_parser("report")
    args = ap.parse_args(argv)
    return {"solve": solve, "recover": recover, "report": report}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
