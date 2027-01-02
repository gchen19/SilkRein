"""SR-2615 — ONE reading of a component value, and its unambiguous SPICE spelling.

A schematic value and a SPICE token look alike and disagree on one letter that
matters: a resistor drawn ``1M`` is one megohm, and ngspice — case-insensitive —
reads the token ``1M`` as one MILLI-ohm (its mega is ``Meg``). Nine orders of
magnitude, no error, a plausible-looking operating point.

**The convention (owner decision, 2026-11-11): the schematic is authoritative.**
``M`` is mega (1e6) and ``m`` is milli (1e-3), everywhere in this repo. This
module is the one parser that says so (:func:`parse`), the one place a value is
respelled for the simulator (:attr:`ComponentValue.spice`, ``1M`` → ``1Meg``,
``4k7`` → ``4.7k``, ``1F`` → ``1``), and the one pass that applies it to a
netlist (:func:`normalize_netlist_values`). ``simulation.materialize_netlist``
runs that pass on everything ``spice_simulate`` / ``spice_sweep_parameter`` /
``spice_monte_carlo`` / ``spice_worst_case`` hand to ngspice.

What is read (case matters ONLY for ``m``/``M`` and ``f``/``F``):

* a plain or exponent number — ``470``, ``.5``, ``1e3``, ``2.2E-6``;
* a prefix — ``f p n u µ m k K Meg/meg/MEG M G T`` (``P N U`` are accepted as
  pico/nano/micro: no schematic means peta);
* an optional unit after it — ``F H R Ω ohm V A W Hz`` (``100nF``, ``10 uH``,
  ``1MΩ``, ``10kOhm``); a bare ``F`` is the farad, a bare ``f`` is femto;
* RKM infix, the letter standing for the decimal point — ``4k7``, ``4R7``,
  ``2M2``, ``4n7``, ``0R1`` (the letter case-exact, so ``2N7002`` is no value).

What is NOT read comes back as ``None`` — never a guess, never a default: a
part number, ``DNP``, a ``{param}`` expression, ``4.7u/16V``, and ``1MF`` /
``1MFD`` (mega-farad by the letter, micro-farad by the legacy habit it comes
from — genuinely ambiguous). The caller reports it as unparsed.

:func:`ngspice_reading` is deliberately the OTHER reading — what the simulator
would make of a token left alone. It is not a second value parser: nothing
takes a component's value from it. It exists so a report can say which
respellings changed the simulated circuit (``1M``: 1e-3 → 1e6) and which were
cosmetic (``10kOhm`` → ``10k``), and it is pinned against the real ngspice in
``tests/test_component_values_2615.py``.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

CONVENTION = ("schematic convention: M = mega (1e6), m = milli (1e-3); written "
              "to ngspice as Meg / m (ngspice alone reads a bare M as milli)")

#: canonical prefix → multiplier. The keys are also the SPICE spellings.
_SCALE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0,
          "k": 1e3, "Meg": 1e6, "G": 1e9, "T": 1e12}
#: prefixes whose case carries no meaning (``10K``, ``100N``, ``1g``).
_ANYCASE = {"p": "p", "n": "n", "u": "u", "k": "k", "g": "G", "t": "T"}
_UNITS = frozenset({"", "f", "h", "r", "ohm", "ohms", "v", "a", "w", "hz"})

_NUMBER = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$", re.DOTALL)
# The infix letter is case-exact and the fraction short, so a part number
# ("2N7002", "1N4148") is not read as 2.7002 n.
_INFIX = re.compile(r"^(\d+)([pnumkKMGTRr])(\d{1,3})([A-Za-z]*)$")
#: The marking of a resistor below an ohm: ``R010`` is 0.01 ohm, ``R47`` is 0.47.
_BELOW_AN_OHM = re.compile(r"^[Rr](\d{1,4})$")


@dataclass(frozen=True)
class ComponentValue:
    """A value as the schematic means it. ``value`` is in SI base units;
    ``mantissa`` + ``prefix`` are the digits and scale as written (RKM infix
    folded to a decimal point), so :attr:`spice` is exact — no float is
    reformatted on the way to the netlist."""
    text: str
    value: float
    mantissa: str
    prefix: str        # a key of _SCALE
    unit: str          # lower-cased, "" when none was written

    @property
    def spice(self) -> str:
        """The token ngspice reads as :attr:`value` — unit dropped, mega
        spelled ``Meg``."""
        return f"{self.mantissa}{self.prefix}"


def _prefix_of(suffix: str) -> tuple[str, str] | None:
    """``(canonical prefix, rest)`` for the letters after the number."""
    if suffix[:3].lower() == "meg":
        return "Meg", suffix[3:]
    head, rest = suffix[:1], suffix[1:]
    if head == "M":
        # "1MF"/"1MFD": mega by the letter, micro by the habit. Not readable.
        return None if rest.upper() in ("F", "FD") else ("Meg", rest)
    if head == "m":
        return "m", rest
    if head.lower() in _ANYCASE:
        return _ANYCASE[head.lower()], rest
    if head == "f" and (rest == "" or rest.lower() in _UNITS):
        return "f", rest                       # "1f", "1fF" — femto; "1F" is a farad
    return "", suffix


def _split_infix(s: str) -> tuple[str, str, str] | None:
    """``"4k7"`` → ``("4.7", "k", "")`` — the letter is the decimal point."""
    m = _INFIX.match(s)
    if not m:
        return None
    whole, letter, frac, unit = m.groups()
    prefix = "" if letter in "Rr" else _prefix_of(letter)[0]
    return f"{whole}.{frac}", prefix, unit


def parse(text: Any) -> ComponentValue | None:
    """Read a schematic value. ``None`` when it is not a magnitude."""
    if not isinstance(text, str):
        return None
    s = text.strip().replace("µ", "u").replace("μ", "u")
    s = s.replace("Ω", "ohm").replace("Ω", "ohm")
    m = _NUMBER.match(s)
    split = None
    if m and (not m.group(2) or m.group(2).isalpha()):
        # One gap is tolerated, between the number and its suffix ("10 uF");
        # "100n 50V" is two things and is not read as either.
        got = _prefix_of(m.group(2)) if m.group(2) else ("", "")
        split = None if got is None else (m.group(1), *got)
    elif m:
        split = _split_infix(s)
    if split is None or split[2].lower() not in _UNITS:
        return None
    mantissa, prefix, unit = split
    return ComponentValue(text, float(mantissa) * _SCALE[prefix], mantissa,
                          prefix, unit.lower())


def parse_value(text: Any) -> float | None:
    """:func:`parse` as a float, in SI base units. A number passes through."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    got = parse(text)
    return None if got is None else got.value


def parse_field(text: Any, *, resistor: bool = False) -> float | None:
    """The value a Value field says first, where a rating or a tolerance may follow:
    ``100uF 35V``, ``10u/25V``, ``100 nF 50V``. On a ``resistor`` a bare number with more
    behind it is ohms (``0.01 1%``) and so is ``R010``; on another part the first says
    nothing (``100 50V`` is not 100 F) and the second is no value."""
    got = parse_value(text)
    if got is not None or not isinstance(text, str) or not text.strip():
        return got
    words = re.split(r"[\s/,;]+", text.strip())
    got = parse_value(" ".join(words[:2]))
    if got is None and (resistor or any(c.isalpha() for c in words[0])):
        got = parse_value(words[0])
    if got is None and resistor and (m := _BELOW_AN_OHM.match(words[0])):
        got = float(f"0.{m.group(1)}")
    return got


def spice_token(value: Any) -> tuple[str, ComponentValue | None]:
    """``(token for the netlist, how it was read)``. A number is its own token;
    a string that :func:`parse` cannot read is passed VERBATIM with ``None`` —
    it may be a ``{param}`` or a model name — and the caller reports it."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value), None
    got = parse(value)
    return (str(value), None) if got is None else (got.spice, got)


# --- what ngspice makes of a token left alone ---------------------------------

_NG_SCALE = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "mil": 25.4e-6,
             "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12,
             "f": 1e-15, "a": 1e-18}
_NG_NUMBER = re.compile(
    r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[tgkmuµμnpfa])?", re.IGNORECASE)


def ngspice_reading(token: str) -> float | None:
    """The number ngspice (measured on 42) takes from ``token``: scale factors
    are case-insensitive, ``m`` is milli, and everything after the scale
    factor is ignored — so ``1M`` is 1e-3, ``4k7`` is 4e3, ``4R7`` is 4 and
    ``1F`` is 1e-15. ``None`` when the token does not start with a number.

    For REPORTING the difference a respelling made — never for a value."""
    m = _NG_NUMBER.match((token or "").strip())
    if not m:
        return None
    return float(m.group(1)) * (_NG_SCALE[m.group(2).lower()] if m.group(2) else 1.0)


def reading_differs(text: str, value: float) -> bool:
    """Would ngspice, handed ``text`` as written, simulate something other
    than ``value``?"""
    alone = ngspice_reading(text)
    return alone is None or not math.isclose(alone, value, rel_tol=1e-9, abs_tol=0.0)


# --- the netlist pass ---------------------------------------------------------

#: A SPICE device line: ``{ref} {node1} {node2} {value} [...rest]``. The value
#: column of R / L / C and of a DC-only V / I source is the fourth field.
DEVICE_LINE = re.compile(
    r"^(?P<ref>[A-Za-z]\w*)\s+(?P<n1>\S+)\s+(?P<n2>\S+)\s+(?P<value>\S+)(?P<rest>.*)$"
)
_PASSIVE = "RLC"          # an unreadable value here is reported
_SOURCE = "VI"            # respelled when readable; "DC", "PULSE(" … are not values


def _note(ref: str, written: str, cv: ComponentValue, by: str) -> dict:
    return {"ref": ref, "from": written, "to": cv.spice, "value": cv.value,
            "ngspice_alone": ngspice_reading(written), "by": by}


def normalize_netlist_values(
    netlist: str, *, schematic_values: dict[str, str] | None = None,
) -> tuple[str, dict]:
    """Respell every top-level R/L/C (and plain V/I) value as unambiguous SPICE.

    Returns ``(netlist, report)``. Lines inside ``.subckt`` (a model's
    internals are SPICE, written by its vendor) and ``.control`` blocks are
    left alone. ``schematic_values`` — ``{REF: Value}`` read off the schematic
    the netlist was exported from — lets the report name what the DRAWING said
    even where kicad-cli had already respelled it, and catches a netlist value
    that disagrees with the drawing.

    ``report``:

    * ``normalized`` — ``[{ref, from, to, value, ngspice_alone, by}]`` for the
      respellings that CHANGED what is simulated (``ngspice_alone`` is what
      the simulator would have read from ``from``). ``by`` is ``"kicad-cli"``
      when its export had already done it, ``"kicad_mcp"`` when this pass did.
    * ``respelled`` — count of cosmetic respellings (``10kOhm`` → ``10k``).
    * ``unparsed`` — ``[{ref, value}]``: R/L/C values this module cannot read,
      passed to ngspice verbatim (``{param}``, a model name, ``4.7u/16V``).
    * ``mismatched`` — ``[{ref, schematic, netlist}]``: the netlist carries a
      different value from the schematic's Value field (a ``Sim.*`` override).
      The netlist value is what was simulated.
    """
    sch = {k.upper(): v for k, v in (schematic_values or {}).items()}
    report: dict = {"convention": CONVENTION, "normalized": [], "respelled": 0,
                    "unparsed": [], "mismatched": [],
                    "schematic_values_checked": schematic_values is not None}
    out: list[str] = []
    depth, in_control = 0, False
    for line in netlist.splitlines():
        stripped = line.lstrip()
        low = stripped.lower()
        if low.startswith(".control"):
            in_control = True
        elif low.startswith(".endc"):
            in_control = False
        elif low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
        m = None
        if (stripped and not depth and not in_control
                and stripped[0].upper() in _PASSIVE + _SOURCE):
            m = DEVICE_LINE.match(stripped)
        out.append(_normalize_line(line, stripped, m, sch, report) if m else line)
    return "\n".join(out) + ("\n" if netlist.endswith("\n") else ""), report


def _normalize_line(line: str, stripped: str, m: re.Match, sch: dict,
                    report: dict) -> str:
    ref, token = m.group("ref"), m.group("value")
    passive = ref[0].upper() in _PASSIVE
    drawn = sch.get(ref.upper()) if passive else None
    cv = parse(token)
    if cv is None:
        if passive:
            report["unparsed"].append({"ref": ref, "value": token})
        return line
    written, by = token, "kicad_mcp"
    if drawn is not None and drawn != token:
        dv = parse(drawn)
        if dv is None:
            report["unparsed"].append({"ref": ref, "value": drawn, "netlist": token})
        elif not math.isclose(dv.value, cv.value, rel_tol=1e-9, abs_tol=0.0):
            report["mismatched"].append(
                {"ref": ref, "schematic": drawn, "netlist": token})
        else:
            written, by = drawn, ("kicad-cli" if token == cv.spice else "kicad_mcp")
    if written != cv.spice:
        if reading_differs(written, cv.value):
            report["normalized"].append(_note(ref, written, cv, by))
        else:
            report["respelled"] += 1
    if token == cv.spice:
        return line
    lead = line[: len(line) - len(stripped)]
    return f"{lead}{ref} {m.group('n1')} {m.group('n2')} {cv.spice}{m.group('rest')}"


def report_warnings(report: dict) -> list[str]:
    """The lines a result's ``warnings`` should carry for ``report``: a value
    THIS pass had to change the meaning of (nobody upstream had), and every
    netlist value that disagrees with the drawing."""
    out = [
        f"{n['ref']}: value {n['from']!r} simulated as {n['to']} "
        f"({n['value']:g}) — ngspice alone reads it as "
        f"{'an error' if n['ngspice_alone'] is None else format(n['ngspice_alone'], 'g')}; "
        f"M is mega and m is milli here"
        for n in report["normalized"] if n["by"] == "kicad_mcp"]
    out += [
        f"{n['ref']}: the SPICE netlist carries {n['netlist']!r} where the "
        f"schematic Value is {n['schematic']!r} (a Sim.* field override?) — "
        f"the netlist value was simulated"
        for n in report["mismatched"]]
    return out


__all__ = [
    "CONVENTION", "DEVICE_LINE", "ComponentValue", "ngspice_reading",
    "normalize_netlist_values", "parse", "parse_field", "parse_value", "reading_differs",
    "report_warnings", "spice_token",
]
