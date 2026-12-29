"""The net classes and DRC rules a net's own declarations ask for (#702).

* A declared pair (``diff_pair_with``) with an ``impedance_ohm``, or with names no
  polarity rule pairs, gets a net class of its own (:func:`split_pair_classes`): a
  class has one width, and every reader of the project pairs two nets that are alone
  in a differential class whatever they are called.
* ``net_class`` names the class a net ends in (:func:`apply_net_classes`). It is a
  name, not a geometry: a new class takes the widths its nets would have had, so naming
  a class never narrows a rail or loses a solved impedance.
* ``max_length_mm`` is a ``length`` rule, and a declared pair with no solved impedance
  gets the ``skew`` rule a solved one has (:func:`declared_dru_rules`).

Every function returns its input unchanged for a spec that declares none of these.
"""
from __future__ import annotations

import re

from silkrein.core.authoring.diff_pair_coupling import (
    MAX_SKEW_MM,
    class_pairs,
    pair_skew_rules,
)
from silkrein.core.authoring.net_constraints import (
    constraint_warnings,
    declared_pairs,
    pair_impedance,
)
from silkrein.core.sexpr import dru_literal

#: Class fields a class built from nets of different classes takes the largest of.
_GEOMETRY = ("clearance", "track_width", "via_diameter", "via_drill", "diff_pair_gap",
             "diff_pair_width", "diff_pair_via_gap")

#: Priority of a named class whose nets had none: before ``Default``, after the derived.
_PRIORITY = 20

_PAIR_PREFIX = "DiffPair"


def _token(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")


def declares_classes(circuit) -> bool:
    """True when a net names its class or its partner: the project needs net classes."""
    return any(getattr(n, "net_class", None) or getattr(n, "diff_pair_with", None)
               for n in getattr(circuit, "nets", ()) or ())


def _class_of(patterns: list[dict]) -> dict[str, str]:
    return {str(p["pattern"]): str(p["netclass"]) for p in patterns}


def _assign(patterns: list[dict], net: str, cname: str) -> None:
    """``net`` matches exactly one class: ``cname``, or none for ``Default``."""
    patterns[:] = [p for p in patterns if p["pattern"] != net]
    if cname != "Default":
        patterns.append({"pattern": net, "netclass": cname})


def split_pair_classes(circuit, classes: list[dict], patterns: list[dict]) -> None:
    """Give each declared pair that needs one its own copy of its differential class,
    IN PLACE, before the impedance solve. A pair whose legs a declared current or a
    recipe moved to another class stays there; an emptied class goes."""
    nets = getattr(circuit, "nets", ()) or ()
    controlled = getattr(getattr(circuit, "board", None), "controlled_impedance", False)
    from silkrein.core.authoring.diff_pair_impedance import DEFAULT_DIFF_TARGETS
    for pair in declared_pairs(nets):
        class_of, by_name = _class_of(patterns), {c["name"]: c for c in classes}
        source = {class_of.get(n) for n in pair}
        cname = source.pop()
        if source or not str(cname).startswith(_PAIR_PREFIX):
            continue
        ohms = pair_impedance(nets, pair)
        named = bool(class_pairs(list(pair), differential=False)[0])
        if ohms is None and (named or (controlled and cname in DEFAULT_DIFF_TARGETS)):
            continue
        own = f"{_PAIR_PREFIX}_{_token(pair[0])}_{_token(pair[1])}"
        classes.insert(classes.index(by_name[cname]) + 1, {**by_name[cname], "name": own})
        for net in pair:
            _assign(patterns, net, own)
        if cname not in _class_of(patterns).values():
            classes.remove(by_name[cname])


def _merged(name: str, sources: list[dict]) -> dict:
    out = {**sources[0], "name": name,
           "priority": min(_PRIORITY, *(int(s.get("priority", _PRIORITY)) for s in sources))}
    for key in _GEOMETRY:
        values = [s[key] for s in sources if s.get(key) is not None]
        if values:
            out[key] = max(values)
    return out


def _follow_records(records: list[dict], class_of: dict[str, str]) -> None:
    """The solved pairs' records name the class each pair ended in, IN PLACE."""
    out = []
    for r in records:
        if "width_mm" not in r:
            out.append(r)
            continue
        by_class: dict[str, list] = {}
        for pair in r.get("pairs") or ():
            by_class.setdefault(class_of.get(pair[0], r["netclass"]), []).append(pair)
        out.extend({**r, "netclass": cname, "pairs": pairs} for cname, pairs in by_class.items())
        if not by_class:
            out.append(r)
    records[:] = out


def apply_net_classes(circuit, classes: list[dict], patterns: list[dict],
                      solved: set[str], records: list[dict]) -> None:
    """Put each net in the class it names, IN PLACE, once every class has its final
    geometry. A class that exists already is joined as it is. ``solved`` names the
    classes whose width is a solved impedance: their nets move only when the class they
    name has that width too, else they stay (:func:`declared_net_warnings` says so)."""
    wanted: dict[str, list[str]] = {}
    for n in getattr(circuit, "nets", ()) or ():
        if getattr(n, "net_class", None):
            wanted.setdefault(n.net_class, []).append(n.name)
    if not wanted:
        return
    by_name = {c["name"]: c for c in classes}
    for cname, nets in wanted.items():
        class_of = _class_of(patterns)
        sources = {net: class_of.get(net, "Default") for net in nets}
        distinct = list(dict.fromkeys(sources.values()))
        if cname in by_name:
            movable = [s for s in distinct if s not in solved or s == cname]
        elif len(distinct) == 1:
            movable = distinct
        else:
            movable = [s for s in distinct if s not in solved]
        if not movable:
            continue
        if cname not in by_name:
            by_name[cname] = _merged(cname, [by_name[s] for s in movable])
            classes.append(by_name[cname])
        for net in nets:
            if sources[net] in movable:
                _assign(patterns, net, cname)
    if records:
        _follow_records(records, _class_of(patterns))


def declared_dru_rules(circuit, skew_written: list[str]) -> list[str]:
    """``skew_written`` (the solved pairs' skew rules), a skew rule per declared pair none
    of them names, and a length rule per net with a ``max_length_mm``. All by net name,
    as KiCad pairs only names it knows."""
    nets = getattr(circuit, "nets", ()) or ()
    left = [p for p in declared_pairs(nets)
            if not any(all(f"'{dru_literal(leg)}'" in rule for leg in p) for rule in skew_written)]
    skew = pair_skew_rules([{"netclass": f"{a}_{b}", "pairs": [(a, b)]} for a, b in left])
    length = [(f'(rule "max_length_{_token(n.name)}"\n'
               f"\t(condition \"A.NetName == '{dru_literal(n.name)}'\")\n"
               f"\t(constraint length (max {n.max_length_mm:.6g}mm)))")
              for n in nets if getattr(n, "max_length_mm", None)]
    return skew_written + skew + length


def needs_dru(circuit) -> bool:
    """True when a net's declaration is a DRC rule, on a spec with or without a board."""
    return any(getattr(n, "max_length_mm", None) or getattr(n, "diff_pair_with", None)
               for n in getattr(circuit, "nets", ()) or ())


def declared_net_warnings(circuit, net_settings: dict | None) -> list[str]:
    """What the build did not do with a declaration, one line each."""
    from silkrein.core.legacy_emit import legacy_emit_classify_net
    nets = getattr(circuit, "nets", ()) or ()
    class_of = _class_of((net_settings or {}).get("netclass_patterns") or [])
    out = list(constraint_warnings(circuit))
    out += [(f"net {n.name!r} declares {n.voltage_v:g} V but is named as a ground: it stays a "
             f"ground and the voltage is not used") for n in nets
            if n.voltage_v is not None and legacy_emit_classify_net(n.name) == "ground"]
    out += [(f"net {n.name!r} names net class {n.net_class!r} but is in "
             f"{class_of.get(n.name, 'Default')!r}: that class carries the width solved for its "
             f"impedance, or a rule that outranks a name; give nets of one class one impedance")
            for n in nets if n.net_class and class_of.get(n.name, "Default") != n.net_class]
    controlled = getattr(circuit.board, "controlled_impedance", False)
    for a, b in declared_pairs(nets):
        if controlled and pair_impedance(nets, (a, b)) is not None:
            continue                                 # the solved class's record says it
        if not controlled:                           # else DiffPair_USB may have its default
            out.append(f"pair {a} / {b}: no impedance is solved for it, so DRC holds its skew "
                       f"({MAX_SKEW_MM:g} mm) and not its gap; give impedance_ohm on a "
                       f"controlled_impedance board for the rest")
    return out
