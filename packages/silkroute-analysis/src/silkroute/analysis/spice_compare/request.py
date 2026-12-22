"""#596 — reading numbers out of a request.

Every number has its unit in its key (``load_high_a``, ``cout_f``). A text such as ``"10u"`` is
refused: only checked floats reach a deck, never a caller's text.
"""
from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

#: The unit a key ends in.
UNITS = {"_v": "V", "_a": "A", "_s": "s", "_hz": "Hz", "_ohm": "ohm", "_f": "F", "_h": "H",
         "_c": "C", "_pct": "%", "_db": "dB", "_deg": "deg", "_v_per_s": "V/s",
         "_a_per_s": "A/s"}
_NAME = re.compile(r"[^\x00-\x1f\x7f]{1,60}")


def refuse(message: str) -> None:
    raise ValueError(message)


def unit_of(key: str) -> str:
    return next((u for s, u in sorted(UNITS.items(), key=lambda kv: -len(kv[0]))
                 if key.endswith(s)), "1")


def number(value, key: str, where: str) -> float:
    """``value`` as a finite float, or a refusal that names the part and the key."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        refuse(f"{where}: {key} must be a number in {unit_of(key)}, not {value!r}")
    if not math.isfinite(value):
        refuse(f"{where}: {key} is {value}, not a finite number")
    return float(value)


def text(value, key: str, where: str, *, longest: int = 60) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > longest or \
            not _NAME.fullmatch(value[:60]) or any(ord(c) < 32 for c in value):
        refuse(f"{where}: {key} must be a text of 1 to {longest} characters on one line, "
               f"not {value!r:.80}")
    return value.strip()


@dataclass(frozen=True)
class Param:
    """One number a model or a bench takes.

    ``default`` is called with the values already known and gives the assumed value; ``why``
    says where that comes from. ``decides`` names the figures that hang on it. Without a
    default the number is required, or (``limit``) a limit that is simply not checked."""

    key: str
    default: Callable[[dict], float | None] | None = None
    why: str = ""
    decides: tuple[str, ...] = ()
    low: float = 0.0            # the value must be above this ...
    or_equal: bool = False      # ... or equal to it
    high: float = math.inf
    limit: bool = False
    required: bool = False
    hint: str = ""              # said when a value is out of range


@dataclass
class Values:
    """The numbers of one part or bench: what was given, and what was assumed."""

    where: str
    given: dict[str, float] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    assumed: dict[str, dict] = field(default_factory=dict)
    values: dict[str, float | None] = field(default_factory=dict)
    not_checked: list[str] = field(default_factory=list)

    def __getitem__(self, key: str) -> float | None:
        return self.values[key]

    def assume(self, key: str, value: float | None, why: str,
               decides: tuple[str, ...] = ()) -> None:
        self.values[key] = value
        self.assumed[key] = {"value": None if value is None else float(f"{value:.6g}"),
                             "unit": unit_of(key), "why": why, "decides": list(decides)}

    def listed(self) -> list[dict]:
        return [{"parameter": k, **a} for k, a in sorted(self.assumed.items())]


def _in_range(p: Param, value: float, where: str) -> float:
    if value < p.low or (value == p.low and not p.or_equal) or value > p.high:
        low = "at least" if p.or_equal else "above"
        top = "" if p.high == math.inf else f" and at most {p.high:g}"
        bottom = "" if p.low == -math.inf else f"{low} {p.low:g}"
        refuse(f"{where}: {p.key} is {value:g} {unit_of(p.key)}; it must be "
               + (bottom + top).removeprefix(" and ") + (f". {p.hint}" if p.hint else ""))
    return value


def _value_and_source(raw, p: Param, where: str) -> tuple[float, str | None]:
    if isinstance(raw, dict):
        extra = set(raw) - {"value", "source"}
        if extra or "value" not in raw:
            refuse(f"{where}: {p.key} takes a number, or {{'value': number, 'source': text}}")
        source = raw.get("source")
        return (_in_range(p, number(raw["value"], p.key, where), where),
                None if source is None else text(source, f"{p.key} source", where, longest=200))
    return _in_range(p, number(raw, p.key, where), where), None


def check_keys(raw: dict, known, where: str) -> None:
    """Refuse a key that nothing reads: a mistyped limit would pass in silence."""
    if not isinstance(raw, dict):
        refuse(f"{where} must be a dict, not {type(raw).__name__}")
    known = sorted(known)
    for key in raw:
        if key in known:
            continue
        near = [k for k in known if str(key) and k.startswith(f"{key}_")]
        hint = f" The key carries the unit: {', '.join(near)}." if near else ""
        refuse(f"{where} has no parameter {str(key)!r:.60}.{hint} Known: {', '.join(known)}")


def read_values(raw: dict, params: tuple[Param, ...], where: str, *,
                context: dict | None = None, source: str | None = None,
                also: tuple[str, ...] = ()) -> Values:
    """``raw`` checked against ``params``. ``context``: numbers the defaults may use."""
    check_keys(raw, {p.key for p in params} | set(also), where)
    out = Values(where)
    for p in params:
        if raw.get(p.key) is None:
            continue
        out.given[p.key], own = _value_and_source(raw[p.key], p, where)
        out.values[p.key] = out.given[p.key]
        if own or source:
            out.sources[p.key] = own or source
    for p in params:
        if p.key in out.values:
            continue
        if p.required:
            refuse(f"{where}: {p.key} ({unit_of(p.key)}) is required")
        if p.limit:
            out.values[p.key] = None
            out.not_checked.append(p.key)
            continue
        out.assume(p.key, p.default({**(context or {}), **out.values}), p.why, p.decides)
    return out


__all__ = ["Param", "Values", "check_keys", "number", "read_values", "refuse", "text", "unit_of"]
