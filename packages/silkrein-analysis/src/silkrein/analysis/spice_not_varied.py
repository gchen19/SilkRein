"""What a tolerance run held fixed, and whether the measurement hangs on it (#700).

``spice_tolerance`` varies the R / L / C lines and the declared ``error_terms``.
Everything else in the deck (a source, a zener reference, an op-amp, a
regulator model) stays at one value, so a limit met by every simulated corner
says nothing about those devices. :func:`describe` reads the deck ngspice ran
and names each of them with the reason, and :func:`qualify_worst_case` /
:func:`qualify_monte_carlo` stop such a result from reading as a full pass.

**The path.** A held device counts against the verdict when it can move the
measured node. That is decided by topology, from the measured node outward:

* resistors, inductors, semiconductors, subcircuits and controlled sources are
  walked through on every pin, so an op-amp's inputs and supplies are both in
  the path of its output;
* a capacitor blocks DC. In ``op`` and ``dc`` it is neither walked nor counted,
  and an inductor is walked but not counted, because its value sets no DC
  voltage. In ``ac`` and ``tran`` both are walked and counted;
* a node that voltage sources tie to ground is fixed: those sources count, and
  whatever else hangs on that rail does not;
* in ``ac`` an independent source is the reference of the response and is not
  counted; nor is a source of 0 V, nor the source a ``dc`` analysis sweeps.

This errs towards naming a device: a stage that only loads a buffered output
is in the path too. ``tolerances={"V1": 0}`` declares a device exact; it stays
in the list with that reason and no longer counts.

Not seen: devices inside a ``.subckt`` (the instance is named instead).
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.analysis import simulation, spice_opamp_standin
from silkrein.analysis.spice_deck_edit import model_slot, x_tokens
from silkrein.core.component_values import parse_value

_GROUND = {"0", "gnd"}
#: Device letter -> how many of the fields after the name are nodes.
_NODES = {"R": 2, "L": 2, "C": 2, "V": 2, "I": 2, "D": 2, "B": 2, "F": 2, "H": 2,
          "W": 2, "Q": 3, "J": 3, "Z": 3, "S": 4, "T": 4, "O": 4}
_KIND = {"R": "resistor", "L": "inductor", "C": "capacitor", "V": "voltage source",
         "I": "current source", "D": "diode", "Q": "bipolar transistor", "M": "MOSFET",
         "J": "JFET", "Z": "MESFET", "X": "subcircuit", "B": "behavioural source",
         "E": "controlled source", "F": "controlled source", "G": "controlled source",
         "H": "controlled source", "K": "inductor coupling", "S": "switch",
         "W": "switch", "T": "transmission line", "O": "transmission line"}
_INCLUDE = re.compile(r"^\.(?:include|inc|lib)\s+(\"[^\"]+\"|'[^']+'|\S+)\s*$", re.IGNORECASE)
_COMMENT = re.compile(r"\s*;.*$|\s+(?:\$|//)\s.*$")
_V_OF = re.compile(r"\bv\s*\(([^()]*)\)", re.IGNORECASE)
_I_OF = re.compile(r"\bi\s*\(\s*([^()\s]+)\s*\)", re.IGNORECASE)
_WAVEFORM = re.compile(r"\b(?:pulse|sin|exp|pwl|sffm|am|trnoise|trrandom)\b", re.IGNORECASE)
_EXACT = "declared exact (tolerance 0 %)"


@dataclass
class _Device:
    ref: str                    # the part's reference, upper case
    name: str                   # the netlist line's own name, upper case
    letter: str
    nodes: list[str]            # lower case, ground as "0"
    senses: list[str] = field(default_factory=list)     # sources whose current it reads
    fields: list[str] = field(default_factory=list)     # what follows the name
    zero: bool = False          # an independent source of exactly 0


def split_exact(tolerances: dict | None, passives: set[str]
                ) -> tuple[dict | None, set[str]]:
    """``tolerances`` without its zeros for devices that are not ``passives``
    (the netlist's R / L / C lines), and the refs of those: ``{"V1": 0}``
    declares the source exact."""
    exact = {str(k).upper() for k, v in (tolerances or {}).items()
             if v == 0 and not isinstance(v, bool)} - passives
    if not exact:
        return tolerances, exact
    return {k: v for k, v in tolerances.items() if str(k).upper() not in exact}, exact


# --- reading the deck -----------------------------------------------------------

def _logical_lines(text: str, base: Path, *, title: bool = True,
                   seen: frozenset = frozenset()):
    """Top-level device lines of a deck and of the files it includes, with
    ``+`` lines joined and comments dropped."""
    joined: list[str] = []
    for raw in text.splitlines()[1 if title else 0:]:
        line = _COMMENT.sub("", raw).strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and joined:
            joined[-1] += " " + line[1:].strip()
        else:
            joined.append(line)
    depth, control = 0, False
    for line in joined:
        word = line.split()[0].lower()
        if word in (".control", ".endc"):
            control = word == ".control"
        elif control:
            continue
        elif word == ".subckt":
            depth += 1
        elif word == ".ends":
            depth = max(0, depth - 1)
        elif depth:
            continue
        elif m := _INCLUDE.match(line):
            path = (base / m.group(1).strip("\"'")).resolve()
            if path not in seen and path.is_file():
                yield from _logical_lines(path.read_text(errors="replace"), path.parent,
                                          title=False, seen=seen | {path})
        elif not line.startswith("."):
            yield line


def _node(token: str) -> str:
    low = token.lower().removeprefix("/")
    return "0" if low in _GROUND else low


def _is_zero_source(rest: list[str]) -> bool:
    text = " ".join(rest)
    if _WAVEFORM.search(text):
        return False
    toks = [t for t in rest if t.upper() != "DC"]
    return not toks or toks[0].upper() == "AC" or parse_value(toks[0]) == 0


def _controlled(plain: list[str], expression: str) -> list[str]:
    """The node fields of an E / G line: output pair and control pairs."""
    if m := re.match(r"poly\s*\(\s*(\d+)\s*\)$", (plain[2:3] or [""])[0], re.IGNORECASE):
        return plain[:2] + plain[3:3 + 2 * int(m.group(1))]
    # E1 out 0 VOL='...' has no control pins; its v(...) are read as an expression
    return plain[:2 if re.search(r"[({=]", expression) else 4]


def _device(line: str) -> _Device:
    toks = x_tokens(line)
    name, letter = toks[0].upper(), toks[0][0].upper()
    fields = toks[1:]
    plain = [t for t in fields if "=" not in t]
    senses: list[str] = []
    if letter == "X":
        slot = model_slot(toks)
        nodes = toks[1:slot] if slot else []
    elif letter == "K":
        nodes = []
    elif letter == "M":                 # d g s [b] model
        nodes = plain[:3 if len(plain) == 4 else 4]
    elif letter in "EG":
        nodes = _controlled(plain, " ".join(fields[2:]))
    elif letter in _NODES:
        nodes = plain[:_NODES[letter]]
    else:                               # a letter we cannot read: every field
        nodes = [t.strip("[]") for t in plain]
    if letter in "FHW" and len(plain) > 2:
        senses = [plain[2].upper()]
    expression = " ".join(fields[2:]) if letter in "BEGRLC" else ""
    named = [n for m in _V_OF.findall(expression) for n in m.split(",")]
    senses += [s.upper() for s in _I_OF.findall(expression)]
    # kicad-cli writes U1 as XU1 and Q1 as MQ1
    ref = name[1:] if re.match(r"X[A-Z]+\d|MQ\d", name) else name
    return _Device(ref, name, letter, [_node(n.strip()) for n in (*nodes, *named)],
                   senses, fields, letter in "VI" and _is_zero_source(fields[2:]))


def _devices(deck: Path | str) -> list[_Device]:
    """The top-level devices of a deck: a file, or its text."""
    text, base = ((deck.read_text(errors="replace"), deck.parent)
                  if isinstance(deck, Path) else (deck, Path()))
    return [_device(line) for line in _logical_lines(text, base)]


# --- the path -------------------------------------------------------------------

def _tied_to_ground(devices: list[_Device]) -> dict[str, list[str]]:
    """``{node: [source names]}`` for each node a chain of voltage sources
    ties to ground."""
    tied: dict[str, list[str]] = {"0": []}
    sources = [d for d in devices if d.letter == "V" and len(d.nodes) == 2]
    grew = True
    while grew:
        grew = False
        for d in sources:
            for a, b in (d.nodes, d.nodes[::-1]):
                if a in tied and b not in tied:
                    tied[b] = [*tied[a], d.name]
                    grew = True
    return tied


def _start(devices: list[_Device], probe: str) -> tuple[list[str], list[str]] | None:
    """``(nodes, device names)`` the measurement is read at; ``None`` when the
    probe is no node or branch of the deck."""
    low = probe.strip().lower()
    if m := re.fullmatch(r"v\((.+)\)", low):
        low = m.group(1)
    for d in devices:
        if low == f"{d.name.lower()}#branch":
            return list(d.nodes), [d.name]
    node = _node(low)
    return ([node], []) if any(node in d.nodes for d in devices) else None


def _in_path(devices: list[_Device], probe: str, kind: str) -> set[str]:
    """Names of the devices that can move ``probe`` (see the module docstring).
    All of them when the probe cannot be placed in the deck."""
    begin = _start(devices, probe)
    if begin is None:
        return {d.name for d in devices}
    dc = kind in ("op", "dc")
    tied = _tied_to_ground(devices)
    by_name = {d.name: d for d in devices}
    at: dict[str, list[_Device]] = {}
    pins = {d.name: d.nodes for d in devices if not (dc and d.letter == "C")}
    if not dc:                          # a coupling reaches both its inductors
        pins.update({d.name: [n for f in d.fields if f.upper() in by_name
                              for n in by_name[f.upper()].nodes]
                     for d in devices if d.letter == "K"})
    for name, ends in pins.items():
        for n in set(ends):
            at.setdefault(n, []).append(by_name[name])
    nodes, names = begin
    path = set(names)
    # a branch current depends on what loads the branch, tied or not
    free = set(nodes) - {"0"} if names else set()
    seen = set(nodes)
    todo = deque(nodes)
    while todo:
        node = todo.popleft()
        if node in tied and node not in free:
            path.update(tied[node])
            continue
        for d in at.get(node, []):
            if d.name in path and d.name not in names:
                continue
            path.add(d.name)
            sensed = [by_name[s] for s in d.senses if s in by_name]
            path.update(s.name for s in sensed)
            for n in (n for s in sensed for n in s.nodes):
                if n != "0" and n not in free:      # its current is what counts
                    free.add(n)
                    seen.add(n)
                    todo.append(n)
            for n in pins[d.name]:
                if n not in seen:
                    seen.add(n)
                    todo.append(n)
    return path


# --- the reasons ----------------------------------------------------------------

_MODEL_PARAMS = "semiconductor model parameters are not varied"
#: Device letter -> why it kept one value.
_WHY = {
    "V": "source value held; error_terms varies a voltage source as kind 'reference'",
    "I": "source value held; no error term varies it",
    "D": ("diode model parameters are not varied; to cover a zener's tolerance, simulate "
          "it as a voltage source with a 'reference' error term"),
    **dict.fromkeys("QMJZ", _MODEL_PARAMS),
    **dict.fromkeys("RLC", "no plain value was varied on this line"),
}


def _reason(d: _Device, injected: set[str]) -> str:
    if d.letter == "X":
        slot = model_slot(["X", *d.fields])
        model = d.fields[slot - 1] if slot else "?"
        if spice_opamp_standin.is_stand_in(model):
            return (f"generic op-amp {model.lower()}, one fixed model; declare its offset "
                    "and bias in error_terms as kind 'opamp'")
        return (f"model {model} runs with one parameter set; error_terms can add an "
                "op-amp's or a reference's error")
    if d.zero:
        return "0 V / 0 A source: it has no value to vary"
    if d.name in injected:
        return ("held at the value given in sources, which error_terms cannot reach; "
                "put it in the netlist to vary it")
    return _WHY.get(d.letter, "this kind of device has no tolerance or error term")


def _counts(d: _Device, kind: str, swept: str | None) -> bool:
    if d.letter in "VI" and (d.zero or kind == "ac" or d.name == swept):
        return False
    return not (kind in ("op", "dc") and d.letter in "LCK")


def _aliases(terms: dict) -> dict[str, set[str]]:
    """The netlist names each ``error_terms`` ref may go by."""
    return {ref: {ref, f"X{ref}", str(decl.get("instance") or ref).upper()}
            for ref, decl in terms.items()}


def _with_sources(devices: list[_Device], sources: list) -> tuple[list[_Device], set[str]]:
    """The devices plus the injected ``sources`` a run that failed early never
    wrote, and the names of all injected ones."""
    given = [s if isinstance(s, simulation.SpiceSource) else simulation.SpiceSource(**s)
             for s in sources]
    have = {d.name for d in devices}
    extra = [_device(s.to_spice_line()) for s in given if s.ref.upper() not in have]
    return devices + extra, {s.ref.upper() for s in given}


def describe(deck: Path | str, *, probe: str, analysis: dict, variables: dict,
             held: dict, terms: dict, injected_terms: list[dict], sources: list,
             exact: set[str]) -> dict:
    """``{"not_varied": {ref: {device, reason, in_path}}, "held_in_path":
    [refs]}`` for one deck.

    ``variables``: what varies, with ``effects`` on netlist devices.
    ``terms``: every declared ``error_terms`` ref, also one whose range is zero
    at this temperature. ``held``: the R / L / C the run left out, with why."""
    kind = analysis["kind"]
    devices, injected = _with_sources(_devices(deck), sources)
    known = {r for d in devices for r in (d.ref, d.name)}
    if unknown := sorted(exact - known):
        msg = f"tolerances names {unknown}, which are not devices of the simulated deck"
        raise ValueError(msg)
    aliases = _aliases(terms)
    varied = {e[0] for v in variables.values() for e in v["effects"]}.union(
        *(aliases[v["part"]] for v in variables.values() if "part" in v))
    termed = set().union(*aliases.values())
    ours = {i["ref"] for i in injected_terms}
    swept = str(analysis.get("source_ref", "")).upper() or None
    path = _in_path(devices, probe, kind)
    listed: dict[str, dict[str, Any]] = {}
    counted: set[str] = set()
    for d in devices:
        names = {d.ref, d.name}
        if names & varied or d.name in ours:
            continue
        declared = bool(names & exact) or held.get(d.name, "").startswith("tolerance is 0 %")
        if names & exact:
            why = _EXACT
        elif d.name in held:
            why = held[d.name]
        elif names & termed:
            why, declared = "its error_terms are zero at this temperature", True
        elif d.name == swept:
            why = "swept by the dc analysis"
        else:
            why = _reason(d, injected)
        in_path = d.name in path
        listed[d.ref] = {"device": _KIND.get(d.letter, "device"), "reason": why,
                         "in_path": in_path}
        if in_path and not declared and _counts(d, kind, swept):
            counted.add(d.ref)
    return {"not_varied": {r: listed[r] for r in sorted(listed)},
            "held_in_path": sorted(counted)}


# --- the verdict ----------------------------------------------------------------

def _note(refs: list[str], what: str) -> str:
    return (f"{what} covers only the varied parts: {', '.join(refs)} can move the measured "
            "node and stayed at one value (reasons in not_varied). Declare its error in "
            "error_terms, or state that it is exact with tolerances={ref: 0}")


def qualify_worst_case(out: dict) -> dict:
    """Withhold ``pass: true`` when a held device is in the path: ``pass`` is
    then ``None`` and ``pass_varied_only`` carries what the corners showed. A
    failure stays a failure."""
    refs = out.get("held_in_path") or []
    out["partial"] = bool(refs)
    if refs and out.get("pass"):
        out.update({"pass": None, "pass_varied_only": True})
        out["warnings"].append(_note(refs, "pass is withheld: this result"))
    return out


def qualify_monte_carlo(out: dict) -> dict:
    """Mark a pass rate that leaves a device in the path out."""
    refs = out.get("held_in_path") or []
    out["partial"] = bool(refs)
    if refs and out.get("pass_rate") is not None:
        out["warnings"].append(_note(refs, "pass_rate"))
    return out


def combine(out: dict, results: list[dict]) -> dict:
    """One verdict over several temperatures: a failure at any of them fails,
    and a withheld or missing one leaves the whole undecided."""
    verdicts = [r.get("pass") for r in results]
    out["pass"] = (False if any(v is False for v in verdicts) else
                   None if None in verdicts else True)
    out["held_in_path"] = sorted({ref for r in results for ref in r.get("held_in_path", [])})
    out["partial"] = bool(out["held_in_path"])
    if out["pass"] is None and all(v or r.get("pass_varied_only")
                                   for v, r in zip(verdicts, results, strict=True)):
        out["pass_varied_only"] = True
    return out


__all__ = ["combine", "describe", "qualify_monte_carlo", "qualify_worst_case",
           "split_exact"]
