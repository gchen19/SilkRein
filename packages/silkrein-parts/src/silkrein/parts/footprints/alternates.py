"""Second-source / drop-in alternates: classify candidates against a chosen part (#461).

The question an out-of-stock or single-source part raises is "what can replace
this without a board change?". :func:`find_alternates` answers it offline, from
candidate *records* — fetching candidates stays in the distributor backends
(``triage_parts`` / ``find_parts_all`` / ``resolve_supply``).

Each candidate is compared with the original on three independent axes:

* **footprint** — ``same`` | ``different`` | ``unknown``. A KiCad footprint id
  on both records (``footprint``) is compared exactly; otherwise the
  normalized package name (``package``, else the distributor's package
  parameter) and the body that any package text of the record states: ``(3x3)``,
  ``5.30mm Width``, a thin SOT-23. A name sold with several bodies (``SOIC-8``,
  ``DFN-8``) is ``unknown`` when a side states none, never ``same``
  (:mod:`~silkrein.parts.footprints.package_match`). This is evidence by name
  and size, not a land-pattern diff; the ``basis`` says which was used.
* **pins** — ``match`` | ``differs`` | ``unknown``, compared pin number by pin
  number on a pin map (``pins``: a list of ``{number, name, function}`` — the
  :class:`~silkrein.parts.extraction.models.PinoutExtraction` pin shape — or a
  ``{number: name}`` map). No pin map on either side is ``unknown``, never an
  assumed match. Names are compared by FUNCTION: alias folding
  (``IN``/``VIN``, ``OUT``/``VOUT``, ``~SHDN``/``SHDN#``...), then one
  synonym table (:mod:`~silkrein.parts.footprints.pin_functions`) maps
  ``VSS``/``V-``, ``VIN+``/``IN+``... to one role. A pin whose names differ
  only in spelling is a match listed in ``pins.names_differ``
  (informational); two different names the table cannot both place make the
  pin ``unknown`` (``pins.unknown``), never a match. A known ``function``
  class that differs is a difference even when names agree.
* **parameters** — ``meets`` | ``marginal`` | ``unknown`` | ``fails``. With a
  ``requirement`` (a ``triage_parts`` spec) its constraints are evaluated on
  the candidate; without one, every class field the original publishes becomes
  a requirement in the field's own direction (a rating must be at least the
  original's, a loss at most, a nominal value equal). That derived requirement
  is conservative: a candidate the board would accept may fail it. With a
  requirement, a regulator that needs another feedback network (fixed for
  adjustable, or another reference voltage) also fails on the original's
  footprint; with another footprint ``parameters.note`` says so.

The class follows from the axes:

* ``drop_in`` — same footprint, every pin matches, parameters meet;
* ``footprint_compatible`` — same footprint, a pin differs (named in
  ``pins.differences``), parameters do not fail;
* ``functional`` — another footprint, same class, parameters meet;
* ``no`` — a parameter fails or the part class differs (``reason``).

When a deciding fact is missing the class is ``unknown`` and ``possible``
lists the classes the known facts still allow — e.g. same package with no pin
map → ``["drop_in", "footprint_compatible"]``. ``provenance`` names where each
fact came from: the record itself, a distributor's parameters, or an
extracted pinout.
"""
from __future__ import annotations

import math
import re
from typing import Any

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.footprints.package_match import compare_packages
from silkrein.parts.footprints.pin_functions import pin_function
from silkrein.parts.footprints.triage_attributes import (
    CLASS_ATTRIBUTE_MAPS,
    Reading,
    _raw_rows,
    extract_fields,
    field_readings,
)
from silkrein.parts.footprints.triage_bias import hold_to_bias
from silkrein.parts.footprints.triage_checks import (
    _interval_display,
    evaluate_candidate,
    reading_conditions,
    settle_fields,
)
from silkrein.parts.footprints.triage_conditions import as_point, gaps, one_sided
from silkrein.parts.footprints.triage_directions import (
    AT_LEAST,
    AT_MOST,
    RAIL_FIELDS,
    SETTABLE_FIELDS,
)
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_packages import normalize_package
from silkrein.parts.footprints.triage_stability import hold_to_gain
from silkrein.parts.footprints.triage_text import fold
from silkrein.parts.footprints.triage_units import Quantity

CLASSES = ("drop_in", "footprint_compatible", "functional", "no")

#: Relative band inside which two nominal values count as equal.
NOMINAL_TOLERANCE = 0.005
#: Fields whose range is what a board can set, not a rating. An output voltage is set by
#: its feedback network and has a rule of its own (:func:`_compare_output`).
_BOARD_SET = SETTABLE_FIELDS - {"output_voltage"}

# --- pin-name folding ------------------------------------------------------------

_PIN_ALIASES: dict[str, str] = {
    "IN": "VIN", "VI": "VIN", "VIN": "VIN",
    "OUT": "VOUT", "VO": "VOUT", "VOUT": "VOUT",
    "GND": "GND", "VSS": "GND", "0V": "GND",
    "VCC": "V+", "VDD": "V+", "VS": "V+", "VS+": "V+", "V+": "V+",
    "VEE": "V-", "VS-": "V-", "V-": "V-",
    "EN": "EN", "CE": "EN", "ON": "EN",
    "ADJ": "FB", "FB": "FB",
    "NC": "NC", "DNC": "NC", "N.C.": "NC", "N/C": "NC",
    "BYP": "BYP", "NR": "BYP", "NR/SS": "BYP",
    "EP": "EP", "PAD": "EP", "EPAD": "EP", "THERMALPAD": "EP",
}
_ACTIVE_LOW_RES = (
    re.compile(r"^~\{(.+)\}$"), re.compile(r"^~(.+)$"), re.compile(r"^/(.+)$"),
    re.compile(r"^!(.+)$"), re.compile(r"^(.+)#$"),
)


def pin_role(name: Any) -> str | None:
    """Fold a pin name to a comparable role: ``"V_IN"`` → ``VIN``, ``"SHDN#"`` →
    ``~SHDN``, ``"nRESET"`` → ``~RESET``. ``None`` for an empty name."""
    if name is None:
        return None
    raw = str(name).strip()
    if not raw:
        return None
    low = False
    if re.match(r"^n[A-Z]", raw):
        raw, low = raw[1:], True
    s = raw.upper().replace(" ", "")
    for rx in _ACTIVE_LOW_RES:
        m = rx.match(s)
        if m:
            s, low = m.group(1), True
            break
    # "-" stays: IN- and IN+ are different pins.
    s = s.replace("_", "")
    s = _PIN_ALIASES.get(s, s)
    return f"~{s}" if low else s


def _norm_function(fn: Any) -> str | None:
    s = str(fn or "").strip().lower()
    return None if s in ("", "unclassified", "unknown") else s


def _pin_map(record: dict) -> dict[str, dict] | None:
    """``{pin_number: {"name", "function"}}`` from a record, or None."""
    pins = record.get("pins")
    if pins is None and isinstance(record.get("pinout"), dict):
        pins = record["pinout"].get("pins")
    if not pins:
        return None
    out: dict[str, dict] = {}
    if isinstance(pins, dict):
        for num, val in pins.items():
            if isinstance(val, dict):
                out[str(num)] = {"name": val.get("name"),
                                 "function": val.get("function")}
            else:
                out[str(num)] = {"name": val, "function": None}
        return out
    for p in pins:
        if isinstance(p, dict) and p.get("number") is not None:
            out[str(p["number"])] = {"name": p.get("name"),
                                     "function": p.get("function")}
    return out or None


def _pin_display(p: dict | None) -> str | None:
    if p is None:
        return None
    name, fn = p.get("name"), _norm_function(p.get("function"))
    if name and fn:
        return f"{name} ({fn})"
    return str(name or fn) if (name or fn) else "?"


def _pin_verdict(a: dict, b: dict) -> tuple[str, bool]:
    """(``match`` | ``differs`` | ``unknown``, names spelled differently).

    An explicit ``function`` on both sides that differs is a difference. The
    names are compared by FUNCTION (:func:`pin_function`), so ``VSS`` and
    ``V-`` match with their spelling reported; an identical spelling matches
    on its own; two different names the table cannot both place are
    ``unknown``, never a match.
    """
    ra, rb = pin_role(a.get("name")), pin_role(b.get("name"))
    fa, fb = _norm_function(a.get("function")), _norm_function(b.get("function"))
    if fa is not None and fb is not None and fa != fb:
        return "differs", ra != rb
    if (ra is None and fa is None) or (rb is None and fb is None):
        # Nothing comparable on one side (no name and no function).
        return "differs", False
    if ra is None or rb is None:
        # A side without a name: only two published functions decide.
        both = fa is not None and fb is not None
        return ("match" if both else "unknown"), False
    if ra == rb:
        return "match", False
    pa, pb = pin_function(ra), pin_function(rb)
    if pa is not None and pb is not None:
        return ("match" if pa == pb else "differs"), True
    return "unknown", True


def _numkey(n: str) -> tuple:
    return tuple((0, int(t)) if t.isdigit() else (1, t)
                 for t in re.findall(r"\d+|\D+", n))


def compare_pins(original: dict, candidate: dict) -> dict:
    """Pin-by-pin comparison → ``{"status", "differences", "names_differ",
    "pins_compared"}`` plus ``unknown`` / ``reason`` when a pin is undecided."""
    om, cm = _pin_map(original), _pin_map(candidate)
    if om is None or cm is None:
        missing = [who for who, m in (("original", om), ("candidate", cm))
                   if m is None]
        return {"status": "unknown",
                "reason": "no pin map for the " + " or ".join(missing)}
    diffs, renamed, unplaced = [], [], []
    for num in sorted(set(om) | set(cm), key=_numkey):
        a, b = om.get(num), cm.get(num)
        verdict, names_differ = (("differs", False) if a is None or b is None
                                 else _pin_verdict(a, b))
        row = {"pin": num, "original": _pin_display(a),
               "candidate": _pin_display(b)}
        if verdict == "differs":
            diffs.append(row)
        elif verdict == "unknown":
            unplaced.append(row)
        elif names_differ:
            renamed.append({**row, "function": pin_function(
                pin_role(a.get("name")))})
    status = "differs" if diffs else "unknown" if unplaced else "match"
    out = {"status": status, "pins_compared": len(set(om) | set(cm)),
           "differences": diffs, "names_differ": renamed}
    if unplaced:
        out["unknown"] = unplaced
        out["reason"] = ("pin function unknown for pin(s) "
                         + ", ".join(r["pin"] for r in unplaced)
                         + ": names differ and the pin-function table "
                         "does not hold both")
    return out


# --- footprint ---------------------------------------------------------------------

_PACKAGE_PARAMETERS = ("Supplier Device Package", "Package / Case", "Package/Case", "Package")


def _package_of(record: dict, part_class: str | None) -> tuple[Any, str]:
    """(raw package string, source) for a record."""
    if record.get("package"):
        return record["package"], "record"
    if part_class in CLASS_ATTRIBUTE_MAPS:
        f = extract_fields(part_class, record)
        if f.get("package_raw"):
            return f["package_raw"], _distributor(record)
    params = record.get("parameters") or {}
    for key in _PACKAGE_PARAMETERS[:3]:
        if params.get(key):
            return params[key], _distributor(record)
    return None, "none"


def _package_texts(record: dict, preferred: Any) -> list[str]:
    """Every package text of the record, ``preferred`` first: often only one of a
    distributor's two package parameters states the body."""
    texts = [str(preferred)]
    for key in _PACKAGE_PARAMETERS:
        texts += [raw for _, raw in _raw_rows(record, key)]
    return list(dict.fromkeys(texts))


def compare_footprint(original: dict, candidate: dict,
                      part_class: str | None = None) -> dict:
    """``{"status": same|different|unknown, "basis", "original", "candidate"}``."""
    fo, fc = original.get("footprint"), candidate.get("footprint")
    if fo and fc:
        same = str(fo).strip() == str(fc).strip()
        return {"status": "same" if same else "different",
                "basis": "kicad_footprint", "original": fo, "candidate": fc}
    ro, so = _package_of(original, part_class)
    rc, sc = _package_of(candidate, part_class)
    no, nc = normalize_package(ro), normalize_package(rc)
    out = {"original": no or ro, "candidate": nc or rc,
           "sources": {"original": so, "candidate": sc}}
    if not no or not nc:
        return {"status": "unknown", "basis": "package_name",
                "reason": "package unknown for the "
                + " and ".join(w for w, n in (("original", no),
                                              ("candidate", nc)) if not n),
                **out}
    return {**compare_packages(_package_texts(original, ro),
                               _package_texts(candidate, rc)), **out}


# --- parameters ----------------------------------------------------------------------


def _direction(field: str) -> str:
    if field in AT_LEAST:
        return ">="
    if field in AT_MOST:
        return "<="
    return "=="


def _disp(v: Any) -> Any:
    if isinstance(v, Quantity):
        return v.display()
    if isinstance(v, tuple) and len(v) == 2 and all(
            isinstance(x, Quantity) for x in v):
        return _interval_display(v)
    return v


def _compare_interval(want: tuple, got: tuple) -> bool | None:
    """An interval (supply range): the candidate's must cover the original's."""
    if want[0].unit != got[0].unit:
        return None
    return got[0].value <= want[0].value and got[1].value >= want[1].value


def _compare_quantity(op: str, want: Quantity, got: Quantity) -> bool | None:
    if want.unit != got.unit:
        return None
    if op == ">=":
        return got.value >= want.value
    if op == "<=":
        return got.value <= want.value
    scale = max(abs(want.value), abs(got.value)) or 1.0
    return abs(got.value - want.value) / scale <= NOMINAL_TOLERANCE


def _compare_value(op: str, want: Any, got: Any) -> bool | None:
    """True/False on a decidable comparison, None when not comparable."""
    result = None
    if isinstance(want, tuple) and isinstance(got, tuple):
        result = _compare_interval(want, got)
    elif isinstance(want, Quantity) and isinstance(got, Quantity):
        result = _compare_quantity(op, want, got)
    elif isinstance(want, bool) or isinstance(got, bool):
        result = want == got if type(want) is type(got) else None
    elif isinstance(want, str) and isinstance(got, str):
        result = fold(want) == fold(got)
    return result


def _reference(span: tuple) -> Quantity:
    """An adjustable part's reference: the end nearest zero, whatever the sign."""
    return min(span, key=lambda q: abs(q.value))


def _compare_output(want: Any, got: Any) -> bool | None:
    """Would ``got`` give the original's output on the same board (#582)?

    Two fixed parts: the same voltage. Two adjustable ones: the same reference,
    since the board's divider multiplies it, and a range that goes as far. One
    of each: no, the feedback network would have to change."""
    spans = [isinstance(v, tuple) for v in (want, got)]
    if not any(spans):
        return _compare_quantity("==", want, got)
    if not all(spans):
        return False
    same_reference = _compare_quantity("==", _reference(want), _reference(got))
    if not same_reference:
        return same_reference
    need, reach = (max(abs(q.value) for q in span) for span in (want, got))
    if math.isinf(need) or math.isinf(reach):
        return None
    return reach >= need * (1 - NOMINAL_TOLERANCE)


def _same_setting(want: Reading, got: Reading) -> bool | None:
    """Would the original's feedback network set ``got`` to the same voltage? Only
    the kind and the reference count here: how high it goes, and what a fixed part
    gives, is for the requirement's own constraints."""
    spans = [isinstance(x.value, tuple) for x in (want, got)]
    if not any(spans):
        return True
    if not all(spans):
        return None if "assumed fixed" in (want.kind, got.kind) else False
    return _compare_quantity("==", _reference(want.value), _reference(got.value))


def _output_row(part_class: str, original: dict, candidate: dict) -> dict | None:
    """The check that says a part of the other kind, or with another reference,
    would give another voltage on this board, whatever the requirement asks. ``None``
    when nothing differs."""
    of, cf = (field_readings(part_class, x).get("output_voltage", [])
              for x in (original, candidate))
    pairs = [(_same_setting(w, g), w, g) for w in of for g in cf]
    ok, want, got = min(pairs, key=lambda p: (False, None, True).index(p[0]),
                        default=(True, None, None))
    if ok:
        return None
    return {"field": "output_voltage", "op": "same setting as the original",
            "required": f"{want.kind} {_disp(want.value)}",
            "actual": f"{got.kind} {_disp(got.value)}",
            "status": "unknown" if ok is None else "fails",
            "note": "the board's feedback network would set another voltage"
                    if ok is False else "whether both are adjustable is not published"}


def _both_set(field: str, want: Any, got: Any) -> bool:
    """Are both values ranges of what the board can set?"""
    return field in _BOARD_SET and isinstance(want, tuple) and isinstance(got, tuple)


def _compare_setting(want: tuple, got: tuple) -> bool | None:
    """Can ``got`` be set to where the board runs, which is somewhere in ``want``? Yes
    when it covers ``want``, no when the two share nothing, else that is not known."""
    covers = _compare_interval(want, got)
    apart = want[1].value < got[0].value or got[1].value < want[0].value
    return None if covers is False and not apart else covers


def _compare_field(field: str, op: str, want: Any, got: Any) -> bool | None:
    if field == "output_voltage":
        return _compare_output(want, got)
    if _both_set(field, want, got):
        return _compare_setting(want, got)
    if field in RAIL_FIELDS and all(isinstance(q, Quantity) for q in (want, got)):
        if want.value * got.value < 0:
            return False                # a negative regulator for a positive one
        # by distance from zero: -40 V reaches as far as -20 V does (#591)
        want, got = (Quantity(abs(q.value), q.unit) for q in (want, got))
    return _compare_value(op, want, got)


def _worst_pair(part_class: str, field: str, wants: list[Reading],
                gots: list[Reading]) -> tuple[bool | None, Reading, Reading]:
    """The least favourable comparison over every vendor's value on both sides,
    ``False`` before ``None`` before ``True`` (#581)."""
    op = _direction(field)
    pairs = [(_at_one_point(part_class, field, w, g,
                            _compare_field(field, op, w.value, g.value)), w, g)
             for w in wants for g in gots]
    return min(pairs, key=lambda p: (False, None, True).index(p[0]))


def _at_one_point(part_class: str, field: str, want: Reading, got: Reading,
                  ok: bool | None) -> bool | None:
    """``ok``, or ``None`` when the two values were measured at conditions that do not
    let it be told: 0.05 V at 10 mA against 0.2 V at 300 mA (#590)."""
    levels = [g.level for g in gaps(
        field, reading_conditions(part_class, got),
        as_point(reading_conditions(part_class, want))).values()]
    # 0.3 V at 10 mA is worse than 0.2 V at 300 mA already: more current adds to it
    undecided = 2 in levels or (0 in levels if ok is False else 3 in levels)
    # 0.05 V at 10 mA passes no 0.2 V at a load that is not stated (#590)
    if ok and one_sided(field, *(reading_conditions(part_class, x) for x in (want, got))):
        undecided = True
    return None if undecided else ok


def _vendors(which: str, found: list[Reading]) -> list[str]:
    return [f"vendors differ on the {which}: "
            + ", ".join(f"{x.source} {x.raw}" for x in found)] if len(found) > 1 else []


def _derived_parameters(part_class: str, original: dict, candidate: dict,
                        key_parameters: list | None) -> dict:
    of = field_readings(part_class, original)
    cf = field_readings(part_class, candidate)
    keys = [s.field for s in CLASS_ATTRIBUTE_MAPS[part_class]["fields"]
            if s.field != "package"]
    if key_parameters:
        keys = [k for k in keys if k in set(key_parameters)]
    checks = []
    for k in keys:
        if k not in of:
            continue
        op = _direction(k)
        if k not in cf:
            checks.append({"field": k, "op": op, "required": _disp(of[k][0].value),
                           "actual": None, "status": "unknown",
                           "note": "candidate does not publish this field"})
            continue
        ok, want, got = _worst_pair(part_class, k, of[k], cf[k])
        notes = _vendors("original", of[k]) + _vendors("candidate", cf[k])
        if want.qualifier or got.qualifier:
            notes.append(f"original given at {want.qualifier or 'no stated condition'}, "
                         f"candidate at {got.qualifier or 'no stated condition'}")
        if ok is None and _both_set(k, want.value, got.value):
            notes.append("the board sets it, and at which value is not known")
        checks.append({"field": k, "op": op, "required": _disp(want.value),
                       "actual": _disp(got.value),
                       "status": ("unknown" if ok is None
                                  else "meets" if ok else "fails"),
                       **({"note": "; ".join(notes)} if notes else {})})
    statuses = {c["status"] for c in checks}
    status = ("fails" if "fails" in statuses else
              "unknown" if "unknown" in statuses or not checks else "meets")
    return {"status": status, "basis": "derived_from_original",
            "checks": checks,
            **({} if checks else
               {"reason": "the original publishes no comparable field"})}


def _requirement_parameters(req: PartRequirement, original: dict,
                            candidate: dict, footprint: str) -> dict:
    """The requirement's checks. On the original's footprint a regulator that needs
    another feedback network fails too; on another one the layout changes anyway,
    so that is only a note, and with an unknown footprint it is undecided."""
    bare = PartRequirement(part_class=req.part_class,
                           constraints=list(req.constraints),
                           operating_point=req.operating_point)
    fields, readings = settle_fields(bare, candidate)
    ev = evaluate_candidate(bare, candidate, fields, readings)
    hold_to_bias(bare, ev, candidate, fields, {})
    hold_to_gain(bare, ev, fields, {})
    status = ev.status if ev.checks else "unknown"
    out = {"status": status, "basis": "requirement",
           "checks": [c.to_dict() for c in ev.checks]}
    row = _output_row(req.part_class, original, candidate)
    if row is None:
        return out
    if footprint == "different":
        out["note"] = (f"{row['note']} (original {row['required']}, candidate "
                       f"{row['actual']}): change it with the layout")
        return out
    if footprint != "same":
        row["status"] = "unknown"
    if status != "fails":
        out["status"] = row["status"]
    out["checks"].append(row)
    return out


def compare_parameters(original: dict, candidate: dict, part_class: str | None,
                       requirement: PartRequirement | None = None,
                       key_parameters: list | None = None,
                       footprint: str = "unknown") -> dict:
    """The parameters axis. ``footprint`` is the footprint axis' status."""
    if requirement is not None and requirement.constraints:
        return _requirement_parameters(requirement, original, candidate, footprint)
    if part_class not in CLASS_ATTRIBUTE_MAPS:
        return {"status": "unknown", "basis": "none",
                "reason": f"no attribute map for part_class {part_class!r}"}
    out = _derived_parameters(part_class, original, candidate, key_parameters)
    if requirement is not None and requirement.operating_point:
        out["note"] = ("operating_point is not used without constraints: each value is held "
                       "to the conditions the original's is given at")
    return out


# --- classification -------------------------------------------------------------------


def _distributor(record: dict) -> str:
    src = record.get("source")
    return f"distributor:{src}" if src else "distributor"


def _pins_source(record: dict) -> str | None:
    if _pin_map(record) is None:
        return None
    return str(record.get("pins_source") or "extracted_pinout")


def classify(footprint: str, pins: str, params: str, same_class: bool | None
             ) -> tuple[str, list[str]]:
    """(class, possible) from the three axis statuses + class agreement."""
    if same_class is False or params == "fails":
        return "no", ["no"]
    possible = {"drop_in", "footprint_compatible", "functional"}
    if footprint == "same":
        possible.discard("functional")
    elif footprint == "different":
        possible -= {"drop_in", "footprint_compatible"}
    if pins == "match":
        possible.discard("footprint_compatible")
    elif pins == "differs":
        possible.discard("drop_in")
    if params != "meets":
        # footprint_compatible only needs "does not fail"; the others need meets.
        possible.add("no")
    if same_class is None:
        possible.add("no")
    ordered = [c for c in CLASSES if c in possible]
    return (ordered[0] if len(ordered) == 1 else "unknown"), ordered


def _reason(cls: str, fp: dict, pins: dict, params: dict,
            same_class: bool | None) -> str:
    if same_class is False:
        return "part class differs"
    if params["status"] == "fails":
        bad = [c["field"] for c in params.get("checks", [])
               if c.get("status") == "fails"]
        return "parameter fails: " + ", ".join(bad)
    if cls == "drop_in":
        return "same footprint, every pin matches, parameters meet"
    if cls == "footprint_compatible":
        return "same footprint; pin(s) differ: " + ", ".join(
            d["pin"] for d in pins.get("differences", []))
    if cls == "functional":
        why = f": {fp['reason']}" if fp.get("reason") else ""
        return f"another package ({fp.get('candidate')}{why}), parameters meet"
    unknown = [n for n, s in (("footprint", fp["status"]),
                              ("pin map", pins["status"]),
                              ("parameters", params["status"]))
               if s in ("unknown", "marginal")]
    return "undecided: " + ", ".join(unknown) + " unknown or marginal"


def compare_candidate(original: dict, candidate: dict,
                      part_class: str | None = None,
                      requirement: PartRequirement | None = None,
                      key_parameters: list | None = None) -> dict:
    """Classify one candidate record against the original (see module doc)."""
    cand_class = candidate.get("part_class")
    same_class = (None if not (part_class and cand_class)
                  else str(cand_class).lower() == part_class)
    if same_class is None and part_class:
        same_class = True  # the caller vouches for the candidate list's class
    fp = compare_footprint(original, candidate, part_class)
    pins = (compare_pins(original, candidate) if fp["status"] != "different"
            else {"status": "not_compared",
                  "reason": "footprints differ; pins are not compared"})
    params = compare_parameters(original, candidate, part_class,
                                requirement, key_parameters, fp["status"])
    cls, possible = classify(fp["status"], pins["status"], params["status"],
                             same_class)
    return {
        "mpn": candidate.get("mpn"),
        "manufacturer": candidate.get("manufacturer"),
        "class": cls,
        "possible": possible,
        "reason": _reason(cls, fp, pins, params, same_class),
        "footprint": fp,
        "pins": pins,
        "parameters": params,
        "stock": candidate.get("quantity_available"),
        "provenance": {
            "footprint": (fp.get("sources") or
                          {"original": "record", "candidate": "record"}),
            "pins": {"original": _pins_source(original),
                     "candidate": _pins_source(candidate)},
            "parameters": {"original": _distributor(original),
                           "candidate": _distributor(candidate)}
            if params.get("basis") == "derived_from_original"
            else {"candidate": _distributor(candidate)},
        },
    }


def find_alternates(original: dict, candidates: list, *,
                    part_class: str | None = None,
                    requirement: Any = None,
                    key_parameters: list | None = None) -> dict:
    """Classify each candidate record as a replacement for ``original``.

    ``original`` and ``candidates`` are PartListing-shaped dicts (``mpn``,
    ``parameters``, ``source``...) optionally carrying ``footprint`` (a KiCad
    footprint id), ``package``, ``pins`` and ``pins_source``. ``part_class``
    (a ``triage_parts`` class; else ``original["part_class"]``) selects the
    attribute map; ``requirement`` (a ``triage_parts`` spec dict or
    :class:`PartRequirement`) replaces the derived parameter comparison;
    ``key_parameters`` limits the derived comparison to those fields.

    Returns ``{"ok", "original", "counts", "alternates", "skipped_self"}``,
    alternates ordered drop_in → footprint_compatible → functional →
    unknown → no, in-stock first within a class.
    """
    if not isinstance(original, dict):
        return {"ok": False, "error": "original must be a part record dict"}
    req = None
    if requirement is not None:
        try:
            req = (requirement if isinstance(requirement, PartRequirement)
                   else PartRequirement.from_dict(requirement))
        except ValueError as exc:
            return {"ok": False, "error": f"invalid requirement: {exc}"}
    pc = (part_class or (req.part_class if req else None)
          or original.get("part_class"))
    pc = str(pc).lower().strip() if pc else None
    if pc is not None and pc not in CLASS_ATTRIBUTE_MAPS:
        known = ", ".join(sorted(CLASS_ATTRIBUTE_MAPS))
        return {"ok": False,
                "error": f"unknown part_class {pc!r} (known: {known})"}
    own = normalize_mpn(original.get("mpn"))
    rows, skipped = [], []
    for c in candidates or []:
        cand = c if isinstance(c, dict) else c.to_dict()
        if own and normalize_mpn(cand.get("mpn")) == own:
            skipped.append(cand.get("mpn"))
            continue
        rows.append(compare_candidate(original, cand, pc, req, key_parameters))
    order = {c: i for i, c in enumerate(
        ("drop_in", "footprint_compatible", "functional", "unknown", "no"))}
    rows.sort(key=lambda r: (order[r["class"]], not (r["stock"] or 0) > 0))
    counts = dict.fromkeys(order, 0)
    for r in rows:
        counts[r["class"]] += 1
    return {
        "ok": True,
        "original": {"mpn": original.get("mpn"), "part_class": pc,
                     "stock": original.get("quantity_available")},
        "counts": counts,
        "alternates": rows,
        "skipped_self": skipped,
    }
