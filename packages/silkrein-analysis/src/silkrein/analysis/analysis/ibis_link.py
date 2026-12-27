"""IBIS behavioural driver → line → IBIS receiver, in ngspice — SR-2634.

Three things, in the order a result is allowed to be trusted:

1. :func:`validate_fixtures` — the buffer (``ibis_buffer``) driven into each
   ``[Rising Waveform]`` / ``[Falling Waveform]`` table's own fixture
   (``R_fixture`` to ``V_fixture``, ``C_fixture``; no package, no line —
   the conditions the table was measured under) must reproduce that table.
   The error is reported per table as a percentage of the table's swing.
   With the two-waveform method the two tables that set ``K(t)`` are
   reproduced by construction up to the solve's discretisation, so what the
   check proves is the circuit — signs, rail references, ``C_comp`` handling,
   the ``pwl`` tables and the time step — not the model; a table that did
   not take part in the solve (a third fixture, or the other table under the
   single-waveform method) is reported as ``held_out``, the out-of-sample
   case.
2. :func:`line_from_board` — ``Z0`` / delay of a routed net from
   ``analysis.impedance.analyze_impedance`` (the accessor
   ``analyze_impedance_tool`` uses; SR-2554's single stackup accessor has not
   landed, so this is the substrate that tool assumes, and the result names
   it).
3. :func:`simulate_link` — the validated buffer, through its package, down
   an ideal lossless ``T`` line, into the receiver's package, ``C_comp`` and
   clamps; one edge per run, rising or falling, absolute voltages. Receiver
   thresholds (``Vinl`` / ``Vinh``) give a ring-back margin.
"""
from __future__ import annotations

import itertools
import shutil
import tempfile
from pathlib import Path

from silkrein.analysis import simulation
from silkrein.analysis.analysis.ibis import IbisError, IbisFile
from silkrein.analysis.analysis.ibis_buffer import (
    _interp_hold,
    _num,
    buffer_tables,
    clamp_lines,
    driver_lines,
    fixture_of,
    k_pwl,
    package_lines,
    package_values,
    sample_error,
    switching_coefficients,
)

#: Largest error, as % of a table's swing, at which a fixture counts as
#: reproduced. Measured on the hand-written model and six public vendor
#: files (``tests/test_ibis_link_2634.py``); see the test for the spread.
FIXTURE_TOLERANCE_PCT = 2.0

NOT_MODELLED = (
    ("the line is ideal and lossless (one Z0 and one delay; no skin or "
     "dielectric loss, no vias, no layer changes)"),
    "supply / ground bounce: the rails are ideal (no SSO)",
    "[Driver Schedule], [Add Submodel], [External Model], series elements",
    ("open-drain / open-source drivers (the external pull is not in the "
     "model)"),
    ("a fixture with L_fixture or R_dut / L_dut / C_dut (that table is not "
     "used)"),
)


def _run(lines: list[str], probes: list[str], *, step: float, stop: float,
         timeout_s: int, backend=None) -> dict:
    """Run a transient; ``{ok, t, <probe>: [...]}``."""
    backend = backend or simulation.SpiceBackend()
    avail = backend.available()
    if not avail["available"]:
        return {"ok": False, "error": avail["reason"]}
    workdir = Path(tempfile.mkdtemp(prefix="kicad_mcp_ibis_"))
    try:
        data = workdir / "out.data"
        cir = ["* kicad_mcp IBIS behavioural buffer", *lines,
               ".options reltol=1e-4 vntol=1e-7",
               ".control", "set filetype=ascii", "set wr_vecnames",
               "set wr_singlescale",
               f"tran {_num(step)} {_num(stop)} 0 {_num(step)}",
               f"wrdata {data} " + " ".join(f"v({p})" for p in probes),
               "quit", ".endc", ".end"]
        path = workdir / "ibis.cir"
        path.write_text("\n".join(cir) + "\n")
        run = backend.run(path, timeout_s=timeout_s)
        if not data.is_file():
            return {"ok": False, "error": "ngspice produced no output",
                    "stderr": (run.get("stderr") or "")[-800:]}
        header, rows = simulation._parse_wrdata(data)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    out: dict = {"ok": True, "t": [r[0] for r in rows]}
    for p in probes:
        col = header.index(f"v({p})")
        out[p] = [r[col] for r in rows]
    return out


def _min_dt(points: list[tuple[float, float]]) -> float:
    dts = [b[0] - a[0] for a, b in itertools.pairwise(points)
           if b[0] > a[0]]
    return min(dts) if dts else 1e-12


def validate_fixtures(model, corner: str = "typ", *, timeout_s: int = 60,
                      tolerance_pct: float = FIXTURE_TOLERANCE_PCT,
                      backend=None, only: list[int] | None = None) -> dict:
    """Drive every usable V-t table's fixture with the behavioural buffer
    and compare. ``{ok, passed, tolerance_pct, edges: {rising, falling},
    tables: [...]}``; ``passed`` needs every table within tolerance."""
    bt = buffer_tables(model, corner)
    lines: list[str] = []
    probes: list[str] = []
    jobs = []
    stop, step = 0.0, None
    ks = {}
    for edge in ("rising", "falling"):
        k = switching_coefficients(model, corner, edge, only=only)
        ks[edge] = k
        if not k["ok"]:
            continue
        waves = (model.rising_waveforms if edge == "rising"
                 else model.falling_waveforms)
        ku = list(zip(k["t"], k["ku"], strict=True))
        kd = list(zip(k["t"], k["kd"], strict=True))
        for i, w in enumerate(waves):
            pts = w.column(corner)
            fx = fixture_of(w, corner)
            if not fx["usable"] or len(pts) < 2:
                continue
            p = f"x{edge[0]}{i}"
            die = f"{p}die"
            lines += driver_lines(p, bt, die, ku, kd)
            lines.append(f"R{p}fix {die} {p}fv {_num(fx['r'])}")
            lines.append(f"V{p}fix {p}fv 0 {_num(fx['v'])}")
            if fx["c"] > 0:
                lines.append(f"C{p}fix {die} 0 {_num(fx['c'])}")
            probes.append(die)
            jobs.append((edge, i, pts, fx, i in k["waveforms_used"]))
            stop = max(stop, pts[-1][0], k["t"][-1])
            dt = _min_dt(pts)
            step = dt if step is None else min(step, dt)
    out: dict = {"corner": corner, "tolerance_pct": tolerance_pct,
                 "edges": {e: {"method": k.get("method"), "ok": k["ok"],
                               "error": k.get("error"),
                               "waveforms_used": k.get("waveforms_used"),
                               "k_range": k.get("k_range"),
                               "warnings": k.get("warnings", [])}
                           for e, k in ks.items()},
                 "tables": []}
    if not jobs:
        return {**out, "ok": True, "passed": False, "validated": False,
                "reason": "no V-t table to validate against"}
    run = _run(lines, probes, step=max(step / 4.0, 1e-14), stop=stop,
               timeout_s=timeout_s, backend=backend)
    if not run["ok"]:
        return {**out, "ok": False, "error": run["error"],
                "stderr": run.get("stderr")}
    worst = 0.0
    for (edge, i, pts, fx, in_solve), die in zip(jobs, probes, strict=True):
        err = sample_error(run["t"], run[die], pts)
        row = {"edge": edge, "table": i + 1, "r_fixture": fx["r"],
               "v_fixture": fx["v"], "in_k_solve": in_solve,
               "held_out": not in_solve, **{k: (round(v, 4)
                                               if isinstance(v, float) else v)
                                           for k, v in err.items()}}
        row["within_tolerance"] = err["max_pct_of_swing"] <= tolerance_pct
        out["tables"].append(row)
        if in_solve:
            worst = max(worst, err["max_pct_of_swing"])
    in_solve_rows = [r for r in out["tables"] if r["in_k_solve"]]
    out["worst_pct_of_swing"] = round(worst, 4)
    out["passed"] = bool(in_solve_rows) and all(
        r["within_tolerance"] for r in in_solve_rows)
    out["validated"] = True
    return {**out, "ok": True}


# --- the board line ---------------------------------------------------------

_STACKUP_LABEL = {
    "board": "board (stackup)",
    "argument": "caller (dielectric_height_mm / eps_r)",
}


def line_from_board(pcb_path: str, net: str, **impedance_kwargs) -> dict:
    """``{ok, z0_ohm, delay_ps, length_mm, eps_eff, layer, kind, substrate,
    stackup_source, …}`` of a routed net, from ``analyze_impedance``."""
    from silkrein.analysis.analysis.impedance import analyze_impedance
    try:
        rep = analyze_impedance(pcb_path, targets={net: 50.0},
                                include_power=True, **impedance_kwargs)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"cannot read {pcb_path}: {exc}"}
    rows = [r for r in rep["nets"] if r["net"] == net
            or r["net"].lstrip("/") == net.lstrip("/")]
    if not rows:     # a bare name matches one hierarchical net
        rows = [r for r in rep["nets"]
                if r["net"].rsplit("/", 1)[-1] == net.rsplit("/", 1)[-1]]
        if len(rows) > 1:
            return {"ok": False, "error":
                    f"net {net!r} matches {len(rows)} nets: "
                    f"{sorted(r['net'] for r in rows)} — give the full name"}
    if not rows:
        why = [w for w in rep.get("warnings", []) if repr(net) in w]
        return {"ok": False, "error":
                f"net {net!r} has no routed track on {pcb_path}"
                + (f" ({why[0]})" if why else "")}
    r = rows[0]
    # SR-3120 / SR-3147: the line's impedance and delay — under the solder mask
    # where the board's stackup declares one (``impedance_basis`` and
    # ``delay_basis`` say which; the bare-copper figures ride beside them).
    # SR-3150: a net under a solder-mask opening is two sections. ``z0_ohm`` is
    # the LONGER section's (``impedance_basis``), the delay is the sum of both
    # (``delay_line_ps``), and the step between them is said, not simulated.
    masked = r.get("impedance_basis") == "masked"
    slow = r.get("delay_basis") in ("masked", "mixed")
    slow_eps = slow and masked
    out = {
        "ok": True, "source": "board", "pcb": str(pcb_path), "net": r["net"],
        "z0_ohm": r["z0_masked_ohm"] if masked else r["z0_ohm"],
        **({"impedance_basis": r["impedance_basis"]} if "impedance_basis" in r else {}),
        **({"z0_bare_ohm": r["z0_ohm"]} if masked else {}),
        "delay_ps": r.get("delay_line_ps", r["delay_masked_ps"] if slow else r["delay_ps"]),
        **({"delay_basis": r["delay_basis"]} if "delay_basis" in r else {}),
        **({"delay_bare_ps": r["delay_ps"], "eps_eff_bare": r["eps_eff"]} if slow else {}),
        "length_mm": r["length_mm"],
        "eps_eff": r["eps_eff_masked"] if slow_eps else r["eps_eff"],
        **{k: r[k] for k in ("mask_coverage", "mask_open_length_mm",
                             "mask_covered_length_mm", "mask_partly_open_length_mm",
                             "other_section") if k in r},
        "layer": r["layer"], "kind": r["kind"], "width_mm": r["width_mm"],
        "substrate": {"height_mm": r["height_mm"], "eps_r": r["eps_r"]},
        "stackup_source": _STACKUP_LABEL.get(rep["stackup_source"],
                                             rep["stackup_source"]),
        "accessor": "analysis.impedance.analyze_impedance (the "
                    "analyze_impedance_tool accessor, on "
                    "resolve_board_stackup)",
        "warnings": [],
    }
    if rep.get("stackup_note"):      # an assumed stack is never silent (SR-2886)
        out["stackup_note"] = rep["stackup_note"]
        out["warnings"].append(rep["stackup_note"])
    if "other_section" in r:
        o = r["other_section"]
        out["warnings"].append(
            f"net {r['net']} runs {r['mask_open_length_mm']} mm under a "
            f"solder-mask opening (bare copper) and the rest under the mask: "
            f"the line is simulated as ONE section at {out['z0_ohm']} ohm "
            f"({r['impedance_basis']}, the longer section) with the two "
            f"sections' delays summed; the {o['length_mm']} mm {o['basis']} "
            f"section at {o['z0_ohm']} ohm and the step between them are not "
            f"simulated")
    for key in ("reason", "reference_note"):       # #861: another width, no plane
        if r["status"] != "outside_model_range" and key in r:
            out["warnings"].append(f"net {r['net']}: {r[key]}; it is modelled at "
                                   f"{out['z0_ohm']} ohm throughout")
    if r.get("multi_layer"):
        out["warnings"].append(
            f"net {r['net']} is routed on more than one layer; the whole "
            f"length is modelled at the {r['layer']} Z0 and vias are not "
            "modelled")
    return out


# --- driver → line → receiver ---------------------------------------------

def _thresholds(model, corner: str) -> dict:
    spec = model.model_spec
    out = {}
    for key in ("vinl", "vinh"):
        shown = key.capitalize()
        tmm = spec.get(shown) or spec.get(key) or spec.get(key.upper())
        v = tmm.get(corner) if tmm is not None else None
        if v is not None:
            out[key], out[f"{key}_source"] = v, f"[Model Spec] {shown} {corner}"
        elif key in model.values:
            out[key], out[f"{key}_source"] = model.values[key], shown
    return out


def _crossing_time(t, v, level, rising, after=0.0):
    for i in range(1, len(t)):
        if t[i] < after:
            continue
        a, b = v[i - 1], v[i]
        if (a < level <= b) if rising else (a > level >= b):
            return t[i - 1] + (t[i] - t[i - 1]) * (level - a) / (b - a)
    return None


def _edge_metrics(t, v, *, edge: str, t_edge: float, th: dict,
                  v_low: float, v_high: float) -> dict:
    rising = edge == "rising"
    vmax, vmin = max(v), min(v)
    out = {"v_max": round(vmax, 4), "v_min": round(vmin, 4),
           "v_final": round(v[-1], 4),
           "overshoot_v": round(vmax - v_high, 4) if rising else None,
           "undershoot_v": round(v_low - vmin, 4) if not rising else None}
    level = th.get("vinh" if rising else "vinl")
    if level is None:
        out["threshold"] = None
        return out
    tc = _crossing_time(t, v, level, rising, after=t_edge)
    out["threshold"] = {"level_v": level,
                        "source": th.get(("vinh" if rising else "vinl")
                                         + "_source")}
    if tc is None:
        out.update(crosses_threshold=False, margin_v=None,
                   verdict="never crosses "
                   + ("Vinh" if rising else "Vinl"))
        return out
    after = [x for tt, x in zip(t, v, strict=True) if tt >= tc]
    # Ring-back margin: how far the signal stays beyond the threshold after
    # the edge has first turned round (its first local extreme past the
    # crossing) — negative means it re-enters the undefined band. The edge
    # itself, which passes through the threshold on its way, is excluded.
    sgn = 1.0 if rising else -1.0
    turn = next((i for i in range(1, len(after))
                 if sgn * (after[i] - after[i - 1]) < 0), None)
    if turn is None:
        margin = sgn * (after[-1] - level)
    else:
        rest = after[turn:]
        margin = (min(rest) - level) if rising else (level - max(rest))
    out.update(crosses_threshold=True,
               t_cross_ps=round((tc - t_edge) * 1e12, 2),
               margin_v=round(margin, 4),
               verdict="ok" if margin >= 0 else "ring-back into the "
               "threshold band")
    return out


def simulate_link(*, drv_model, drv_component, drv_pin: str | None,
                  rcv_model=None, rcv_component=None, rcv_pin=None,
                  z0_ohm: float, delay_ps: float, corner: str = "typ",
                  edges: tuple[str, ...] = ("rising", "falling"),
                  package: bool = True, load_ohm: float | None = None,
                  timeout_s: int = 60, backend=None,
                  keep_raw: bool = False) -> dict:
    """One run per edge of the behavioural driver down a ``z0_ohm`` /
    ``delay_ps`` line. Returns ``{ok, edges: {edge: {...}}, ...}``."""
    bt = buffer_tables(drv_model, corner)
    rbt = buffer_tables(rcv_model, corner) if rcv_model is not None else None
    dpkg = (package_values(drv_component, drv_pin, corner) if package
            else {"r": 0.0, "l": 0.0, "c": 0.0, "source": {}})
    rpkg = (package_values(rcv_component, rcv_pin, corner)
            if package and rcv_model is not None
            else {"r": 0.0, "l": 0.0, "c": 0.0, "source": {}})
    td = delay_ps * 1e-12
    ks = {e: switching_coefficients(drv_model, corner, e)
          for e in ("rising", "falling")}
    for k in ks.values():
        if not k["ok"]:
            raise IbisError(k["error"])
    k_dur = max(ks["rising"]["duration_s"], ks["falling"]["duration_s"])
    th = _thresholds(rcv_model, corner) if rcv_model is not None else {}
    refs = bt["refs"]
    out_edges = {}
    for edge in edges:
        t_edge = 1e-12
        stop = t_edge + k_dur + 24.0 * td
        kp = k_pwl([(t_edge, edge)], ks["rising"], ks["falling"], stop,
                   initial="low" if edge == "rising" else "high")
        lines = driver_lines("d", bt, "ddie", kp["ku"], kp["kd"])
        lines += package_lines("d", "ddie", "dpin", dpkg)
        lines.append(f"T1 dpin 0 rpin 0 Z0={_num(z0_ohm)} TD={_num(td)}")
        if rbt is not None:
            lines += package_lines("r", "rdie", "rpin", rpkg)
            lines += clamp_lines("r", rbt, "rdie")
        else:
            lines.append("Rrxnull rpin rdie 1e-6")
        lines.append(f"Rrxload rdie 0 {_num(load_ohm or 1e9)}")
        # The K sources' breakpoints set ngspice's step through the edge;
        # this caps it elsewhere (the line's ringing).
        step = min(td / 40.0, k_dur / 400.0)
        run = _run(lines, ["rdie", "dpin"], step=max(step, 1e-14),
                   stop=stop, timeout_s=timeout_s, backend=backend)
        if not run["ok"]:
            return {"ok": False, "error": run["error"],
                    "stderr": run.get("stderr")}
        t, v = run["t"], run["rdie"]
        n = len(t)
        stride = max(1, n // 80)
        out_edges[edge] = {
            **_edge_metrics(t, v, edge=edge, t_edge=t_edge, th=th,
                            v_low=refs["pulldown"], v_high=refs["pullup"]),
            "t_edge_ps": round(t_edge * 1e12, 3),
            "v_launch_pin": round(_interp_hold(
                list(zip(t, run["dpin"], strict=True)),
                t_edge + min(k_dur, 2 * td) * 0.999), 4),
            "k_method": ks[edge]["method"],
            "samples": n,
            **({"raw": {"t": t, "v_rx": v, "v_tx_pin": run["dpin"]}}
               if keep_raw else {}),
            "waveform_points": [{"t_ps": round(t[i] * 1e12, 3),
                                 "v_rx": round(v[i], 4),
                                 "v_tx_pin": round(run["dpin"][i], 4)}
                                for i in range(0, n, stride)],
        }
    return {
        "ok": True, "corner": corner, "z0_ohm": z0_ohm,
        "delay_ps": round(delay_ps, 3),
        "driver_package": dpkg, "receiver_package": rpkg,
        "rails": {"pullup": refs["pullup"], "pulldown": refs["pulldown"]},
        "thresholds": th, "edges": out_edges,
    }


def resolve_side(f: IbisFile, spec: dict):
    """(model, component, pin name) for a ``{path, pin | model,
    component}`` spec already parsed into ``f``."""
    from silkrein.analysis.analysis.ibis_derive import resolve_model
    res = resolve_model(f, model=spec.get("model"), pin=spec.get("pin"),
                        component=spec.get("component"))
    info = res["info"]
    comp = None
    if info.get("component"):
        comp = f.component(info["component"])
    elif f.components:
        comp = f.component(spec.get("component"))
    return res["model"], comp, info.get("pin"), info


# --- the tool ---------------------------------------------------------------

_SPEC_KEYS = {"path", "pin", "model", "component"}


def _side(spec, role: str):
    from silkrein.analysis.analysis.ibis import parse_ibis
    if not isinstance(spec, dict):
        msg = f"{role}_ibis must be a dict {{path, pin | model, component?}}"
        raise IbisError(msg)
    unknown = set(spec) - _SPEC_KEYS
    if unknown:
        msg = (f"{role}_ibis: unknown key(s) {sorted(unknown)}; known: "
               f"{sorted(_SPEC_KEYS)}")
        raise IbisError(msg)
    if not spec.get("path") or not (spec.get("pin") or spec.get("model")):
        msg = f"{role}_ibis needs 'path' and 'pin' or 'model'"
        raise IbisError(msg)
    f = parse_ibis(spec["path"])
    model, comp, pin, info = resolve_side(f, spec)
    from silkrein.analysis.analysis.ibis_derive import model_flags
    flags = model_flags(model)
    if flags["refuse"]:
        msg = f"model {model.name} is not supported — " + "; ".join(
            flags["refuse"])
        raise IbisError(msg)
    return f, model, comp, pin, info, flags["warn"]


def _check_driver_type(model) -> None:
    from silkrein.analysis.analysis.ibis_derive import _DRIVER_TYPES, _REFUSE_AS_DRIVER
    mtype = (model.model_type or "").lower()
    if mtype in _REFUSE_AS_DRIVER:
        msg = (f"model {model.name} (Model_type {model.model_type}) cannot be "
               f"the driver: {_REFUSE_AS_DRIVER[mtype]}")
        raise IbisError(msg)
    if mtype not in _DRIVER_TYPES:
        msg = (f"model {model.name}: Model_type {model.model_type!r} is not "
               f"supported as a driver (supported: {sorted(_DRIVER_TYPES)})")
        raise IbisError(msg)


class _Refused(Exception):
    """A result that ends the analysis: ``ok: False`` plus what is known."""

    def __init__(self, result: dict) -> None:
        super().__init__(result.get("error"))
        self.result = result


def _caller_line(z0_ohm, delay_ps, length_mm, eps_eff) -> dict:
    if z0_ohm is None or z0_ohm <= 0:
        return {"ok": False, "error":
                "give z0_ohm (> 0) with delay_ps or length_mm + eps_eff, or "
                "pcb_path + net"}
    if delay_ps is None:
        if length_mm is None or eps_eff is None:
            return {"ok": False, "error":
                    "provide delay_ps, or length_mm + eps_eff"}
        delay_ps = simulation.line_delay_ps(length_mm, eps_eff)
    if delay_ps <= 0:
        return {"ok": False, "error": "line delay must be > 0"}
    return {"ok": True, "source": "caller", "z0_ohm": z0_ohm,
            "delay_ps": delay_ps, "length_mm": length_mm, "eps_eff": eps_eff,
            "warnings": []}


def resolve_line(*, z0_ohm=None, delay_ps=None, length_mm=None, eps_eff=None,
                 pcb_path=None, net=None, impedance_kwargs=None) -> dict:
    """The line from the board (``pcb_path`` + ``net``) or from the caller
    (``z0_ohm`` + ``delay_ps`` or ``length_mm`` + ``eps_eff``) — not both."""
    if not (pcb_path or net):
        return _caller_line(z0_ohm, delay_ps, length_mm, eps_eff)
    typed = [k for k, v in (("z0_ohm", z0_ohm), ("delay_ps", delay_ps),
                            ("length_mm", length_mm), ("eps_eff", eps_eff))
             if v is not None]
    if not (pcb_path and net):
        return {"ok": False, "error": "give pcb_path and net together"}
    if typed:
        return {"ok": False, "error":
                f"the board supplies the line; do not also pass "
                f"{', '.join(typed)}"}
    return line_from_board(pcb_path, net, **(impedance_kwargs or {}))


def _validated(dm, corner: str, timeout_s: int, result: dict,
               warnings: list[str]) -> dict:
    """The fixture check; raises :class:`_Refused` unless it passed (or
    there was no V-t table to check, which is a warning)."""
    val = validate_fixtures(dm, corner, timeout_s=timeout_s,
                            tolerance_pct=FIXTURE_TOLERANCE_PCT)
    result["validation"] = val
    result["driver"]["k_methods"] = {e: v["method"]
                                     for e, v in val["edges"].items()}
    if not val["ok"]:
        raise _Refused({**result, "ok": False, "error": val["error"]})
    for e, v in val["edges"].items():
        if not v["ok"]:
            raise _Refused({**result, "ok": False, "error": v["error"]})
        warnings += [f"{e} K: {w}" for w in v["warnings"]]
    if val["validated"] and not val["passed"]:
        bad = [r for r in val["tables"] if r["in_k_solve"]
               and not r["within_tolerance"]]
        raise _Refused({**result, "ok": False, "error":
                        f"model {dm.name} ({corner}) does not reproduce its "
                        f"own V-t fixture(s) within {val['tolerance_pct']} % "
                        "of the swing: " + ", ".join(
                            f"{r['edge']} #{r['table']} "
                            f"{r['max_pct_of_swing']:.2f} %" for r in bad)
                        + " — not used on a line"})
    if not val["validated"]:
        warnings.append(f"model {dm.name}: {val.get('reason')} — the edge is "
                        "the [Ramp] estimate and is NOT validated")
    return val


def _receiver(rside, result: dict, warnings: list[str]):
    if rside is None:
        warnings.append("no receiver_ibis: the far end is open (1 GΩ), no "
                        "clamps, no C_comp, no thresholds")
        return None, None, None
    rf, rm, rc, rp, rinfo, rwarn = rside
    warnings += list(rwarn) + [f"receiver file: {w}" for w in rf.warnings[:5]]
    mt = (rm.model_type or "").lower()
    if mt.startswith("output") or mt == "3-state":
        warnings.append(f"receiver Model_type {rm.model_type}: only its "
                        "clamps and C_comp are used (the driver is off)")
    result["receiver"] = {**rinfo, "model_type": rm.model_type}
    return rm, rc, rp


def _open_sides(driver_ibis, receiver_ibis, corner: str):
    try:
        df, dm, dc, dp, dinfo, dwarn = _side(driver_ibis, "driver")
        _check_driver_type(dm)
        buffer_tables(dm, corner)          # refuses a composite corner
        rside = (_side(receiver_ibis, "receiver")
                 if receiver_ibis is not None else None)
    except IbisError as exc:
        raise _Refused({"ok": False, "error": str(exc)}) from exc
    return (df, dm, dc, dp, dinfo, dwarn), rside


def _analyze(*, driver_ibis, receiver_ibis, line_kw: dict, corner: str,
             edge: str, package: bool, timeout_s: int) -> dict:
    edges = {"both": ("rising", "falling"), "rising": ("rising",),
             "falling": ("falling",)}.get(edge)
    if edges is None:
        raise _Refused({"ok": False, "error":
                        "edge must be 'rising', 'falling' or 'both', got "
                        f"{edge!r}"})
    (df, dm, dc, dp, dinfo, dwarn), rside = _open_sides(
        driver_ibis, receiver_ibis, corner)
    line = resolve_line(**line_kw)
    if not line["ok"]:
        raise _Refused(line)
    warnings = list(dwarn) + list(line.get("warnings", []))
    warnings += [f"driver file: {w}" for w in df.warnings[:5]]
    result: dict = {"corner": corner, "line": line,
                    "not_modelled": list(NOT_MODELLED),
                    "driver": {**dinfo, "model_type": dm.model_type}}
    _validated(dm, corner, timeout_s, result, warnings)
    rm, rc, rp = _receiver(rside, result, warnings)
    sim = simulate_link(drv_model=dm, drv_component=dc, drv_pin=dp,
                        rcv_model=rm, rcv_component=rc, rcv_pin=rp,
                        z0_ohm=line["z0_ohm"], delay_ps=line["delay_ps"],
                        corner=corner, edges=edges, package=package,
                        timeout_s=timeout_s)
    if not sim["ok"]:
        raise _Refused({**result, **sim})
    result.update({k: v for k, v in sim.items() if k != "ok"})
    result["driver"]["package"] = sim["driver_package"]
    result["warnings"] = warnings
    result["ok"] = True
    return result


def analyze_ibis_link(*, driver_ibis: dict, receiver_ibis: dict | None = None,
                      z0_ohm=None, delay_ps=None, length_mm=None,
                      eps_eff=None, pcb_path=None, net=None,
                      corner: str = "typ", edge: str = "both",
                      package: bool = True, timeout_s: int = 60,
                      impedance_kwargs: dict | None = None) -> dict:
    """Validate the driver against its own V-t fixtures, then run it down
    the line into the receiver. Refuses (``ok: False`` with the validation
    table) when a fixture is not reproduced within
    :data:`FIXTURE_TOLERANCE_PCT`."""
    line_kw = {"z0_ohm": z0_ohm, "delay_ps": delay_ps,
               "length_mm": length_mm, "eps_eff": eps_eff,
               "pcb_path": pcb_path, "net": net,
               "impedance_kwargs": impedance_kwargs}
    try:
        return _analyze(driver_ibis=driver_ibis, receiver_ibis=receiver_ibis,
                        line_kw=line_kw, corner=corner, edge=edge,
                        package=package, timeout_s=timeout_s)
    except _Refused as stop:
        return stop.result
    except IbisError as exc:
        return {"ok": False, "error": str(exc)}
