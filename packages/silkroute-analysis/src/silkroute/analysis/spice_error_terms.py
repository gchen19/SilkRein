"""#467 — error terms beyond passive tolerance for the SPICE tolerance tools.

``spice_tolerance`` varies the value of every top-level R / L / C. A sensor
front end's error budget is usually set by what that leaves out: an op-amp's
input offset and its drift, input bias current into the source impedance, and a
reference's initial tolerance and tempco. This module turns a per-part
declaration of those terms into **variables** the Monte Carlo and worst-case
loops vary exactly as they vary a resistor.

The declaration (``error_terms``, a dict keyed by part ref, or the path of a
JSON sidecar holding one)::

    {"U1": {"kind": "opamp", "noninverting": "VINP", "inverting": "VINM",
            "vos_v": 1e-3, "vos_drift_v_per_c": 5e-6,
            "ib_a": 10e-9, "ios_a": 2e-9},
     "VREF": {"kind": "reference", "tolerance_pct": 0.1,
              "tempco_ppm_per_c": 50},
     "U2": {"kind": "reference", "output": "REF", "nominal_v": 2.5,
            "tolerance_pct": 0.2, "tempco_ppm_per_c": 20},
     "R1": {"kind": "passive", "tempco_ppm_per_c": 100}}

**How each term reaches the circuit — never by editing a vendor model:**

* *op-amp* ``vos_v`` / ``vos_drift_v_per_c``: the instance line's
  non-inverting node is moved to a new node, and a voltage source
  ``VOS_<ref>`` from the original net to it carries the offset, so the
  op-amp sees ``V(+) + Vos``. ``ib_a`` / ``ios_a``: current sources
  ``IBP_<ref>`` / ``IBN_<ref>`` from each input pin to ground draw the bias
  current INTO the pin (``Ib+ = Ib + Ios/2``, ``Ib- = Ib - Ios/2``).
* *reference*, when the ref is a plain-valued voltage source in the netlist
  (an ideal reference): its value is scaled. Otherwise ``output`` +
  ``nominal_v`` name the reference IC's output pin and voltage, the pin is
  moved to a new node, and a series source ``VREFERR_<ref>`` adds
  ``nominal_v × error``.
* *passive* ``tempco_ppm_per_c``: the R / L / C value is scaled.

**Every term is a ± range** — the datasheet's max, sign unknown — and is one
variable: ``U1.vos``, ``U1.vos_drift``, ``U1.ib``, ``U1.ios``,
``VREF.tolerance``, ``VREF.tempco``, ``R1.tempco``. A drift / tempco term's
range is ``coefficient × |T - T_nominal|``: it is zero (and reported under
``held``) at the nominal temperature, and grows with the distance from it.
A temperature sweep (:func:`over_temperature`) therefore widens the bounds
but does not move the nominal: no systematic (signed) drift is modelled.

What is NOT modelled: ageing / long-term drift, bias-current drift (state
``ib_a`` at the hottest temperature of interest), offset that depends on
common-mode or supply voltage (CMRR / PSRR), noise, and correlation between
terms (every variable is independent).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, NoReturn

from silkroute.analysis.spice_deck_edit import new_run_dir
from silkroute.core.component_values import DEVICE_LINE, parse_value

#: The temperature drift terms are referred to when the caller names none.
T_NOMINAL_C = 25.0

_KINDS = ("opamp", "reference", "passive")
_FIELDS = {
    "opamp": {"kind", "noninverting", "inverting", "instance", "vos_v",
              "vos_drift_v_per_c", "ib_a", "ios_a"},
    "reference": {"kind", "instance", "output", "nominal_v", "tolerance_pct",
                  "tempco_ppm_per_c"},
    "passive": {"kind", "tempco_ppm_per_c"},
}


class ErrorTermError(ValueError):
    """An ``error_terms`` declaration that cannot be applied to the netlist."""


def _refuse(message: str) -> NoReturn:
    raise ErrorTermError(message)


def load_error_terms(error_terms: Any) -> dict:
    """``{REF: declaration}`` from a dict or the path of a JSON sidecar."""
    if error_terms is None:
        return {}
    if isinstance(error_terms, (str, Path)):
        path = Path(error_terms)
        try:
            error_terms = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError) as e:
            _refuse(f"error_terms sidecar {path.name!r} could not be read: {e}")
    if not isinstance(error_terms, dict):
        _refuse("error_terms must be a dict {ref: {kind, ...}} or a JSON path")
    out: dict[str, dict] = {}
    for ref, decl in error_terms.items():
        if not isinstance(decl, dict):
            _refuse(f"error_terms[{ref!r}] must be a dict")
        kind = decl.get("kind")
        if kind not in _KINDS:
            _refuse(f"error_terms[{ref!r}].kind must be one of {list(_KINDS)}; "
                    f"got {kind!r}")
        extra = set(decl) - _FIELDS[kind]
        if extra:
            _refuse(f"error_terms[{ref!r}] ({kind}) has unknown keys "
                    f"{sorted(extra)}; allowed {sorted(_FIELDS[kind])}")
        out[str(ref).upper()] = dict(decl)
    return {r: out[r] for r in sorted(out)}


def _magnitude(decl: dict, key: str, ref: str) -> float:
    """A non-negative finite number (a datasheet max), 0 when absent."""
    value = decl.get(key, 0.0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value < 0:
        _refuse(f"error_terms[{ref!r}].{key} must be a non-negative number "
                f"(the datasheet max; its sign is varied); got {value!r}")
    return float(value)


# --- netlist surgery ------------------------------------------------------------

def _top_level_lines(netlist: str) -> list[tuple[int, str]]:
    """``(index, stripped)`` of top-level device lines (outside ``.subckt`` and
    ``.control``), skipping the title line, comments and continuations."""
    out: list[tuple[int, str]] = []
    depth = 0
    control = False
    for i, raw in enumerate(netlist.splitlines()):
        line = raw.strip()
        if i == 0 or not line or line.startswith(("*", "+")):
            continue
        low = line.lower()
        if low.startswith(".control"):
            control = True
        elif low.startswith(".endc"):
            control = False
        elif low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        elif not line.startswith(".") and not depth and not control:
            out.append((i, line))
    return out


def _find_line(netlist: str, names: list[str]) -> tuple[int, str] | None:
    wanted = [n.upper() for n in names]
    lines = _top_level_lines(netlist)
    for name in wanted:
        hits = [(i, s) for i, s in lines if s.split()[0].upper() == name]
        if len(hits) > 1:
            _refuse(f"{name} appears on more than one device line")
        if hits:
            return hits[0]
    return None


def _node_slots(tokens: list[str]) -> list[int]:
    """Token indices that are nodes on an instance line we know how to read."""
    letter = tokens[0][0].upper()
    if letter in "EG":
        return list(range(1, min(5, len(tokens))))
    if letter == "X":
        plain = [i for i, t in enumerate(tokens) if i and "=" not in t
                 and t.lower() != "params:"]
        return plain[:-1]                 # the last plain token is the subckt
    _refuse(f"{tokens[0]}: only X (subcircuit) and E / G (controlled source) "
            f"instance lines can carry an op-amp or reference term")


def _instance(netlist: str, ref: str, decl: dict) -> tuple[int, list[str]]:
    names = [decl["instance"]] if decl.get("instance") else [ref, f"X{ref}"]
    hit = _find_line(netlist, names)
    if hit is None:
        _refuse(f"error_terms[{ref!r}]: no top-level device line named "
                f"{' or '.join(names)}; pass 'instance' with its netlist name")
    idx, line = hit
    lines = netlist.splitlines()
    if idx + 1 < len(lines) and lines[idx + 1].lstrip().startswith("+"):
        _refuse(f"error_terms[{ref!r}]: instance {line.split()[0]} continues "
                f"on a '+' line, which is not supported")
    return idx, line.split()


def _slot_of(tokens: list[str], net: str, ref: str, role: str) -> int:
    slots = [i for i in _node_slots(tokens) if tokens[i].lower() == str(net).lower()]
    if len(slots) != 1:
        _refuse(f"error_terms[{ref!r}].{role}: net {net!r} must appear exactly "
                f"once among the nodes of {tokens[0]} "
                f"({[tokens[i] for i in _node_slots(tokens)]}); found {len(slots)}")
    return slots[0]


class _Surgery:
    """Accumulates the edits of every term on one netlist."""

    def __init__(self, netlist: str):
        self.lines = netlist.splitlines()
        self.trailing_nl = netlist.endswith("\n")
        self.added: list[str] = []
        self.devices: dict[str, float] = {}      # injected/scaled device → nominal
        self.injected: list[dict] = []

    def text(self) -> str:
        return self.netlist_with(self.added)

    def netlist_with(self, added: list[str]) -> str:
        lines = list(self.lines)
        end = next((i for i in range(len(lines) - 1, 0, -1)
                    if lines[i].strip().lower() == ".end"), len(lines))
        lines[end:end] = ["* --- error-term sources ---", *added]
        return "\n".join(lines) + ("\n" if self.trailing_nl else "")

    def split_node(self, idx: int, tokens: list[str], slot: int, new: str) -> str:
        old = tokens[slot]
        tokens[slot] = new
        raw = self.lines[idx]
        self.lines[idx] = raw[: len(raw) - len(raw.lstrip())] + " ".join(tokens)
        return old

    def add_source(self, name: str, pos: str, neg: str, why: str) -> str:
        if _find_line("\n".join(self.lines + self.added), [name]) is not None:
            _refuse(f"cannot inject {name}: the netlist already has that ref")
        self.added.append(f"{name} {pos} {neg} 0")
        self.devices[name] = 0.0
        self.injected.append({"ref": name, "between": [pos, neg], "carries": why})
        return name

    def plain_value(self, ref: str) -> float:
        """Nominal of a top-level device whose 4th field is its value
        (``DC 2.5`` with nothing after is rewritten to ``2.5``)."""
        hit = _find_line("\n".join(self.lines), [ref])
        if hit is None:
            _refuse(f"{ref} is not a top-level device line")
        idx, line = hit
        toks = line.split()
        if len(toks) == 5 and toks[3].upper() == "DC":
            toks = toks[:3] + toks[4:]
            raw = self.lines[idx]
            self.lines[idx] = raw[: len(raw) - len(raw.lstrip())] + " ".join(toks)
        m = DEVICE_LINE.match(" ".join(toks))
        value = parse_value(m.group("value")) if m and len(toks) == 4 else None
        if value is None or value == 0:
            _refuse(f"{ref}: value must be a plain non-zero number with nothing "
                    f"after it (got {' '.join(toks[3:])!r})")
        self.devices[ref.upper()] = value
        return value


# --- the variables -------------------------------------------------------------

def _var(part: str, param: str, effects: list, *, rng: float, unit: str,
         scale_pct: float | None = None, per_c: float | None = None) -> tuple[str, dict]:
    entry = {"part": part, "param": param, "range": rng, "unit": unit,
             "effects": effects, "source": "error_terms"}
    if scale_pct is not None:
        entry["tolerance_pct"] = scale_pct
    if per_c is not None:
        entry["per_c"] = per_c
    return f"{part}.{param}", entry


def _opamp(s: _Surgery, ref: str, d: dict, dt: float) -> list:
    vos = _magnitude(d, "vos_v", ref)
    drift = _magnitude(d, "vos_drift_v_per_c", ref)
    ib, ios = _magnitude(d, "ib_a", ref), _magnitude(d, "ios_a", ref)
    for key in ("noninverting", "inverting"):
        if not d.get(key):
            _refuse(f"error_terms[{ref!r}] (opamp) needs {key!r} (the input net)")
    idx, toks = _instance("\n".join(s.lines), ref, d)
    plus = _slot_of(toks, d["noninverting"], ref, "noninverting")
    minus = _slot_of(toks, d["inverting"], ref, "inverting")
    out: list = []
    pin_plus = toks[plus]
    if vos or drift:
        pin_plus = f"vos_{ref.lower()}_p"
        net = s.split_node(idx, toks, plus, pin_plus)
        src = s.add_source(f"VOS_{ref}", pin_plus, net, f"{ref} input offset")
        out.append(_var(ref, "vos", [(src, "offset", vos)], rng=vos, unit="V"))
        out.append(_var(ref, "vos_drift", [(src, "offset", drift * dt)],
                        rng=drift * dt, unit="V", per_c=drift))
    if ib or ios:
        ip = s.add_source(f"IBP_{ref}", pin_plus, "0", f"{ref} + input bias")
        im = s.add_source(f"IBN_{ref}", toks[minus], "0", f"{ref} - input bias")
        out.append(_var(ref, "ib", [(ip, "offset", ib), (im, "offset", ib)],
                        rng=ib, unit="A"))
        out.append(_var(ref, "ios", [(ip, "offset", ios / 2), (im, "offset", -ios / 2)],
                        rng=ios / 2, unit="A"))
    if not out:
        _refuse(f"error_terms[{ref!r}] (opamp) declares no non-zero term")
    return out


def _reference(s: _Surgery, ref: str, d: dict, dt: float) -> list:
    tol = _magnitude(d, "tolerance_pct", ref)
    tc = _magnitude(d, "tempco_ppm_per_c", ref)
    frac_tol, frac_tc = tol / 100.0, tc * 1e-6 * dt
    name = d.get("instance") or ref
    if not d.get("output"):
        hit = _find_line("\n".join(s.lines), [name])
        if hit is None or hit[1][0].upper() != "V":
            _refuse(f"error_terms[{ref!r}] (reference): {name} is not a voltage "
                    f"source line — pass 'output' (net) + 'nominal_v' for an IC")
        nominal = s.plain_value(name)
        dev = name.upper()
        eff_tol, eff_tc = [(dev, "scale", frac_tol)], [(dev, "scale", frac_tc)]
        unit, r_tol, r_tc = "fraction", frac_tol, frac_tc
    else:
        nominal = d.get("nominal_v")
        if isinstance(nominal, bool) or not isinstance(nominal, (int, float)) \
                or not math.isfinite(nominal) or nominal == 0:
            _refuse(f"error_terms[{ref!r}] (reference) with 'output' needs a "
                    f"non-zero numeric 'nominal_v'")
        idx, toks = _instance("\n".join(s.lines), ref, d)
        slot = _slot_of(toks, d["output"], ref, "output")
        pin = f"referr_{ref.lower()}_o"
        net = s.split_node(idx, toks, slot, pin)
        dev = s.add_source(f"VREFERR_{ref}", net, pin, f"{ref} reference error")
        eff_tol = [(dev, "offset", abs(nominal) * frac_tol)]
        eff_tc = [(dev, "offset", abs(nominal) * frac_tc)]
        unit, r_tol, r_tc = "V", abs(nominal) * frac_tol, abs(nominal) * frac_tc
    out = [_var(ref, "tolerance", eff_tol, rng=r_tol, unit=unit, scale_pct=tol),
           _var(ref, "tempco", eff_tc, rng=r_tc, unit=unit,
                scale_pct=tc * 1e-4 * dt, per_c=tc * 1e-6)]
    if not (tol or tc):
        _refuse(f"error_terms[{ref!r}] (reference) declares no non-zero term")
    return out


def _passive(s: _Surgery, ref: str, d: dict, dt: float) -> list:
    tc = _magnitude(d, "tempco_ppm_per_c", ref)
    if ref[0] not in "RLC":
        _refuse(f"error_terms[{ref!r}] (passive) must name an R / L / C")
    s.plain_value(ref)
    frac = tc * 1e-6 * dt
    return [_var(ref, "tempco", [(ref, "scale", frac)], rng=frac, unit="fraction",
                 scale_pct=frac * 100.0, per_c=tc * 1e-6)]


_BUILDERS = {"opamp": _opamp, "reference": _reference, "passive": _passive}


def apply_error_terms(netlist: str, error_terms: Any, *,
                      temperature_c: float | None = None,
                      t_nominal_c: float = T_NOMINAL_C) -> dict:
    """Inject and resolve every declared term.

    Returns ``{"netlist", "variables": {var: entry}, "held": {var: reason},
    "devices": {device: nominal}, "injected": [...], "delta_t_c"}``.
    ``variables`` entries carry ``effects`` — ``[(device, "scale"|"offset",
    amount)]`` — which is how :func:`device_values` turns a deviation in
    ``[-1, 1]`` per variable into netlist values."""
    terms = load_error_terms(error_terms)
    dt = 0.0 if temperature_c is None else abs(float(temperature_c) - float(t_nominal_c))
    s = _Surgery(netlist)
    variables: dict[str, dict] = {}
    held: dict[str, str] = {}
    for ref, decl in terms.items():
        for name, entry in _BUILDERS[decl["kind"]](s, ref, decl, dt):
            if entry["range"] == 0:
                held[name] = ("zero at the nominal temperature"
                              if "per_c" in entry else "declared 0")
            else:
                variables[name] = entry
    return {"netlist": s.text() if s.added else "\n".join(s.lines)
            + ("\n" if s.trailing_nl else ""),
            "variables": variables, "held": held, "devices": s.devices,
            "injected": s.injected, "delta_t_c": dt}


def device_values(nominals: dict, variables: dict, devs: dict) -> dict:
    """``{device: value}`` for a deviation ``devs[var]`` in ``[-1, 1]``.

    value = nominal × Π(1 + dev·a) over its ``scale`` effects
    + Σ dev·b over its ``offset`` effects. Only devices some variable touches
    are returned."""
    scale: dict[str, float] = {}
    offset: dict[str, float] = {}
    for var, entry in variables.items():
        dev = devs.get(var, 0.0)
        for device, mode, amount in entry["effects"]:
            if mode == "scale":
                scale[device] = scale.get(device, 1.0) * (1.0 + dev * amount)
            else:
                offset[device] = offset.get(device, 0.0) + dev * amount
    touched = set(scale) | set(offset)
    return {d: nominals[d] * scale.get(d, 1.0) + offset.get(d, 0.0)
            for d in sorted(touched)}


def budget(sensitivity: list[dict]) -> dict:
    """Output error broken down by contributor from the one-at-a-time probes:
    each variable's half swing, its share of the root-sum-square, and the two
    totals. ``rss`` assumes independent terms; ``worst_case_sum`` adds every
    magnitude (linear stack-up). Both are first-order: the signed corners
    carry the interaction."""
    rows = [{"ref": e["ref"], "half_swing": e["half_swing"]} for e in sensitivity]
    sq = math.fsum(r["half_swing"] ** 2 for r in rows)
    for r in rows:
        r["share_rss"] = r["half_swing"] ** 2 / sq if sq > 0 else 0.0
    return {"contributors": rows, "rss": math.sqrt(sq),
            "worst_case_sum": math.fsum(r["half_swing"] for r in rows)}


# --- temperature sweep ---------------------------------------------------------

def over_temperature(fn, source, *, temperatures_c: list, out_dir=None,
                     **kw) -> dict:
    """Run ``fn`` (``spice_tolerance.worst_case`` or ``monte_carlo``) once per
    temperature and report each result plus the envelope across them."""
    if not isinstance(temperatures_c, (list, tuple)) or not temperatures_c or \
            not all(isinstance(t, (int, float)) and not isinstance(t, bool)
                    and math.isfinite(t) for t in temperatures_c):
        _refuse("temperatures_c must be a non-empty list of numbers (°C)")
    if len(temperatures_c) > 25:
        _refuse("temperatures_c is capped at 25 points")
    src = Path(source)
    rows = []
    for t in temperatures_c:
        # one folder per temperature directly under .spice_tolerance: a relative
        # .include was written for the decks two levels below it
        work = (Path(out_dir) / f"t_{t:g}C" if out_dir else
                new_run_dir(src.parent / ".spice_tolerance", f"{src.stem}_t_{t:g}C"))
        res = fn(source, temperature_c=float(t), out_dir=work, **kw)
        rows.append({"temperature_c": float(t), "result": res})
    out: dict[str, Any] = {"ok": all(r["result"].get("ok") for r in rows),
                           "temperatures_c": [float(t) for t in temperatures_c],
                           "by_temperature": rows}
    hi = [(r["result"].get("max", {}).get("value")
           if "max" in r["result"] else r["result"].get("stats", {}).get("max"),
           r["temperature_c"]) for r in rows]
    lo = [(r["result"].get("min", {}).get("value")
           if "min" in r["result"] else r["result"].get("stats", {}).get("min"),
           r["temperature_c"]) for r in rows]
    hi = [p for p in hi if p[0] is not None]
    lo = [p for p in lo if p[0] is not None]
    if out["ok"] and hi and lo:
        v_hi, t_hi = max(hi)
        v_lo, t_lo = min(lo)
        out["envelope"] = {"max": {"value": v_hi, "temperature_c": t_hi},
                           "min": {"value": v_lo, "temperature_c": t_lo}}
    verdicts = [r["result"].get("pass") for r in rows]
    out["pass"] = (None if any(v is None for v in verdicts) else all(verdicts))
    return out


__all__ = [
    "T_NOMINAL_C",
    "ErrorTermError",
    "apply_error_terms",
    "budget",
    "device_values",
    "load_error_terms",
    "over_temperature",
]
