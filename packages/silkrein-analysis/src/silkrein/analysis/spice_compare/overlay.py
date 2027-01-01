"""#596 — the candidates' output drawn over each other, as one page that loads nothing.

Every part keeps its colour in all panels: its place in the request. Names, reasons and
sources are other people's text and are escaped; none of them reaches a script as code.
"""
from __future__ import annotations

import json
import math
from html import escape

from . import curves, opamp
from .benches import Bench
from .overlay_assets import SCRIPT, STYLE

_W, _H, _LEFT, _RIGHT, _TOP, _BOTTOM = 560, 280, 66, 12, 10, 40
_BUCKETS = 260
_WORDS = {
    "droop_v": "Droop", "overshoot_v": "Overshoot", "settling_s": "Settling time",
    "ripple_low_load_v": "Ripple, low load", "ripple_high_load_v": "Ripple, high load",
    "switching_frequency_low_load_hz": "Switching frequency, low load",
    "switching_frequency_high_load_hz": "Switching frequency, high load",
    "efficiency_low_load": "Efficiency, low load",
    "efficiency_high_load": "Efficiency, high load",
    "slew_rate_v_per_s": "Slew rate", "gain_error_v": "Output error",
    "supply_current_a": "Supply current", "startup_time_s": "Start-up time",
    "startup_overshoot_v": "Start-up overshoot",
}
_FIDELITY = {"vendor": "vendor model", "from_datasheet": "model from given figures",
             "user_supplied": "user-supplied model", "unverified": "model from an unknown site",
             "generic": "generic model"}


def ticks(low: float, high: float, about: int = 5) -> tuple[list[float], int]:
    """Round values between two others, and the decimals they need."""
    raw = (high - low) / about
    size = 10 ** math.floor(math.log10(raw))
    step = next(m * size for m in (1, 2, 5, 10) if m * size >= raw * 0.999)
    first = math.ceil(low / step - 1e-9)
    count = math.floor(high / step + 1e-9) - first + 1
    return ([(first + i) * step for i in range(count)],
            max(0, -math.floor(math.log10(step) + 1e-9)))


def quantity(value: float, unit: str) -> str:
    """``0.0072 V`` as ``7.2 mV``."""
    if unit == "1":
        return f"{100 * value:.3g} %" if value < 0.9995 else "100 %"
    if value == 0:
        return f"0 {unit}"
    power = min(max(math.floor(math.log10(abs(value) * 1.0005) / 3), -4), 3)
    return f"{value / 1000 ** power:.3g} {('p', 'n', 'u', 'm', '', 'k', 'M', 'G')[power + 4]}{unit}"


def _json(value) -> str:
    return (json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))


def _view(waves: dict, start: float, end: float, zero: float,
          scale: float) -> tuple[list, list] | None:
    inside = (waves["time"] >= start) & (waves["time"] <= end)
    t, y = waves["time"][inside], waves["out"][inside]
    if t.size < 2:
        return None
    at = curves.keep(t, [y], _BUCKETS)
    return curves.rounded((t[at] - zero) * scale, 6), curves.rounded(y[at], 7)


def _panel(title: str, sub: str, series: list[tuple[int, str, tuple[list, list]]],
           unit: str, begin: tuple = ()) -> str:
    xs = [*begin] + [v for _, _, (x, _) in series for v in (x[0], x[-1])]
    ys = [v for _, _, (_, y) in series for v in (min(y), max(y))]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    room = max(0.06 * (y1 - y0), 1e-6 * max(abs(y0), abs(y1), 1.0))
    y0, y1 = y0 - room, y1 + room
    wide, tall = _W - _LEFT - _RIGHT, _H - _TOP - _BOTTOM
    fx = lambda v: _LEFT + (v - x0) / (x1 - x0) * wide  # noqa: E731
    fy = lambda v: _TOP + (y1 - v) / (y1 - y0) * tall   # noqa: E731
    out = [f'<figure><h2>{escape(title)}</h2><p class="sub">{escape(sub)}</p>',
           (f'<svg viewBox="0 0 {_W} {_H}" role="img" tabindex="0" aria-label="'
            f'{escape(title, quote=True)}: output voltage of {len(series)} parts over time">')]
    marks, digits = ticks(y0, y1)
    out += [(f'<line class="grid" x1="{_LEFT}" x2="{_W - _RIGHT}" y1="{fy(v):.1f}" '
             f'y2="{fy(v):.1f}"/><text x="{_LEFT - 8}" y="{fy(v) + 4:.1f}" '
             f'text-anchor="end">{v:.{digits}f}</text>') for v in marks]
    marks, digits = ticks(x0, x1)
    out += [f'<text x="{fx(v):.1f}" y="{_H - _BOTTOM + 17}" text-anchor="middle">'
            f"{v:.{digits}f}</text>" for v in marks]
    out.append(f'<text x="{_LEFT + wide / 2:.0f}" y="{_H - 5}" text-anchor="middle">'
               f"time, {unit}</text>"
               f'<text x="14" y="{_TOP + tall / 2:.0f}" text-anchor="middle" '
               f'transform="rotate(-90 14 {_TOP + tall / 2:.0f})">output, V</text>')
    for slot, _, (x, y) in series:
        path = " ".join(f"{fx(a):.1f},{fy(b):.1f}" for a, b in zip(x, y, strict=True))
        out.append(f'<polyline class="curve c{slot}" points="{path}"/>')
    data = {"x0": x0, "x1": x1, "left": _LEFT, "width": wide, "full": _W, "unit": unit,
            "digits": digits + 2, "series": [
                {"slot": slot, "name": name, "x": x, "y": y} for slot, name, (x, y) in series]}
    out.append(f'<line class="hair" y1="{_TOP}" y2="{_H - _BOTTOM}"/></svg><div class="tip">'
               f'</div><script type="application/json">{_json(data)}</script></figure>')
    return "".join(out)


def _scale(span_s: float) -> tuple[float, str]:
    return next((k, u) for k, u, top in ((1e9, "ns", 2e-6), (1e6, "us", 2e-3), (1e3, "ms", 2.0),
                                         (1.0, "s", math.inf)) if span_s <= top)


def _step_panel(title: str, sub: str, held: list, key: str, until: str) -> str:
    """The parts after a step, as long as the slowest needs to settle."""
    whole = min(r["times_s"][until] - r["times_s"][key] for _, r, _ in held)
    settled = [r["metrics"]["settling_s"]["value"] for _, r, _ in held]
    span = whole if None in settled else min(whole, max(4 * max(settled), whole / 12))
    scale, unit = _scale(span)
    series = [(slot, r["name"], view) for slot, r, w in held
              if (view := _view(w, r["times_s"][key] - 0.08 * span, r["times_s"][key] + span,
                                r["times_s"][key], scale))]
    return _panel(title, sub, series, unit)


def _steady_panel(title: str, sub: str, held: list, load: str) -> str | None:
    """A few cycles of each part, all from the start of a cycle."""
    ripple = f"ripple_{load}_v"
    held = [(slot, r, w) for slot, r, w in held if r["metrics"][ripple]["value"] is not None]
    if not held:
        return None
    windows = [r["metrics"][ripple] for _, r, _ in held]
    cycle = [(m["window_s"][1] - m["window_s"][0]) / m["cycles"] for m in windows]
    span = min(4 * max(cycle), *(m["window_s"][1] - m["window_s"][0] for m in windows))
    scale, unit = _scale(span)
    series = [(slot, r["name"], view) for (slot, r, w), m in zip(held, windows, strict=True)
              if (view := _view(w, m["window_s"][0], m["window_s"][0] + span,
                                m["window_s"][0], scale))]
    return _panel(title, sub, series, unit, (0.0,)) if series else None


def _panels(bench: Bench, held: list) -> list[str]:
    v = bench.values
    if bench.kind == opamp.OPAMP:
        return [_step_panel("Input step", f"input from {v['input_low_v']:g} V to "
                            f"{v['input_high_v']:g} V at time 0", held, "step_up", "step_down"),
                _step_panel("Step back", "input back at time 0", held, "step_down", "end")]
    low, high = quantity(v["load_low_a"], "A"), quantity(v["load_high_a"], "A")
    return [p for p in (
        _step_panel("Load rises", f"{low} to {high} at time 0", held, "step_up", "step_down"),
        _step_panel("Load falls", f"{high} to {low} at time 0", held, "step_down", "end"),
        _steady_panel("Steady at the low load", low, held, "low_load"),
        _steady_panel("Steady at the high load", high, held, "high_load")) if p]


def _cell(metric: dict) -> str:
    if metric["value"] is None:
        return f"<td>no figure<small>{escape(metric['reason'])}</small></td>"
    notes = [_FIDELITY[metric["fidelity"]]]
    if metric["assumed"]:
        notes.append("assumed: " + ", ".join(metric["assumed"]))
    if metric.get("note"):
        notes.append(metric["note"])
    return (f"<td>{escape(quantity(metric['value'], metric['unit']))}"
            f"<small>{escape('; '.join(notes))}</small></td>")


def _table(rows: list[dict]) -> str:
    good = [r for r in rows if r["metrics"]]
    if not good:
        return ""
    head = "".join(f'<th scope="col">{escape(r["name"])}</th>' for r in good)
    body = "".join(
        f'<tr><th scope="row">{escape(_WORDS.get(k, k))}</th>'
        + "".join(_cell(r["metrics"][k]) for r in good) + "</tr>"
        for k in good[0]["metrics"])
    return (f'<div class="scroll"><table><thead><tr><td></td>{head}</tr></thead>'
            f"<tbody>{body}</tbody></table></div>")


def page(bench: Bench, rows: list[dict], waves: dict[str, dict | None],
         ranking: dict) -> str:
    held = [(n, r, waves[r["name"]]) for n, r in enumerate(rows, 1)
            if waves.get(r["name"]) is not None]
    slots = {r["name"]: n for n, r, _ in held}
    key = "".join(
        f'<li><i class="b{slots[r["name"]]}"></i>{escape(r["name"])} '
        f'<span class="sub">{escape(_FIDELITY[r["fidelity"]])}'
        f"{', ' + r['mode'].replace('_', ' ') if r['mode'] else ''}</span></li>"
        for r in rows if r["name"] in slots)
    out = "".join(f"<li>{escape(r['name'])}: {escape(r['status'].replace('_', ' '))}. "
                  f"{escape('; '.join(r['reasons']))}</li>" for r in rows if not r["metrics"])
    v = bench.values
    what = (f"op-amp, {v['vee_v']:g} V to {v['vcc_v']:g} V, gain {v['gain']:g}"
            if bench.kind == opamp.OPAMP else
            f"{bench.kind}, {v['vin_v']:g} V to {v['vout_v']:g} V, "
            f"{quantity(v['cout_f'], 'F')} at the output")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "style-src 'unsafe-inline'; script-src 'unsafe-inline'\">"
        f"<title>SPICE comparison</title><style>{STYLE}</style></head><body>"
        f'<h1>Candidates on one test bench</h1><p class="sub">{escape(what)}. Simulated, '
        f"not measured.</p>"
        + (f'<ul class="key">{key}</ul><div class="panels">{"".join(_panels(bench, held))}</div>'
           if held else "<p>No candidate gave a figure.</p>")
        + (f'<h2 class="gap">Without figures</h2><ul>{out}</ul>' if out else "")
        + _table(rows) + f'<p class="note">{escape(ranking["note"])}</p>'
        + f"<script>{SCRIPT}</script></body></html>")


__all__ = ["page", "quantity", "ticks"]
