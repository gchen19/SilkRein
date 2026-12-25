"""What a triage part class reads: its fields and the candidate parameter keys.

An offline caller writes the candidates' ``parameters`` and the spec's
constraints by hand, so a wrong name is the usual first failure. Before this
module a constraint on a field the class does not have read as *marginal —
candidate is missing this field* on every candidate, and a ``parameters`` key
that no field reads was dropped without a word. Here:

* :func:`class_vocabulary` — the class's fields, each with the parameter keys
  it reads (in the order tried);
* :func:`unknown_constraint_error` — a constraint whose field no source can
  supply is refused, with the vocabulary attached;
* :func:`unknown_ranking_error` — the same for a priority or a weight;
* :func:`unrecognised_parameters` — every candidate parameter key no field
  reads, with the nearest field where one is close.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

from silkrein.parts.extraction.electrical_characteristics import QUANTITIES
from silkrein.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_classes import KEYS_CAPTURED
from silkrein.parts.footprints.triage_directions import COMPUTED_FIELDS, SIZE_FIELDS
from silkrein.parts.footprints.triage_loss import LOSS_CLASSES
from silkrein.parts.footprints.triage_model import PartRequirement

#: Below this similarity a key gets no ``nearest`` (a guess would mislead).
_NEAREST_FLOOR = 0.6
#: Words that many keys share. "Current - Limit" and "Current - Output" have one of them
#: in common, and nothing else; "Mounting Type" is no "Output Type".
_SHARED_WORDS = frozenset({"current", "voltage", "output", "input", "supply", "max", "min",
                           "typ", "to", "type", "size", "frequency"})
#: Names whose words mislead: the field each is here, or none.
_KNOWN_NAMES = {
    "supply_current": "quiescent_current", "Current - Supply (Max)": "quiescent_current",
    "unity_gain_stable": "min_stable_gain", "decompensated": "min_stable_gain",
    "Drive Voltage (Max Rds On, Min Rds On)": None,  # a gate drive, no resistance
    "Noise - 10Hz to 10kHz": None,                   # not the noise from 0.1 to 10 Hz
    "Current - Drain (Idss) @ Vds (Vgs=0)": None}    # a leakage, no rating


def _keys_checked(part_class: str, unverified: list[str], fields: dict) -> str:
    """What the class's parameter keys were compared with, in words."""
    if len(unverified) == len(fields):
        return "never compared with a live DigiKey payload"
    but = " (except unverified_fields)" if unverified else ""
    if when := KEYS_CAPTURED.get(part_class):
        return (f"verified{but} against a DigiKey capture that is not in this repository, dated "
                f"{when}; not checked since")
    return f"no dated capture is recorded for these keys{but}: treat them as unverified"


def class_vocabulary(part_class: str) -> dict:
    """``{"part_class", "fields": {field: [parameter keys]}, ...}`` for one class.

    The keys are what a candidate's ``parameters`` map must use (DigiKey's
    ``ParameterText`` names); the field names are what a constraint, a
    priority or a weight names. ``datasheet_fields`` are the class's quantities that
    only a datasheet table gives, ``unverified_fields`` those whose parameter keys were
    never compared with a live distributor payload, ``parameter_keys_checked`` what the
    others were compared with and when, and ``computed_fields`` what is worked
    out from the spec's operating point and board (#594). ``size_fields`` are the two that
    every class has (#595), with their units.
    """
    fields: dict[str, list[str]] = {}
    for spec in CLASS_ATTRIBUTE_MAPS[part_class]["fields"]:
        keys = fields.setdefault(spec.field, [])
        keys.extend(a for a in spec.attributes if a not in keys)
    cmap = CLASS_ATTRIBUTE_MAPS[part_class]
    unverified = [spec.field for spec in cmap["fields"] if spec.unverified]
    return {"part_class": part_class, "fields": fields,
            "datasheet_fields": list(cmap.get("datasheet", ())),
            **({"unverified_fields": unverified} if unverified else {}),
            "parameter_keys_checked": _keys_checked(part_class, unverified, fields),
            **({"computed_fields": list(COMPUTED_FIELDS)} if part_class in LOSS_CLASSES else {}),
            "size_fields": dict(SIZE_FIELDS),
            "note": "constraints name fields; a candidate's parameters use "
                    "the keys listed under each field"}


def known_fields(part_class: str, with_datasheets: bool) -> set[str]:
    """What a constraint or a priority may name: the class's fields, and with
    datasheet tables every quantity a table can state (#591). Loss and junction
    temperature need no source, but a class with a loss model (#594)."""
    fields = {spec.field for spec in CLASS_ATTRIBUTE_MAPS[part_class]["fields"]}
    fields |= SIZE_FIELDS.keys()
    if part_class in LOSS_CLASSES:
        fields |= COMPUTED_FIELDS.keys()
    return fields | set(QUANTITIES) if with_datasheets else fields


def _with_datasheet(vocab: dict) -> dict[str, list[str]]:
    """The class's fields for finding a near name, those only a table gives included."""
    return {**{f: [] for f in vocab["datasheet_fields"]}, **vocab["fields"]}


def unknown_constraint_error(req: PartRequirement,
                             with_datasheets: bool) -> dict | None:
    """A structured error when a constraint names a field nothing supplies.

    A class field is supplied by the distributor parameters; with datasheet
    tables (``with_datasheets``) any electrical-characteristics quantity is
    too. ``None`` when every constraint field is known.
    """
    known = known_fields(req.part_class, with_datasheets)
    unknown = [c.field for c in req.constraints if c.field not in known]
    if not unknown:
        return None
    vocab = class_vocabulary(req.part_class)
    listed = [f for f in unknown if f in QUANTITIES]
    hints = {f: n for f in unknown if f not in QUANTITIES
             and (n := _nearest_field(f, _with_datasheet(vocab))) is not None}
    return {"ok": False,
            "error": f"constraints name fields the {req.part_class} class "
                     f"does not have: {', '.join(unknown)} (fields: "
                     f"{', '.join(vocab['fields'])})"
                     + (f". Only a datasheet table gives {', '.join(listed)}"
                        if listed else ""),
            "unknown_fields": unknown,
            **({"did_you_mean": hints} if hints else {}),
            "vocabulary": vocab}


def unknown_ranking_error(req: PartRequirement, weights: Any, with_datasheets: bool,
                          special: tuple[str, ...]) -> dict | None:
    """The same for a priority or a weight. ``special``: what can be ranked on beside the
    class's fields. An agent told only that ``unit_price`` is unknown gave up on the price and
    got a ranking on the constraints (#598)."""
    known = known_fields(req.part_class, with_datasheets) | set(special)
    named = {"priorities": req.priorities, "weights": weights if isinstance(weights, dict) else ()}
    for what, names in named.items():
        unknown = [str(n) for n in names if n not in known]
        if not unknown:
            continue
        vocab = class_vocabulary(req.part_class)
        fields = vocab["fields"]
        listed = [n for n in unknown if n in QUANTITIES]
        hints = {n: near for n in unknown if n not in QUANTITIES
                 and (near := _nearest_ranked(n, _with_datasheet(vocab), special)) is not None}
        guess = f". Did you mean {', '.join(dict.fromkeys(hints.values()))}?" if hints else ""
        table = f". Only a datasheet table gives {', '.join(listed)}" if listed else ""
        return {"ok": False,
                "error": f"{what} name unknown fields: {', '.join(unknown)}{guess}{table} "
                         f"(fields: {', '.join([*special, *fields])})",
                "unknown_fields": unknown,
                **({"did_you_mean": hints} if hints else {}),
                "vocabulary": class_vocabulary(req.part_class)}
    return None


#: What else people call the things that every part is ranked on.
_RANKED_NAMES = {
    "price": (r"(?:unit|piece|total|lowest|low|min|best)?_?(?:price|cost)s?"
              r"(?:_(?:per|at|each|usd|eur)\w*)?"),
    "stock": r"(?:in_?)?stock(?:_\w+)?|availability|inventory|quantity_available",
    "package": r"package_\w+|case(?:_size)?|footprint",
    "lifecycle": r"life_?cycle(?:_\w+)?|(?:part|product)_status|status"}


def _nearest_ranked(name: str, fields: dict[str, list[str]],
                    special: tuple[str, ...]) -> str | None:
    plain = re.sub(r"\W+", "_", name.strip().lower()).strip("_")
    for field in special:
        if re.fullmatch(_RANKED_NAMES.get(field, field), plain):
            return field
    return _nearest_field(name, fields)


def misplaced_key_hint(spec: Any) -> str:
    """For a spec refused for an unknown key: a field is no key, it goes in a constraint."""
    if not isinstance(spec, dict) or spec.get("part_class") not in CLASS_ATTRIBUTE_MAPS:
        return ""
    known = known_fields(spec["part_class"], with_datasheets=True)
    fields = sorted(str(k) for k in spec if k in known)
    return "" if not fields else (
        f". {', '.join(fields)}: a field is limited in constraints, "
        f'[{{"field": "{fields[0]}", "op": "<=", "value": ..., "unit": ...}}]')


def unrecognised_parameters(part_class: str, candidates: list[dict]) -> list[dict]:
    """Every candidate ``parameters`` key that no field of the class reads.

    One row per key, ``{"key", "candidates", "nearest_field",
    "parameter_key"}``: how many candidates carry it, and, where the key is
    close to a field name or to one of its parameter keys, that field and the
    key it reads. A key that IS a field name (``quiescent_current``) gets
    that field: the value belongs under the field's parameter key.
    """
    fields = class_vocabulary(part_class)["fields"]
    accepted = {k for keys in fields.values() for k in keys}
    counts: dict[str, int] = {}
    for cand in candidates:
        for key in (cand.get("parameters") or {}):
            if key not in accepted:
                counts[str(key)] = counts.get(str(key), 0) + 1
    rows = []
    for key in sorted(counts):
        row: dict[str, Any] = {"key": key, "candidates": counts[key]}
        nearest = _field_for_key(str(key), fields)
        if nearest is not None:
            row["nearest_field"] = nearest
            row["parameter_key"] = fields[nearest][0]
        rows.append(row)
    return rows


def vocabulary_extras(part_class: str, entries: list[dict]) -> dict:
    """The keys :func:`triage_parts` adds to its result for naming help.

    ``unrecognised_parameters`` when any candidate key matched no field;
    ``vocabulary`` too when there was such a key, a check found a field
    missing, or there were no candidates (an empty list asks for it).
    """
    unrec = unrecognised_parameters(part_class, [e["candidate"] for e in entries])
    fields = class_vocabulary(part_class)["fields"]
    missing = any(c.actual is None and c.field in fields
                  for e in entries for c in e["evaluation"].checks)
    out: dict[str, Any] = {}
    if unrec:
        out["unrecognised_parameters"] = unrec
    if unrec or missing or not entries:
        out["vocabulary"] = class_vocabulary(part_class)
    return out


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _similarity(a: str, b: str) -> float:
    """The better of a character match and a word-set overlap, so
    ``supply_current`` is close to ``Current - Supply`` (same words, other
    order) and ``gain_bandwidth`` to ``gain_bandwidth_hz``."""
    na, nb = " ".join(sorted(_words(a))), " ".join(sorted(_words(b)))
    ratio = difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    wa, wb = _words(a), _words(b)
    overlap = len(wa & wb) / len(wa | wb) if wa | wb else 0.0
    return max(ratio, overlap,
               difflib.SequenceMatcher(None, na, nb).ratio() if na and nb else 0.0)


def _shares_a_word(a: str, b: str) -> bool:
    """Do two names have more in common than ``Current`` or ``Voltage``? Either a word
    that says what is meant, a misspelt one included, or all the words of the shorter."""
    wa, wb = sorted((_words(a), _words(b)), key=len)
    # a shared word is no misspelling of another one: "typ" and "type"
    alike = {w for w in wa if w in wb or (
        w not in _SHARED_WORDS and difflib.get_close_matches(w, wb, n=1, cutoff=0.8))}
    return bool(alike - _SHARED_WORDS) or alike == wa


def _field_for_key(key: str, fields: dict[str, list[str]]) -> str | None:
    """The field a parameter key belongs to. One that another class reads is that
    field here too, or none: "Current - Quiescent (Iq)" shares words with "Current -
    Output" and is no output current (#591)."""
    elsewhere = {spec.field for cmap in CLASS_ATTRIBUTE_MAPS.values()
                 for spec in cmap["fields"] if key in spec.attributes}
    if elsewhere:
        return next((f for f in fields if f in elsewhere), None)
    return _nearest_field(key, fields)


def _nearest_field(name: str, fields: dict[str, list[str]]) -> str | None:
    """The field whose name or parameter keys ``name`` is closest to."""
    if name in _KNOWN_NAMES:
        field = _KNOWN_NAMES[name]
        return field if field in fields else None
    best, score = None, _NEAREST_FLOOR
    for field, keys in fields.items():
        s = max((_similarity(name, t) for t in (field, *keys) if _shares_a_word(name, t)),
                default=0.0)
        if s > score or (s == score and best is None):
            best, score = field, s
    return best
