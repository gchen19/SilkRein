"""#596 — ``spice_compare_candidates``: one bench, N parts, one row each."""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path, PurePath

from silkrein.analysis import simulation
from silkrein.analysis.spice_deck_edit import new_run_dir
from silkrein.analysis.spice_deck_guard import SpiceDeckRefused

from . import curves, linear, opamp, overlay, ranking, rows, switchers, vendor
from . import figures as fig
from .benches import CONVERTERS, MOST_POINTS, Bench, Times, mode_of, plan, read_bench
from .decks import deck, nets_of, probes_of
from .request import Param, Values, check_keys, read_values, refuse, text

#: One colour each in the overlay plot, and a result that can be read.
MOST_CANDIDATES = 8
#: Bytes the result may take as the server sends it.
RESULT_BYTES = 95_000
_KEYS = ("name", "mpn", "parameters", "mode", "source", "model")
_LIMITS = {
    "opamp": tuple(p for p in opamp.PARAMS if p.key in opamp.LIMITS),
    "converter": (),
}
#: What a converter is allowed to be asked. Checked against the bench before a run.
RATINGS = (Param("vin_min_v", limit=True), Param("vin_max_v", limit=True),
           Param("load_max_a", limit=True))


@dataclass
class Candidate:
    name: str
    mpn: str
    values: Values                  # a vendor part: its limits only
    ratings: Values
    mode: str | None
    model: dict | None
    notes: list[str]
    library: dict | None = None     # which file of the vendor's ran: its origin and SHA-256
    ruled_out_by: tuple[str, ...] = ()      # numbers that the bench assumes

    @property
    def numbers(self) -> Values | None:
        """The behavioural model's numbers; ``None`` for a model file."""
        return None if self.model else self.values


def _split_ratings(raw: dict) -> tuple[dict, dict]:
    keys = {p.key for p in RATINGS}
    return ({k: v for k, v in raw.items() if k not in keys},
            {k: v for k, v in raw.items() if k in keys})


def _vendor_values(bench: Bench, raw: dict, where: str, source: str | None) -> Values:
    """A vendor part takes limits only: a number for a model that does not run would do
    nothing."""
    kind = "opamp" if bench.kind == opamp.OPAMP else "converter"
    allowed = tuple(replace(p, default=None, why="", decides=(), limit=True)
                    for p in _LIMITS[kind])
    extra = sorted(set(raw) - {p.key for p in allowed})
    if extra:
        refuse(f"{where}: {', '.join(extra)} belong to the behavioural model; a candidate with "
               "a vendor model takes limits only: "
               + ", ".join([p.key for p in allowed] or [p.key for p in RATINGS]))
    out = read_values(raw, allowed, where, source=source)
    out.values.setdefault("supply_current_a", 0.0)
    return out


def _behavioural(bench: Bench, raw: dict, where: str, source: str | None,
                 notes: list[str]) -> Values:
    b = bench.numbers()
    if bench.kind == opamp.OPAMP:
        params, module = opamp.PARAMS, opamp
    elif bench.kind == linear.LDO:
        params, module = linear.PARAMS, linear
    else:
        check_keys(raw, [*(p.key for p in switchers.PARAMS), switchers.ON_TIME.key], where)
        raw, note = switchers.from_on_time(raw, b, where)
        if note:
            notes.append(note)
        params, module = switchers.PARAMS, switchers
    out = read_values(raw, params, where, context=b, source=source)
    module.check(out, b)
    out.not_checked += [k for k in module.UNCHECKED if k in out.assumed]
    if not bench.startup:
        out.assumed.pop("soft_start_s", None)
    return out


def _read_mode(bench: Bench, raw: dict, values: Values, where: str) -> str | None:
    if bench.kind not in (switchers.BUCK, switchers.BOOST):
        if raw.get("mode") is not None:
            refuse(f"{where}: a {bench.kind} has no mode")
        return None
    mode = mode_of(raw.get("mode"), where) or bench.mode
    if raw.get("model") is not None:
        if raw.get("mode") is not None:
            refuse(f"{where}: a vendor model has the mode its pins and its maker give it")
        return None
    if mode is None:
        mode = "pulse_skipping"
        values.assumed["mode"] = {"value": mode, "unit": "", "why": "most small converters "
                                  "skip pulses at light load", "decides": list(switchers.OF_MODE)}
    switchers.for_mode(values, mode)
    return mode


def read_candidate(bench: Bench, raw: dict, n: int) -> Candidate:
    check_keys(raw, _KEYS, f"candidate {n + 1}")
    name = text(raw.get("name") or raw.get("mpn"), "name (or mpn)", f"candidate {n + 1}")
    mpn = text(raw.get("mpn") or name, "mpn", name)
    source = raw.get("source")
    if source is not None:
        source = text(source, "source", name, longest=200)
    given = raw.get("parameters") or {}
    if not isinstance(given, dict):
        refuse(f"{name}: parameters must be a dict")
    notes: list[str] = []
    ratings_raw: dict = {}
    if bench.kind in CONVERTERS:
        given, ratings_raw = _split_ratings(given)
    ratings = read_values(ratings_raw, RATINGS if bench.kind in CONVERTERS else (), name,
                          source=source)
    model = None
    if raw.get("model") is not None:
        model = vendor.read_model(raw["model"], nets_of(bench), name)
        values = _vendor_values(bench, given, name, source)
    else:
        values = _behavioural(bench, given, name, source, notes)
    mode = _read_mode(bench, raw, values, name)
    has = rows.metric_units(bench)
    for a in values.assumed.values():
        a["decides"] = [k for k in a["decides"] if k in has]
    unsourced = sorted(k for v in (values, ratings) for k in v.given if k not in v.sources)
    if unsourced:
        notes.append(f"{name}: no source is given for {', '.join(unsourced)}")
    return Candidate(name, mpn, values, ratings, mode, model, notes)


def _outside_ratings(bench: Bench, c: Candidate) -> list[str]:
    if bench.kind == opamp.OPAMP:
        return opamp.supply_violations(c.values, bench.numbers())
    v, r = bench.values, c.ratings
    out = linear.violations(c.numbers, bench.numbers()) \
        if bench.kind == linear.LDO and c.numbers else []
    if r["vin_min_v"] is not None and v["vin_v"] < r["vin_min_v"]:
        out.append(f"input of {v['vin_v']:g} V is below the minimum of {r['vin_min_v']:g} V")
    if r["vin_max_v"] is not None and v["vin_v"] > r["vin_max_v"]:
        out.append(f"input of {v['vin_v']:g} V is above the maximum of {r['vin_max_v']:g} V")
    if r["load_max_a"] is not None and v["load_high_a"] > r["load_max_a"]:
        out.append(f"load of {v['load_high_a']:g} A is above the rated {r['load_max_a']:g} A")
    return out


def _before_the_run(bench: Bench, c: Candidate, times: Times) -> None:
    """Raise :class:`rows.Failed` for a part that a run can say nothing about."""
    outside = _outside_ratings(bench, c)
    if outside:
        raise rows.Failed("outside_limits", outside)
    if times.points > MOST_POINTS:
        why = (f"{times.end:.3g} s in steps of {times.max_step:.3g} s is more than "
               f"{MOST_POINTS:,} points; give shorter settle_s, high_s and recover_s")
        raise rows.Failed("too_long", [why])


def _folder(name: str) -> str:
    """A folder no other candidate has, whatever the order they come in."""
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_") or "part"
    return f"{safe[:40]}-{sha256(name.encode()).hexdigest()[:6]}"


def _simulate(bench: Bench, c: Candidate, times: Times, folder: Path, *,
              timeout_s: float, backend) -> dict:
    """The finished run, or :class:`rows.Failed`."""
    models = []
    if c.model:
        entry, why, c.library = vendor.admit(c.mpn, c.model)
        if entry is None:
            raise rows.Failed("model_failed", [why])
        models.append(entry)
    folder.mkdir(parents=True)
    source = folder / "bench.cir"
    source.write_text(deck(bench, times, c.numbers, c.mode, c.model), encoding="utf-8")
    try:
        result = simulation.simulate(
            source, {"kind": "tran", "step_s": times.max_step, "stop_s": times.end},
            probes=probes_of(bench), models=models, out_dir=folder, backend=backend,
            timeout_s=timeout_s)
    except subprocess.TimeoutExpired:
        why = (f"ngspice did not finish within {timeout_s:g} s; raise timeout_s, or give "
               "shorter settle_s, high_s and recover_s")
        raise rows.Failed("timeout", [why]) from None
    except (SpiceDeckRefused, ValueError, RuntimeError, OSError) as exc:
        raise rows.Failed("model_failed" if c.model else "simulation_failed",
                          [str(exc)[:600]]) from exc
    if not result["ok"]:
        early = any("stopped at" in e for e in result["errors"])
        loaded = bool(result.get("artifacts"))
        raise rows.Failed("stopped_early" if early else "simulation_failed" if loaded or
                          not c.model else "model_failed",
                          [e[:300] for e in result["errors"][:5]])
    return result


def _measure(bench: Bench, c: Candidate, times: Times, result: dict) -> tuple[dict, dict]:
    w = rows.waves_of(result, probes_of(bench), times)
    if bench.kind == opamp.OPAMP:
        outside = opamp.violations(c.values, bench.numbers(), w)
        if outside:
            raise rows.outside(bench, times, w, outside, c.values, c.numbers)
        return rows.opamp_metrics(bench, times, w, c.numbers), w
    nominal = c.numbers["switching_frequency_hz"] if c.numbers and bench.kind != linear.LDO \
        else None
    try:
        metrics = rows.converter_metrics(bench, times, w, nominal)
    except rows.Failed as exc:
        if c.numbers is None:
            raise rows.on_assumptions(exc, None, [], None) from exc
        model, b = linear if bench.kind == linear.LDO else switchers, bench.numbers()
        why = model.certain(c.numbers, b) if "low" in exc.sides else None
        some = [] if why else model.suspects(c.numbers, b, w, exc.sides)
        # what decided it is not called unchecked as well
        c.values.not_checked = [k for k in c.values.not_checked if k not in some]
        raise rows.on_assumptions(exc, why, some, c.numbers) from exc
    if c.numbers is not None:
        c.notes += [f"{c.name}: {n}" for n in (
            rows.pass_limit(c.numbers, bench, w, metrics) if bench.kind == linear.LDO
            else rows.current_limits(c.numbers, w, metrics))]
    return metrics, w


def _run(bench: Bench, c: Candidate, times: Times, folder: Path, *, timeout_s: float,
         backend) -> tuple[dict, dict | None]:
    """``(row, waves)``. A row without figures has no waves either."""
    row: dict = {"name": c.name, "mpn": c.mpn, "status": "ok", "reasons": [],
                 "fidelity": None, "mode": c.mode, "metrics": None}
    waves = None
    try:
        _before_the_run(bench, c, times)
        result = _simulate(bench, c, times, folder, timeout_s=timeout_s, backend=backend)
        metrics, waves = _measure(bench, c, times, result)
        row["metrics"], row["fidelity"] = rows.with_fidelity(
            metrics, (c.model["fidelity"] if c.model else c.numbers, bench.values))
    except rows.Failed as exc:
        row |= {"status": exc.status, "reasons": exc.reasons}
        c.ruled_out_by = exc.bench
        waves = None
    sources = {**c.values.sources, **c.ratings.sources}
    row["parameters"] = {k: {"value": v, **({"source": sources[k]} if k in sources else {})}
                         for k, v in sorted({**c.values.given, **c.ratings.given}.items())}
    if c.library:
        row["library"] = c.library
    row["assumed"] = c.values.listed()
    row["not_checked"] = sorted({*c.values.not_checked, *c.ratings.not_checked})
    row["times_s"] = {"step_up": times.step, "step_down": times.back, "end": times.end}
    files = {k: folder / v for k, v in (("folder", "."), ("deck", "sim.cir"),
                                        ("waveform", "out.dat"), ("log", "ngspice.log"))}
    row["files"] = {k: str(p) for k, p in files.items() if p.exists()}
    return row, waves


def _warnings(bench: Bench, cands: list[Candidate], out_rows: list[dict]) -> list[str]:
    notes = [n for c in cands for n in c.notes]
    notes += [f"{r['name']}: no figures ({r['status']}): {'; '.join(r['reasons'])}"
              for r in out_rows if r["status"] != "ok"]
    for r in out_rows:
        gone = [f"{k}: {m['reason']}" for k, m in (r["metrics"] or {}).items()
                if m["value"] is None and "does not switch" not in m["reason"]]
        if gone:
            hint = (". A longer settle_s, high_s or recover_s, or a higher load_low_a, gives "
                    "the periods" if any("are needed" in g for g in gone) else "")
            notes.append(f"{r['name']}: no value for " + "; ".join(gone) + hint)
        notes += [f"{r['name']}: {k}: {m['note']}" for k, m in (r["metrics"] or {}).items()
                  if k.startswith("ripple") and m.get("note")]
        if r["not_checked"]:
            notes.append(f"{r['name']}: not checked, because no limit was given: "
                         + ", ".join(r["not_checked"]))
    kinds = sorted({r["fidelity"] for r in out_rows if r["fidelity"]})
    if len(kinds) > 1:
        notes.append(f"the rows are of different fidelity ({', '.join(kinds)}); compare "
                     "figures within one fidelity only")
    return notes


def _level_v(bench: Bench) -> float:
    """The size of the voltages on the bench's output."""
    if bench.kind == opamp.OPAMP:
        return bench.values["vcc_v"] - bench.values["vee_v"]
    return bench.values["vout_v"]


def _with_curves(result: dict, waves: dict[str, dict | None]) -> dict:
    """The result with as much of each output waveform as fits."""
    most = 400
    while most >= 25:
        for row in result["rows"]:
            w = waves[row["name"]]
            if w is None:
                continue
            t, data, note = curves.shorten(w["time"], {"out": w["out"]}, most, axis="time")
            row["curve"] = {"time_s": curves.rounded(t, 9), "out_v": curves.rounded(data["out"]),
                            **note}
        if curves.json_size(result) <= RESULT_BYTES:
            return result
        most //= 2
    for row in result["rows"]:
        row.pop("curve", None)
    result["warnings"].append("the result has no curves: they did not fit; the full waveform "
                              "of each part is in its folder")
    return result


def ngspice_takes(path: PurePath) -> bool:
    """Can ngspice read a file name in this folder? A drive's colon and Windows' separators do
    not matter to it."""
    name = path.as_posix()
    if re.fullmatch(r"[A-Za-z]:", path.drive):
        name = name[2:]
    return re.search(r"[^A-Za-z0-9_./~+-]", name) is None


def _check_folder(out_dir) -> Path:
    root = Path(out_dir).expanduser().absolute()
    if not ngspice_takes(root):
        refuse(f"out_dir {str(root)!r} has a space or another character that ngspice cannot "
               "take in a file name; use letters, digits, _ - + and .")
    return root


def compare_candidates(bench: dict, candidates: list, *, out_dir: str | Path,
                       timeout_s: float = 60, backend=None) -> dict:
    """Put every candidate through one test bench and return a row of figures for each.

    A part whose model does not load, whose run does not finish or whose output never reaches
    regulation has a row that says so and no figures. A fault in the request itself raises
    ``ValueError`` before anything runs."""
    b = read_bench(bench)
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= MOST_CANDIDATES:
        refuse(f"candidates must be a list of 1 to {MOST_CANDIDATES} parts")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or \
            not 0 < timeout_s <= 3600:
        refuse("timeout_s must be a number of seconds up to 3600")
    cands = [read_candidate(b, raw, n) for n, raw in enumerate(candidates)]
    names = [c.name for c in cands]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        refuse(f"two candidates are called {', '.join(twice)}; give each its own name")
    root = _check_folder(out_dir)
    found = (backend or simulation.SpiceBackend()).available()
    if not found["available"]:
        return {"ok": False, "error": found["reason"]}
    times = plan(b, [c.numbers for c in cands])
    run_dir = new_run_dir(root, "spice_compare")
    done = [_run(b, c, t, run_dir / _folder(c.name), timeout_s=timeout_s, backend=backend)
            for c, t in zip(cands, times, strict=True)]
    for key in {k for c in cands for k in c.ruled_out_by}:
        # after the runs: the figures of the other parts do not hang on it
        b.values.assumed[key]["decides"] = list(rows.metric_units(b))
    out_rows = [row for row, _ in done]
    waves = {row["name"]: w for row, w in done}
    result = {
        "ok": any(r["status"] == "ok" for r in out_rows),
        "complete": all(r["status"] == "ok" and all(
            m["value"] is not None or "does not switch" in m["reason"]
            for m in r["metrics"].values()) for r in out_rows),
        "bench": b.describe(),
        "ngspice": found["version"],
        "rows": out_rows,
        "ranking": ranking.rank(out_rows, _level_v(b)),
        "fidelity": {k: v for k, v in rows.FIDELITY.items()
                     if any(m["fidelity"] == k for r in out_rows
                            for m in (r["metrics"] or {}).values())},
        "definitions": {k: v for k, v in fig.DEFINITIONS.items()
                        if any(u.startswith(k.removesuffix("_v").removesuffix("_hz"))
                               for u in rows.metric_units(b))},
        "warnings": _warnings(b, cands, out_rows),
        "files": {"folder": str(run_dir)},
    }
    page = run_dir / "overlay.html"
    page.write_text(overlay.page(b, out_rows, waves, result["ranking"]), encoding="utf-8")
    saved = run_dir / "comparison.json"
    result["files"] |= {"overlay": str(page), "comparison": str(saved)}
    result = _with_curves(result, waves)
    saved.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return result


__all__ = ["MOST_CANDIDATES", "RESULT_BYTES", "compare_candidates"]
