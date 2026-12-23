#!/usr/bin/env python3
"""The pre-registered analysis of #644: Touchstone files in, RESULTS.md out.

    python analyze.py measurements/            # writes RESULTS.md beside this file
    python analyze.py --check                  # only checks the frozen files

Needs numpy only. Every rule is in PREREGISTRATION.md; there is no option that
changes one. The script refuses to run (exit 3) when any file named in
``frozen.json`` - predictions, board files, fab packages, pre-registration,
protocol, this script - differs from its recorded SHA-256.

Exit status: 0 SUPPORTED, 1 NOT SUPPORTED, 2 INCOMPLETE, 3 refused.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DESIGNS = {"A": "ifa_a_tuned", "B": "ifa_b_mid", "C": "ifa_c_untuned"}

# --- the frozen rules ---------------------------------------------------------
F0_HZ, BAND_HZ, BAR_DB = 2.44e9, (2.4e9, 2.4835e9), -10.0
WINDOW_HZ, MAX_STEP_HZ = (1.8e9, 3.4e9), 5e6
REAL_DIP_DB, PROMINENCE_DB = -6.0, 3.0      # the gate's own thresholds
MAX_MEDIAN_ERROR_PCT = 3.0
PRIMARY_UNITS = PRIMARY_SESSIONS = 3
MAX_DC_OHM = 1.0                            # feed to ground: an inverted F is a DC short
CHECK_MAX = {"LOAD": 0.05, "OPEN": 0.10}    # |corrected - defined| on the end-of-session check

# On-board standards at the calibration plane, and the 5.0 mm of line between it
# and the gate's port plane. Closed forms, not fitted to anything.
Z0, EPS_EFF, TAN_LOSS_NP_M, OFFSET_M = 50.0, 3.36, 0.85, 5.0e-3
OPEN_EXTENSION_M, SHORT_L_H, LOAD_R_OHM, LOAD_L_H = 0.31e-3, 0.10e-9, 50.0, 0.35e-9

C0 = 299792458.0
NAME = re.compile(r"S(\d+)_(?:(CAL|CHK)-(OPEN|SHORT|LOAD|THRU)|([ABC])-(\d\d))(_touch|_reject\d+)?\.s1p")
UNITS = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}


class BadFileError(ValueError):
    """A Touchstone file the analysis cannot use, with the reason."""


# --- frozen files -------------------------------------------------------------

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def frozen_mismatches(root: Path) -> list[str]:
    """Every file in ``frozen.json`` that is missing or changed."""
    out = []
    for name, digest in json.loads((root / "frozen.json").read_text())["files"].items():
        path = root / name
        if not path.is_file():
            out.append(f"{name}: missing")
        elif sha256(path) != digest:
            out.append(f"{name}: changed")
    return out


# --- Touchstone ---------------------------------------------------------------

def read_s1p(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """``(frequency in Hz, complex S11)`` of a 50 ohm one-port file."""
    scale, form, rows = None, None, []
    for number, raw in enumerate(path.read_text(errors="replace").splitlines(), 1):
        line = raw.partition("!")[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            t = line[1:].upper().split()
            if (len(t) != 5 or t[0] not in UNITS or t[1] != "S"
                    or t[2] not in {"RI", "MA", "DB"} or t[3] != "R"):
                msg = f"option line not understood: {line!r}"
                raise BadFileError(msg)
            if float(t[4]) != Z0:
                msg = f"reference impedance {t[4]}, not 50"
                raise BadFileError(msg)
            scale, form = UNITS[t[0]], t[2]
            continue
        if scale is None:
            msg = "data before an option line"
            raise BadFileError(msg)
        try:
            row = [float(v) for v in line.split()]
        except ValueError as exc:
            msg = f"line {number} is not numeric"
            raise BadFileError(msg) from exc
        if len(row) != 3 or not all(map(math.isfinite, row)):
            msg = f"line {number} is not three finite numbers"
            raise BadFileError(msg)
        rows.append(row)
    if len(rows) < 3:
        msg = "no data"
        raise BadFileError(msg)
    f, a, b = np.array(rows).T
    f = f * scale
    if np.any(np.diff(f) <= 0):
        msg = "frequencies do not increase"
        raise BadFileError(msg)
    if f[0] > WINDOW_HZ[0] or f[-1] < WINDOW_HZ[1]:
        msg = f"sweep {f[0] / 1e9:.3f}-{f[-1] / 1e9:.3f} GHz does not cover 1.8-3.4 GHz"
        raise BadFileError(msg)
    if np.max(np.diff(f)) > MAX_STEP_HZ * (1 + 1e-6):
        msg = "frequency step above 5 MHz"
        raise BadFileError(msg)
    if form == "RI":
        s = a + 1j * b
    else:
        s = (a if form == "MA" else 10 ** (a / 20)) * np.exp(1j * np.radians(b))
    keep = (f >= WINDOW_HZ[0]) & (f <= WINDOW_HZ[1])
    return f[keep], s[keep]


# --- moving the reference plane -----------------------------------------------

def gamma_per_m(f: np.ndarray) -> np.ndarray:
    return TAN_LOSS_NP_M * f / F0_HZ + 2j * np.pi * f * math.sqrt(EPS_EFF) / C0


def standards(f: np.ndarray, parasitics: float = 1.0) -> dict[str, np.ndarray]:
    """Reflection of the board's own standards at the calibration plane."""
    w = 2j * np.pi * f

    def refl(z):
        return (z - Z0) / (z + Z0)
    return {"OPEN": np.exp(-2 * gamma_per_m(f) * OPEN_EXTENSION_M * parasitics),
            "SHORT": refl(w * SHORT_L_H * parasitics),
            "LOAD": refl(LOAD_R_OHM + w * LOAD_L_H * parasitics)}


def error_box(measured: dict, actual: dict) -> np.ndarray:
    """Three-term one-port error box ``(e00, e11, delta)`` per frequency."""
    names = ("OPEN", "SHORT", "LOAD")
    g = np.stack([actual[n] for n in names], axis=1)
    m = np.stack([measured[n] for n in names], axis=1)
    a = np.stack([np.ones_like(g), g * m, -g], axis=2)
    return np.linalg.solve(a, m[..., None])[..., 0]


def at_cal_plane(box: np.ndarray, m: np.ndarray) -> np.ndarray:
    e00, e11, delta = box.T
    return (m - e00) / (m * e11 - delta)


def at_port_plane(f: np.ndarray, g: np.ndarray) -> np.ndarray:
    """From the calibration plane back to the plane the gate's port stands on."""
    return g * np.exp(-2 * gamma_per_m(f) * OFFSET_M)


# --- reading a sweep ----------------------------------------------------------

def _rise(s: np.ndarray) -> float:
    """How far ``s`` climbs above ``s[0]`` before it goes below it (or ends)."""
    below = np.flatnonzero(s < s[0])
    return float(np.max(s[:below[0]] if below.size else s) - s[0])


def resonance(f: np.ndarray, s_db: np.ndarray) -> float | None:
    """The genuine |S11| dip nearest 2.44 GHz, or ``None``.

    The gate's rule (at or below -6 dB, 3 dB of prominence on both sides), with
    prominence measured to the next lower point, so that ripple on the flank of a
    dip is not a dip. No smoothing and no interpolation."""
    dips = [i for i in range(1, len(f) - 1)
            if s_db[i] < s_db[i - 1] and s_db[i] <= s_db[i + 1] and s_db[i] <= REAL_DIP_DB
            and min(_rise(s_db[i:]), _rise(s_db[i::-1])) >= PROMINENCE_DB]
    return float(f[min(dips, key=lambda i: abs(f[i] - F0_HZ))]) if dips else None


def bandwidth_hz(f: np.ndarray, s_db: np.ndarray, f_dip: float | None) -> float | None:
    """Width of the span at or below -10 dB around the dip; ``None`` if there is none.
    The gate's own figure is for the span in the band, so it has none for board C."""
    if f_dip is None:
        return None
    k = int(np.argmin(np.abs(f - f_dip)))
    if s_db[k] > BAR_DB:
        return None
    edges = []
    for step in (-1, 1):
        i = k
        while 0 <= i + step < len(f) and s_db[i + step] <= BAR_DB:
            i += step
        j = i + step
        edges.append(f[i] if not 0 <= j < len(f) else
                     f[i] + (BAR_DB - s_db[i]) / (s_db[j] - s_db[i]) * (f[j] - f[i]))
    return float(edges[1] - edges[0])


def read_sweep(f: np.ndarray, g: np.ndarray) -> dict:
    s_db = 20 * np.log10(np.maximum(np.abs(g), 1e-12))
    f_res = resonance(f, s_db)
    band = (f >= BAND_HZ[0]) & (f <= BAND_HZ[1])
    return {"f_res_hz": f_res, "worst_db": float(np.max(s_db[band])),
            "bw_hz": bandwidth_hz(f, s_db, f_res), "max_db": float(np.max(s_db))}


# --- the campaign -------------------------------------------------------------

def load(data: Path) -> tuple[dict, dict, list[str]]:
    """``(sweeps by file stem, units by serial, problems)``."""
    problems, sweeps, seen = [], {}, {}
    for path in sorted(p for p in data.iterdir() if p.is_file()):
        if path.name == "units.csv" or path.name.startswith("."):
            continue
        if not NAME.fullmatch(path.name):
            problems.append(f"{path.name}: not a file name of the protocol")
            continue
        try:
            sweeps[path.stem] = read_s1p(path)
        except BadFileError as exc:
            problems.append(f"{path.name}: {exc}")
            continue
        digest = hashlib.sha256(sweeps[path.stem][1].tobytes()).hexdigest()
        if digest in seen:
            problems.append(f"{path.name}: the same data as {seen[digest]}")
        seen[digest] = path.name

    units: dict[str, dict] = {}
    table = data / "units.csv"
    if not table.is_file():
        return sweeps, units, [*problems, "units.csv: missing"]
    with table.open(newline="") as handle:
        for row in csv.DictReader(handle):
            try:
                name = row["unit"].strip()
                ok = {"yes": True, "no": False}[row["visual_ok"].strip().lower()]
                dc = float(row["dc_ohm"])
                note = (row.get("note") or "").strip()
            except (KeyError, ValueError, AttributeError):
                problems.append(f"units.csv: row not understood: {row}")
                continue
            if not re.fullmatch(r"[ABC]-\d\d", name) or name in units:
                problems.append(f"units.csv: bad or repeated unit {name!r}")
                continue
            units[name] = {"valid": ok and dc <= MAX_DC_OHM, "visual_ok": ok, "dc_ohm": dc,
                           "note": note}
    return sweeps, units, problems


def session_box(sweeps: dict, n: int, parasitics: float) -> tuple[np.ndarray | None, dict]:
    """The session's error box and its end-of-session check."""
    out: dict = {"valid": False, "check": {}, "why": ""}
    names = [f"S{n}_CAL-{k}" for k in ("OPEN", "SHORT", "LOAD")]
    names += [f"S{n}_CHK-{k}" for k in CHECK_MAX]
    missing = [k for k in names if k not in sweeps]
    if missing:
        out["why"] = "missing or unreadable: " + ", ".join(missing)
        return None, out
    f = sweeps[names[0]][0]
    if any(not np.array_equal(sweeps[k][0], f) for k in names):
        out["why"] = "calibration files on different frequency grids"
        return None, out
    actual = standards(f, parasitics)
    try:
        box = error_box({k: sweeps[f"S{n}_CAL-{k}"][1] for k in actual}, actual)
    except np.linalg.LinAlgError:
        out["why"] = "calibration standards are not distinct"
        return None, out
    for k, limit in CHECK_MAX.items():
        off = float(np.max(np.abs(at_cal_plane(box, sweeps[f"S{n}_CHK-{k}"][1]) - actual[k])))
        out["check"][k] = off
        if not off <= limit:
            out["why"] += f"{k} check off by {off:.3f} (limit {limit}); "
    out["valid"] = not out["why"]
    return box, out


def median(values: list[float | None]) -> float:
    """Median with ``None`` (no dip) as plus infinity: a miss, never dropped."""
    return float(np.median([math.inf if v is None else v for v in values]))


def evaluate(sweeps: dict, units: dict, predictions: dict, parasitics: float = 1.0) -> dict:
    problems, rows = [], []
    numbers = sorted({int(NAME.fullmatch(f"{k}.s1p")[1]) for k in sweeps})
    boxes, sessions = {}, {}
    for n in numbers:
        boxes[n], sessions[n] = session_box(sweeps, n, parasitics)
    primary_u = {d: [u for u in sorted(units) if u[0] == d and units[u]["valid"]][:PRIMARY_UNITS]
                 for d in DESIGNS}
    # A session counts as a whole: every primary unit once, between calibration and check.
    for n in numbers:
        absent = [f"S{n}_{u}.s1p" for us in primary_u.values() for u in us if f"S{n}_{u}" not in sweeps]
        if absent:
            sessions[n]["valid"] = False
            sessions[n]["why"] += "missing or unreadable: " + ", ".join(absent)
    primary_s = [n for n in numbers if sessions[n]["valid"]][:PRIMARY_SESSIONS]
    if len(primary_s) < PRIMARY_SESSIONS:
        problems.append(f"{len(primary_s)} valid sessions, {PRIMARY_SESSIONS} needed")
    problems += [f"design {d}: {len(us)} valid units, {PRIMARY_UNITS} needed"
                 for d, us in primary_u.items() if len(us) < PRIMARY_UNITS]

    for stem, (f, s) in sweeps.items():
        m = NAME.fullmatch(f"{stem}.s1p")
        if not m[4]:
            continue
        n, unit = int(m[1]), f"{m[4]}-{m[5]}"
        row = {"file": f"{stem}.s1p", "session": n, "unit": unit, "tag": (m[6] or "").strip("_")}
        rows.append(row)
        if unit not in units:
            problems.append(f"{stem}.s1p: {unit} is not in units.csv")
        row["primary"] = not row["tag"] and n in primary_s and unit in primary_u[m[4]]
        if boxes[n] is None:
            continue
        if not np.array_equal(f, sweeps[f"S{n}_CAL-OPEN"][0]):
            problems.append(f"{stem}.s1p: not on its calibration's frequency grid")
            continue
        row.update(read_sweep(f, at_port_plane(f, at_cal_plane(boxes[n], s))))

    by_unit = []
    for d, serials in primary_u.items():
        p = predictions["designs"][DESIGNS[d]]
        for unit in serials:
            got = [r for r in rows if r["unit"] == unit and r["primary"] and "worst_db" in r]
            have = {r["session"] for r in got}
            problems += [f"S{n}_{unit}.s1p: missing or unusable" for n in primary_s if n not in have]
            if not got:
                continue
            f_res = median([r["f_res_hz"] for r in got])
            by_unit.append({
                "unit": unit, "design": d, "connections": len(got), "f_res_hz": f_res,
                "error_pct": 100 * (f_res - p["resonance_hz"]) / p["resonance_hz"],
                "worst_db": median([r["worst_db"] for r in got]),
                "bw_hz": float(np.median([r["bw_hz"] or 0.0 for r in got])),
                "spread_pct": 100 * (max(r["f_res_hz"] or math.inf for r in got)
                                     - min(r["f_res_hz"] or math.inf for r in got))
                / p["resonance_hz"] if all(r["f_res_hz"] for r in got) else math.inf})

    designs = {}
    for d, board in DESIGNS.items():
        us = [u for u in by_unit if u["design"] == d]
        if not us:
            continue
        worst = median([u["worst_db"] for u in us])
        passes = [u["worst_db"] <= BAR_DB for u in us]
        predicted = predictions["designs"][board]["passed"]
        designs[d] = {"worst_db": worst, "measured_pass": worst <= BAR_DB, "predicted_pass": predicted,
                      "right": (worst <= BAR_DB) == predicted, "split": len(set(passes)) > 1,
                      "bw_hz": float(np.median([u["bw_hz"] for u in us])),
                      "median_error_pct": median([abs(u["error_pct"]) for u in us])}
    error = median([abs(u["error_pct"]) for u in by_unit]) if by_unit else math.inf
    c1 = error <= MAX_MEDIAN_ERROR_PCT
    c2 = len(designs) == len(DESIGNS) and all(v["right"] for v in designs.values())
    return {"problems": problems, "sessions": sessions, "primary_sessions": primary_s,
            "rows": rows, "units": by_unit, "designs": designs, "median_error_pct": error,
            "resonance_ok": c1, "verdicts_ok": c2,
            "outcome": "INCOMPLETE" if problems else "SUPPORTED" if c1 and c2 else "NOT SUPPORTED"}


# --- the report ---------------------------------------------------------------

def _num(v, fmt: str, scale: float = 1.0, none: str = "none") -> str:
    return none if v is None or not math.isfinite(v) else format(v / scale, fmt)


def _table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(map(str, r)) + " |" for r in rows), ""]


def _verdict(passed: bool) -> str:
    return "pass" if passed else "fail"


def report(root: Path, r: dict, units: dict, predictions: dict, secondary: dict,
           aside: list[str]) -> str:
    p = {d: predictions["designs"][b] for d, b in DESIGNS.items()}
    out = ["# Hardware validation of the openEMS antenna gate: results", "",
           f"**{r['outcome']}**", "",
           "Written by `analyze.py` under `PREREGISTRATION.md`. One-port S11 only: nothing here",
           "says anything about efficiency, gain or radiation pattern.", "",
           f"`frozen.json` SHA-256: `{sha256(root / 'frozen.json')}`", "",
           "## Criteria", ""]
    if r["problems"]:
        out += ["The data set is incomplete, so there is no verdict; the two rows below are for the",
                "data in hand only.", ""]
    out += _table(["criterion", "measured", "limit", "met"], [
        ["median absolute resonance error, all primary units",
         _num(r["median_error_pct"], ".2f", none="no dip") + " %", f"{MAX_MEDIAN_ERROR_PCT:g} %",
         "yes" if r["resonance_ok"] else "no"],
        ["gate verdict right on all three designs",
         f"{sum(v['right'] for v in r['designs'].values())} of 3", "3 of 3",
         "yes" if r["verdicts_ok"] else "no"]])
    out += ["## Designs", ""]
    out += _table(["design", "gate resonance GHz", "gate worst in-band dB", "gate", "measured worst dB",
                   "measured", "gate right", "units split", "median abs. error %",
                   "gate -10 dB bandwidth MHz", "measured MHz"], [
        [d, f"{p[d]['resonance_hz'] / 1e9:.4f}", f"{p[d]['in_band_max_db']:.2f}",
         _verdict(v["predicted_pass"]), f"{v['worst_db']:.2f}", _verdict(v["measured_pass"]),
         "yes" if v["right"] else "**no**", "**yes**" if v["split"] else "no",
         _num(v["median_error_pct"], ".2f", none="no dip"),
         f"{p[d]['bandwidth_hz'] / 1e6:.0f}", f"{v['bw_hz'] / 1e6:.0f}"]
        for d, v in r["designs"].items()])
    out += ["## Units", "", "Medians over the primary sessions. `spread` is the largest minus the",
            "smallest resonance over the re-connections.", ""]
    out += _table(["unit", "connections", "resonance GHz", "error %", "worst in-band dB", "verdict",
                   "-10 dB bandwidth MHz", "spread %"], [
        [u["unit"], u["connections"], _num(u["f_res_hz"], ".4f", 1e9, "no dip"),
         _num(u["error_pct"], "+.2f", none="no dip"), f"{u['worst_db']:.2f}",
         _verdict(u["worst_db"] <= BAR_DB), f"{u['bw_hz'] / 1e6:.0f}",
         _num(u["spread_pct"], ".2f", none="no dip") + (" (unstable)" if u["spread_pct"] > 1 else "")]
        for u in r["units"]])
    out += ["## Problems", "", *([f"- {x}" for x in r["problems"]] or ["None."]), ""]
    out += ["## Unit inspection", ""]
    out += _table(["unit", "looks right", "feed to ground ohm", "used", "note"], [
        [k, "yes" if v["visual_ok"] else "no", f"{v['dc_ohm']:g}", "yes" if v["valid"] else "**no**",
         v["note"].replace("|", "/")] for k, v in sorted(units.items())])
    out += ["## Sessions", ""]
    out += _table(["session", "load check", "open check", "valid", "primary", "why not"], [
        [f"S{n}", _num(s["check"].get("LOAD"), ".3f"), _num(s["check"].get("OPEN"), ".3f"),
         "yes" if s["valid"] else "**no**", "yes" if n in r["primary_sessions"] else "no", s["why"]]
        for n, s in r["sessions"].items()])
    out += ["## Every connection", "",
            "Includes rejected connections, touch tests, spares and invalid sessions.", ""]
    out += _table(["file", "primary", "resonance GHz", "worst in-band dB", "-10 dB bandwidth MHz",
                   "largest S11 dB"], [
        [x["file"], "yes" if x["primary"] else "no",
         _num(x.get("f_res_hz"), ".4f", 1e9, "no dip" if "worst_db" in x else "not usable"),
         _num(x.get("worst_db"), ".2f"), _num(x.get("bw_hz"), ".0f", 1e6), _num(x.get("max_db"), "+.2f")]
        for x in r["rows"]])
    if aside:
        out += ["## Files set aside, not read", "", *(f"- {x}" for x in aside), ""]
    out += ["## Secondary, no part of the verdict", "",
            "The same data with one input changed. None of these was fitted to the measurement.", ""]
    out += _table(["what changed", "median abs. error %", "verdicts right", "would read"], [
        [k, _num(v["median_error_pct"], ".2f", none="no dip"),
         f"{sum(x['right'] for x in v['designs'].values())} of 3", v["outcome"]]
        for k, v in secondary.items()])
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("data", type=Path, nargs="?")
    ap.add_argument("--check", action="store_true", help="only check the frozen files")
    ap.add_argument("--root", type=Path, default=HERE, help=argparse.SUPPRESS)      # tests
    a = ap.parse_args(argv)
    if not a.check and (a.data is None or not a.data.is_dir()):
        ap.error("give the measurements folder, or --check")
    changed = frozen_mismatches(a.root)
    if changed:
        print("REFUSED: frozen files differ from frozen.json", *changed, sep="\n  ", file=sys.stderr)
        return 3
    if a.check:
        print("ok: every frozen file matches; frozen.json", sha256(a.root / "frozen.json"))
        return 0
    predictions = json.loads((a.root / "predictions.json").read_text())
    sweeps, units, problems = load(a.data)
    result = evaluate(sweeps, units, predictions)
    result["problems"] = problems + result["problems"]
    if problems:
        result["outcome"] = "INCOMPLETE"
    ordered = {"designs": {k: {**v, **v["as_ordered"]} for k, v in predictions["designs"].items()}}
    secondary = {"prediction for the laminate as the fab states it": evaluate(sweeps, units, ordered),
                 "standards with half the parasitics": evaluate(sweeps, units, predictions, 0.5),
                 "standards with 1.5 times the parasitics": evaluate(sweeps, units, predictions, 1.5)}
    aside = sorted(x.name for x in (a.data / "set_aside").glob("*"))
    text = report(a.root, result, units, predictions, secondary, aside)
    (a.root / "RESULTS.md").write_text(text)
    print(result["outcome"], *result["problems"], sep="\n  ")
    return {"SUPPORTED": 0, "NOT SUPPORTED": 1, "INCOMPLETE": 2}[result["outcome"]]


if __name__ == "__main__":
    sys.exit(main())
