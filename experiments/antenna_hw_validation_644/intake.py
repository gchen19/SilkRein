#!/usr/bin/env python3
"""Get the sweeps of #644 off the VNA without mix-ups, and prove the bench first.

    python intake.py rehearse FOLDER                 # before ordering: is the bench good enough?
    python intake.py session 1 --inbox EXPORTS       # walks through session 1, one connection at a time
    python intake.py status                          # what each session still lacks

`session` says what to connect, has the operator type the serial that is printed on the board, takes the one new
file from the inbox, checks it, and files it under the protocol's name with a log row. It never shows a resonance, a
pass or a prediction: whoever measures must not learn how the boards are doing. Rules: TEST_PROCEDURE.md.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np
from analyze import BAND_HZ, HERE, BadFileError, load, read_s1p, resonance, session_box

ORDER = {1: "A-02 C-03 A-03 C-01 B-02 A-01 B-01 B-03 C-02", 2: "C-01 C-02 A-02 B-03 C-03 B-02 A-03 A-01 B-01",
         3: "C-01 A-01 B-01 C-02 C-03 B-02 A-02 A-03 B-03"}       # PROTOCOL.md
SOCKET = {"OPEN": "J1", "SHORT": "J2", "LOAD": "J3", "THRU": "J4"}
MAX_SHIFT_PCT, MAX_CHANGE, NOISY = 0.5, 0.05, 0.02
MAX_PAUSE_MIN = 30                  # a longer gap is an interrupted session (PROTOCOL.md)
REPEATS = ("R1", "R2", "R3")
TESTS = {"HOLD": "hand on the cable behind the sleeves", "MOVE": "whole fixture moved 0.5 m and turned 90 degrees",
         "PERSON": "a person 1 m away instead of 3 m", "RADIO": "Wi-Fi and phones on instead of off",
         "END": "one hour later, nothing changed"}
ASK = {"date": "Date (YYYY-MM-DD)", "vna": "VNA model", "firmware": "VNA firmware", "cal_kit": "Calibration kit",
       "pigtail": "Pigtail number (a new one each session)", "warm_up_min": "Minutes since the VNA was switched on",
       "temp_c": "Temperature, C", "humidity_pct": "Humidity, %", "place": "Place (e.g. 'bench 1', no address)",
       "within_1m": "Everything within 1 m of the board", "radios_off": "Wi-Fi, phones and Bluetooth off or away? (yes/no)",
       "fixture_marks": "Board, sleeves and cable on their marks? (yes/no)"}


# --- the rehearsal, on a bought antenna --------------------------------------------------------

def rehearse(folder: Path) -> int:
    """Compare every condition with the middle one of three recalibrated repeats."""
    names = [*REPEATS, *TESTS]
    missing = [n for n in names if not (folder / f"{n}.s1p").is_file()]
    if missing:
        print("missing:", ", ".join(f"{n}.s1p" for n in missing))
        return 2
    got = {}
    for n in names:
        try:
            f, s = read_s1p(folder / f"{n}.s1p")
        except BadFileError as exc:
            print(f"{n}.s1p: {exc}")
            return 2
        got[n] = (f, np.abs(s), resonance(f, 20 * np.log10(np.maximum(np.abs(s), 1e-12))))
    digests = [hashlib.sha256(v[1].tobytes()).hexdigest() for v in got.values()]
    if len(set(digests)) < len(digests):
        print("two files hold the same sweep")
        return 2
    if any(v[2] is None for v in got.values()) or any(not np.array_equal(v[0], got["R1"][0]) for v in got.values()):
        print("a sweep has no clear dip, or the files are on different frequency grids")
        return 2
    ref = sorted(REPEATS, key=lambda n: got[n][2])[1]
    f, base, dip = got[ref]
    band = (f >= BAND_HZ[0]) & (f <= BAND_HZ[1])
    ready = True
    print(f"dip {dip / 1e9:.4f} GHz (compare it with the antenna's data sheet)\n{'file':8}{'shift %':>9}{'|S11| change':>14}")
    for n in names:
        shift, change = 100 * (got[n][2] - dip) / dip, float(np.max(np.abs(got[n][1] - base)[band]))
        ok = abs(shift) <= MAX_SHIFT_PCT and change <= MAX_CHANGE
        ready &= ok
        print(f"{n:8}{shift:9.2f}{change:14.3f}  {'ok' if ok else 'TOO MUCH: ' + TESTS.get(n, 'repeat with a new calibration')}")
    print("READY" if ready else "NOT READY: fix the bench and rehearse again; do not order boards")
    return 0 if ready else 1


# --- a session ---------------------------------------------------------------------------------

def steps(n: int, swaps: dict[str, str]) -> list[tuple[str, str, str]]:
    """``(file stem, what to connect, what the operator must type)`` in the protocol's order."""
    order = ORDER.get(n) or ORDER[(n - 1) % 3 + 1]
    cal = [(f"S{n}_CAL-{k}", f"CAL-01, socket {SOCKET[k]}", f"CAL-01 {SOCKET[k]}") for k in SOCKET]
    units = []
    for u in order.split():
        real = swaps.get(u, u)
        units.append((f"S{n}_{real}", f"board {real}", real))
        if n == 1 and u == "A-01":
            units.append((f"S1_{real}_touch", f"board {real} still connected, hand on the cable behind the sleeves", f"{real} touch"))
    return cal + units + [(f"S{n}_CHK-{k}", f"CAL-01, socket {SOCKET[k]}", f"CAL-01 {SOCKET[k]}") for k in ("OPEN", "LOAD")]


def primary_swaps(table: Path) -> dict[str, str]:
    """``{planned serial: spare}`` where a board failed inspection, by the analysis's own reading of units.csv."""
    if not table.is_file():
        raise SystemExit(f"fill in {table} first (PROTOCOL.md, 'Before any RF')")
    _, units, problems = load(table.parent)
    bad = [p for p in problems if p.startswith("units.csv")]
    if bad:
        raise SystemExit("correct units.csv first:\n  " + "\n  ".join(bad))
    out = {}
    for d in "ABC":
        mine = [u for u in sorted(units) if u[0] == d and units[u]["valid"]][:3]
        plan = [f"{d}-0{i}" for i in (1, 2, 3)]
        if len(mine) < 3:
            raise SystemExit(f"design {d}: only {len(mine)} good boards")
        out |= dict(zip([p for p in plan if p not in mine], [u for u in mine if u not in plan], strict=True))
    return out


def problem(path: Path, stem: str, data: Path) -> tuple[str, str]:
    """``(why the file is refused, a warning)``. Says nothing about how the antenna performs."""
    try:
        f, s = read_s1p(path)
    except BadFileError as exc:
        return str(exc), ""
    n = stem.split("_")[0]
    for old in data.glob("S*.s1p"):
        g, t = read_s1p(old)
        if old.name.startswith(f"{n}_") and not np.array_equal(f, g):
            return f"not the frequency points of {old.name}: were the settings changed?", ""
        if s.shape == t.shape and np.convolve(s == t, np.ones(40), "valid").max() > 39.5:
            return f"all or part of this is still the sweep of {old.name}: wait for a full new sweep", ""
    size = float(np.median(np.abs(s)))
    if stem.endswith("-LOAD") and size > 0.5:
        return "this does not look like the LOAD socket", ""
    if stem.endswith(("-OPEN", "-SHORT")):
        if size < 0.7:
            return "this does not look like an OPEN or SHORT socket", ""
        other = data / f"{n}_CAL-{'SHORT' if stem.endswith('OPEN') else 'OPEN'}.s1p"
        if other.is_file() and float(np.median(np.abs(s - read_s1p(other)[1]))) < 1.0:
            if "_CHK-" in stem:
                return "OPEN looks like the SHORT of the calibration. If this is socket J1, those two were swapped: type quit and start the next session", ""
            return "OPEN and SHORT look alike: wrong socket?", ""
    rough = np.abs(s[1:-1] - (s[:-2] + s[2:]) / 2)
    spike = float(rough.max()) > max(NOISY, 6 * float(np.median(rough)))
    return "", "the trace has a spike: a radio nearby, or a loose joint?" if spike else ""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def refuse_a_late_return(data: Path, n: int) -> None:
    """The calibration only holds while nothing has moved, so an old session is not resumed."""
    start, log = data / "log" / f"S{n}.json", data / "log" / f"S{n}.csv"
    if not start.is_file():
        return
    rows = list(csv.DictReader(log.open(newline=""))) if log.is_file() else []
    last = rows[-1]["time"] if rows else json.loads(start.read_text())["started"]
    if time.time() - time.mktime(time.strptime(last, "%Y-%m-%dT%H:%M:%S")) > 60 * MAX_PAUSE_MIN:
        raise SystemExit(f"session {n} was interrupted: keep its files and start the next number with a new pigtail")


def held(data: Path, n: int) -> str:
    """Whether the calibration still held at the end. Uses the standards only, no antenna."""
    ok = session_box(load(data)[0], n, 1.0)[1]["valid"]
    return "its end check held" if ok else "its end check FAILED: measure one more session, next number, new pigtail"


def ask(text: str) -> str:
    answer = input(f"{text}: ").strip()
    if answer.lower() == "quit":
        raise SystemExit("stopped; run the same command to go on")
    return answer


def conditions(path: Path, n: int) -> None:
    """Ask once per session for what the sweeps cannot tell."""
    if path.is_file():
        return
    c = {}
    for k, question in ASK.items():
        while not c.get(k):
            c[k] = ask(question)
    used = [json.loads(p.read_text())["pigtail"] for p in path.parent.glob("S*.json")]
    warm = c["warm_up_min"].isdecimal() and int(c["warm_up_min"]) >= 30
    bad = [w for w, wrong in (("the VNA needs 30 minutes (type a whole number)", not warm), ("this pigtail was used before", c["pigtail"] in used),
                              ("radios must be off", c["radios_off"].lower() != "yes"),
                              ("the fixture must be on its marks", c["fixture_marks"].lower() != "yes")) if wrong]
    if bad:
        raise SystemExit(f"session {n} not started: " + "; ".join(bad))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(c | {"started": now()}, indent=1) + "\n")


def listing(inbox: Path) -> dict[Path, int]:
    """Exports with their times, so that one saved over an older name still counts as new."""
    return {p: p.stat().st_mtime_ns for p in inbox.glob("*") if p.suffix.lower() == ".s1p"}


def new_file(inbox: Path, before: dict[Path, int]) -> Path | None:
    found = [p for p, when in listing(inbox).items() if before.get(p) != when]
    if len(found) != 1:
        print(f"  expected 1 new .s1p file in the inbox, found {len(found)}. Nothing was filed.")
        return None
    return found[0]


def file_one(stem: str, what: str, typed: str, inbox: Path, data: Path, log: Path) -> None:
    """One connection: name it twice, sweep once, file it."""
    print(f"\n{stem}: connect {what}")
    while ask(f"  type what you connected, as printed ({typed})").upper() != typed.upper():
        print("  that is not the board for this step. Nothing was filed.")
    while True:
        before = listing(inbox)
        note = ask("  wait for a steady trace, export it, press Enter (for a visibly bad joint: r, a space, the reason)")
        is_reject = re.match(r"r(?![a-z])", note, re.IGNORECASE) is not None
        if note and not is_reject and ask("  file this sweep as the result, with that note? (yes/no)").lower() != "yes":
            print("  not filed; export again")
            continue
        path = new_file(inbox, before)
        if path is None:
            continue
        why, warning = problem(path, stem, data)
        if why:
            print(f"  refused: {why}")
            continue
        if warning:
            print(f"  warning: {warning}")
        rejected = is_reject and "_" not in stem.partition("_")[2]
        if rejected and (data / f"{stem}_reject1.s1p").exists():
            print("  one reconnection is allowed; this sweep is filed as the result")
            rejected = False
        name = f"{stem}_reject1.s1p" if rejected else f"{stem}.s1p"
        shutil.copy2(path, data / name)
        with log.open("a", newline="") as fh:
            csv.writer(fh).writerow([now(), name, path.name,
                                     hashlib.sha256(path.read_bytes()).hexdigest(), typed, note, warning])
        print(f"  filed as {name}")
        if not rejected:
            return
        print("  reconnect once, then export again")


def session(n: int, inbox: Path, data: Path) -> int:
    swaps = primary_swaps(data / "units.csv")
    for bad, spare in swaps.items():
        print(f"{spare} takes the place of {bad}, which failed inspection")
    todo = steps(n, swaps)
    if all((data / f"{s}.s1p").is_file() for s, *_ in todo):
        print(f"session {n} is already complete; {held(data, n)}")
        return 0
    refuse_a_late_return(data, n)
    conditions(data / "log" / f"S{n}.json", n)
    log = data / "log" / f"S{n}.csv"
    if not log.is_file():
        log.write_text("time,file,exported_as,sha256,typed,note,warning\n")
    for i, (stem, what, typed) in enumerate(todo, 1):
        if not (data / f"{stem}.s1p").is_file():
            print(f"\nstep {i} of {len(todo)}", end="")
            file_one(stem, what, typed, inbox, data, log)
    print(f"\nsession {n} is complete; {held(data, n)}. Copy {data} to a second place now.")
    return 0


def status(data: Path) -> int:
    for n in sorted({1, 2, 3} | {int(p.stem[1:]) for p in (data / "log").glob("S*.csv")}):
        todo = steps(n, primary_swaps(data / "units.csv"))
        lack = [s for s, *_ in todo if not (data / f"{s}.s1p").is_file()]
        print(f"session {n}: {len(todo) - len(lack)} of {len(todo)} filed" + (f"; next {lack[0]}" if lack else f"; {held(data, n)}"))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=HERE / "measurements")
    sub = ap.add_subparsers(dest="do", required=True)
    sub.add_parser("rehearse").add_argument("folder", type=Path)
    s = sub.add_parser("session")
    s.add_argument("number", type=int)
    s.add_argument("--inbox", type=Path, required=True, help="the folder the VNA software exports to")
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.do == "rehearse":
        return rehearse(a.folder)
    if a.do == "status":
        return status(a.data)
    if not a.inbox.is_dir():
        raise SystemExit(f"no such folder: {a.inbox}")
    return session(a.number, a.inbox, a.data)


if __name__ == "__main__":
    sys.exit(main())
