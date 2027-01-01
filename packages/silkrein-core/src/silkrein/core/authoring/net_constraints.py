"""What a spec's net says about itself: partner, impedance, length, class, voltage (#702).

Five optional keys of a ``nets[]`` entry, read by :func:`parse_net_constraints`:

* ``diff_pair_with`` - the name of the other leg. One leg saying it is enough. It
  replaces the pairing by name, so the legs may be called anything.
* ``impedance_ohm`` - the net's target impedance: single-ended, or the pair's
  DIFFERENTIAL impedance on a net that is a leg of a declared pair. It becomes a
  ``board.impedance_targets`` entry (:func:`board_with_net_targets`), so there is one
  solver, one net class and one DRC rule per target however it was declared.
* ``max_length_mm`` - the longest the net may be routed: a DRC ``length`` rule.
* ``net_class`` - the KiCad net class the net belongs to, by name.
* ``voltage_v`` - the nominal voltage of a supply rail. It makes the net a power net
  whatever its name, and replaces the voltage the name would give.

The build also records them in the project file (:func:`constraint_text_variables`), as
the schematic has no place for them: a tool that is handed the project, not the spec,
reads them back with :func:`project_net_constraints` and puts them on its net graph.
Nothing here writes a byte for a spec that uses none of the five.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from ..kicad_files import KiCadFileError, project_error, read_project

#: The five keys, in the order they are recorded.
FIELDS = ("diff_pair_with", "impedance_ohm", "max_length_mm", "net_class", "voltage_v")

#: The ``.kicad_pro`` ``text_variables`` key the declared fields are recorded in, as JSON.
CONSTRAINTS_VAR = "SILKREIN_NET_CONSTRAINTS"

#: Letters, digits and ``_ - + .``: a comma joins composite classes, a quote ends a DRC
#: rule's string.
_CLASS_NAME = re.compile(r"[A-Za-z0-9_+.\-]+")


def _number(value, where: str, unit: str, *, positive: bool) -> float | None:
    if value is None:
        return None
    try:
        got = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError):
        got = math.nan
    if math.isfinite(got) and (got > 0 or (got != 0 and not positive)):
        return got
    kind = "above zero" if positive else "other than zero (a ground is known by its name)"
    msg = f"{where} must be a number {kind} ({unit}), got {value!r}"
    raise ValueError(msg)


def _name(value, where: str, what: str) -> str | None:
    if value is None or (isinstance(value, str) and value):
        return value
    msg = f"{where} must be {what}, got {value!r}"
    raise ValueError(msg)


def parse_net_constraints(n: dict, i: int) -> dict:
    """The five fields of ``nets[i]`` as ``NetSpec`` keywords, each checked on its own;
    what they say about each other is :func:`check_net_constraints`'s."""
    at = f"nets[{i}]"
    cls = _name(n.get("net_class"), f"{at}.net_class", "a net class name")
    if cls is not None and not _CLASS_NAME.fullmatch(cls):
        msg = f"{at}.net_class {cls!r}: use letters, digits and _ - + . only"
        raise ValueError(msg)
    return {
        "diff_pair_with": _name(n.get("diff_pair_with"), f"{at}.diff_pair_with",
                                "the name of the pair's other net"),
        "impedance_ohm": _number(n.get("impedance_ohm"), f"{at}.impedance_ohm", "ohms",
                                 positive=True),
        "max_length_mm": _number(n.get("max_length_mm"), f"{at}.max_length_mm", "mm",
                                 positive=True),
        "net_class": cls,
        "voltage_v": _number(n.get("voltage_v"), f"{at}.voltage_v", "volts", positive=False),
    }


def _get(net, key: str):
    return net.get(key) if isinstance(net, dict) else getattr(net, key, None)


def declared_pairs(nets) -> list[tuple[str, str]]:
    """The declared pairs, each once, ``(leg that comes first in the spec, other)``."""
    out: dict[frozenset, tuple[str, str]] = {}
    order = {_get(n, "name"): k for k, n in enumerate(nets)}
    for n in nets:
        name, other = _get(n, "name"), _get(n, "diff_pair_with")
        if other is not None and other in order:
            pair = (name, other) if order[name] <= order[other] else (other, name)
            out.setdefault(frozenset(pair), pair)
    return list(out.values())


def pair_impedance(nets, pair: tuple[str, str]) -> float | None:
    """The differential impedance either leg of ``pair`` declares."""
    return next((float(z) for n in nets if _get(n, "name") in pair
                 and (z := _get(n, "impedance_ohm")) is not None), None)


def check_net_constraints(nets) -> None:
    """Refuse fields that contradict each other across nets, all named at once."""
    from .pcb.spec_model import LENGTH_CLASS_ENUM
    by_name = {n.name: n for n in nets}
    partner: dict[str, str] = {}
    bad: list[str] = []
    for n in nets:
        other = n.diff_pair_with
        if n.net_class in LENGTH_CLASS_ENUM:
            bad.append(f"net {n.name!r}: net_class {n.net_class!r} is a length_class value, "
                       f"which has a class of its own; pick another name")
        if other is None:
            continue
        if other not in by_name or other == n.name:
            bad.append(f"net {n.name!r}: diff_pair_with {other!r} is not another net of the spec")
            continue
        for a, b in ((n.name, other), (other, n.name)):
            if partner.setdefault(a, b) != b:
                bad.append(f"net {a!r} is paired with both {partner[a]!r} and {b!r}")
    for a, b in declared_pairs(nets):
        legs = by_name[a], by_name[b]
        ohms = {leg.impedance_ohm for leg in legs} - {None}
        if len(ohms) > 1:
            bad.append(f"pair {a!r} / {b!r}: impedance_ohm is the pair's differential impedance, "
                       f"and its legs declare {sorted(ohms)}")
        classes = {leg.net_class for leg in legs} - {None}
        if len(classes) > 1:
            bad.append(f"pair {a!r} / {b!r}: its legs name two net classes, {sorted(classes)}")
        bad.extend(f"net {leg.name!r}: a leg of a differential pair is no supply rail, so it "
                   f"cannot declare voltage_v" for leg in legs if leg.voltage_v is not None)
    if bad:
        raise ValueError("; ".join(dict.fromkeys(bad)))


# --- impedance: into the board block -------------------------------------------

def _same_target(target, names: tuple[str, ...]) -> bool:
    if not isinstance(target, dict):
        return False
    if len(names) == 2:
        return {str(x) for x in target.get("pair") or ()} == set(names)
    return not target.get("pair") and str(target.get("net") or target.get("name")) == names[0]


def _ohms(target: dict, keys: tuple[str, ...]) -> float | None:
    try:
        return next((float(target[k]) for k in keys if target.get(k) is not None), None)
    except (TypeError, ValueError):
        return None


def net_targets(nets) -> list[dict]:
    """The ``board.impedance_targets`` entries the nets' ``impedance_ohm`` stands for."""
    pairs = declared_pairs(nets)
    paired = {name for pair in pairs for name in pair}
    out: list[dict] = [{"net": name, "z0": z} for n in nets
                       if (z := _get(n, "impedance_ohm")) is not None
                       and (name := _get(n, "name")) not in paired]
    return out + [{"pair": list(p), "zdiff": z} for p in pairs
                  if (z := pair_impedance(nets, p)) is not None]


def board_with_net_targets(board_raw, nets):
    """``board_raw`` (the spec's ``board`` block) with :func:`net_targets` added to its
    ``impedance_targets``; the same object when there is nothing to add. A target the
    block already gives for the same net or pair is kept (it may carry a layer or a
    width) and must agree on the ohms. Without ``controlled_impedance`` nothing is
    added: the fab holds no impedance there (:func:`constraint_warnings` says so)."""
    wanted = net_targets(nets)
    if not wanted or not isinstance(board_raw, dict) or not board_raw.get("controlled_impedance"):
        return board_raw
    given = board_raw.get("impedance_targets") or []
    if not isinstance(given, list):
        return board_raw                                  # the board parser's to refuse
    added = []
    for t in wanted:
        names = tuple(t.get("pair") or (t["net"],))
        ohms = t["zdiff"] if "pair" in t else t["z0"]
        same = next((g for g in given if _same_target(g, names)), None)
        if same is None:
            added.append(t)
            continue
        theirs = _ohms(same, ("zdiff", "zdiff_ohm", "z_diff", "z_diff_ohm") if "pair" in t
                       else ("z0", "z0_ohm", "impedance_ohm"))
        if theirs != ohms:
            msg = (f"{' / '.join(names)}: impedance_ohm is {ohms:g} and "
                   f"board.impedance_targets says {theirs}: declare it once")
            raise ValueError(msg)
    return {**board_raw, "impedance_targets": [*given, *added]} if added else board_raw


# --- the record in the project file --------------------------------------------

def net_constraints(circuit) -> dict[str, dict]:
    """``{net: {field: value}}`` of the declared fields; ``diff_pair_with`` on both legs."""
    nets = [n for n in getattr(circuit, "nets", ()) or () if getattr(n, "name", None)]
    out = {n.name: {k: v for k in FIELDS if (v := getattr(n, k, None)) is not None}
           for n in nets}
    for a, b in declared_pairs(nets):
        out[a]["diff_pair_with"], out[b]["diff_pair_with"] = b, a
        if (ohms := pair_impedance(nets, (a, b))) is not None:
            out[a]["impedance_ohm"] = out[b]["impedance_ohm"] = ohms
    return {name: got for name, got in out.items() if got}


def constraint_text_variables(circuit) -> dict[str, str]:
    """The project ``text_variables`` that carry the fields; ``{}`` when none is declared."""
    got = net_constraints(circuit)
    return {CONSTRAINTS_VAR: json.dumps(got, sort_keys=True)} if got else {}


def project_net_constraints(path: Path | str) -> dict[str, dict]:
    """The record beside ``path`` (a project, schematic or board file); ``{}`` when the
    project file is missing or carries none. One that is there and cannot be read raises
    :class:`~silkrein.core.kicad_files.KiCadFileError` (#1046): nobody knows what it
    declared, and an empty answer reads as "nothing"."""
    pro = Path(path).with_suffix(".kicad_pro")
    if why := project_error(pro):
        msg = (f"{why} So the voltages, pairs, impedances and lengths declared for this "
               "project's nets are not known")
        raise KiCadFileError(pro, why.code, msg)
    try:
        doc = read_project(pro)
        got = json.loads(doc["text_variables"][CONSTRAINTS_VAR])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(got, dict):
        return {}
    return {str(net): row for net, row in got.items() if isinstance(row, dict)}


def for_graph_nets(constraints: dict[str, dict], names) -> dict[str, dict]:
    """``constraints`` keyed by the netlist's own names: KiCad writes a net labelled only
    on a sheet as ``/sheet/NAME``. A name two sheets both use is left out."""
    names = [str(n) for n in names]
    leaves: dict[str, list[str]] = {}
    for name in names:
        leaves.setdefault(name.rsplit("/", 1)[-1], []).append(name)
    here: dict[str, str] = {}
    for net in constraints:
        hits = [net] if net in names else leaves.get(net, [])
        if len(hits) == 1:
            here[net] = hits[0]
    out = {here[net]: dict(row) for net, row in constraints.items() if net in here}
    for row in out.values():
        if "diff_pair_with" in row:
            row["diff_pair_with"] = here.get(row["diff_pair_with"], row["diff_pair_with"])
    return out


def constraint_warnings(circuit) -> list[str]:
    """What this board will not hold of an ``impedance_ohm``: on a board without
    ``controlled_impedance`` it is recorded and nothing is solved from it."""
    nets = [n.name for n in circuit.nets if n.impedance_ohm is not None]
    if not nets or getattr(circuit.board, "controlled_impedance", False):
        return []
    return [(f"impedance_ohm on {', '.join(nets)} is recorded but not built: the board does not "
             f"set controlled_impedance, so no width is solved and no DRC rule checks it. Set "
             f"board.controlled_impedance: true")]
