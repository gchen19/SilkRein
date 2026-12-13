"""The IBIS behavioural buffer as an ngspice circuit — SR-2634.

``ibis_derive`` reduces a ``[Model]`` to one resistor behind a ramp. This
module builds the buffer the IBIS specification describes instead:

* **pull-up / pull-down** — voltage-controlled current sources whose current
  is the ``[Pullup]`` / ``[Pulldown]`` table itself (an ngspice ``B`` source
  with a ``pwl()`` of the pad voltage, re-referenced to the table's rail),
  each scaled by a switching coefficient ``K_u(t)`` / ``K_d(t)``;
* **clamps** — ``[POWER Clamp]`` / ``[GND Clamp]`` the same way, always on;
* **die capacitance** — ``C_comp`` (the sum of the ``C_comp_*`` split when
  the file gives one) from the pad to ground;
* **package** — ``R_pkg`` – ``L_pkg`` in series from die to pin and
  ``C_pkg`` at the pin, or the pin's own ``R_pin`` / ``L_pin`` / ``C_pin``
  when the ``[Pin]`` row states them.

``K_u(t)`` / ``K_d(t)`` come from the V-t tables by the two-equation method:
at every instant the two ``[Rising Waveform]`` tables (or two ``[Falling
Waveform]``), each measured into its own ``R_fixture`` to ``V_fixture``, give
two Kirchhoff equations at the die pad

    K_u·I_pu(v_i) + K_d·I_pd(v_i) = −(v_i − V_fix,i)/R_fix,i − C·dv_i/dt − I_clamp(v_i)

in the two unknowns. ``C`` is ``C_comp`` (+ ``C_fixture``), so the die
capacitance the circuit then carries is the one the tables were measured
with — it is not counted twice. With one table per edge the single-waveform
method (``K_d = 1 − K_u``) is used, and with none a linear ramp over the
``[Ramp]`` time; both are named in the result as weaker.

Signs are IBIS's: a table current is positive **into** the buffer. An
ngspice ``B n+ n- I=…`` source carries its current from ``n+`` to ``n-``
through itself, so ``B die 0 I=<table>`` is that current exactly.

The pull-up returns its current to ground rather than to its own rail; for a
single-ended pad with ideal rails only the pad current matters, and that is
what the tables state. Rail noise (SSO) is therefore not modelled.
"""
from __future__ import annotations

import itertools
import math

from silkroute.analysis.analysis.ibis import CORNERS, IbisError, IbisModel, Waveform
from silkroute.analysis.analysis.ibis_derive import _iv_points, _pick, _references

#: Waveform fixture keys this model accounts for; any other non-zero one
#: (an inductive fixture, or DUT package parasitics) makes that table unusable.
_FIXTURE_HANDLED = {"r_fixture", "v_fixture", "v_fixture_min",
                    "v_fixture_max", "c_fixture"}


def _interp_hold(points: list[tuple[float, float]], x: float) -> float:
    """Piecewise-linear ``y(x)``, held flat beyond the ends (a V-t table
    has settled at both ends; extrapolating its last slope would not)."""
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in itertools.pairwise(points):
        if x0 <= x <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def _table_eval(points: list[tuple[float, float]], x: float) -> float:
    """Table current at ``x`` with the end segments extended — the same rule
    ngspice's ``pwl()`` applies, so the K solve and the circuit agree."""
    if not points:
        return 0.0
    if len(points) == 1:
        return points[0][1]
    i = 1
    while i < len(points) - 1 and points[i][0] < x:
        i += 1
    (x0, y0), (x1, y1) = points[i - 1], points[i]
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _strict(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Drop repeated abscissae (ngspice ``pwl`` wants them increasing)."""
    out: list[tuple[float, float]] = []
    for x, y in points:
        if out and x <= out[-1][0]:
            continue
        out.append((x, y))
    return out


def buffer_tables(model: IbisModel, corner: str) -> dict:
    """The I-V tables, their reference rails and ``C_comp`` of one column.

    ``corner`` is ``typ`` / ``min`` / ``max``: the V-t tables are measured
    per column, so a composite corner (``fast`` / ``slow``) has no table to
    derive switching coefficients from and is refused.
    """
    if corner not in CORNERS:
        msg = (f"the behavioural buffer needs one IBIS column (typ / min / "
               f"max), got {corner!r}: a composite corner has no V-t table")
        raise IbisError(msg)
    notes: list[str] = []
    refs = _references(model, corner, notes)
    tables = {k: _strict(_iv_points(model, k, corner, notes))
              for k in ("pullup", "pulldown", "power_clamp", "gnd_clamp")}
    if model.c_comp_split:
        parts = [_pick(v, corner, k, notes)
                 for k, v in model.c_comp_split.items()]
        c_comp = sum(p for p in parts if p)
        c_src = "sum of " + ", ".join(sorted(model.c_comp_split))
    else:
        c_comp = _pick(model.c_comp, corner, "C_comp", notes) or 0.0
        c_src = "C_comp"
    return {"corner": corner, "refs": refs, "tables": tables,
            "c_comp": c_comp, "c_comp_source": c_src, "notes": notes}


def device_current(bt: dict, v: float, ku: float, kd: float) -> float:
    """Current into the buffer at pad voltage ``v`` with the stages scaled
    by ``ku`` / ``kd`` (clamps always on)."""
    r, t = bt["refs"], bt["tables"]
    total = 0.0
    if t["pullup"]:
        total += ku * _table_eval(t["pullup"], r["pullup"] - v)
    if t["pulldown"]:
        total += kd * _table_eval(t["pulldown"], v - r["pulldown"])
    if t["power_clamp"]:
        total += _table_eval(t["power_clamp"], r["power_clamp"] - v)
    if t["gnd_clamp"]:
        total += _table_eval(t["gnd_clamp"], v - r["gnd_clamp"])
    return total


def fixture_of(w: Waveform, corner: str) -> dict:
    """``{r, v, c, usable, reason}`` of a V-t table's fixture at ``corner``."""
    fx = w.fixture
    v = fx.get(f"v_fixture_{corner}") if corner != "typ" else None
    if v is None:
        v = fx.get("v_fixture", 0.0)
    out = {"r": fx.get("r_fixture"), "v": v, "c": fx.get("c_fixture") or 0.0,
           "usable": True, "reason": None}
    extra = sorted(k for k, val in fx.items()
                   if k not in _FIXTURE_HANDLED and val)
    if not out["r"]:
        out.update(usable=False, reason="no R_fixture")
    elif extra:
        out.update(usable=False, reason=(
            "fixture states " + ", ".join(extra) + " (inductive fixture / "
            "DUT package parasitics are not modelled)"))
    return out


def _usable_waves(model: IbisModel, corner: str, edge: str) -> list[dict]:
    waves = (model.rising_waveforms if edge == "rising"
             else model.falling_waveforms)
    def row(i: int, w: Waveform) -> dict:
        pts = w.column(corner)
        fx = fixture_of(w, corner)
        return {"index": i, "points": pts, "fixture": fx,
                "usable": fx["usable"] and len(pts) >= 2,
                "reason": fx["reason"] if not fx["usable"] else (
                    None if len(pts) >= 2 else f"{corner} column empty")}
    return [row(i, w) for i, w in enumerate(waves)]


#: Where, inside each interval of the tables' common time grid, K is
#: sampled. The tables are piecewise linear, so dv/dt is constant inside an
#: interval and jumps at its ends; sampling just inside both ends keeps that
#: jump (the C_comp current changes there) instead of smearing it.
_SUBSAMPLE = (0.01, 0.25, 0.5, 0.75, 0.99)


def _grid_samples(series: list[list[tuple[float, float]]]
                  ) -> list[tuple[float, list[tuple[float, float]]]]:
    """``[(t, [(v, dv/dt) per table])]`` on the tables' union grid: the
    first instant at rest (dv/dt = 0, the DC state the edge starts from),
    then :data:`_SUBSAMPLE` points of every interval with that interval's
    exact slope, then the last instant at rest."""
    ts = sorted({t for pts in series for t, _ in pts})
    vals = [[_interp_hold(pts, t) for t in ts] for pts in series]
    out = [(ts[0], [(v[0], 0.0) for v in vals])]
    for i in range(len(ts) - 1):
        t0, t1 = ts[i], ts[i + 1]
        d = t1 - t0
        if d <= 0:
            continue
        slopes = [(v[i + 1] - v[i]) / d for v in vals]
        out.extend((t0 + frac * d,
                    [(v[i] + s * frac * d, s)
                     for v, s in zip(vals, slopes, strict=True)])
                   for frac in _SUBSAMPLE)
    out.append((ts[-1] + 1e-15, [(v[-1], 0.0) for v in vals]))
    return out


def simplify(ts: list[float], ys: list[list[float]], tol: float = 2e-4
             ) -> list[int]:
    """Indices to keep so that linear interpolation of every series in
    ``ys`` stays within ``tol`` of it (Ramer-Douglas-Peucker on the time
    axis). The K tables are flat for most of their length."""
    keep = {0, len(ts) - 1}
    stack = [(0, len(ts) - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        worst, at = 0.0, None
        span = ts[hi] - ts[lo]
        for i in range(lo + 1, hi):
            f = (ts[i] - ts[lo]) / span if span > 0 else 0.0
            for y in ys:
                e = abs(y[i] - (y[lo] + f * (y[hi] - y[lo])))
                if e > worst:
                    worst, at = e, i
        if at is not None and worst > tol:
            keep.add(at)
            stack += [(lo, at), (at, hi)]
    return sorted(keep)


def _pick_pair(cands: list[dict]) -> tuple[dict, dict] | None:
    """The two tables whose fixtures pull hardest in opposite directions —
    the best-conditioned pair for the two-equation solve."""
    best, best_score = None, -1.0
    for a, b in itertools.combinations(cands, 2):
        score = abs(a["fixture"]["v"] - b["fixture"]["v"])
        if score > best_score:
            best, best_score = (a, b), score
    if best is None or best_score <= 0:
        return None
    return best


class _Solver:
    """The Kirchhoff equation at the die pad for one buffer column."""

    def __init__(self, bt: dict) -> None:
        self.bt = bt
        self.cc = bt["c_comp"]

    def rhs(self, v: float, dv: float, fx: dict) -> float:
        clamp = device_current(self.bt, v, 0.0, 0.0)
        return -(v - fx["v"]) / fx["r"] - (self.cc + fx["c"]) * dv - clamp

    def ipu(self, v: float) -> float:
        bt = self.bt
        return _table_eval(bt["tables"]["pullup"], bt["refs"]["pullup"] - v)

    def ipd(self, v: float) -> float:
        bt = self.bt
        return _table_eval(bt["tables"]["pulldown"],
                           v - bt["refs"]["pulldown"])

    def two(self, a: dict, b: dict, edge: str, warnings: list[str]):
        ts: list[float] = []
        ku: list[float] = []
        kd: list[float] = []
        singular = 0
        for t, ((va, da), (vb, db)) in _grid_samples([a["points"],
                                                       b["points"]]):
            a11, a12 = self.ipu(va), self.ipd(va)
            a21, a22 = self.ipu(vb), self.ipd(vb)
            b1 = self.rhs(va, da, a["fixture"])
            b2 = self.rhs(vb, db, b["fixture"])
            det = a11 * a22 - a12 * a21
            scale = max(abs(a11 * a22), abs(a12 * a21), 1e-30)
            ts.append(t)
            if abs(det) < 1e-9 * scale:
                singular += 1
                ku.append(ku[-1] if ku else (0.0 if edge == "rising" else 1.0))
                kd.append(kd[-1] if kd else (1.0 if edge == "rising" else 0.0))
                continue
            ku.append((b1 * a22 - b2 * a12) / det)
            kd.append((a11 * b2 - a21 * b1) / det)
        if singular:
            warnings.append(f"{singular} of {len(ts)} instants had a singular "
                            "2x2 system; the previous K was held")
        return ts, ku, kd

    def one(self, a: dict):
        ts: list[float] = []
        ku: list[float] = []
        for t, ((va, da),) in _grid_samples([a["points"]]):
            pu, pd = self.ipu(va), self.ipd(va)
            den = pu - pd
            k = ((self.rhs(va, da, a["fixture"]) - pd) / den
                 if abs(den) > 1e-15 else (ku[-1] if ku else 0.0))
            ts.append(t)
            ku.append(k)
        return ts, ku, [1.0 - k for k in ku]


def _ramp_k(model: IbisModel, corner: str, edge: str,
            warnings: list[str]):
    ramp = model.ramp
    dt = None
    if ramp is not None:
        dt = _pick(ramp.dt_r if edge == "rising" else ramp.dt_f, corner,
                   "[Ramp]", warnings)
    if not dt:
        return None
    warnings.append(
        f"no usable [{edge.capitalize()} Waveform]: K ramps linearly over "
        "the [Ramp] 20-80 % time / 0.6; the edge shape is not the "
        "buffer's and nothing validates it")
    on, off = [0.0, 1.0], [1.0, 0.0]
    return ([0.0, dt / 0.6], on, off) if edge == "rising" else (
        [0.0, dt / 0.6], off, on)


def switching_coefficients(model: IbisModel, corner: str, edge: str,
                           only: list[int] | None = None) -> dict:
    """``K_u(t)``, ``K_d(t)`` for one edge at one column.

    ``only`` restricts the solve to those V-t tables (0-based, in file
    order) — the leave-one-out check: solve from one table, predict the
    other.

    Returns ``{ok, method, t, ku, kd, waveforms_used, k_range, warnings}``;
    ``method`` is ``"two-waveform"``, ``"single-waveform"`` or ``"ramp"``.
    """
    if edge not in ("rising", "falling"):
        msg = f"edge must be 'rising' or 'falling', got {edge!r}"
        raise IbisError(msg)
    bt = buffer_tables(model, corner)
    if not bt["tables"]["pullup"] or not bt["tables"]["pulldown"]:
        return {"ok": False, "error":
                f"model {model.name}: a push-pull buffer needs both [Pullup]"
                " and [Pulldown]"}
    warnings = list(bt["notes"])
    waves = _usable_waves(model, corner, edge)
    cands = [w for w in waves if w["usable"]
             and (only is None or w["index"] in only)]
    warnings += [f"[{edge.capitalize()} Waveform] #{w['index'] + 1} not "
                 f"used: {w['reason']}" for w in waves if not w["usable"]]
    pair = _pick_pair(cands) if len(cands) >= 2 else None
    solver = _Solver(bt)
    if pair is not None:
        ts, ku, kd = solver.two(pair[0], pair[1], edge, warnings)
        method, used = "two-waveform", [pair[0]["index"], pair[1]["index"]]
    elif cands:
        a = min(cands, key=lambda w: abs((w["fixture"]["r"] or 50.0) - 50.0))
        ts, ku, kd = solver.one(a)
        method, used = "single-waveform", [a["index"]]
        warnings.append(
            f"only one usable [{edge.capitalize()} Waveform]: K_d = 1 - K_u "
            "assumed (the single-waveform method); the switching of the "
            "stage that turns off is not measured")
    else:
        got = _ramp_k(model, corner, edge, warnings)
        if got is None:
            return {"ok": False, "error":
                    f"model {model.name}: no usable [{edge.capitalize()} "
                    "Waveform] and no [Ramp] — the edge is unknown"}
        ts, ku, kd = got
        method, used = "ramp", []
    if len(ts) > 2:
        idx = simplify(ts, [ku, kd])
        ts, ku, kd = ([x[i] for i in idx] for x in (ts, ku, kd))
    return {
        "ok": True, "edge": edge, "corner": corner, "method": method,
        "t": ts, "ku": ku, "kd": kd, "waveforms_used": used,
        "fixtures": [w["fixture"] for w in waves],
        "k_range": {"ku": [min(ku), max(ku)], "kd": [min(kd), max(kd)]},
        "c_comp": bt["c_comp"], "c_comp_source": bt["c_comp_source"],
        "duration_s": ts[-1] - ts[0],
        "warnings": warnings,
    }


# --- netlist ---------------------------------------------------------------

def _num(x: float) -> str:
    return f"{x:.9g}"


def _wrap(head: str, items: list[str], tail: str = "") -> list[str]:
    """One SPICE statement over several ``+`` continuation lines."""
    lines, cur = [], head
    for it in items:
        if len(cur) + len(it) > 200:
            lines.append(cur)
            cur = "+"
        cur += " " + it
    lines.append(cur + tail)
    return lines


def _pwl_expr(control: str, points: list[tuple[float, float]]) -> list[str]:
    pts = points if len(points) >= 2 else [
        (points[0][0] - 1.0, points[0][1]), (points[0][0] + 1.0, points[0][1])]
    items = [f"{_num(x)},{_num(y)}," for x, y in pts]
    items[-1] = items[-1].rstrip(",")
    return [f"pwl({control},", *items, ")"]


def _b_source(name: str, node: str, scale: str | None, control: str,
              points: list[tuple[float, float]]) -> list[str]:
    head = f"B{name} {node} 0 I = " + (f"{scale}*" if scale else "")
    parts = _pwl_expr(control, points)
    return _wrap(head + parts[0], parts[1:-1], parts[-1])


def k_pwl(edges: list[tuple[float, str]], k_rise: dict, k_fall: dict,
          t_stop: float, initial: str = "low") -> dict:
    """PWL points of ``K_u`` / ``K_d`` for a sequence of ``(t, edge)``.

    Each edge plays its K table from its start time; an edge that starts
    before the previous table finished cuts it short (the result counts
    those)."""
    k0 = k_fall if initial == "low" else k_rise
    ku = [(0.0, k0["ku"][-1])]
    kd = [(0.0, k0["kd"][-1])]
    truncated = 0
    starts = [t for t, _ in edges] + [t_stop]
    for (t_e, edge), t_next in zip(edges, starts[1:], strict=False):
        k = k_rise if edge == "rising" else k_fall
        t0 = k["t"][0]
        last_t = ku[-1][0]
        if t_e > last_t:
            ku.append((t_e, ku[-1][1]))
            kd.append((t_e, kd[-1][1]))
        for t, a, b in zip(k["t"], k["ku"], k["kd"], strict=True):
            ta = t_e + (t - t0)
            if ta <= ku[-1][0]:
                continue
            if ta >= t_next:
                truncated += 1
                break
            ku.append((ta, a))
            kd.append((ta, b))
    return {"ku": ku, "kd": kd, "truncated_edges": truncated}


def _vsrc_pwl(name: str, node: str, pts: list[tuple[float, float]]) -> list[str]:
    items = [f"{_num(t)} {_num(v)}" for t, v in pts]
    return _wrap(f"V{name} {node} 0 PWL(", items, " )")


def driver_lines(prefix: str, bt: dict, die: str, ku: list, kd: list) -> list[str]:
    """Driver elements on node ``die``: the switched pull-up / pull-down,
    the clamps, ``C_comp``, and the K sources (nodes ``<prefix>ku`` /
    ``<prefix>kd``)."""
    r, t = bt["refs"], bt["tables"]
    out = _vsrc_pwl(f"{prefix}ku", f"{prefix}ku", ku)
    out += _vsrc_pwl(f"{prefix}kd", f"{prefix}kd", kd)
    out += _b_source(f"{prefix}pu", die, f"v({prefix}ku)",
                     f"({_num(r['pullup'])})-v({die})", t["pullup"])
    out += _b_source(f"{prefix}pd", die, f"v({prefix}kd)",
                     f"v({die})-({_num(r['pulldown'])})", t["pulldown"])
    return out + clamp_lines(prefix, bt, die)


def clamp_lines(prefix: str, bt: dict, die: str) -> list[str]:
    """The always-on part of a buffer: clamps and ``C_comp``."""
    r, t = bt["refs"], bt["tables"]
    out: list[str] = []
    if t["power_clamp"]:
        out += _b_source(f"{prefix}pc", die, None,
                         f"({_num(r['power_clamp'])})-v({die})",
                         t["power_clamp"])
    if t["gnd_clamp"]:
        out += _b_source(f"{prefix}gc", die, None,
                         f"v({die})-({_num(r['gnd_clamp'])})", t["gnd_clamp"])
    if bt["c_comp"] > 0:
        out.append(f"C{prefix}comp {die} 0 {_num(bt['c_comp'])}")
    return out


def package_values(component, pin_name: str | None, corner: str) -> dict:
    """R/L/C between die and pin: the ``[Pin]`` row's own values where it
    states them, ``[Package]`` (this column, typ when NA) otherwise."""
    out = {"r": 0.0, "l": 0.0, "c": 0.0, "source": {}}
    if component is None:
        return out
    pin = component.pins.get(pin_name) if pin_name else None
    for key in ("r", "l", "c"):
        v_pin = getattr(pin, f"{key}_pin") if pin is not None else None
        if v_pin is not None:
            out[key] = v_pin
            out["source"][key] = f"[Pin] {pin.name} {key.upper()}_pin"
            continue
        pkg = component.package.get(f"{key}_pkg")
        if pkg is not None:
            v = pkg.get(corner)
            if v is None:
                v = pkg.typ
            if v is not None:
                out[key] = v
                out["source"][key] = f"[Package] {key.upper()}_pkg {corner}"
    return out


def package_lines(prefix: str, die: str, pin: str, pkg: dict) -> list[str]:
    """``die`` —R—L— ``pin``, ``C`` at ``pin``. Zero R and zero L are a
    short (a 1 µΩ resistor; ngspice refuses a zero-henry inductor)."""
    out = []
    if pkg["l"] > 0:
        mid = f"{prefix}pk"
        out.append(f"R{prefix}pkg {die} {mid} {_num(max(pkg['r'], 1e-6))}")
        out.append(f"L{prefix}pkg {mid} {pin} {_num(pkg['l'])}")
    else:
        out.append(f"R{prefix}pkg {die} {pin} {_num(max(pkg['r'], 1e-6))}")
    if pkg["c"] > 0:
        out.append(f"C{prefix}pkg {pin} 0 {_num(pkg['c'])}")
    return out


def swing_of(points: list[tuple[float, float]]) -> float:
    vs = [v for _, v in points]
    return max(vs) - min(vs)


def sample_error(sim_t: list[float], sim_v: list[float],
                 table: list[tuple[float, float]], t_offset: float = 0.0
                 ) -> dict:
    """Simulated V(t) against a V-t table at the table's own instants."""
    sim = list(zip(sim_t, sim_v, strict=True))
    errs = []
    for t, v in table:
        errs.append(_interp_hold(sim, t + t_offset) - v)
    swing = swing_of(table) or 1.0
    worst = max(range(len(errs)), key=lambda i: abs(errs[i]))
    return {"max_abs_v": abs(errs[worst]),
            "max_pct_of_swing": abs(errs[worst]) / swing * 100.0,
            "rms_pct_of_swing": math.sqrt(sum(e * e for e in errs)
                                          / len(errs)) / swing * 100.0,
            "worst_at_s": table[worst][0], "swing_v": swing,
            "points": len(table)}
