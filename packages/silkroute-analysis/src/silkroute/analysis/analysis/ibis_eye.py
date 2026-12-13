"""Channel / eye simulation: IBIS driver → lossy board line → IBIS
receiver, PRBS excitation, in ngspice — SR-2633.

The pieces, each checked before an eye number is reported:

* **driver** — the SR-2634 behavioural buffer (``ibis_buffer``), its K(t)
  tables replayed at every transition of the bit pattern, validated against
  its own V-t fixtures (``ibis_link.validate_fixtures``) first. An ideal
  linear driver (a PWL source behind a resistor) exists for the closed-form
  checks.
* **line** — ``lossy_line``: an RLGC ladder with skin-effect and
  dielectric-loss branches, checked per run by an ngspice AC sweep of the
  same ladder against the closed-form attenuation at the pattern's Nyquist
  frequency (:func:`check_line`).
* **receiver** — clamps, ``C_comp`` and package of the receiving model;
  thresholds from ``[Model Spec]`` / ``Vinl`` / ``Vinh``.
* **eye** — the receiver waveform folded at the unit interval: eye height
  (inner opening at the best sampling phase) and eye width (the span of
  phases where every 1 is above the high threshold and every 0 below the
  low one).
"""
from __future__ import annotations

import bisect
import math

from silkroute.analysis.analysis.ibis_buffer import (
    _num,
    _vsrc_pwl,
    buffer_tables,
    clamp_lines,
    driver_lines,
    k_pwl,
    package_lines,
    package_values,
    switching_coefficients,
)
from silkroute.analysis.analysis.ibis_link import _run
from silkroute.analysis.analysis.lossy_line import (
    alpha_closed_form,
    fit_cells,
    ladder_lines,
    per_metre,
    sections_for,
)

#: The ladder's AC loss must agree with the closed form within this (as a
#: fraction of the closed-form dB loss) at the check frequency.
LINE_TOLERANCE = 0.05


def prbs(order: int = 7, n_bits: int | None = None, seed: int = 0x7F
         ) -> list[int]:
    """PRBS-7 (x⁷ + x⁶ + 1), -9 (x⁹ + x⁵ + 1) or -15 (x¹⁵ + x¹⁴ + 1) from
    a Fibonacci LFSR; one full period unless ``n_bits`` is given."""
    taps = {7: (7, 6), 9: (9, 5), 15: (15, 14)}
    if order not in taps:
        msg = f"PRBS order must be one of {sorted(taps)}, got {order}"
        raise ValueError(msg)
    a, b = taps[order]
    state = seed & ((1 << order) - 1) or 1
    n = n_bits if n_bits is not None else (1 << order) - 1
    out = []
    for _ in range(n):
        bit = ((state >> (a - 1)) ^ (state >> (b - 1))) & 1
        state = ((state << 1) | bit) & ((1 << order) - 1)
        out.append(bit)
    return out


def trim_settled(k: dict, tol: float = 1e-3) -> dict:
    """A K table cut after the last instant it is more than ``tol`` from
    its final value — the fixture's slow RC tail adds nothing to K."""
    ku, kd = k["ku"], k["kd"]
    last = 0
    for i in range(len(ku)):
        if abs(ku[i] - ku[-1]) > tol or abs(kd[i] - kd[-1]) > tol:
            last = i
    end = min(len(ku), last + 2)
    out = dict(k)
    out.update(t=k["t"][:end], ku=ku[:end], kd=kd[:end])
    out["settled_s"] = out["t"][-1] - out["t"][0]
    return out


def edge_time(kr: dict, kf: dict) -> float:
    """The faster of the two edges' K 10-90 % transition times — what
    sets the ladder's section count and the time step."""
    def t1090(k):
        ys = k["ku"]
        lo, hi = ys[0], ys[-1]
        a = next((t for t, y in zip(k["t"], ys, strict=True)
                  if abs(y - lo) >= 0.1 * abs(hi - lo)), k["t"][0])
        b = next((t for t, y in zip(k["t"], ys, strict=True)
                  if abs(y - lo) >= 0.9 * abs(hi - lo)), k["t"][-1])
        return max(b - a, 1e-12)
    return min(t1090(kr), t1090(kf))


def bit_edges(bits: list[int], ui: float, t0: float
              ) -> list[tuple[float, str]]:
    edges, prev = [], 0
    for n, b in enumerate(bits):
        if b != prev:
            edges.append((t0 + n * ui, "rising" if b else "falling"))
        prev = b
    return edges


# --- the line ---------------------------------------------------------------

def line_params(*, z0_ohm: float, eps_eff: float, length_mm: float,
                width_mm: float, thickness_mm: float, tan_d: float) -> dict:
    p = per_metre(z0_ohm=z0_ohm, eps_eff=eps_eff, width_mm=width_mm,
                  thickness_mm=thickness_mm, tan_d=tan_d)
    p["length_m"] = length_mm * 1e-3
    p["delay_s"] = p["length_m"] / p["v"]
    return p


def check_line(p: dict, sections: int, f_hz: float, *, timeout_s: int = 60,
               lossless: bool = False) -> dict:
    """ngspice AC of the ladder between two ``Z0`` terminations against the
    closed-form attenuation at ``f_hz`` (and its DC divider)."""
    lines = ["V1 s 0 AC 1", f"Rs s a {_num(p['z0'])}"]
    lines += ladder_lines("w", "a", "b", p=p, length_m=p["length_m"],
                          sections=sections, lossless=lossless)
    lines += [f"RL b 0 {_num(p['z0'])}"]
    import shutil
    import tempfile
    from pathlib import Path

    from silkroute.analysis import simulation
    backend = simulation.SpiceBackend()
    if not backend.available()["available"]:
        return {"ok": False, "error": "ngspice not available"}
    work = Path(tempfile.mkdtemp(prefix="kicad_mcp_line_"))
    try:
        data = work / "ac.data"
        cir = work / "ac.cir"
        cir.write_text("\n".join(
            ["* lossy line check", *lines, ".control", "set filetype=ascii",
             "set wr_vecnames", "set wr_singlescale",
             f"ac lin 3 {_num(f_hz)} {_num(f_hz * 1.0001)}",
             f"wrdata {data} vm(b)", "quit", ".endc", ".end"]) + "\n")
        backend.run(cir, timeout_s=timeout_s)
        if not data.is_file():
            return {"ok": False, "error": "ngspice AC produced no output"}
        header, rows = simulation._parse_wrdata(data)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    vm = rows[0][header.index("vm(b)")]
    got_db = -20.0 * math.log10(2.0 * vm)
    want = 0.0 if lossless else alpha_closed_form(p, f_hz)["db_per_m"] \
        * p["length_m"]
    rel = abs(got_db - want) / want if want > 0 else abs(got_db)
    return {"ok": True, "f_hz": f_hz, "ladder_db": round(got_db, 4),
            "closed_form_db": round(want, 4),
            "rel_error": round(rel, 4),
            "within_tolerance": rel <= LINE_TOLERANCE if want > 0
            else abs(got_db) < 0.05,
            "tolerance": LINE_TOLERANCE}


# --- the channel ------------------------------------------------------------

def _ideal_driver_lines(bits, ui, t0, *, v_high, v_low, r_ohm, rise_s,
                        node) -> list[str]:
    pts = [(0.0, v_low)]
    level = v_low
    for t_e, edge in bit_edges(bits, ui, t0):
        target = v_high if edge == "rising" else v_low
        pts += [(t_e, level), (t_e + rise_s, target)]
        level = target
    return [*_vsrc_pwl("idl", "isrc", pts), f"Ridl isrc {node} {_num(r_ohm)}"]


def simulate_channel(*, bits: list[int], ui_s: float, line: dict,
                     driver: dict, receiver: dict | None = None,
                     termination: dict | None = None, corner: str = "typ",
                     lossless: bool = False, timeout_s: int = 300,
                     rise_hint_s: float | None = None) -> dict:
    """One transient of the pattern. ``driver`` is ``{"kind": "ibis",
    "model", "component", "pin", "package"}`` or ``{"kind": "ideal",
    "v_high", "v_low", "r_ohm", "rise_s"}``; ``receiver`` is ``{"model",
    "component", "pin", "package"}`` or ``None`` (open end);
    ``termination`` is ``{"r_ohm", "v_ohm"?}`` at the receiver pin."""
    t0 = 0.0
    warnings: list[str] = []
    stop = t0 + len(bits) * ui_s + 2.0 * line["delay_s"] + ui_s
    if driver["kind"] == "ibis":
        bt = buffer_tables(driver["model"], corner)
        kr = trim_settled(switching_coefficients(driver["model"], corner,
                                                 "rising"))
        kf = trim_settled(switching_coefficients(driver["model"], corner,
                                                 "falling"))
        settle = max(kr["settled_s"], kf["settled_s"])
        kp = k_pwl(bit_edges(bits, ui_s, t0 + 1e-12), kr, kf, stop)
        if kp["truncated_edges"] and settle > ui_s * 1.001:
            warnings.append(
                f"{kp['truncated_edges']} edges start before the previous "
                f"edge's K table has settled ({settle * 1e12:.0f} ps > the "
                f"{ui_s * 1e12:.0f} ps bit): the buffer is switched again "
                "mid-transition, which the V-t tables did not measure")
        lines = driver_lines("d", bt, "ddie", kp["ku"], kp["kd"])
        pkg = (package_values(driver.get("component"), driver.get("pin"),
                              corner) if driver.get("package", True)
               else {"r": 0.0, "l": 0.0, "c": 0.0})
        lines += package_lines("d", "ddie", "dpin", pkg)
        rise = edge_time(kr, kf)
    else:
        lines = _ideal_driver_lines(
            bits, ui_s, t0, v_high=driver["v_high"],
            v_low=driver.get("v_low", 0.0), r_ohm=driver["r_ohm"],
            rise_s=driver["rise_s"], node="dpin")
        rise = driver["rise_s"]
    rise = rise_hint_s or rise
    n_sec = sections_for(line["delay_s"], rise)
    lines += ladder_lines("w", "dpin", "rpin", p=line,
                          length_m=line["length_m"], sections=n_sec,
                          lossless=lossless)
    if receiver is not None:
        rbt = buffer_tables(receiver["model"], corner)
        rpkg = (package_values(receiver.get("component"),
                               receiver.get("pin"), corner)
                if receiver.get("package", True)
                else {"r": 0.0, "l": 0.0, "c": 0.0})
        lines += package_lines("r", "rdie", "rpin", rpkg)
        lines += clamp_lines("r", rbt, "rdie")
    else:
        lines.append("Rrxnull rpin rdie 1e-6")
    if termination:
        if termination.get("v_term"):
            lines += [f"Rterm rpin vterm {_num(termination['r_ohm'])}",
                      f"Vterm vterm 0 {_num(termination['v_term'])}"]
        else:
            lines.append(f"Rterm rpin 0 {_num(termination['r_ohm'])}")
    lines.append("Rrxleak rdie 0 1e9")
    # a cap on the step between edges; through an edge the PWL breakpoints
    # and ngspice's truncation-error control set it
    step = min(ui_s / 64.0, max(rise / 2.0, line["delay_s"] / n_sec))
    run = _run(lines, ["rdie", "dpin"], step=step, stop=stop,
               timeout_s=timeout_s)
    if not run["ok"]:
        return run
    return {"ok": True, "t": run["t"], "v_rx": run["rdie"],
            "v_tx": run["dpin"], "sections": n_sec, "stop_s": stop,
            "warnings": warnings, "t0": t0}


# --- the eye ----------------------------------------------------------------

def sample(t: list[float], v: list[float], x: float) -> float:
    """``v`` at ``x`` (linear between samples, held beyond the ends)."""
    i = bisect.bisect_left(t, x)
    if i <= 0:
        return v[0]
    if i >= len(t):
        return v[-1]
    t0, t1 = t[i - 1], t[i]
    return v[i] if t1 == t0 else v[i - 1] + (v[i] - v[i - 1]) * (
        x - t0) / (t1 - t0)


def eye_metrics(t: list[float], v: list[float], bits: list[int], ui_s: float,
                *, t0: float, latency_s: float, v_th_high: float,
                v_th_low: float, skip_bits: int, phases: int = 64) -> dict:
    """Fold ``v(t)`` at ``ui_s``. Bit ``n`` is sampled at ``t0 + n·UI +
    latency + φ`` for ``φ`` in ``[0, UI)``; ``opening(φ) = min(1s) −
    max(0s)``. Returns the best phase's opening (eye height), the width of
    the phase window where ``min(1s) ≥ v_th_high`` and ``max(0s) ≤
    v_th_low``, and the margins to the thresholds at the best phase."""
    rows = []
    for j in range(phases):
        phi = j * ui_s / phases
        ones, zeros = [], []
        for n in range(skip_bits, len(bits)):
            x = sample(t, v, t0 + n * ui_s + latency_s + phi)
            (ones if bits[n] else zeros).append(x)
        if not ones or not zeros:
            return {"ok": False, "error": "the pattern has no 1s or no 0s "
                    "after the skipped bits"}
        rows.append((phi, min(ones), max(zeros)))
    best = max(rows, key=lambda r: r[1] - r[2])
    ok_ph = [r[1] >= v_th_high and r[2] <= v_th_low for r in rows]
    # widest circular run of passing phases
    width = 0
    if all(ok_ph):
        width = phases
    else:
        run = 0
        for flag in ok_ph + ok_ph:
            run = run + 1 if flag else 0
            width = max(width, min(run, phases))
    return {
        "ok": True,
        "eye_height_v": round(best[1] - best[2], 4),
        "best_phase_ps": round(best[0] * 1e12, 2),
        "v_one_min": round(best[1], 4), "v_zero_max": round(best[2], 4),
        "margin_high_v": round(best[1] - v_th_high, 4),
        "margin_low_v": round(v_th_low - best[2], 4),
        "eye_width_ps": round(width * ui_s / phases * 1e12, 2),
        "eye_width_ui": round(width / phases, 4),
        "eye_open": width > 0,
        "phases": phases, "bits_folded": len(bits) - skip_bits,
    }


def latency_of(t, v, bits, ui_s, t0, v_mid) -> float | None:
    """Time from the first 0→1 launch to the receiver's first crossing of
    ``v_mid`` after it."""
    n1 = next((n for n, b in enumerate(bits) if b), None)
    if n1 is None:
        return None
    t_launch = t0 + n1 * ui_s
    for i in range(1, len(t)):
        if t[i] < t_launch:
            continue
        if v[i - 1] < v_mid <= v[i]:
            tc = t[i - 1] + (t[i] - t[i - 1]) * (v_mid - v[i - 1]) / (
                v[i] - v[i - 1])
            return tc - t_launch
    return None


def fit_summary(line: dict) -> dict:
    fit = fit_cells(line)
    return {"skin_cells": len(fit["skin"]),
            "dielectric_branches": len(fit["dielectric"]),
            "skin_fit_worst_rel": round(fit["skin_fit_worst_rel"], 4),
            "dielectric_fit_worst_rel": round(
                fit["dielectric_fit_worst_rel"], 4),
            "band_hz": fit["band_hz"]}


# --- the tool ---------------------------------------------------------------

NOT_MODELLED = (
    "AMI / equalisation, crosstalk, multi-drop, differential pairs",
    "jitter: the bit clock is ideal; the eye width is the ISI-only width",
    ("the return conductor's resistance and surface roughness (the "
     "reference plane is lossless and the copper smooth)"),
    ("vias, stubs and layer changes: one uniform line at the net's "
     "dominant layer"),
    "supply / ground bounce (ideal rails)",
)


def board_loss(pcb_path: str, layer: str) -> dict:
    """Copper thickness and tanδ of a signal layer from the board's stackup
    (:func:`~.board_stackup.resolve_board_stackup`, the stack the line's Z0 was
    solved on) — the dielectrics between it and its reference, as
    ``impedance.layer_geometry`` picks them. ``tan_d`` is declared-only (SR-1182):
    an assumed stack gives the copper thickness and no loss tangent."""
    from silkroute.analysis.analysis.impedance import layer_geometry
    from silkroute.core.analysis.board_stackup import resolve_board_stackup
    stack = resolve_board_stackup(pcb_path)
    st = stack.layers
    geo = layer_geometry(st, layer)
    out: dict = {"copper_thickness_mm": None, "tan_d": None,
                 "stackup_source": stack.source}
    if geo is None:
        return out
    out["copper_thickness_mm"] = geo["copper_thickness_mm"]
    if stack.assumed:
        return out
    copper = [i for i, x in enumerate(st) if x.kind == "copper"]
    idx = next(i for i in copper if st[i].name == layer)
    pos = copper.index(idx)
    nbrs = [copper[pos - 1]] if pos > 0 else []
    if pos < len(copper) - 1:
        nbrs.append(copper[pos + 1])
    if pos in (0, len(copper) - 1):
        nbrs = nbrs[:1]
    tds = []
    for nb in nbrs:
        lo, hi = sorted((idx, nb))
        tds += [st[k].loss_tangent for k in range(lo + 1, hi)
                if st[k].kind == "dielectric" and st[k].loss_tangent]
    if tds:
        out["tan_d"] = sum(tds) / len(tds)
    return out


def _resolve_eye_line(kw: dict) -> dict:
    from silkroute.analysis.analysis.ibis_link import resolve_line
    board = bool(kw.get("pcb_path") or kw.get("net"))
    line = resolve_line(z0_ohm=kw.get("z0_ohm"), delay_ps=None,
                        length_mm=kw.get("length_mm"),
                        eps_eff=kw.get("eps_eff"),
                        pcb_path=kw.get("pcb_path"), net=kw.get("net"))
    if not line["ok"]:
        return line
    width = kw.get("width_mm")
    thick = kw.get("copper_thickness_mm")
    tan_d = kw.get("tan_d")
    src = {"width_mm": "caller", "copper_thickness_mm": "caller",
           "tan_d": "caller"}
    if board:
        loss = board_loss(kw["pcb_path"], line["layer"])
        if width is None:
            width, src["width_mm"] = line["width_mm"], "board (routed width)"
        if thick is None and loss["copper_thickness_mm"]:
            thick = loss["copper_thickness_mm"]
            src["copper_thickness_mm"] = (
                "board (stackup)" if loss["stackup_source"] == "board"
                else loss["stackup_source"])
        if tan_d is None and loss["tan_d"]:
            tan_d, src["tan_d"] = loss["tan_d"], "board (stackup)"
    if thick is None:
        thick, src["copper_thickness_mm"] = 0.035, "default 35 µm (1 oz)"
    missing = [k for k, v in (("width_mm", width), ("tan_d", tan_d),
                              ("length_mm", line.get("length_mm")),
                              ("eps_eff", line.get("eps_eff"))) if v is None]
    if missing:
        return {"ok": False, "error":
                "the lossy line needs " + ", ".join(missing)
                + (" (the board's stackup does not state it)" if board
                   else "")}
    p = line_params(z0_ohm=line["z0_ohm"], eps_eff=line["eps_eff"],
                    length_mm=line["length_mm"], width_mm=width,
                    thickness_mm=thick, tan_d=tan_d)
    return {**line, "ok": True, "params": p, "width_mm": width,
            "copper_thickness_mm": thick, "tan_d": tan_d,
            "loss_sources": src}


class _Stop(Exception):
    def __init__(self, result: dict) -> None:
        super().__init__(result.get("error"))
        self.result = result


def _eye_inputs(kw: dict) -> dict:
    from silkroute.analysis.analysis.ibis_link import _open_sides, _Refused, _thresholds, _validated
    try:
        (df, dm, dc, dp, dinfo, dwarn), rside = _open_sides(
            kw["driver_ibis"], kw.get("receiver_ibis"), kw["corner"])
    except _Refused as exc:
        raise _Stop(exc.result) from exc
    rate = kw.get("bit_rate_mbps")
    if not rate or rate <= 0:
        raise _Stop({"ok": False, "error": "give bit_rate_mbps > 0"})
    line = _resolve_eye_line(kw)
    if not line["ok"]:
        raise _Stop(line)
    warnings = list(dwarn) + list(line.get("warnings", []))
    warnings += [f"driver file: {w}" for w in df.warnings[:5]]
    result: dict = {"corner": kw["corner"], "driver": {
        **dinfo, "model_type": dm.model_type}}
    try:
        _validated(dm, kw["corner"], kw["timeout_s"], result, warnings)
    except _Refused as exc:
        raise _Stop(exc.result) from exc
    rx = None
    th: dict = {}
    if rside is not None:
        rf, rm, rc, rp, rinfo, rwarn = rside
        warnings += list(rwarn) + [f"receiver file: {w}"
                                   for w in rf.warnings[:5]]
        rx = {"model": rm, "component": rc, "pin": rp,
              "package": kw["package"]}
        result["receiver"] = {**rinfo, "model_type": rm.model_type}
        th = _thresholds(rm, kw["corner"])
    return {"dm": dm, "dc": dc, "dp": dp, "rx": rx, "th": th,
            "line": line, "warnings": warnings, "result": result,
            "ui": 1e-6 / rate}


def _bits(pattern: str, n_bits: int | None) -> list[int]:
    orders = {"prbs7": 7, "prbs9": 9, "prbs15": 15}
    if pattern not in orders:
        msg = f"pattern must be one of {sorted(orders)}, got {pattern!r}"
        raise _Stop({"ok": False, "error": msg})
    return prbs(orders[pattern], n_bits)


def analyze_eye(**kw) -> dict:
    """See ``analyze_ibis_eye_tool``."""
    kw.setdefault("corner", "typ")
    kw.setdefault("package", True)
    kw.setdefault("timeout_s", 600)
    from silkroute.analysis.analysis.ibis import IbisError
    try:
        return _analyze_eye(kw)
    except _Stop as stop:
        return stop.result
    except IbisError as exc:
        return {"ok": False, "error": str(exc)}


def _analyze_eye(kw: dict) -> dict:
    bits = _bits(kw.get("pattern", "prbs7"), kw.get("n_bits"))
    inp = _eye_inputs(kw)
    ui, line, result = inp["ui"], inp["line"], inp["result"]
    p = line["params"]
    kr = trim_settled(switching_coefficients(inp["dm"], kw["corner"],
                                             "rising"))
    kf = trim_settled(switching_coefficients(inp["dm"], kw["corner"],
                                             "falling"))
    n_sec = sections_for(p["delay_s"], edge_time(kr, kf))
    chk = check_line(p, n_sec, 0.5 / ui)
    result["line"] = {k: v for k, v in line.items() if k != "params"}
    result["line"].update(
        sections=n_sec, loss_check=chk, fit=fit_summary(p),
        loss_at_nyquist=alpha_closed_form(p, 0.5 / ui) | {
            "total_db": round(alpha_closed_form(p, 0.5 / ui)["db_per_m"]
                              * p["length_m"], 4)})
    if not chk["ok"] or not chk["within_tolerance"]:
        return {**result, "ok": False, "error":
                "the ladder does not reproduce the closed-form line loss at "
                f"Nyquist ({chk}) — no eye reported"}
    term = ({"r_ohm": kw["termination_ohm"],
             "v_term": kw.get("termination_v") or 0.0}
            if kw.get("termination_ohm") else None)
    sim = simulate_channel(
        bits=bits, ui_s=ui, line=p,
        driver={"kind": "ibis", "model": inp["dm"], "component": inp["dc"],
                "pin": inp["dp"], "package": kw["package"]},
        receiver=inp["rx"], termination=term, corner=kw["corner"],
        timeout_s=kw["timeout_s"])
    if not sim["ok"]:
        return {**result, **sim}
    warnings = inp["warnings"] + sim["warnings"]
    th = dict(inp["th"])
    skip = math.ceil((3 * p["delay_s"] + max(kr["settled_s"],
                                             kf["settled_s"])) / ui) + 1
    if skip >= len(bits) - 8:
        return {**result, "ok": False, "error":
                f"the pattern ({len(bits)} bits) is too short: {skip} bits "
                "are needed for the line and the buffer to settle"}
    tail = [x for tt, x in zip(sim["t"], sim["v_rx"], strict=True)
            if tt >= skip * ui]
    if "vinh" not in th or "vinl" not in th:
        mid = 0.5 * (max(tail) + min(tail))
        th = {"vinh": mid, "vinl": mid,
              "vinh_source": "midpoint of the received swing (no receiver "
                             "thresholds)",
              "vinl_source": "midpoint of the received swing"}
        warnings.append("no receiver Vinl / Vinh: the eye width is taken at "
                        "the midpoint of the received swing")
    v_mid = 0.5 * (th["vinh"] + th["vinl"])
    lat = latency_of(sim["t"], sim["v_rx"], bits, ui, sim["t0"], v_mid)
    if lat is None:
        eye = {"ok": True, "eye_open": False, "eye_height_v": None,
               "eye_width_ps": 0.0,
               "verdict": "the receiver never crosses the threshold"}
    else:
        eye = eye_metrics(sim["t"], sim["v_rx"], bits, ui, t0=sim["t0"],
                          latency_s=lat, v_th_high=th["vinh"],
                          v_th_low=th["vinl"], skip_bits=skip)
        eye["latency_ps"] = round(lat * 1e12, 2)
    result.update({
        "ok": True, "pattern": kw.get("pattern", "prbs7"),
        "bits": len(bits), "bit_rate_mbps": kw["bit_rate_mbps"],
        "ui_ps": round(ui * 1e12, 3), "thresholds": th, "eye": eye,
        "skipped_bits": skip, "samples": len(sim["t"]),
        "warnings": warnings, "not_modelled": list(NOT_MODELLED)})
    return result
