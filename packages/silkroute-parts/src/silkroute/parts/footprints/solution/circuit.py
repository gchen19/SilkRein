"""#595 — the parts around a regulator in a saved application circuit.

Takes what ``extract-circuit`` printed (``{"ok", "extraction", "spec", ...}``), or its
``spec`` or ``extraction`` block alone. The circuit was read from the datasheet's figure by a
language model and is a draft; it is the maker's example, sized for the example's voltages
and load. So a value that the extraction marks as depending on the design is not used, and
the others are held to the needs of the project's own operating point (``bill``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from silkroute.core.pin_limits import normalize_mpn
from silkroute.parts.footprints.triage_units import parse_quantity

from .inputs import refuse

_COUNTED = re.compile(r"^\s*(\d{1,2})\s*[x\u00d7]\s*(?=\d)", re.IGNORECASE)
#: "4k7", "2R2", "4u7": the unit's letter stands where the point does.
_INFIX = re.compile(r"^(\d+)([RrkKMunpµ])(\d+)$")
_UNIT = {"inductor": "H", "capacitor": "F", "resistor": "ohm"}
#: Which role a part has, by its kind and the words of the extracted role. The first that
#: matches counts; what none matches is "other".
_WORDS: tuple[tuple[str, str, str], ...] = (
    ("capacitor", r"boot", "bootstrap"),
    ("capacitor|resistor", r"comp(?!arator)", "compensation"),
    ("capacitor", r"feed_?forward|\bff\b", "other"),
    ("capacitor", r"(^|_)(c|p?v)?in(put)?(\d|_|$)", "input_capacitor"),
    ("capacitor", r"(^|_)[cv]?out(put)?(\d|_|$)", "output_capacitor"),
    ("capacitor", r"vcc|vdd|vreg|vina|bypass", "bypass"),
    # a divider is the feedback's only where the role says so: a part has one for its enable
    # pin, its input lockout or a battery's voltage too
    ("resistor", r"(feedback|fb|(^|_)v?out(put)?_(v(oltage)?_)?divider).*(top|upper|high)|^r_?fbt",
     "feedback_top"),
    ("resistor", r"(feedback|fb|(^|_)v?out(put)?_(v(oltage)?_)?divider).*(bot|lower|low)|^r_?fbb",
     "feedback_bottom"),
    ("diode", r"catch|rectif|freewheel|boost", "diode"),
    # a buck's own inductor is its "output filter" too; any other filter is beside the stage
    ("inductor", r"^(?!.*(ferrite|bead|common_mode|(^|_)emi(_|$)|(^|_)in(put)?_.*filter"
                 r"|(?<!output_)(?<!lc_)filter))", "inductor"))


@dataclass(frozen=True)
class Drawn:
    """One part of the figure."""

    ref: str
    role: str
    said: str                       # the role as extracted
    qty: int
    value: str | None               # its text, without the count
    depends: bool                   # on the design


def kind_of(role: str) -> str | None:
    """The kind of passive that a role takes, or ``None`` where either may do."""
    if role == "inductor":
        return "inductor"
    if role in ("feedback_top", "feedback_bottom"):
        return "resistor"
    return "capacitor" if role in ("input_capacitor", "output_capacitor", "bootstrap",
                                   "bypass") else None


def read_value(text: str | None, kind: str | None) -> float | None:
    """``"4.7uH"``, ``"100k"`` or ``"4k7"`` in the base unit of ``kind``; ``None`` for a text
    that does not say it."""
    unit = _UNIT.get(kind or "")
    if not text or unit is None:
        return None
    plain = str(text).strip().replace("Ω", "").replace("ohms", "").replace("ohm", "").strip()
    if m := _INFIX.match(plain):
        plain = f"{m[1]}.{m[3]}{'' if m[2] in 'Rr' else m[2]}"
    if unit == "ohm":
        plain = re.sub(r"[Rr]$", "", plain) + "ohm"
    q = parse_quantity(plain)
    if q is None or q.unit != unit or q.value < 0 or (q.value == 0 and unit != "ohm"):
        return None
    return q.value


def _role(kind: str, said: str) -> str:
    words = said.strip().lower().replace(" ", "_").replace("-", "_")
    return next((role for kinds, pattern, role in _WORDS
                 if re.fullmatch(kinds, kind) and re.search(pattern, words)), "other")


def _block(raw: Any, name: str) -> dict:
    """The circuit itself, out of the wrapping it was saved in."""
    if not isinstance(raw, dict):
        refuse(f"{name}: application_circuit must be the saved output of extract-circuit")
    if raw.get("ok") is False:
        reason = raw.get("error") or "no reason given"
        refuse(f"{name}: the saved application circuit is a failed extraction "
               f"({reason!s:.80})")
    block = next((raw[k] for k in ("extraction", "spec") if isinstance(raw.get(k), dict)), raw)
    if not isinstance(block.get("design_dependent_values") or [], (list, tuple)):
        refuse(f"{name}: application_circuit.design_dependent_values must be a list")
    if not isinstance(block.get("parts"), list) or not block["parts"]:
        refuse(f"{name}: application_circuit has no parts")
    return block


def read_circuit(raw: Any, mpn: str, name: str) -> tuple[list[Drawn], str]:
    """``(the parts around the regulator, what to call the circuit)``."""
    block = _block(raw, name)
    about = str(block.get("part_number") or "").strip()
    ours, theirs = normalize_mpn(mpn), normalize_mpn(about)
    if not theirs or not (ours.startswith(theirs) or theirs.startswith(ours)):
        refuse(f"{name}: the application circuit is that of {about or 'no named part'}, "
               f"not of {mpn}")
    depends = set(map(str, block.get("design_dependent_values") or ()))
    main, out = str(block.get("primary_part") or ""), []
    for p in block["parts"]:
        if not isinstance(p, dict) or not p.get("ref"):
            refuse(f"{name}: application_circuit has a part without a reference")
        ref, kind = str(p["ref"]), str(p.get("type") or "").strip().lower()
        if ref == main or (not main and normalize_mpn(kind) == theirs):
            continue
        text = None if p.get("value") in (None, "") else str(p["value"])
        count = _COUNTED.match(text or "")
        out.append(Drawn(
            ref=ref, role=_role(kind, str(p.get("role") or "")), said=str(p.get("role") or kind),
            qty=int(count[1]) or 1 if count else 1,
            value=text[count.end():].strip() if count else text,
            depends=ref in depends or bool(p.get("value_is_design_dependent"))))
    variant = block.get("application_variant")
    return out, f"the application circuit of {about}" + (f" ({variant!s:.120})" if variant else "")


__all__ = ["Drawn", "kind_of", "read_circuit", "read_value"]
