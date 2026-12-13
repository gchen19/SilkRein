"""Numbers a reflection estimate needs, derived from an IBIS model — SR-2593.

``analyze_reflection`` models a driver as a ramp behind one resistor and a
receiver as a capacitor. This module reduces an IBIS ``[Model]`` to exactly
those numbers, one corner at a time, and says where each came from:

* **swing** — the two levels the pad rests at with only the buffer on it
  (where the driving-high / driving-low currents cross zero). For a CMOS
  stage those are the ``[Pullup Reference]`` / ``[Pulldown Reference]``
  rails (``[Voltage Range]`` and 0 V when a reference keyword is absent);
  a stage that does not reach its rails is reported as such.
* **output impedance at the switching point** — the buffer's I-V curve is not
  a resistor, so the resistance depends on where it is read. It is read where
  the buffer actually sits while the edge is on the line: the intersection of
  the pull-up (rising) or pull-down (falling) curve, clamps included, with
  the load line of a transmission line of ``z0_ohm`` that still holds the
  previous logic level. The chord resistance there is the one Thevenin
  resistance that launches the same first step into that line as the table
  does — which is the quantity the reflection model consumes. (Checked
  against the files' own V-t tables: on six public vendor / sample files the
  launch level solved from the I-V tables lands on the settled level of the
  ``[Rising Waveform]`` into the same fixture within 1.2 % of the rail on
  all 204 model-corners, median 0.03 %.)
* **edge rate** — ``[Ramp]`` ``dt`` *is* the 20 %–80 % time (into
  ``R_load``); or the 20 %–80 % crossings of the ``[Rising Waveform]`` /
  ``[Falling Waveform]`` whose fixture is closest to the line.
* **receiver load** — ``C_comp``.

What it does **not** model is listed in :data:`NOT_MODELLED` and returned
with every result.
"""
from __future__ import annotations

import itertools

from silkroute.analysis.analysis.ibis import CORNERS, IbisError, IbisFile, IbisModel, TypMinMax

#: Named corners. ``typ`` / ``min`` / ``max`` read every keyword in that one
#: column, exactly as the file pairs them. ``fast`` / ``slow`` are the SI
#: composites: strongest drive + highest rail + fastest ramp into the
#: *smallest* die capacitance, and the reverse.
CORNER_COLUMNS = {
    "typ": {"iv": "typ", "voltage": "typ", "ramp": "typ", "c_comp": "typ"},
    "min": {"iv": "min", "voltage": "min", "ramp": "min", "c_comp": "min"},
    "max": {"iv": "max", "voltage": "max", "ramp": "max", "c_comp": "max"},
    "fast": {"iv": "max", "voltage": "max", "ramp": "max", "c_comp": "min"},
    "slow": {"iv": "min", "voltage": "min", "ramp": "min", "c_comp": "max"},
}

#: A linear 0→100 % ramp spends 60 % of its duration between 20 % and 80 %.
RAMP_20_80_FRACTION = 0.6

NOT_MODELLED = (
    "package parasitics (R_pkg/L_pkg/C_pkg, R_pin/L_pin/C_pin)",
    "driver C_comp (it is already inside the [Ramp] / waveform edge time)",
    "the shape of the edge (a linear ramp with the model's 20-80 % time)",
    "the I-V curve away from the first-step operating point (one resistor)",
    "receiver clamp currents ([GND Clamp] / [POWER Clamp])",
)

# Model types that can launch both edges by themselves.
_DRIVER_TYPES = {"output", "i/o", "3-state"}
_REFUSE_AS_DRIVER = {
    "input": "it is an input",
    "terminator": "it is a terminator",
    "series": "it is a series element",
    "series_switch": "it is a series switch",
    "open_drain": "an open-drain output cannot drive high; the rising edge "
                  "is set by the external pull-up, which is not in the model",
    "open_sink": "an open-sink output cannot drive high; the rising edge is "
                 "set by the external pull-up, which is not in the model",
    "i/o_open_drain": "an open-drain output cannot drive high; the rising "
                      "edge is set by the external pull-up",
    "i/o_open_sink": "an open-sink output cannot drive high; the rising edge "
                     "is set by the external pull-up",
    "open_source": "an open-source output cannot drive low; the level the "
                   "edge starts from is set by the external pull-down",
    "i/o_open_source": "an open-source output cannot drive low; the level "
                       "the edge starts from is set by the external pull-down",
}
# Keywords that make the tables an incomplete description of the buffer.
_REFUSE_KEYWORDS = {
    "[External Model]":
        "its behaviour is defined in another language (SPICE / VHDL-AMS / "
        "Verilog-AMS), not by the I-V and V-t tables",
}
_WARN_KEYWORDS = {
    "[Algorithmic Model]":
        "AMI equalisation is not modelled; only the analog tables are used",
    "[Add Submodel]":
        "the added submodel (dynamic clamp / bus hold / on-die termination) "
        "is not modelled",
    "[Driver Schedule]":
        "the multi-stage driver schedule is not modelled; the top-level "
        "tables are used as one stage",
    "[Receiver Thresholds]":
        "the receiver's Vinl / Vinh are used; its Vth and ac / dc "
        "thresholds are not",
}


def corner_columns(corner: str) -> dict:
    if corner not in CORNER_COLUMNS:
        msg = f"corner must be one of {sorted(CORNER_COLUMNS)}, got {corner!r}"
        raise IbisError(msg)
    return dict(CORNER_COLUMNS[corner])


def _pick(tmm: TypMinMax | None, column: str, what: str,
          notes: list[str]) -> float | None:
    """A column of a typ/min/max value, falling back to ``typ`` — out loud —
    when the file states ``NA`` for it."""
    if tmm is None:
        return None
    v = tmm.get(column)
    if v is None and column != "typ" and tmm.typ is not None:
        notes.append(f"{what}: {column} column is NA, typ used")
        return tmm.typ
    return v


def _c_comp(model: IbisModel, column: str, notes: list[str]) -> float | None:
    """The die capacitance: the sum of the ``C_comp_*`` split when the file
    states one (it then supersedes ``C_comp``, as ``ibis_buffer`` already
    reads it), else ``C_comp`` — SR-2636."""
    if not model.c_comp_split:
        return _pick(model.c_comp, column, "C_comp", notes)
    parts = [_pick(v, column, k, notes)
             for k, v in sorted(model.c_comp_split.items())]
    notes.append("C_comp: the sum of " + ", ".join(sorted(model.c_comp_split))
                 + " (the file's split die capacitance)")
    return sum(p for p in parts if p is not None)


def interp(points: list[tuple[float, float]], x: float) -> float:
    """Piecewise-linear ``y(x)``; beyond the table the end segment is
    extended (IBIS tables are meant to span −Vcc … 2·Vcc)."""
    if not points:
        return 0.0
    if len(points) == 1:
        return points[0][1]
    lo, hi = 0, len(points) - 1
    if x <= points[0][0]:
        hi = 1
    elif x >= points[-1][0]:
        lo = hi - 1
    else:
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if points[mid][0] <= x:
                lo = mid
            else:
                hi = mid
    (x0, y0), (x1, y1) = points[lo], points[hi]
    if x1 == x0:
        return y0
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def _iv_points(model: IbisModel, table: str, column: str,
               notes: list[str]) -> list[tuple[float, float]]:
    t = model.iv.get(table)
    if t is None:
        return []
    pts = t.column(column)
    if not pts and column != "typ":
        pts = t.column("typ")
        if pts:
            notes.append(f"[{table}]: {column} column is NA, typ used")
    return pts


def _references(model: IbisModel, column: str, notes: list[str]) -> dict:
    vr = model.ranges.get("voltage_range")
    v_rail = _pick(vr, column, "[Voltage Range]", notes)

    def ref(key: str, shown: str, default: float | None,
            default_name: str) -> tuple[float | None, str]:
        v = _pick(model.ranges.get(key), column, shown, notes)
        if v is not None:
            return v, shown
        return default, default_name

    pu, pu_src = ref("pullup_reference", "[Pullup Reference]",
                     v_rail, "[Voltage Range]")
    pd, pd_src = ref("pulldown_reference", "[Pulldown Reference]",
                     0.0, "0 V (no [Pulldown Reference])")
    pc, _ = ref("power_clamp_reference", "[POWER Clamp Reference]",
                v_rail, "[Voltage Range]")
    gc, _ = ref("gnd_clamp_reference", "[GND Clamp Reference]", 0.0, "0 V")
    return {"pullup": pu, "pullup_source": pu_src,
            "pulldown": pd, "pulldown_source": pd_src,
            "power_clamp": pc if pc is not None else pu,
            "gnd_clamp": gc if gc is not None else 0.0}


def pad_current(model: IbisModel, v_pad: float, *, state: str, column: str,
                refs: dict | None = None) -> float:
    """Current **into** the pad (IBIS sign) at pad voltage ``v_pad`` with the
    buffer driving ``state`` (``"high"`` or ``"low"``): the pull-up or
    pull-down table plus both clamps, each re-referenced from the
    table-relative voltage the file stores."""
    notes: list[str] = []
    refs = refs or _references(model, column, notes)
    total = 0.0
    if state == "high":
        total += interp(_iv_points(model, "pullup", column, notes),
                        refs["pullup"] - v_pad)
    else:
        total += interp(_iv_points(model, "pulldown", column, notes),
                        v_pad - refs["pulldown"])
    pc = _iv_points(model, "power_clamp", column, notes)
    if pc:
        total += interp(pc, refs["power_clamp"] - v_pad)
    gc = _iv_points(model, "gnd_clamp", column, notes)
    if gc:
        total += interp(gc, v_pad - refs["gnd_clamp"])
    return total


def _bisect(fn, lo: float, hi: float) -> float:
    flo = fn(lo)
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        fmid = fn(mid)
        if (fmid > 0) == (flo > 0):
            lo, flo = mid, fmid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return 0.5 * (lo + hi)


def _boundary(pred, lo: float, hi: float) -> float | None:
    """The voltage where ``pred`` flips between ``lo`` and ``hi``; ``None``
    when it holds the same value at both ends."""
    at_lo = pred(lo)
    if pred(hi) == at_lo:
        return None
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if pred(mid) == at_lo:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12:
            break
    return 0.5 * (lo + hi)


def static_levels(model: IbisModel, *, column: str) -> dict:
    """The levels the pad rests at with nothing but the buffer on it: where
    the driving-low and driving-high currents (clamps included) cross zero.

    For a rail-to-rail CMOS stage these are the two reference rails. They are
    solved rather than assumed because not every buffer is one: a charge-pump
    line driver rests below ground, and a buffer with an on-die pull-up or
    termination never reaches its rail. ``rail_to_rail`` says which case this
    is; the notes say by how much.
    """
    notes: list[str] = []
    refs = _references(model, column, notes)
    v_high, v_low = refs["pullup"], refs["pulldown"]
    out = {"ok": False, "refs": refs, "notes": notes,
           "v_high_ref": v_high, "v_low_ref": v_low}
    if v_high is None:
        out["error"] = (f"model {model.name}: no [Voltage Range] or [Pullup "
                        "Reference] — the high level is unknown")
        return out
    if v_high <= v_low:
        out["error"] = (f"model {model.name}: pull-up reference {v_high} V "
                        f"is not above pull-down reference {v_low} V")
        return out
    span = v_high - v_low
    lo, hi = v_low - span, v_high + span
    tol = 1e-15      # amps: "zero", with room for interpolation rounding
    for table in ("pullup", "pulldown"):
        if not _iv_points(model, table, column, notes):
            out["error"] = (
                f"model {model.name}: no [{table.capitalize()}] table — the "
                "resting levels of the stage cannot be found")
            return out
    # lowest pad voltage at which the high state stops sourcing current
    v_oh = _boundary(lambda v: pad_current(model, v, state="high",
                                           column=column, refs=refs) >= -tol,
                     lo, hi)
    # highest pad voltage at which the low state stops sinking current
    v_ol = _boundary(lambda v: pad_current(model, v, state="low",
                                           column=column, refs=refs) <= tol,
                     lo, hi)
    for shown, level in (("[Pullup]", v_oh), ("[Pulldown]", v_ol)):
        if level is None:
            out["error"] = (
                f"model {model.name}: the {shown} current ({column}) does "
                f"not cross zero between {lo:.4g} V and {hi:.4g} V — the "
                "stage has no resting level inside its own tables, so it is "
                "not a rail-referenced push-pull driver")
            return out
    # bisection lands within a picovolt of a rail it is converging on
    if abs(v_oh - v_high) < 1e-9:
        v_oh = v_high
    if abs(v_ol - v_low) < 1e-9:
        v_ol = v_low
    rail_to_rail = (abs(v_oh - v_high) <= 0.02 * span
                    and abs(v_ol - v_low) <= 0.02 * span)
    if not rail_to_rail:
        notes.append(
            f"not a rail-to-rail stage: it rests at {v_ol:.4g} V low / "
            f"{v_oh:.4g} V high against reference rails {v_low:.4g} V / "
            f"{v_high:.4g} V; the swing between the resting levels is used")
    out.update(ok=v_oh > v_ol, v_oh=v_oh, v_ol=v_ol,
               rail_to_rail=rail_to_rail)
    if v_oh <= v_ol:
        out["error"] = (f"model {model.name}: resting high level {v_oh:.4g} "
                        f"V is not above resting low level {v_ol:.4g} V")
    return out


def output_impedance(model: IbisModel, *, z0_ohm: float, column: str,
                     edge: str = "rising") -> dict:
    """Chord resistance of the driver at its first-step operating point on a
    ``z0_ohm`` line.

    Rising: the line rests at the low level ``V_ol``, so the pad sees ``Z0``
    to that level and the pull-up must source ``(V − V_ol)/Z0``. The pad
    voltage ``V*`` solving that against the table is the launched level, and
    ``R = (V_oh − V*) / I*`` — the resistance that, behind a ``V_ol → V_oh``
    step, launches the same ``V*``. Falling is the mirror image against the
    pull-down. ``V_ol`` / ``V_oh`` are :func:`static_levels` (the reference
    rails for a CMOS stage). Returns ``{ok, r_ohm, v_launch, i_launch_a, …}``
    or ``{ok: False, error}`` when the table cannot move the line at all.
    """
    lv = static_levels(model, column=column)
    if not lv["ok"]:
        return {"ok": False, "error": lv["error"]}
    notes: list[str] = list(lv["notes"])
    refs = lv["refs"]
    v_high, v_low = lv["v_oh"], lv["v_ol"]
    table = "pullup" if edge == "rising" else "pulldown"
    pts = _iv_points(model, table, column, [])

    if edge == "rising":
        # f(V) = current sourced by the buffer − current the line takes.
        def f(v: float) -> float:
            return (-pad_current(model, v, state="high", column=column,
                                 refs=refs) - (v - v_low) / z0_ohm)
        start_drive = f(v_low)
    else:
        def f(v: float) -> float:
            return ((v_high - v) / z0_ohm
                    - pad_current(model, v, state="low", column=column,
                                  refs=refs))
        start_drive = -f(v_high)
    if start_drive <= 0:
        return {"ok": False, "error":
                f"model {model.name}: the [{table.capitalize()}] table "
                f"({column}) carries no drive current at the far level — "
                "it cannot launch an edge"}
    v_star = _bisect(f, v_low, v_high)
    if edge == "rising":
        i_star = (v_star - v_low) / z0_ohm
        drop = v_high - v_star
        v_table = refs["pullup"] - v_star
    else:
        i_star = (v_high - v_star) / z0_ohm
        drop = v_star - v_low
        v_table = v_star - refs["pulldown"]
    if i_star <= 0:
        return {"ok": False, "error":
                f"model {model.name}: no launch current on a {z0_ohm} Ω line"}
    return {
        "ok": True,
        "edge": edge,
        "r_ohm": drop / i_star,
        "v_launch": v_star,
        "i_launch_a": i_star,
        "v_high": v_high,
        "v_low": v_low,
        "v_high_ref": lv["v_high_ref"],
        "v_low_ref": lv["v_low_ref"],
        "rail_to_rail": lv["rail_to_rail"],
        "z0_ohm": z0_ohm,
        "table": f"[{table.capitalize()}]",
        "table_voltage": v_table,
        "extrapolated": not (pts[0][0] <= v_table <= pts[-1][0]),
        "column": column,
        "notes": notes,
    }


def _crossing(points: list[tuple[float, float]], level: float,
              rising: bool) -> float | None:
    for (t0, v0), (t1, v1) in itertools.pairwise(points):
        hit = (v0 < level <= v1) if rising else (v0 > level >= v1)
        if hit:
            return t0 + (t1 - t0) * (level - v0) / (v1 - v0)
    return None


def waveform_edge(model: IbisModel, *, column: str, edge: str = "rising",
                  z0_ohm: float | None = None) -> dict | None:
    """20 %–80 % time of the V-t table whose fixture is closest to the line.

    Only tables measured into a resistive fixture tied to the rail the edge
    starts from are candidates (a rising edge into a ground-referenced
    ``R_fixture``) — the same condition ``[Ramp]`` is defined under. Returns
    ``None`` when the model has no such table.
    """
    waves = (model.rising_waveforms if edge == "rising"
             else model.falling_waveforms)
    best = None
    for w in waves:
        pts = w.column(column)
        if len(pts) < 2:
            continue
        v0, v1 = pts[0][1], pts[-1][1]
        swing = v1 - v0
        if (swing <= 0) if edge == "rising" else (swing >= 0):
            continue
        v_fix = w.fixture.get("v_fixture", 0.0)
        # The fixture must hold the pad at the level the edge starts from.
        if abs(v_fix - v0) > 0.2 * abs(swing):
            continue
        r_fix = w.fixture.get("r_fixture")
        score = abs((r_fix or 50.0) - (z0_ohm or 50.0))
        if best is None or score < best[0]:
            best = (score, w, pts, v0, swing)
    if best is None:
        return None
    _, w, pts, v0, swing = best
    rising = edge == "rising"
    t20 = _crossing(pts, v0 + 0.2 * swing, rising)
    t80 = _crossing(pts, v0 + 0.8 * swing, rising)
    if t20 is None or t80 is None or t80 <= t20:
        return None
    return {"t_20_80_s": t80 - t20, "swing_v": abs(swing),
            "fixture": dict(w.fixture), "samples": len(pts)}


def edge_time(model: IbisModel, *, column: str, edge: str = "rising",
              source: str = "ramp", z0_ohm: float | None = None) -> dict:
    """The 20 %–80 % edge time and where it came from.

    ``source="ramp"`` (default) reads ``[Ramp]``, which every IBIS driver
    must carry; ``"waveform"`` reads the V-t tables. Whichever is asked for,
    the other is reported next to it when the model has it, with the ratio —
    the two routinely differ, because ``[Ramp]`` is one straight line through
    a curve.
    """
    notes: list[str] = []
    out: dict = {"ok": False, "edge": edge, "column": column}
    ramp_s = None
    if model.ramp is not None:
        dt = model.ramp.dt_r if edge == "rising" else model.ramp.dt_f
        ramp_s = _pick(dt, column, "[Ramp]", notes)
        if ramp_s is not None:
            dv = model.ramp.dv_r if edge == "rising" else model.ramp.dv_f
            out["ramp"] = {
                "t_20_80_s": ramp_s,
                "dv_v": _pick(dv, column, "[Ramp]", []),
                "r_load_ohm": (model.ramp.r_load
                               if model.ramp.r_load is not None else 50.0),
            }
    wf = waveform_edge(model, column=column, edge=edge, z0_ohm=z0_ohm)
    if wf is not None:
        out["waveform"] = wf
    if ramp_s and wf:
        out["waveform_over_ramp"] = wf["t_20_80_s"] / ramp_s
    if source not in ("ramp", "waveform"):
        return {**out, "error":
                f"edge source must be 'ramp' or 'waveform', got {source!r}"}
    if source == "ramp":
        if not ramp_s:
            return {**out, "error":
                    f"model {model.name}: no usable [Ramp] dV/dt_"
                    f"{'r' if edge == 'rising' else 'f'}"}
        t = ramp_s
        out["source"] = "[Ramp] dV/dt_" + ("r" if edge == "rising" else "f")
    else:
        if wf is None:
            return {**out, "error":
                    f"model {model.name}: no [{edge.capitalize()} Waveform] "
                    "into a resistive fixture at the starting rail"}
        t = wf["t_20_80_s"]
        out["source"] = f"[{edge.capitalize()} Waveform]"
    out.update(ok=True, t_20_80_s=t,
               linear_ramp_0_100_s=t / RAMP_20_80_FRACTION, notes=notes)
    return out


def model_flags(model: IbisModel) -> dict:
    """``{refuse: [...], warn: [...]}`` — why the tables are not (all of) the
    buffer, each entry naming the keyword."""
    refuse, warn = [], []
    for kw in model.unsupported:
        if kw in _REFUSE_KEYWORDS:
            refuse.append(f"{kw}: {_REFUSE_KEYWORDS[kw]}")
        elif kw in _WARN_KEYWORDS:
            warn.append(f"{kw}: {_WARN_KEYWORDS[kw]}")
        else:
            refuse.append(f"{kw}: series / switch elements are not modelled")
    return {"refuse": refuse, "warn": warn}


def driver_numbers(model: IbisModel, *, z0_ohm: float, corner: str = "typ",
                   edge_source: str = "ramp") -> dict:
    """Everything the reflection model needs from a driving ``[Model]`` at
    one corner. ``{ok: False, error}`` names the keyword or ``Model_type``
    that makes the model unusable as a driver."""
    cols = corner_columns(corner)
    flags = model_flags(model)
    if flags["refuse"]:
        return {"ok": False, "error":
                f"model {model.name} is not supported — "
                + "; ".join(flags["refuse"])}
    mtype = (model.model_type or "").lower()
    if mtype in _REFUSE_AS_DRIVER:
        return {"ok": False, "error":
                f"model {model.name} (Model_type {model.model_type}) cannot "
                f"be the driver: {_REFUSE_AS_DRIVER[mtype]}"}
    if mtype not in _DRIVER_TYPES:
        return {"ok": False, "error":
                f"model {model.name}: Model_type {model.model_type!r} is not "
                f"supported as a driver (supported: {sorted(_DRIVER_TYPES)})"}
    rise = output_impedance(model, z0_ohm=z0_ohm, column=cols["iv"],
                            edge="rising")
    if not rise["ok"]:
        return rise
    # iv and voltage columns move together in every named corner, so the
    # references output_impedance read are this corner's.
    fall = output_impedance(model, z0_ohm=z0_ohm, column=cols["iv"],
                            edge="falling")
    edge = edge_time(model, column=cols["ramp"], edge="rising",
                     source=edge_source, z0_ohm=z0_ohm)
    if not edge["ok"]:
        return edge
    notes = list(rise["notes"]) + list(edge.get("notes", []))
    c_comp = _c_comp(model, cols["c_comp"], notes)
    return {
        "ok": True,
        "model": model.name,
        "model_type": model.model_type,
        "corner": corner,
        "columns": cols,
        "v_high": rise["v_high"],
        "v_high_source": (
            _references(model, cols["voltage"], [])["pullup_source"]
            if rise["rail_to_rail"] else "zero crossing of [Pullup] + clamps"),
        "rail_to_rail": rise["rail_to_rail"],
        "v_low": rise["v_low"],
        "source_impedance_ohm": rise["r_ohm"],
        "rising": rise,
        "falling": fall if fall["ok"] else {"ok": False,
                                            "error": fall["error"]},
        "edge": edge,
        "t_20_80_ps": edge["t_20_80_s"] * 1e12,
        "rise_time_ps": edge["linear_ramp_0_100_s"] * 1e12,
        "c_comp_pf": None if c_comp is None else c_comp * 1e12,
        "warnings": flags["warn"] + notes,
    }


def receiver_numbers(model: IbisModel, *, corner: str = "typ") -> dict:
    """The receiving ``[Model]`` as the reflection model sees it: ``C_comp``
    as a lumped load, plus the thresholds for the reader."""
    cols = corner_columns(corner)
    flags = model_flags(model)
    if flags["refuse"]:
        return {"ok": False, "error":
                f"model {model.name} is not supported — "
                + "; ".join(flags["refuse"])}
    mtype = (model.model_type or "").lower()
    if mtype in ("series", "series_switch"):
        return {"ok": False, "error":
                f"model {model.name} (Model_type {model.model_type}) is a "
                "series element, not a receiver"}
    notes: list[str] = []
    c_comp = _c_comp(model, cols["c_comp"], notes)
    if c_comp is None:
        return {"ok": False, "error":
                f"model {model.name} has no C_comp"}
    warn = list(flags["warn"]) + notes
    if mtype.startswith("output") or mtype in ("open_drain", "open_sink",
                                               "open_source"):
        warn.append(f"Model_type {model.model_type} is an output; its C_comp "
                    "is used as the load anyway")
    return {
        "ok": True,
        "model": model.name,
        "model_type": model.model_type,
        "corner": corner,
        "columns": cols,
        "load_cap_pf": c_comp * 1e12,
        "vinl": model.values.get("vinl"),
        "vinh": model.values.get("vinh"),
        "warnings": warn,
    }


def resolve_model(f: IbisFile, *, model: str | None = None,
                  pin: str | None = None,
                  component: str | None = None) -> dict:
    """Find the ``[Model]`` a request means.

    ``model`` names a ``[Model]`` (or a ``[Model Selector]``); ``pin`` names
    a ``[Pin]`` of ``component`` (default: the file's first). A pin whose
    model is a selector resolves to the selector's first entry — the IBIS
    default — unless ``model`` picks one of its entries; the choice and the
    alternatives are returned. Raises :class:`IbisError` naming what was not
    found.
    """
    info: dict = {"path": f.path}
    name = model
    if pin is not None:
        comp = f.component(component)
        p = comp.pins.get(pin)
        if p is None:
            by_signal = [q for q in comp.pins.values() if q.signal == pin]
            if len(by_signal) == 1:
                p = by_signal[0]
            else:
                msg = (f"[Component] {comp.name} has no pin {pin!r}"
                       + (f" ({len(by_signal)} pins carry that signal name)"
                       if by_signal else ""))
                raise IbisError(msg)
        info.update(component=comp.name, pin=p.name, signal=p.signal,
                    pin_model=p.model,
                    pin_rlc={"r_pin": p.r_pin, "l_pin": p.l_pin,
                             "c_pin": p.c_pin})
        if p.model.upper() in ("POWER", "GND", "NC"):
            msg = f"pin {p.name} ({p.signal}) is {p.model}, not a buffer"
            raise IbisError(msg)
        if p.model in f.model_selectors:
            options = [e[0] for e in f.model_selectors[p.model]]
            if not options:
                msg = f"[Model Selector] {p.model} is empty"
                raise IbisError(msg)
            if model is None:
                name = options[0]
                info["selector"] = {"name": p.model, "chosen": name,
                                    "by_default": True, "options": options}
            elif model in options:
                info["selector"] = {"name": p.model, "chosen": model,
                                    "by_default": False, "options": options}
            else:
                msg = (f"model {model!r} is not in [Model Selector] {p.model} "
                       f"of pin {p.name}; options: {options}")
                raise IbisError(msg)
        elif model is None:
            name = p.model
        elif model != p.model:
            msg = f"pin {p.name} uses model {p.model!r}, not {model!r}"
            raise IbisError(msg)
    elif name is None:
        msg = "give a model name or a pin"
        raise IbisError(msg)
    elif name in f.model_selectors and name not in f.models:
        options = [e[0] for e in f.model_selectors[name]]
        if not options:
            msg = f"[Model Selector] {name} is empty"
            raise IbisError(msg)
        info["selector"] = {"name": name, "chosen": options[0],
                            "by_default": True, "options": options}
        name = options[0]
    if name not in f.models:
        msg = (f"no [Model] {name!r} in {f.path or 'the file'}; it defines "
               f"{len(f.models)} models"
               + (f": {sorted(f.models)[:12]}" if f.models else ""))
        raise IbisError(msg)
    info["model"] = name
    return {"model": f.models[name], "info": info}


def all_corners(fn, **kwargs) -> dict:
    """``fn(corner=…)`` for typ / min / max — the per-corner table."""
    return {c: fn(corner=c, **kwargs) for c in CORNERS}
