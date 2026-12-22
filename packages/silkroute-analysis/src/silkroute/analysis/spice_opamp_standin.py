"""Generic op-amp stand-ins, caller subckt overrides, and non-physical results.

What :func:`simulation.simulate` does to every deck, kept here so the
simulation module does not grow:

* **Say what stands in for a part.** A part with no vendor model is simulated
  as KiCad's ``kicad_builtin_opamp`` (``Simulation_SPICE.sp``): a single-pole
  macro-model with a **10 mV input offset**, open-loop gain 20 k, a 20 Hz
  pole (GBW 400 kHz) and 10 ohm output, its output clamped to the supply pins
  by diodes with ``N=0.01``. Those diodes' saturation current scales with
  temperature as ``exp(EG / (N Vt) * (T/Tnom - 1))``, which overflows a few
  degrees above 27 C: at ``.temp 70`` the clamp carries ~1e236 A and the
  output reads half the supply. Every top-level instance of a generic op-amp
  is listed in ``model_fidelity.stand_ins`` with the parameters it actually
  runs with, and a warning names it. A parameter it does not have (``SR=``,
  ``GBW=``) fails the run (:mod:`spice_deck_audit`, #586).
* **A zero-offset ideal model** (``models=["opamp_ideal"]``):
  ``silkroute_ideal_opamp`` (and ``_dual`` / ``_quad``) with the same pin
  order as KiCad's, ``VOFF=0``, gain 1e6, GBW 10 MHz, 0.01 ohm output, and a
  clamp whose diodes do not scale with temperature. Requesting it rebinds
  every top-level ``kicad_builtin_opamp*`` instance to it, so the offset comes
  only from what the caller declares (``error_terms`` ``vos_v``) and is not
  counted twice.
* **Caller overrides.** ngspice keeps the FIRST definition of a subckt and
  ignores a later one with a warning on stderr. A ``directives`` entry that
  redefines a subckt the deck already defines (``.subckt kicad_builtin_opamp
  …``) is renamed, and the top-level instances that reference the name are
  pointed at it, so the override takes effect; ``model_fidelity.overrides``
  says which instances it reached. A pasted library that brings its own helper
  is the same case: its models keep using that helper, not the deck's (#586).
  Any other second definition that differs
  from the first (from an included file, or a ``.model``) fails the run.
* **Non-physical results fail the run.** A non-finite value, or a node above
  a megavolt / branch above a megaamp, is not a solution of a board circuit;
  the run returns ``ok: False`` with the offending values instead of data.
"""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from silkroute.analysis.spice_deck_edit import (
    model_slot,
    rename_inner_models,
    x_tokens,
)
from silkroute.core.component_values import parse_value

#: The friendly ``models=[...]`` name of the ideal stand-in.
IDEAL_MODEL = "opamp_ideal"
LIBRARY_FILE = "silkroute_ideal_opamp.sp"

#: KiCad generic op-amp subckt → its zero-offset ideal equivalent (same pins).
REBIND = {
    "kicad_builtin_opamp": "silkroute_ideal_opamp",
    "kicad_builtin_opamp_dual": "silkroute_ideal_opamp_dual",
    "kicad_builtin_opamp_quad": "silkroute_ideal_opamp_quad",
}
_DEFAULTS = {
    "kicad": {"POLE": 20.0, "GAIN": 20e3, "VOFF": 10e-3, "ROUT": 10.0},
    "ideal": {"POLE": 10.0, "GAIN": 1e6, "VOFF": 0.0, "ROUT": 0.01},
}
_FAMILY = {**dict.fromkeys(REBIND, "kicad"), **dict.fromkeys(REBIND.values(), "ideal")}

#: |value| above this (V or A) is not a solution of a board circuit.
NONPHYSICAL_LIMIT = 1e6
#: KiCad's model drives its clamp from a 100 uS transconductor, so a clamp
#: branch can carry at most 100 uS x the supply span (3 mA at 30 V). More means
#: the clamp diodes have overflowed (they do from about 29 C).
CLAMP_LIMIT_A = 10e-3
OVERRIDE_SUFFIX = "__override"

_LIBRARY = """\
* SilkRoute zero-offset ideal op-amp stand-ins. Pin order matches KiCad's
* kicad_builtin_opamp / _dual / _quad. Single pole; output clamped to the
* supply pins by diodes whose saturation current does not vary with .temp.
* A 1 S transconductor into GAIN ohms keeps gmin leakage out of the result.
.subckt silkroute_ideal_opamp in+ in- vcc vee out
+ params: POLE=10 GAIN=1e6 VOFF=0 ROUT=0.01
  Voff in+ inoff dc {VOFF}
  G10 0 int inoff in- 1
  R1 int 0 {GAIN}
  C1 int 0 {1/(6.283185*GAIN*POLE)}
  Eout 2 0 int 0 1
  Rout 2 out {ROUT}
  Elow lee 0 vee 0 1
  Ehigh lcc 0 vcc 0 1
  Dlow lee int Dsr_clamp
  Dhigh int lcc Dsr_clamp
  .model Dsr_clamp D N=0.01 XTI=0 EG=0.01
.ends
.subckt silkroute_ideal_opamp_dual out1 in1- in1+ vee in2+ in2- out2 vcc
+ params: POLE=10 GAIN=1e6 VOFF=0 ROUT=0.01
X1 in1+ in1- vcc vee out1 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
X2 in2+ in2- vcc vee out2 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
.ends
.subckt silkroute_ideal_opamp_quad out1 in1- in1+ vcc in2+ in2- out2 out3 in3- in3+
+ vee in4+ in4- out4 params: POLE=10 GAIN=1e6 VOFF=0 ROUT=0.01
X1 in1+ in1- vcc vee out1 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
X2 in2+ in2- vcc vee out2 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
X3 in3+ in3- vcc vee out3 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
X4 in4+ in4- vcc vee out4 silkroute_ideal_opamp POLE={POLE} GAIN={GAIN} VOFF={VOFF} ROUT={ROUT}
.ends
"""

_SUBCKT_RE = re.compile(r"^\s*\.subckt\s+(\S+)", re.IGNORECASE | re.MULTILINE)
_INCLUDE_RE = re.compile(r"^\s*\.(?:include|inc|lib)\s+(\"[^\"]+\"|'[^']+'|\S+)",
                         re.IGNORECASE | re.MULTILINE)


def is_stand_in(subckt: str) -> bool:
    """Is ``subckt`` one of the generic op-amps, KiCad's or the ideal one?"""
    return subckt.lower() in _FAMILY


def library_text() -> str:
    """The ``.subckt`` text of the ideal stand-ins."""
    return _LIBRARY


# --- top-level X lines --------------------------------------------------------


def _top_level_x(body: str):
    """``(index, tokens, model_slot)`` of each top-level ``X`` line."""
    lines = body.split("\n")
    depth = 0
    for i, line in enumerate(lines[1:], 1):     # line 0 is the title
        low = line.strip().lower()
        if low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        elif depth == 0 and low[:1] == "x":
            tokens = x_tokens(line)
            slot = model_slot(tokens)
            if slot is not None:
                yield i, tokens, slot


def _rebind(body: str, mapping: dict[str, str]) -> tuple[str, dict[str, list[str]]]:
    """Point top-level X lines whose model is a key of ``mapping`` (any case)
    at its value. Returns the body and ``{old name: [refs]}``."""
    low_map = {k.lower(): v for k, v in mapping.items()}
    lines = body.split("\n")
    hit: dict[str, list[str]] = {}
    for i, tokens, slot in list(_top_level_x(body)):
        new = low_map.get(tokens[slot].lower())
        if new is None:
            continue
        hit.setdefault(tokens[slot].lower(), []).append(tokens[0])
        tokens[slot] = new
        lines[i] = " ".join(tokens)
    return "\n".join(lines), hit


def _params(tokens: list[str], slot: int, family: str) -> dict[str, Any]:
    out: dict[str, Any] = dict(_DEFAULTS[family])
    for tok in tokens[slot + 1:]:
        if "=" not in tok:
            continue
        key, _, raw = tok.partition("=")
        key = key.upper()
        if key in out:
            value = parse_value(raw)
            out[key] = raw if value is None else value  # an expression: as written
    return out


def stand_ins(body: str) -> list[dict]:
    """Every top-level instance of a generic op-amp, with what it assumes."""
    found = []
    for _i, tokens, slot in _top_level_x(body):
        family = _FAMILY.get(tokens[slot].lower())
        if family is None:
            continue
        p = _params(tokens, slot, family)
        gbw = (p["GAIN"] * p["POLE"]
               if all(isinstance(p[k], float) for k in ("GAIN", "POLE")) else None)
        found.append({
            "ref": tokens[0][1:],
            "subckt": tokens[slot].lower(),
            "assumes": {
                "vos_v": p["VOFF"], "open_loop_gain": p["GAIN"],
                "pole_hz": p["POLE"], "gbw_hz": gbw, "rout_ohm": p["ROUT"],
                "output": "clamped to its vcc / vee pins",
                "temperature": ("clamp diodes overflow from about 29 C: an "
                                "elevated .temp gives no valid solution"
                                if family == "kicad" else
                                "parameters do not vary with .temp"),
            },
        })
    return found


def _warning(s: dict) -> str:
    a = s["assumes"]
    vos = a["vos_v"]
    vos_txt = f"{vos * 1e3:g} mV" if isinstance(vos, float) else str(vos)
    gain = a["open_loop_gain"]
    gain = f"{gain:g}" if isinstance(gain, float) else str(gain)
    gbw = f"{a['gbw_hz']:g} Hz" if a["gbw_hz"] is not None else "as written"
    head = (f"{s['ref']} is simulated with the generic op-amp {s['subckt']}, "
            f"not a model of the part: input offset {vos_txt}, open-loop "
            f"gain {gain}, GBW {gbw}")
    if s["subckt"].startswith("kicad_builtin"):
        return (head + "; its output clamp fails from about 29 C. Pass "
                f"models=['{IDEAL_MODEL}'] for a zero-offset stand-in and "
                "declare the part's offset in error_terms.")
    return head + "."


# --- caller overrides ---------------------------------------------------------


def _strip_quotes(path: str) -> str:
    return path[1:-1] if path[:1] in "\"'" and path[-1:] == path[:1] else path


def _defined_subckts(body: str, extra_lines: list[str]) -> set[str]:
    """Subckt names the deck defines before the caller's directives: inline
    ``.subckt`` lines plus those in every ``.include`` / ``.lib`` file."""
    text = body + "\n" + "\n".join(extra_lines)
    names = {m.lower() for m in _SUBCKT_RE.findall(text)}
    for raw in _INCLUDE_RE.findall(text):
        try:
            inc = Path(_strip_quotes(raw)).read_text(errors="replace")
        except OSError:
            continue
        names |= {m.lower() for m in _SUBCKT_RE.findall(inc)}
    return names


def _top_level_subckts(text: str) -> set[str]:
    """Names of the ``.subckt`` definitions in ``text``, lower case, without
    those nested in another (they are local to it)."""
    names, depth = set(), 0
    for m in re.finditer(r"^\s*\.(subckt\s+(\S+)|ends\b)", text,
                         re.IGNORECASE | re.MULTILINE):
        if m.group(2) and not depth:
            names.add(m.group(2).lower())
        depth = max(0, depth + (1 if m.group(2) else -1))
    return names


def _rename_in_directive(text: str, name: str, new: str) -> str:
    esc = re.escape(name)
    text = re.sub(rf"^(\s*\.subckt\s+){esc}(?=\s)", rf"\g<1>{new}", text,
                  flags=re.IGNORECASE | re.MULTILINE)
    return re.sub(rf"^(\s*\.ends\s+){esc}\b", rf"\g<1>{new}", text,
                  flags=re.IGNORECASE | re.MULTILINE)


# --- the per-run entry points -------------------------------------------------


class StandIns:
    """One run's stand-in / override bookkeeping (see the module docstring)."""

    def __init__(self, generic_names: list[str], directives: list[str],
                 work_dir: Path):
        self.ideal = IDEAL_MODEL in generic_names
        self.generic_names = [n for n in generic_names if n != IDEAL_MODEL]
        self.include_lines: list[str] = []
        if self.ideal:
            lib = Path(work_dir) / LIBRARY_FILE
            lib.write_text(_LIBRARY)
            self.include_lines.append(f'.include "{lib}"')
        self.directives = list(directives)
        self.renames: dict[str, str] = {}
        self.inner: dict[str, list[str]] = {}
        self.report: dict[str, Any] = {}

    def resolve_overrides(self, body: str, model_lines: list[str]) -> list[str]:
        """Rename each directive ``.subckt`` that redefines one the deck
        already has, there and in the directives' other subckts that use it;
        returns the directives to splice."""
        text = "\n".join(d.rstrip("\n") for d in self.directives)
        names = _top_level_subckts(text) & _defined_subckts(body, model_lines)
        if not names:
            return self.directives
        self.renames = {n: f"{n}{OVERRIDE_SUFFIX}" for n in names}
        for name, new in self.renames.items():
            text = _rename_in_directive(text, name, new)
        text, self.inner = rename_inner_models(text, self.renames)
        return [text]

    def rewrite(self, body: str, model_fidelity: dict) -> str:
        """Rebind instances (ideal stand-in, then overrides) and record the
        result in ``model_fidelity`` — the dict every later return carries."""
        if self.ideal:
            body, hit = _rebind(body, REBIND)
            if hit:
                model_fidelity["rebound_to_ideal"] = {
                    k: sorted(r[1:] for r in v) for k, v in hit.items()}
        if self.renames:
            body, hit = _rebind(body, self.renames)
            model_fidelity["overrides"] = [
                {"subckt": name, "defined_as": new,
                 "instances": sorted(r[1:] for r in hit.get(name, [])),
                 **({"used_inside_directives": True} if name in self.inner else {})}
                for name, new in sorted(self.renames.items())]
        found = stand_ins(body)
        if found:
            model_fidelity["stand_ins"] = found
        return body


def _bad(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and (
        not math.isfinite(value) or abs(value) > NONPHYSICAL_LIMIT)


def _clamp_overflow(data: dict, fid: dict) -> dict[str, float]:
    """Clamp branch currents of KiCad generic op-amps above what the model's
    transconductor can supply (an ``op`` result's ``print all``)."""
    prefixes = tuple(f"e.x{s['ref'].lower()}." for s in fid.get("stand_ins", [])
                     if _FAMILY.get(s["subckt"]) == "kicad")
    return {k: v for k, v in data.items()
            if prefixes and k.lower().startswith(prefixes)
            and k.lower().endswith(("elow#branch", "ehigh#branch"))
            and isinstance(v, float) and abs(v) > CLAMP_LIMIT_A}


def _nonphysical(result: dict, fid: dict) -> dict[str, float]:
    kind = result.get("kind")
    data = result.get("data")
    bad: dict[str, float] = {}
    if kind == "op" and isinstance(data, dict):
        bad = {k: v for k, v in data.items() if _bad(v)}
        bad.update(_clamp_overflow(data, fid))
    elif kind in ("dc", "tran") and isinstance(data, dict):
        for k, series in data.items():
            hits = [v for v in series or [] if _bad(v)]
            if hits:
                bad[k] = max(hits, key=lambda v: abs(v) if math.isfinite(v) else math.inf)
    elif kind == "noise":
        bad = {k: result[k] for k in ("inoise_total", "onoise_total")
               if result.get(k) is not None and not math.isfinite(result[k])}
    elif kind == "ac" and isinstance(data, dict):
        for k, series in data.items():
            if any(not math.isfinite(v) for v in (series or {}).get("magnitude_db", [])):
                bad[k] = math.nan
    return bad


def finish(result: dict) -> dict:
    """Add the stand-in / override warnings, and turn a non-physical solution
    into a failed run."""
    fid = result.get("model_fidelity") or {}
    notes = [_warning(s) for s in fid.get("stand_ins", [])]
    notes += [f"directive subckt {o['subckt']} overrides the deck's definition "
              "but no top-level instance uses it; instances inside other "
              "subckts keep the original"
              for o in fid.get("overrides", [])
              if not o["instances"] and not o.get("used_inside_directives")]
    notes += [f"the directives define subckt {o['subckt']} for their own "
              f"subckts, and {', '.join(o['instances'])} was pointed at it too "
              "instead of the deck's definition; if that is not meant, rename it "
              "in the directives"
              for o in fid.get("overrides", [])
              if o["instances"] and o.get("used_inside_directives")]
    if notes:
        result["warnings"] = list(result.get("warnings") or []) + notes
    if not result.get("ok"):
        return result
    bad = _nonphysical(result, fid)
    if not bad:
        return result
    shown = sorted(bad.items(), key=lambda kv: -abs(kv[1]) if math.isfinite(kv[1]) else -math.inf)
    errors = [f"non-physical solution: {k} = {v:g} (not finite, above "
              f"{NONPHYSICAL_LIMIT:g}, or an op-amp clamp current above "
              f"{CLAMP_LIMIT_A:g} A); ngspice did not reach a real operating "
              "point, so no value is reported" for k, v in shown[:5]]
    if any(s["subckt"].startswith("kicad_builtin") for s in fid.get("stand_ins", [])):
        errors.append("the generic op-amp kicad_builtin_opamp's output clamp "
                      "overflows at elevated .temp; models=['opamp_ideal'] "
                      "has a clamp that does not")
    result.pop("data", None)
    result.update(ok=False, errors=errors, nonphysical=dict(shown))
    return result


__all__ = [
    "IDEAL_MODEL",
    "NONPHYSICAL_LIMIT",
    "REBIND",
    "StandIns",
    "finish",
    "is_stand_in",
    "library_text",
    "stand_ins",
]


def model_names(*tables) -> list[str]:
    """Every model name of ``tables`` plus the ideal op-amp stand-in, sorted."""
    return sorted({IDEAL_MODEL, *(name for table in tables for name in table)})
