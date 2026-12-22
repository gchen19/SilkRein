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
* :func:`unrecognised_parameters` — every candidate parameter key no field
  reads, with the nearest field where one is close.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

from silkroute.parts.extraction.electrical_characteristics import QUANTITIES
from silkroute.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkroute.parts.footprints.triage_model import PartRequirement

#: Below this similarity a key gets no ``nearest`` (a guess would mislead).
_NEAREST_FLOOR = 0.6


def class_vocabulary(part_class: str) -> dict:
    """``{"part_class", "fields": {field: [parameter keys]}}`` for one class.

    The keys are what a candidate's ``parameters`` map must use (DigiKey's
    ``ParameterText`` names); the field names are what a constraint, a
    priority or a weight names.
    """
    fields: dict[str, list[str]] = {}
    for spec in CLASS_ATTRIBUTE_MAPS[part_class]["fields"]:
        keys = fields.setdefault(spec.field, [])
        keys.extend(a for a in spec.attributes if a not in keys)
    return {"part_class": part_class, "fields": fields,
            "note": "constraints name fields; a candidate's parameters use "
                    "the keys listed under each field"}


def unknown_constraint_error(req: PartRequirement,
                             with_datasheets: bool) -> dict | None:
    """A structured error when a constraint names a field nothing supplies.

    A class field is supplied by the distributor parameters; with datasheet
    tables (``with_datasheets``) any electrical-characteristics quantity is
    too. ``None`` when every constraint field is known.
    """
    known = set(class_vocabulary(req.part_class)["fields"])
    if with_datasheets:
        known |= set(QUANTITIES)
    unknown = [c.field for c in req.constraints if c.field not in known]
    if not unknown:
        return None
    vocab = class_vocabulary(req.part_class)
    hints = {f: n for f in unknown
             if (n := _nearest_field(f, vocab["fields"])) is not None}
    return {"ok": False,
            "error": f"constraints name fields the {req.part_class} class "
                     f"does not have: {', '.join(unknown)} (fields: "
                     f"{', '.join(vocab['fields'])})",
            "unknown_fields": unknown,
            **({"did_you_mean": hints} if hints else {}),
            "vocabulary": vocab}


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
        nearest = _nearest_field(key, fields)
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


def _nearest_field(name: str, fields: dict[str, list[str]]) -> str | None:
    """The field whose name or parameter keys ``name`` is closest to."""
    best, score = None, _NEAREST_FLOOR
    for field, keys in fields.items():
        s = max(_similarity(name, t) for t in (field, *keys))
        if s > score or (s == score and best is None):
            best, score = field, s
    return best
