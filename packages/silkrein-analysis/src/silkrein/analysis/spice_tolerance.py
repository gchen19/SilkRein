"""SR-2587 — SPICE analysis over component tolerances: Monte Carlo + worst case.

``simulate`` / ``sweep_parameter`` answer "what does the nominal circuit do".
A design review asks the next question: *does it still meet its limit when
every R / L / C sits somewhere inside its tolerance band?* Two answers live
here, both built on the same netlist mutator ``sweep_parameter`` uses
(``simulation._rewrite_component_value``) so there is one way a value gets
into a netlist:

* :func:`monte_carlo` — draw every toleranced component independently, run the
  analysis per draw, return the distribution of ONE scalar measurement, the
  pass rate against a caller-stated limit, and a sensitivity ranking.
* :func:`worst_case` — extreme-value (corner) analysis. One-at-a-time ±tol
  runs give each component's signed sensitivity; two more runs evaluate the
  corners those signs point at. ``2N + 3`` simulations instead of ``2**N``.

**Where the tolerances come from** (first hit wins, per component):

1. ``tolerances={"R1": 0.1}`` — an explicit override, ± percent;
2. ``parts[].ratings.tolerance_pct`` — the same field
   ``analysis/derating.py::_check_divider_tolerance`` reads;
3. a stated default by component class (:data:`DEFAULT_TOLERANCE_PCT`).

Every result carries ``tolerances`` (per component: nominal, percent, and
which of the three it came from) and ``defaulted`` — the refs that ran on a
default. A pass rate computed on assumed tolerances is an assumption, and the
result says so in ``warnings``.

**What did not vary** is in ``not_varied``, per device with the reason. When
one of those can move the measured node (``held_in_path``), a worst case that
meets its limits returns ``pass: None``, not ``True``, and a Monte Carlo is
marked ``partial`` (:mod:`spice_not_varied`).

**The blind spot of the corner method** is stated in every ``worst_case``
result (``method_note``): it evaluates only vertices of the tolerance box and
takes each component's direction from a one-at-a-time probe around nominal.
A response with an extremum INSIDE the box (a resonance peak read at a fixed
frequency), or a sensitivity whose sign depends on the other components, is
not bounded by it. The ±tol probes detect the first kind when it shows at the
endpoints (``non_monotonic``); nothing here detects the second short of
``method="exhaustive"``, and even that only visits vertices.

Determinism: sampling uses a private ``random.Random(seed)`` — never the
module-global generator — and components are iterated in sorted-ref order, so
a result does not depend on ``PYTHONHASHSEED`` or on netlist line order.
"""
from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

from silkrein.analysis import simulation, spice_not_varied
from silkrein.analysis import spice_error_terms as error_terms_mod
from silkrein.core.component_values import DEVICE_LINE, parse_value
from silkrein.core.component_values import report_warnings as component_values_warnings

#: Stated defaults, ± percent, used when neither ``tolerances`` nor
#: ``parts[].ratings.tolerance_pct`` covers a component. They are the common
#: commodity grades (1 % thick-film resistor, 10 % X7R MLCC, 20 % power
#: inductor) — an ASSUMPTION about the BOM, which is why every result names
#: the parts that ran on one.
DEFAULT_TOLERANCE_PCT: dict[str, float] = {"R": 1.0, "C": 10.0, "L": 20.0}

MAX_RUNS = 5000
MAX_EXHAUSTIVE_COMPONENTS = 10

_METHOD_NOTE = (
    "extreme-value (corner) analysis: each component's direction is taken "
    "from one-at-a-time runs at +tol and -tol around nominal, then the two "
    "corners those signs point at are simulated ({runs} simulations for "
    "{n} components, not 2**N). BLIND SPOT: only vertices of the tolerance "
    "box are evaluated, so a response with an extremum inside the box "
    "(a resonance peak read at a fixed frequency) is under-bounded, and a "
    "sensitivity whose sign flips with the other components' values is "
    "missed. Components whose two probes move the measurement the same way "
    "are listed in non_monotonic; treat the bounds as a lower estimate of "
    "the spread when that list is non-empty."
)
_EXHAUSTIVE_NOTE = (
    "exhaustive corner analysis: all 2**{n} = {runs} vertices of the "
    "tolerance box were simulated. BLIND SPOT: vertices only — a response "
    "with an extremum inside the box is still under-bounded."
)

# --- values ------------------------------------------------------------------
# One reading of a value token, shared with everything else that simulates
# (SR-2615): ``component_values.parse_value`` — the schematic convention, M is
# mega. ``_Runner`` loads its netlist through ``simulation.materialize_netlist``,
# which has already respelled every value so ngspice reads it the same way;
# the nominal-vs-rewritten check in ``_setup`` still proves that per run.


def _fmt(value: float) -> str:
    """A float as a netlist token — 17 significant digits, so a perturbed
    value round-trips exactly and two seeds never collide by rounding."""
    return repr(float(value))


# --- which components vary, and by how much -----------------------------------

def _netlist_passives(netlist: str) -> tuple[dict[str, str], dict[str, str]]:
    """``({ref: value_token}, {ref: why_skipped})`` for top-level R/L/C lines.

    The first line is the title, whatever it says.
    Lines inside a ``.subckt`` are not candidates (a model's internals are not
    BOM parts). A ref that appears on more than one device line anywhere is
    skipped: the mutator rewrites one of them, which may not be the one the
    caller means."""
    found: dict[str, str] = {}
    skipped: dict[str, str] = {}
    seen: dict[str, int] = {}
    depth = 0
    for raw in netlist.splitlines()[1:]:
        line = raw.strip()
        if not line or line.startswith(("*", "+")):
            continue
        low = line.lower()
        if low.startswith(".subckt"):
            depth += 1
            continue
        if low.startswith(".ends"):
            depth = max(0, depth - 1)
            continue
        if line.startswith("."):
            continue
        m = DEVICE_LINE.match(line)
        if not m:
            continue
        ref = m.group("ref").upper()
        seen[ref] = seen.get(ref, 0) + 1
        if depth or ref[0] not in DEFAULT_TOLERANCE_PCT:
            continue
        found[ref] = m.group("value")
    for ref in sorted(found):
        if seen[ref] > 1:
            skipped[ref] = "ref appears on more than one device line"
            del found[ref]
    return found, skipped


def _ratings_tolerances(parts: Any) -> dict[str, float]:
    """``{REF: tolerance_pct}`` from a spec's parts list (or a whole spec).

    Reads ``parts[].ratings.tolerance_pct`` — the field derating reads. A part
    without it simply contributes nothing; a non-numeric or negative value is
    an error rather than a silent fall-through to the default."""
    if parts is None:
        return {}
    if isinstance(parts, dict):
        parts = parts.get("parts", [])
    out: dict[str, float] = {}
    for p in parts:
        if not isinstance(p, dict):
            _refuse("parts must be a list of spec part dicts "
                          "({ref, ratings: {tolerance_pct}})", TypeError)
        ref = p.get("ref")
        tol = (p.get("ratings") or {}).get("tolerance_pct")
        if not ref or tol is None:
            continue
        out[str(ref).upper()] = _check_pct(tol, f"parts[{ref}].ratings.tolerance_pct")
    return out


def _refuse(message: str, exc: type[Exception] = ValueError) -> NoReturn:
    """Refuse an input. Always raises — ``ValueError`` unless told otherwise."""
    raise exc(message)


def _check_pct(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _refuse(f"{what} must be a number (± percent); got {value!r}",
                      TypeError)
    if not math.isfinite(value) or value < 0 or value >= 100:
        _refuse(f"{what} must be in [0, 100) percent; got {value!r}")
    return float(value)


def resolve_tolerances(
    netlist: str,
    *,
    parts: Any = None,
    tolerances: dict | None = None,
    components: list | None = None,
    default_tolerance_pct: dict | None = None,
) -> dict:
    """Decide which components vary and by how much.

    Returns ``{"varied": {ref: {nominal, tolerance_pct, source}}, "held":
    {ref: reason}, "defaulted": [refs], "defaults_pct": {...}}`` with every
    mapping in sorted-ref order. ``source`` is ``"explicit"`` | ``"ratings"``
    | ``"default"``."""
    defaults = dict(DEFAULT_TOLERANCE_PCT)
    for k, v in (default_tolerance_pct or {}).items():
        key = str(k).upper()
        if key not in DEFAULT_TOLERANCE_PCT:
            _refuse(
                f"default_tolerance_pct keys are component classes "
                f"{sorted(DEFAULT_TOLERANCE_PCT)}; got {k!r}")
        defaults[key] = _check_pct(v, f"default_tolerance_pct[{k!r}]")
    explicit = {str(k).upper(): _check_pct(v, f"tolerances[{k!r}]")
                for k, v in (tolerances or {}).items()}
    rated = _ratings_tolerances(parts)
    found, held = _netlist_passives(netlist)

    if components is not None:
        wanted = [str(c).upper() for c in components]
        missing = sorted(c for c in wanted if c not in found and c not in held)
        if missing:
            _refuse(
                f"components {missing} are not R/L/C device lines in the "
                f"netlist (found: {sorted(found)})")
        for ref in sorted(set(found) - set(wanted)):
            held[ref] = "not in components"
            del found[ref]
    unknown = sorted(set(explicit) - set(found) - set(held))
    if unknown:
        _refuse(
            f"tolerances names {unknown}, which are not R/L/C device lines in "
            f"the netlist (found: {sorted(found)}); the error of a source or an IC "
            f"goes in error_terms, and 0 declares any device exact")

    varied: dict[str, dict] = {}
    for ref in sorted(found):
        nominal = parse_value(found[ref])
        if nominal is None or nominal == 0:
            held[ref] = f"value {found[ref]!r} is not a plain non-zero number"
            continue
        if ref in explicit:
            tol, src = explicit[ref], "explicit"
        elif ref in rated:
            tol, src = rated[ref], "ratings"
        else:
            tol, src = defaults[ref[0]], "default"
        if tol == 0:
            held[ref] = f"tolerance is 0 % ({src})"
            continue
        varied[ref] = {"nominal": nominal, "tolerance_pct": tol, "source": src}
    return {
        "varied": varied,
        "held": {r: held[r] for r in sorted(held)},
        "defaulted": [r for r, v in varied.items() if v["source"] == "default"],
        "defaults_pct": defaults,
    }


# --- the scalar being measured -------------------------------------------------

_STATS_BY_KIND = {
    "op": ("value",),
    "ac": ("magnitude_db_at", "phase_deg_at", "cutoff_hz", "peak_db", "peak_hz"),
    "tran": ("final", "max", "min", "at_time"),
    "dc": ("final", "max", "min", "at_sweep"),
}


def _validate_measure(measure: dict, kind: str) -> dict:
    if not isinstance(measure, dict) or not measure.get("probe"):
        _refuse("measure must be a dict with a 'probe' (net name)")
    allowed = _STATS_BY_KIND.get(kind)
    if allowed is None:
        _refuse(
            f"tolerance analysis supports analysis kinds "
            f"{sorted(_STATS_BY_KIND)}; got {kind!r}")
    stat = measure.get("stat", allowed[0])
    if stat not in allowed:
        _refuse(
            f"measure.stat for a {kind!r} analysis must be one of "
            f"{list(allowed)}; got {stat!r}")
    out = {"probe": measure["probe"], "stat": stat}
    for key, stats in (("at_hz", ("magnitude_db_at", "phase_deg_at")),
                       ("at_s", ("at_time",)), ("at_v", ("at_sweep",))):
        if stat in stats:
            if not isinstance(measure.get(key), (int, float)):
                _refuse(f"measure.stat {stat!r} needs a numeric {key!r}")
            out[key] = float(measure[key])
    if stat == "cutoff_hz":
        out["drop_db"] = float(measure.get("drop_db", 3.0))
        if out["drop_db"] <= 0:
            _refuse("measure.drop_db must be > 0")
    return out


def _lookup(mapping: dict, name: str):
    if name in mapping:
        return mapping[name]
    low = name.lower()
    for k, v in mapping.items():
        if str(k).lower() == low:
            return v
    _refuse(f"probe {name!r} not in the result "
            f"(have: {sorted(map(str, mapping))})", KeyError)


def _interp(xs: list, ys: list, x: float, *, log_x: bool = False) -> float:
    """Piecewise-linear ``y(x)``; ``x`` outside the swept range is an error,
    never an extrapolation."""
    if len(xs) < 2 or not (min(xs) <= x <= max(xs)):
        _refuse(f"{x:g} is outside the swept range "
                f"{min(xs, default=math.nan):g}..{max(xs, default=math.nan):g}")
    f = math.log10 if log_x else (lambda v: v)
    for i in range(len(xs) - 1):
        a, b = xs[i], xs[i + 1]
        if min(a, b) <= x <= max(a, b):
            if a == b:
                return ys[i]
            t = (f(x) - f(a)) / (f(b) - f(a))
            return ys[i] + t * (ys[i + 1] - ys[i])
    _refuse(f"{x:g} not bracketed by the sweep")


def _cutoff_hz(freq: list, mag: list, drop_db: float) -> float:
    """First downward crossing of (first-point level - ``drop_db``),
    log-interpolated in frequency."""
    target = mag[0] - drop_db
    for i in range(len(mag) - 1):
        if mag[i] >= target > mag[i + 1]:
            t = (target - mag[i]) / (mag[i + 1] - mag[i])
            return 10 ** (math.log10(freq[i])
                          + t * (math.log10(freq[i + 1]) - math.log10(freq[i])))
    _refuse(f"no -{drop_db:g} dB crossing inside the swept range "
            f"{freq[0]:g}..{freq[-1]:g} Hz — widen the AC sweep")


def _measure_ac(result: dict, series: dict, measure: dict) -> float:
    freq, mag, stat = result["freq_hz"], series["magnitude_db"], measure["stat"]
    if stat == "magnitude_db_at":
        return _interp(freq, mag, measure["at_hz"], log_x=True)
    if stat == "phase_deg_at":
        return _interp(freq, series["phase_deg"], measure["at_hz"], log_x=True)
    if stat == "peak_db":
        return max(mag)
    if stat == "peak_hz":
        return freq[mag.index(max(mag))]
    return _cutoff_hz(freq, mag, measure["drop_db"])


_SERIES_STATS = {"final": lambda ys: ys[-1], "max": max, "min": min}


def extract_measure(result: dict, measure: dict) -> float:
    """One scalar out of a ``simulate()`` result. ``measure`` is the validated
    form. Raises ``ValueError`` / ``KeyError`` when the result does not carry
    it — the caller records that run as failed rather than as a number."""
    kind, stat = result["kind"], measure["stat"]
    series = _lookup(result["data"], measure["probe"])
    if kind == "op":
        return float(series)
    if kind == "ac":
        return _measure_ac(result, series, measure)
    if not series:
        _refuse("empty series")
    if stat in _SERIES_STATS:
        return float(_SERIES_STATS[stat](series))
    if kind == "tran":
        return _interp(result["time_s"], series, measure["at_s"])
    return _interp(result["sweep_v"], series, measure["at_v"])


# --- running one perturbed circuit --------------------------------------------

class _Runner:
    """Materialises the base netlist ONCE (as ``sweep_parameter`` does) and
    evaluates the measurement at a ``{ref: multiplier}`` assignment."""

    def __init__(self, source, *, analysis, measure, sources, probes, models,
                 directives, out_dir, backend, timeout_s):
        src = Path(source)
        self.work, self.netlist, self.values, directives = simulation._open_run(
            src, out_dir, ".spice_tolerance", directives, point="run")
        self.analysis = (analysis if isinstance(analysis, simulation.SpiceAnalysis)
                         else simulation.SpiceAnalysis(
                             kind=analysis["kind"],
                             params={k: v for k, v in analysis.items() if k != "kind"}))
        self.measure = _validate_measure(measure, self.analysis.kind)
        probes = list(probes)
        if not any(str(p).lower() == self.measure["probe"].lower() for p in probes):
            probes.append(self.measure["probe"])
        self.kw = {"sources": list(sources), "probes": probes, "models": list(models),
                       "directives": list(directives), "backend": backend,
                       "timeout_s": timeout_s}
        self.nominals: dict[str, float] = {}      # device ref → nominal value
        self.variables: dict[str, dict] = {}      # variable → {effects: [...]}
        self.runs = 0

    def device_values(self, devs: dict) -> dict:
        """``{device: value}`` at a deviation in ``[-1, 1]`` per variable."""
        return error_terms_mod.device_values(self.nominals, self.variables, devs)

    def run(self, devs: dict | None, label: str) -> tuple[float | None, str | None, dict]:
        """``(value, error, artifacts)``. ``devs=None`` runs the netlist
        untouched; otherwise every device a variable touches is rewritten to
        its value at that deviation (:meth:`device_values`) through the same
        mutator ``sweep_parameter`` uses."""
        netlist = self.netlist
        if devs is not None:
            for ref, value in self.device_values(devs).items():
                netlist = simulation._rewrite_component_value(netlist, ref, _fmt(value))
        run_dir = self.work / label
        run_dir.mkdir(parents=True, exist_ok=True)
        cir = run_dir / "tolerance.cir"
        cir.write_text(netlist)
        self.runs += 1
        try:
            res = simulation.simulate(cir, self.analysis, out_dir=run_dir, **self.kw)
        except simulation.spice_deck_guard.SpiceDeckRefused:
            raise                   # SR-2654: a refusal of the request, not a run
        except Exception as e:
            return None, f"{type(e).__name__}: {e}", {"cir": str(cir)}
        arts = res.get("artifacts", {})
        if not res.get("ok"):
            return None, "; ".join(map(str, res.get("errors", []))) or "simulation failed", arts
        try:
            value = extract_measure(res, self.measure)
        except (KeyError, ValueError, IndexError, TypeError) as e:
            return None, f"measure: {e}", arts
        if not math.isfinite(value):
            return None, f"measure is not finite ({value!r})", arts
        return value, None, arts


def _passive_variables(varied: dict) -> dict:
    """The SR-2587 tolerance of each R / L / C as a variable."""
    return {r: {"effects": [(r, "scale", v["tolerance_pct"] / 100.0)]}
            for r, v in varied.items()}


def _apply_terms(runner: _Runner, error_terms, temperature_c, t_nominal_c) -> dict:
    """Inject the #467 error terms into the runner's netlist; returns the
    result fields that describe them."""
    applied = error_terms_mod.apply_error_terms(
        runner.netlist, error_terms, temperature_c=temperature_c,
        t_nominal_c=t_nominal_c)
    runner.netlist = applied["netlist"]
    runner.nominals.update(applied["devices"])
    runner.variables.update(applied["variables"])
    if temperature_c is not None:
        runner.kw["directives"].append(f".temp {float(temperature_c)!r}")
    return {"error_terms": applied["variables"],
            "error_terms_held": applied["held"],
            "injected": applied["injected"],
            "temperature": {"temperature_c": temperature_c,
                            "t_nominal_c": float(t_nominal_c),
                            "delta_t_c": applied["delta_t_c"]}}


def _variables(out: dict) -> dict:
    """Every varied quantity — passive tolerances and error terms — in
    sorted order: the set Monte Carlo draws and worst case probes."""
    merged = {**out["tolerances"], **out.get("error_terms", {})}
    return {k: merged[k] for k in sorted(merged)}


def _setup(source, *, analysis, measure, parts, tolerances, components,
           default_tolerance_pct, limits, sources, probes, models, directives,
           out_dir, backend, timeout_s, error_terms=None, temperature_c=None,
           t_nominal_c=error_terms_mod.T_NOMINAL_C) -> tuple[_Runner | None, dict]:
    """Shared front half: resolve tolerances, run nominal, check the value
    parser against the simulator. Returns ``(runner, base_result)``; a
    ``None`` runner means ``base_result`` is the final (failed) answer."""
    limits = _validate_limits(limits)
    terms_declared = error_terms_mod.load_error_terms(error_terms)
    runner = _Runner(source, analysis=analysis, measure=measure, sources=sources,
                     probes=probes, models=models, directives=directives,
                     out_dir=out_dir, backend=backend, timeout_s=timeout_s)
    tolerances, exact = spice_not_varied.split_exact(
        tolerances, set().union(*_netlist_passives(runner.netlist)))
    tol = resolve_tolerances(runner.netlist, parts=parts, tolerances=tolerances,
                             components=components,
                             default_tolerance_pct=default_tolerance_pct)
    varied = tol["varied"]
    runner.nominals = {r: v["nominal"] for r, v in varied.items()}
    runner.variables = _passive_variables(varied)
    terms = _apply_terms(runner, error_terms, temperature_c, t_nominal_c)
    warnings: list[str] = component_values_warnings(runner.values)
    if tol["defaulted"]:
        warnings.append(
            f"{len(tol['defaulted'])} of {len(varied)} components ran on a "
            f"DEFAULT tolerance ({', '.join(tol['defaulted'])}) — declare "
            f"parts[].ratings.tolerance_pct or pass tolerances= to make the "
            f"result a statement about this BOM")
    base = {
        "ok": True,
        "measure": runner.measure,
        "analysis": {"kind": runner.analysis.kind, **runner.analysis.params},
        "tolerances": varied,
        "defaulted": tol["defaulted"],
        "default_tolerance_pct": tol["defaults_pct"],
        "held": tol["held"],
        **terms,
        "limits": limits,
        "values": {k: v for k, v in runner.values.items() if k != "excluded_from_sim"},
        "excluded_from_sim": runner.values.get("excluded_from_sim", []),
        "warnings": warnings,
        "artifacts": {"work_dir": str(runner.work)},
    }

    def list_held(deck: Path | str, exact: set[str]) -> None:
        base.update(spice_not_varied.describe(
            deck, probe=runner.measure["probe"], analysis=base["analysis"],
            variables=runner.variables, held=tol["held"], terms=terms_declared,
            injected_terms=terms["injected"], sources=runner.kw["sources"], exact=exact))

    if not runner.variables:
        list_held(runner.netlist, set())
        base.update(ok=False, errors=[(
            "no component to vary: the netlist has no R/L/C device line with "
            "a plain numeric value and a non-zero tolerance, and no non-zero "
            "error term (see 'held' / 'error_terms_held')")])
        return None, base
    nominal, err, arts = runner.run(None, "nominal")
    base["artifacts"]["nominal"] = arts
    list_held(Path(arts["cir"]) if arts.get("cir") else runner.netlist,
              exact if err is None else set())
    if err is not None:
        base.update(ok=False, errors=[f"nominal run failed: {err}"])
        return None, base
    base["nominal"] = nominal
    # Guard: the perturbed runs are centred on OUR reading of each value token.
    # If that disagrees with the simulator's reading, every result is centred
    # on the wrong circuit — say so instead of reporting a tidy distribution.
    recentred, err, _ = runner.run(dict.fromkeys(runner.variables, 0.0),
                                   "nominal_rewritten")
    if err is not None or not math.isclose(recentred, nominal, rel_tol=1e-6,
                                           abs_tol=1e-12):
        base.update(ok=False, errors=[(
            "value-parse check failed: the netlist with every varied "
            "component rewritten to its parsed nominal measures "
            f"{recentred if err is None else err!r}, the untouched netlist "
            f"{nominal!r}. A value token is being read differently from "
            f"ngspice — pass components= to exclude it")])
        return None, base
    return runner, base


def _validate_limits(limits: dict | None) -> dict | None:
    if limits is None:
        return None
    if not isinstance(limits, dict) or not ({"min", "max"} & set(limits)):
        _refuse("limits must be {'min': x} and/or {'max': y}")
    extra = set(limits) - {"min", "max"}
    if extra:
        _refuse(f"limits has unknown keys {sorted(extra)}")
    out = {k: float(limits[k]) for k in ("min", "max") if limits.get(k) is not None}
    if "min" in out and "max" in out and out["min"] > out["max"]:
        _refuse("limits.min is above limits.max")
    return out


def _passes(value: float, limits: dict) -> bool:
    return limits.get("min", -math.inf) <= value <= limits.get("max", math.inf)


def _pct_of_nominal(value: float, nominal: float) -> float | None:
    return None if nominal == 0 else (value - nominal) / abs(nominal) * 100.0


# --- Monte Carlo ---------------------------------------------------------------

def _draw(rng: random.Random, distribution: str) -> float:
    """One deviation in units of the tolerance, always inside [-1, 1]."""
    if distribution == "uniform":
        return rng.uniform(-1.0, 1.0)
    while True:                       # gaussian, tol = 3 sigma, truncated at tol
        z = rng.gauss(0.0, 1.0 / 3.0)
        if -1.0 <= z <= 1.0:
            return z


def _summary(values: list[float]) -> dict:
    s = sorted(values)
    n = len(s)
    mean = math.fsum(s) / n
    var = math.fsum((v - mean) ** 2 for v in s) / (n - 1) if n > 1 else 0.0

    def pct(p: float) -> float:
        k = (n - 1) * p / 100.0
        lo, hi = math.floor(k), math.ceil(k)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    return {"n": n, "mean": mean, "std": math.sqrt(var), "min": s[0],
            "max": s[-1], "median": pct(50), "p01": pct(1), "p05": pct(5),
            "p95": pct(95), "p99": pct(99)}


def _histogram(values: list[float], bins: int) -> dict:
    lo, hi = min(values), max(values)
    if hi == lo:
        return {"edges": [lo, hi], "counts": [len(values)]}
    width = (hi - lo) / bins
    counts = [0] * bins
    for v in values:
        counts[min(bins - 1, int((v - lo) / width))] += 1
    return {"edges": [lo + i * width for i in range(bins + 1)], "counts": counts}


def _wilson(k: int, n: int, z: float = 1.959964) -> list[float]:
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [max(0.0, mid - half), min(1.0, mid + half)]


def _mc_sensitivity(refs: list[str], devs: list[dict], values: list[float],
                    tolerances: dict) -> list[dict]:
    """Rank components by how much of the output scatter tracks their own
    deviation: Pearson r between the sampled deviation (in percent) and the
    measurement, plus the least-squares slope. ``r_squared`` values add up to
    ~1 for a linear, additive response; a sum well below 1 means interaction
    or curvature the ranking does not capture."""
    n = len(values)
    my = math.fsum(values) / n
    syy = math.fsum((y - my) ** 2 for y in values)
    out = []
    for ref in refs:
        pct = tolerances[ref].get("tolerance_pct")
        scale = pct if pct is not None else tolerances[ref]["range"]
        xs = [d[ref] * scale for d in devs]
        mx = math.fsum(xs) / n
        sxx = math.fsum((x - mx) ** 2 for x in xs)
        sxy = math.fsum((x - mx) * (y - my) for x, y in zip(xs, values, strict=True))
        r = sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else 0.0
        slope = sxy / sxx if sxx > 0 else 0.0
        out.append({"ref": ref, "correlation": r, "r_squared": r * r,
                    # per % of the part, or per unit (V / A) of an offset term
                    ("slope_per_pct" if pct is not None else "slope_per_unit"): slope,
                    "tolerance_pct": pct})
    out.sort(key=lambda e: (-abs(e["correlation"]), e["ref"]))
    return out


def _mc_report(out: dict, values: list[float], devs: list[dict],
               failures: list[dict], *, runs: int, histogram_bins: int,
               return_samples: bool) -> dict:
    """Fill a Monte Carlo result from the completed runs: failures first (they
    decide ``ok``), then statistics, pass rate and the sensitivity ranking."""
    varied = _variables(out)
    out["failed_runs"] = len(failures)
    out["failures"] = failures[:10]
    if failures:
        out["ok"] = False
        out.setdefault("errors", []).append(
            f"{len(failures)} of {runs} runs failed (first 10 in 'failures'); "
            f"statistics cover the {len(values)} that completed")
    if len(values) < 2:
        out["ok"] = False
        out.setdefault("errors", []).append("fewer than 2 runs completed")
        return out
    stats = _summary(values)
    nominal = out["nominal"]
    stats["min_pct_of_nominal"] = _pct_of_nominal(stats["min"], nominal)
    stats["max_pct_of_nominal"] = _pct_of_nominal(stats["max"], nominal)
    out["stats"] = stats
    out["histogram"] = _histogram(values, histogram_bins)
    if return_samples:
        out["samples"] = values
    lim = out["limits"]
    if lim is not None:
        passed = sum(1 for v in values if _passes(v, lim))
        out["pass_count"] = passed
        out["pass_rate"] = passed / len(values)
        out["pass_rate_ci95"] = _wilson(passed, len(values))
    else:
        out["pass_rate"] = None
    out["sensitivity"] = _mc_sensitivity(list(varied), devs, values, varied)
    explained = math.fsum(e["r_squared"] for e in out["sensitivity"])
    out["sensitivity_r_squared_sum"] = explained
    if stats["std"] > 0 and explained < 0.8:
        out["warnings"].append(
            f"the per-component correlations explain only {explained:.0%} of "
            f"the scatter — the response is non-linear or the components "
            f"interact, so read the ranking as approximate")
    return out


def monte_carlo(
    source: Path | str,
    *,
    analysis: dict | simulation.SpiceAnalysis,
    measure: dict,
    runs: int = 200,
    seed: int = 0,
    distribution: str = "uniform",
    limits: dict | None = None,
    parts: Any = None,
    tolerances: dict | None = None,
    components: list | None = None,
    default_tolerance_pct: dict | None = None,
    sources: list = (),
    probes: list = (),
    models: list = (),
    directives: list = (),
    histogram_bins: int = 10,
    return_samples: bool = True,
    out_dir: Path | str | None = None,
    backend: simulation.SpiceBackend | None = None,
    timeout_s: int = 60,
    error_terms: Any = None,
    temperature_c: float | None = None,
    t_nominal_c: float = error_terms_mod.T_NOMINAL_C,
) -> dict:
    """Monte Carlo over component tolerances. See the module docstring for
    where tolerances come from; the MCP wrapper documents the result shape.

    ``distribution`` is ``"uniform"`` (flat across ±tol — the conservative
    reading of a tolerance band) or ``"gaussian"`` (tol = 3σ, truncated at
    ±tol). Both keep every draw inside the band, so on a monotonic circuit no
    sample can leave the :func:`worst_case` bounds.

    ``error_terms`` (#467) adds op-amp offset / bias and reference / tempco
    variables (:mod:`spice_error_terms`); ``temperature_c`` sizes the drift
    terms by ``|T - t_nominal_c|`` and runs ngspice at ``.temp T``."""
    for name, val in (("runs", runs), ("seed", seed)):
        if isinstance(val, bool) or not isinstance(val, int):
            _refuse(f"{name} must be an integer; got {val!r}", TypeError)
    if not 2 <= runs <= MAX_RUNS:
        _refuse(f"runs must be in 2..{MAX_RUNS}; got {runs!r}")
    if distribution not in ("uniform", "gaussian"):
        _refuse(
            f"distribution must be 'uniform' or 'gaussian'; got {distribution!r}")
    if not 1 <= int(histogram_bins) <= 200:
        _refuse("histogram_bins must be in 1..200")
    runner, out = _setup(
        source, analysis=analysis, measure=measure, parts=parts,
        tolerances=tolerances, components=components,
        default_tolerance_pct=default_tolerance_pct, limits=limits,
        sources=sources, probes=probes, models=models, directives=directives,
        out_dir=out_dir, backend=backend, timeout_s=timeout_s,
        error_terms=error_terms, temperature_c=temperature_c,
        t_nominal_c=t_nominal_c)
    out.update(method="monte_carlo", seed=seed, runs_requested=runs,
               distribution={
                   "kind": distribution,
                   "note": ("independent per component, flat across ±tolerance"
                            if distribution == "uniform" else
                            "independent per component, normal with "
                            "tolerance = 3 sigma, truncated at ±tolerance")})
    if runner is None:
        return out
    refs = list(_variables(out))              # sorted
    rng = random.Random(seed)                 # private: never the global RNG
    devs: list[dict] = []
    values: list[float] = []
    failures: list[dict] = []
    for i in range(runs):
        # Draw for EVERY component before running, so a failed run cannot
        # shift the stream the later runs see.
        dev = {ref: _draw(rng, distribution) for ref in refs}
        value, err, _ = runner.run(dev, "mc_run")
        if err is not None:
            failures.append({"run": i, "error": err,
                             "values": runner.device_values(dev)})
            continue
        devs.append(dev)
        values.append(value)

    out["simulations"] = runner.runs
    return spice_not_varied.qualify_monte_carlo(_mc_report(
        out, values, devs, failures, runs=runs, histogram_bins=int(histogram_bins),
        return_samples=return_samples))


# --- worst case ----------------------------------------------------------------

def _probe_each_component(out: dict, evaluate: Callable) -> dict[str, int]:
    """One-at-a-time runs at both ends of every band. Fills
    ``out["sensitivity"]`` / ``out["non_monotonic"]`` and returns each
    component's direction: +1 when raising it raises the measurement, -1 when
    it lowers it, 0 when it does nothing (or a probe failed)."""
    varied, nominal = _variables(out), out["nominal"]
    refs = list(varied)
    sens: list[dict] = []
    direction: dict[str, int] = {}
    for ref in refs:
        hi = evaluate({r: (1 if r == ref else 0) for r in refs}, "oat")
        lo = evaluate({r: (-1 if r == ref else 0) for r in refs}, "oat")
        if hi is None or lo is None:
            direction[ref] = 0
            continue
        d_hi, d_lo = hi - nominal, lo - nominal
        swing = (hi - lo) / 2.0
        direction[ref] = (swing > 0) - (swing < 0)
        tol = varied[ref].get("tolerance_pct")
        sens.append({
            "ref": ref, "tolerance_pct": tol,
            "at_plus_tol": hi, "at_minus_tol": lo,
            "delta_plus": d_hi, "delta_minus": d_lo,
            "half_swing": abs(swing), "direction": direction[ref],
            # normalised: % change of the measurement per % change of the part
            "pct_per_pct": (None if nominal == 0 or not tol else
                            swing / abs(nominal) * 100.0 / tol),
            **({} if tol is not None else
               {"per_unit": swing / varied[ref]["range"],
                "unit": varied[ref]["unit"]}),
            # both probes on the same side of nominal ⇒ an extremum sits
            # inside this component's band
            "monotonic": not (d_hi * d_lo > 0),
        })
    total = math.fsum(e["half_swing"] for e in sens)
    for e in sens:
        e["share"] = e["half_swing"] / total if total > 0 else 0.0
    sens.sort(key=lambda e: (-e["half_swing"], e["ref"]))
    out["sensitivity"] = sens
    out["non_monotonic"] = sorted(e["ref"] for e in sens if not e["monotonic"])
    return direction


def _wc_report(out: dict, points: list[tuple[float, dict]], *, signed: bool,
               values_at: Callable[[dict], dict]) -> dict:
    """Bounds, warnings and the verdict from every point that was simulated.
    With ``signed`` the last two points are the signed corners (max, min)."""
    nominal = out["nominal"]
    v_max, s_max = max(points, key=lambda p: p[0])
    v_min, s_min = min(points, key=lambda p: p[0])
    out["max"] = {"value": v_max, "pct_of_nominal": _pct_of_nominal(v_max, nominal),
                  "corner": s_max, "values": values_at(s_max)}
    out["min"] = {"value": v_min, "pct_of_nominal": _pct_of_nominal(v_min, nominal),
                  "corner": s_min, "values": values_at(s_min)}
    out["budget"] = error_terms_mod.budget(out["sensitivity"])
    out["max_deviation_pct"] = (None if nominal == 0 else
                                max(v_max - nominal, nominal - v_min)
                                / abs(nominal) * 100.0)
    if signed:
        c_max, c_min = points[-2][0], points[-1][0]
        out["signed_corners"] = {"max": c_max, "min": c_min}
        if v_max > c_max or v_min < c_min:
            out["warnings"].append(
                "a one-at-a-time probe (or nominal) lies outside the signed "
                "corners — the response is not monotonic over the tolerance "
                "box, so the reported bounds are the extreme of the points "
                "simulated and NOT a guaranteed worst case")
    if out["non_monotonic"]:
        out["warnings"].append(
            f"non-monotonic in {', '.join(out['non_monotonic'])}: both the "
            f"+tol and -tol probe moved the measurement the same way, so an "
            f"extremum lies inside the band and corner analysis under-bounds "
            f"it. Cross-check with spice_monte_carlo")
    lim = out["limits"]
    if lim is not None:
        out["pass"] = _passes(v_max, lim) and _passes(v_min, lim)
        out["margin"] = {
            **({"to_max": lim["max"] - v_max} if "max" in lim else {}),
            **({"to_min": v_min - lim["min"]} if "min" in lim else {}),
        }
    else:
        out["pass"] = None
    return out


def worst_case(
    source: Path | str,
    *,
    analysis: dict | simulation.SpiceAnalysis,
    measure: dict,
    method: str = "signed",
    limits: dict | None = None,
    parts: Any = None,
    tolerances: dict | None = None,
    components: list | None = None,
    default_tolerance_pct: dict | None = None,
    sources: list = (),
    probes: list = (),
    models: list = (),
    directives: list = (),
    out_dir: Path | str | None = None,
    backend: simulation.SpiceBackend | None = None,
    timeout_s: int = 60,
    error_terms: Any = None,
    temperature_c: float | None = None,
    t_nominal_c: float = error_terms_mod.T_NOMINAL_C,
) -> dict:
    """Extreme-value (corner) analysis over component tolerances.

    ``method="signed"`` (default) is the sensitivity-signed corner pair;
    ``"exhaustive"`` simulates all ``2**N`` vertices and is refused above
    :data:`MAX_EXHAUSTIVE_COMPONENTS` components. Both report the bounds as the
    extreme over EVERY point they simulated, so a one-at-a-time probe that
    beats the signed corner widens the bound (and is flagged) rather than
    being discarded. ``error_terms`` / ``temperature_c`` as in
    :func:`monte_carlo`; the result's ``budget`` breaks the output error down
    by contributor (root-sum-square and linear sum of the probe swings)."""
    if method not in ("signed", "exhaustive"):
        _refuse(f"method must be 'signed' or 'exhaustive'; got {method!r}")
    runner, out = _setup(
        source, analysis=analysis, measure=measure, parts=parts,
        tolerances=tolerances, components=components,
        default_tolerance_pct=default_tolerance_pct, limits=limits,
        sources=sources, probes=probes, models=models, directives=directives,
        out_dir=out_dir, backend=backend, timeout_s=timeout_s,
        error_terms=error_terms, temperature_c=temperature_c,
        t_nominal_c=t_nominal_c)
    out["method"] = ("sensitivity_signed_corners" if method == "signed"
                     else "exhaustive_corners")
    if runner is None:
        return out
    refs = list(_variables(out))
    n = len(refs)
    if method == "exhaustive" and n > MAX_EXHAUSTIVE_COMPONENTS:
        out.update(ok=False, errors=[(
            f"exhaustive needs 2**{n} = {2 ** n} simulations; the cap is "
            f"{MAX_EXHAUSTIVE_COMPONENTS} components. Use method='signed' or "
            f"narrow components=")])
        return out
    errors: list[str] = []
    # Every simulated point: (value, {ref: sign}) with sign in {-1, 0, +1}.
    points: list[tuple[float, dict]] = [(out["nominal"], dict.fromkeys(refs, 0))]

    def evaluate(signs: dict, label: str) -> float | None:
        value, err, arts = runner.run(signs, label)
        if err is not None:
            errors.append(f"{label}: {err}")
            return None
        if label in ("corner_max", "corner_min"):
            out["artifacts"][label] = arts
        points.append((value, dict(signs)))
        return value

    direction = _probe_each_component(out, evaluate)
    if method == "signed":
        evaluate(dict(direction), "corner_max")
        evaluate({r: -s for r, s in direction.items()}, "corner_min")
    else:
        for combo in itertools.product((-1, 1), repeat=n):
            evaluate(dict(zip(refs, combo, strict=True)), "corner")

    out["simulations"] = runner.runs
    note = _METHOD_NOTE if method == "signed" else _EXHAUSTIVE_NOTE
    out["method_note"] = note.format(runs=runner.runs if method == "signed" else 2 ** n,
                                     n=n)
    if errors:
        out.update(ok=False, errors=errors[:10])
        return out
    return spice_not_varied.qualify_worst_case(_wc_report(
        out, points, signed=method == "signed", values_at=runner.device_values))


__all__ = [
    "DEFAULT_TOLERANCE_PCT",
    "MAX_EXHAUSTIVE_COMPONENTS",
    "MAX_RUNS",
    "extract_measure",
    "monte_carlo",
    "resolve_tolerances",
    "worst_case",
]
