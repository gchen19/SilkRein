"""IBIS (I/O Buffer Information Specification) ``.ibs`` reader — SR-2593.

Stdlib only. Reads the part of an IBIS file a board-level reflection estimate
needs and is explicit about the rest:

* header — ``[IBIS Ver]``, ``[File Name]``, ``[File Rev]``, ``[Date]``,
  ``[Source]``, ``[Notes]``, ``[Disclaimer]``, ``[Copyright]``,
  ``[Comment Char]``;
* ``[Component]`` — ``[Manufacturer]``, ``[Package]``, ``[Pin]`` (with the
  optional per-pin R/L/C columns in whatever order the header line gives),
  ``[Diff Pin]``;
* ``[Model Selector]``;
* ``[Model]`` — ``Model_type`` and the other sub-parameters, ``C_comp``,
  ``[Model Spec]``, ``[Voltage Range]``, ``[Temperature Range]``, the four
  ``[… Reference]`` keywords, the ``[Pulldown]`` / ``[Pullup]`` /
  ``[GND Clamp]`` / ``[POWER Clamp]`` I-V tables, ``[Ramp]``,
  ``[Rising Waveform]`` / ``[Falling Waveform]`` and the ``[Rgnd]`` /
  ``[Rpower]`` / ``[Rac]`` / ``[Cac]`` terminator values — every one with its
  typ / min / max columns.

Everything else is *named*, never silently dropped:

* :data:`UNSUPPORTED_MODEL_KEYWORDS` change what a buffer does electrically
  (``[External Model]``, ``[Algorithmic Model]``, ``[Add Submodel]``,
  ``[Driver Schedule]``, the series elements …). They land in
  ``IbisModel.unsupported``; the derivation layer (``ibis_derive``) refuses
  or warns per keyword.
* any other keyword lands in ``ignored`` (per model / component / file) with
  the line it was seen on.

This is a reader, not a checker: it does not enforce the IBIS rules that
``ibischk`` enforces (monotonicity, table spans, line length). A file that
``ibischk`` rejects may parse here; the few structural rules whose breach
it accepted silently are repeated as warnings by ``ibis_conformance``, which
also records why each read-past keyword may be read past (SR-2636, cross-
checked against ``ibischk8`` 8.0.0).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from silkroute.analysis.analysis.ibis_conformance import conformance_warnings

CORNERS = ("typ", "min", "max")


class IbisError(ValueError):
    """The file is not readable as IBIS (or a request names nothing in it)."""


# IBIS scale suffixes are case-sensitive: ``M`` is mega, ``m`` milli. ``K`` is
# not in the specification but vendor files use it; it has no other meaning.
# Powers of ten, applied in decimal so ``3.0ns`` reads as the double nearest
# 3e-9 rather than 3.0 * 1e-9 = 3.0000000000000004e-09 (SR-2636).
_SCALE = {
    "T": 12, "G": 9, "M": 6, "k": 3, "K": 3,
    "m": -3, "u": -6, "n": -9, "p": -12, "f": -15,
}
_NUM_RE = re.compile(
    r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)([A-Za-z%]*)$")
_KEYWORD_RE = re.compile(r"^\s*\[([^\]]+)\]\s?(.*)$")
_COMMENT_CHAR_RE = re.compile(r"^\s*\[comment[ _]char\]\s*(\S)_char", re.IGNORECASE)


def parse_number(token: str) -> float | None:
    """``"2.8774pF"`` → 2.8774e-12, ``"100M"`` → 1e8, ``"NA"`` → ``None``.

    Raises :class:`IbisError` on anything that is not an IBIS number.
    """
    tok = token.strip()
    if tok.upper() == "NA":
        return None
    m = _NUM_RE.match(tok)
    if not m:
        msg = f"not an IBIS number: {token!r}"
        raise IbisError(msg)
    unit = m.group(2)
    if unit and unit[0] in _SCALE:
        return float(Decimal(m.group(1)).scaleb(_SCALE[unit[0]]))
    return float(m.group(1))


def _is_number(token: str) -> bool:
    try:
        parse_number(token)
    except IbisError:
        return False
    return True


@dataclass
class TypMinMax:
    """One IBIS value in its three columns; ``None`` is ``NA`` / absent."""
    typ: float | None = None
    min: float | None = None
    max: float | None = None

    @classmethod
    def from_tokens(cls, tokens: list[str]) -> TypMinMax:
        vals = [parse_number(t) for t in tokens[:3]]
        vals += [None] * (3 - len(vals))
        return cls(*vals)

    def get(self, corner: str) -> float | None:
        if corner not in CORNERS:
            msg = f"corner must be one of {CORNERS}, got {corner!r}"
            raise IbisError(msg)
        return getattr(self, corner)

    def to_dict(self) -> dict:
        return {"typ": self.typ, "min": self.min, "max": self.max}


@dataclass
class IVTable:
    """``[Pulldown]`` … rows: voltage, then current typ / min / max (A).

    ``[Pullup]`` and ``[POWER Clamp]`` voltages are *reference-relative*
    (``V_table = V_ref − V_pad``) exactly as the file states them; this class
    does not re-reference.
    """
    rows: list[tuple[float, float | None, float | None, float | None]] \
        = field(default_factory=list)

    def column(self, corner: str) -> list[tuple[float, float]]:
        """``(V, I)`` points of one corner, ``NA`` rows dropped, V ascending."""
        idx = 1 + CORNERS.index(corner)
        pts = [(r[0], r[idx]) for r in self.rows if r[idx] is not None]
        return sorted(pts)

    def to_dict(self) -> dict:
        return {"rows": [list(r) for r in self.rows]}


@dataclass
class Waveform:
    """``[Rising Waveform]`` / ``[Falling Waveform]``: fixture + V(t) rows."""
    fixture: dict[str, float] = field(default_factory=dict)
    rows: list[tuple[float, float | None, float | None, float | None]] \
        = field(default_factory=list)

    def column(self, corner: str) -> list[tuple[float, float]]:
        idx = 1 + CORNERS.index(corner)
        return [(r[0], r[idx]) for r in self.rows if r[idx] is not None]

    def to_dict(self) -> dict:
        return {"fixture": dict(self.fixture),
                "rows": [list(r) for r in self.rows]}


@dataclass
class Ramp:
    """``[Ramp]``. ``dv`` is the 20 %–80 % voltage swing into ``r_load`` and
    ``dt`` the time that swing takes — the file's ``dV/dt`` ratio kept as its
    two numbers, which is how IBIS defines it."""
    dv_r: TypMinMax = field(default_factory=TypMinMax)
    dt_r: TypMinMax = field(default_factory=TypMinMax)
    dv_f: TypMinMax = field(default_factory=TypMinMax)
    dt_f: TypMinMax = field(default_factory=TypMinMax)
    r_load: float | None = None    # None ⇒ the IBIS default, 50 Ω

    def to_dict(self) -> dict:
        return {"dv_r": self.dv_r.to_dict(), "dt_r": self.dt_r.to_dict(),
                "dv_f": self.dv_f.to_dict(), "dt_f": self.dt_f.to_dict(),
                "r_load": self.r_load}


@dataclass
class IbisModel:
    name: str
    line: int = 0
    model_type: str | None = None
    params: dict[str, str] = field(default_factory=dict)      # Polarity, Enable
    values: dict[str, float] = field(default_factory=dict)    # Vinl, Vmeas, …
    c_comp: TypMinMax | None = None
    c_comp_split: dict[str, TypMinMax] = field(default_factory=dict)
    model_spec: dict[str, TypMinMax] = field(default_factory=dict)
    ranges: dict[str, TypMinMax] = field(default_factory=dict)
    iv: dict[str, IVTable] = field(default_factory=dict)
    ramp: Ramp | None = None
    rising_waveforms: list[Waveform] = field(default_factory=list)
    falling_waveforms: list[Waveform] = field(default_factory=list)
    terminator: dict[str, TypMinMax] = field(default_factory=dict)
    unsupported: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)

    def to_dict(self, tables: bool = True) -> dict:
        d = {
            "name": self.name,
            "model_type": self.model_type,
            "params": dict(self.params),
            "values": dict(self.values),
            "c_comp": self.c_comp.to_dict() if self.c_comp else None,
            "c_comp_split": {k: v.to_dict()
                             for k, v in self.c_comp_split.items()},
            "model_spec": {k: v.to_dict() for k, v in self.model_spec.items()},
            "ranges": {k: v.to_dict() for k, v in self.ranges.items()},
            "ramp": self.ramp.to_dict() if self.ramp else None,
            "terminator": {k: v.to_dict() for k, v in self.terminator.items()},
            "unsupported": list(self.unsupported),
            "ignored": list(self.ignored),
        }
        if tables:
            d["iv"] = {k: v.to_dict() for k, v in self.iv.items()}
            d["rising_waveforms"] = [w.to_dict() for w in self.rising_waveforms]
            d["falling_waveforms"] = [w.to_dict()
                                      for w in self.falling_waveforms]
        else:
            d["iv_rows"] = {k: len(v.rows) for k, v in self.iv.items()}
            d["rising_waveforms"] = [
                {"fixture": dict(w.fixture), "rows": len(w.rows)}
                for w in self.rising_waveforms]
            d["falling_waveforms"] = [
                {"fixture": dict(w.fixture), "rows": len(w.rows)}
                for w in self.falling_waveforms]
        return d


@dataclass
class IbisPin:
    name: str
    signal: str
    model: str
    r_pin: float | None = None
    l_pin: float | None = None
    c_pin: float | None = None

    def to_dict(self) -> dict:
        return {"name": self.name, "signal": self.signal, "model": self.model,
                "r_pin": self.r_pin, "l_pin": self.l_pin, "c_pin": self.c_pin}


@dataclass
class IbisComponent:
    name: str
    manufacturer: str = ""
    package: dict[str, TypMinMax] = field(default_factory=dict)
    pins: dict[str, IbisPin] = field(default_factory=dict)
    diff_pins: list[dict] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "manufacturer": self.manufacturer,
            "package": {k: v.to_dict() for k, v in self.package.items()},
            "pins": [p.to_dict() for p in self.pins.values()],
            "diff_pins": [dict(d) for d in self.diff_pins],
            "ignored": list(self.ignored),
        }


@dataclass
class IbisFile:
    path: str | None = None
    header: dict[str, str] = field(default_factory=dict)
    comment_char: str = "|"
    components: list[IbisComponent] = field(default_factory=list)
    models: dict[str, IbisModel] = field(default_factory=dict)
    model_selectors: dict[str, list[tuple[str, str]]] = \
        field(default_factory=dict)
    ignored: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ended: bool = False
    first_keyword: str | None = None     # normalised; [IBIS Ver] by the spec

    def component(self, name: str | None = None) -> IbisComponent:
        if not self.components:
            msg = "the file has no [Component]"
            raise IbisError(msg)
        if name is None:
            return self.components[0]
        for c in self.components:
            if c.name == name:
                return c
        msg = (f"no [Component] {name!r}; the file has "
               f"{[c.name for c in self.components]}")
        raise IbisError(msg)

    def unsupported(self) -> dict[str, list[str]]:
        """``{model name: [unsupported keywords]}`` for the models that carry
        any — the by-name refusal list."""
        return {m.name: list(m.unsupported)
                for m in self.models.values() if m.unsupported}

    def to_dict(self, tables: bool = True) -> dict:
        return {
            "header": dict(self.header),
            "comment_char": self.comment_char,
            "components": [c.to_dict() for c in self.components],
            "model_selectors": {k: [list(e) for e in v]
                                for k, v in self.model_selectors.items()},
            "models": {k: m.to_dict(tables=tables)
                       for k, m in self.models.items()},
            "ignored": list(self.ignored),
            "warnings": list(self.warnings),
        }


# --- keyword tables -------------------------------------------------------

_HEADER_TEXT = {
    "ibis ver": "ibis_ver", "file name": "file_name", "file rev": "file_rev",
    "date": "date", "source": "source", "notes": "notes",
    "disclaimer": "disclaimer", "copyright": "copyright",
}
_RANGE_KEYWORDS = {
    "voltage range": "voltage_range",
    "temperature range": "temperature_range",
    "pullup reference": "pullup_reference",
    "pulldown reference": "pulldown_reference",
    "power clamp reference": "power_clamp_reference",
    "gnd clamp reference": "gnd_clamp_reference",
}
_IV_KEYWORDS = {
    "pulldown": "pulldown", "pullup": "pullup",
    "gnd clamp": "gnd_clamp", "power clamp": "power_clamp",
}
_TERMINATOR_KEYWORDS = {"rgnd": "rgnd", "rpower": "rpower",
                        "rac": "rac", "cac": "cac"}

#: Keywords that change the buffer's electrical behaviour and that this
#: reader does not model. Display spelling → why it matters.
UNSUPPORTED_MODEL_KEYWORDS = {
    "external model": "[External Model]",
    "algorithmic model": "[Algorithmic Model]",
    "add submodel": "[Add Submodel]",
    "driver schedule": "[Driver Schedule]",
    "receiver thresholds": "[Receiver Thresholds]",
    "on": "[On]", "off": "[Off]",
    "r series": "[R Series]", "l series": "[L Series]",
    "rl series": "[Rl Series]", "c series": "[C Series]",
    "lc series": "[Lc Series]", "rc series": "[Rc Series]",
    "series current": "[Series Current]", "series mosfet": "[Series MOSFET]",
}
# Blocks closed by their own [End …] keyword: everything inside is skipped.
_BLOCK_END = {
    "external model": "end external model",
    "algorithmic model": "end algorithmic model",
}
# Keywords that open a scope of their own, outside any [Model] / [Component].
_TOP_LEVEL_SKIPPED = {
    "submodel": None,
    "define package model": "end package model",
    "external circuit": "end external circuit",
    "test data": None, "test load": None,
    "interconnect model set selector": "end interconnect model set selector",
    "interconnect model set": "end interconnect model set",
}
_C_COMP_SPLIT = ("c_comp_pullup", "c_comp_pulldown",
                 "c_comp_power_clamp", "c_comp_gnd_clamp")
_MODEL_VALUE_PARAMS = ("vinl", "vinh", "vmeas", "cref", "rref", "vref")
_MODEL_TEXT_PARAMS = ("polarity", "enable")
_WAVEFORM_FIXTURE = (
    "r_fixture", "v_fixture", "v_fixture_min", "v_fixture_max",
    "c_fixture", "l_fixture", "r_dut", "l_dut", "c_dut")


def _norm_keyword(raw: str) -> str:
    return " ".join(raw.replace("_", " ").lower().split())


def _split_assign(text: str) -> tuple[str, list[str]]:
    """``"R_fixture = 50"`` / ``"C_comp 1p 2p 3p"`` → (name, value tokens)."""
    if "=" in text:
        name, _, rest = text.partition("=")
        return name.strip(), rest.split()
    parts = text.split()
    return parts[0], parts[1:]


class _Parser:
    def __init__(self, path: str | None) -> None:
        self.f = IbisFile(path=path)
        self.component: IbisComponent | None = None
        self.model: IbisModel | None = None
        self.kw: str | None = None           # current keyword (normalised)
        self.skip_until: str | None = None   # inside a skipped [End …] block
        self.skipping_scope = False             # inside a skipped top-level scope
        self.header_key: str | None = None
        self.pin_cols: list[str] = []
        self.diff_cols: list[str] = []
        self.selector: str | None = None
        self.waveform: Waveform | None = None
        self.lineno = 0

    # -- helpers
    def _warn(self, msg: str) -> None:
        self.f.warnings.append(f"line {self.lineno}: {msg}")

    def _note_ignored(self, display: str) -> None:
        tag = f"{display} (line {self.lineno})"
        if self.model is not None:
            self.model.ignored.append(tag)
        elif self.component is not None:
            self.component.ignored.append(tag)
        else:
            self.f.ignored.append(tag)

    def _strip_comment(self, line: str) -> str:
        i = line.find(self.f.comment_char)
        return line if i < 0 else line[:i]

    # -- driver
    def feed(self, raw: str) -> None:
        self.lineno += 1
        m = _COMMENT_CHAR_RE.match(raw)
        if m:
            self.f.comment_char = m.group(1)
            self.f.first_keyword = self.f.first_keyword or "comment char"
            return
        line = self._strip_comment(raw).rstrip()
        if not line.strip():
            return
        if self.f.ended:
            return
        m = _KEYWORD_RE.match(line)
        if m:
            self._keyword(_norm_keyword(m.group(1)), m.group(1).strip(),
                          m.group(2).strip())
        else:
            self._data(line.strip())

    def _keyword(self, kw: str, shown: str, rest: str) -> None:
        self.f.first_keyword = self.f.first_keyword or kw
        if self.skip_until is not None:
            if kw == self.skip_until:
                self.skip_until = None
            return
        self.header_key = None
        self.waveform = None
        self.selector = None
        display = f"[{shown}]"

        if kw == "end":
            self.f.ended = True
        elif kw in _HEADER_TEXT:
            self.kw = kw
            self.header_key = _HEADER_TEXT[kw]
            self.f.header[self.header_key] = rest
        elif self._open_scope(kw, display, rest) or self.skipping_scope:
            pass
        elif self.model is not None:
            self._model_keyword(kw, display, rest)
        elif self.component is not None:
            self._component_keyword(kw, display, rest)
        else:
            self.kw = None
            self._note_ignored(display)

    def _open_scope(self, kw: str, display: str, rest: str) -> bool:
        """Keywords that start a scope of their own — ``[Component]``,
        ``[Model]``, ``[Model Selector]`` and the skipped ones. True when
        ``kw`` was one."""
        first = rest.split()[0] if rest.split() else ""
        if kw == "component":
            self.model = None
            self.component = IbisComponent(name=rest)
            self.f.components.append(self.component)
        elif kw == "model":
            self.component = None
            if first in self.f.models:
                self._warn(f"[Model] {first} defined twice; the later one "
                           "wins")
            self.model = IbisModel(name=first, line=self.lineno)
            self.f.models[first] = self.model
        elif kw == "model selector":
            self.component = self.model = None
            self.selector = first
            self.f.model_selectors[first] = []
        elif kw in _TOP_LEVEL_SKIPPED:
            self.component = self.model = None
            self.kw = None
            self.f.ignored.append(f"{display} {rest} (line {self.lineno})"
                                  .replace("  ", " "))
            end = _TOP_LEVEL_SKIPPED[kw]
            if end:
                self.skip_until = end
            else:
                self.skipping_scope = True
            return True
        else:
            return False
        self.skipping_scope = False
        self.kw = kw
        return True

    def _component_keyword(self, kw: str, display: str, rest: str) -> None:
        comp = self.component
        assert comp is not None
        self.kw = kw
        if kw == "manufacturer":
            comp.manufacturer = rest
        elif kw == "package":
            pass
        elif kw == "pin":
            self.pin_cols = [c.lower() for c in rest.split()]
        elif kw == "diff pin":
            self.diff_cols = [c.lower() for c in rest.split()]
        else:
            self.kw = None
            self._note_ignored(display)

    def _model_keyword(self, kw: str, display: str, rest: str) -> None:
        model = self.model
        assert model is not None
        self.kw = kw
        if kw in _RANGE_KEYWORDS:
            model.ranges[_RANGE_KEYWORDS[kw]] = TypMinMax.from_tokens(
                rest.split())
        elif kw in _IV_KEYWORDS:
            model.iv[_IV_KEYWORDS[kw]] = IVTable()
        elif kw in _TERMINATOR_KEYWORDS:
            model.terminator[_TERMINATOR_KEYWORDS[kw]] = TypMinMax.from_tokens(
                rest.split())
        elif kw == "ramp":
            model.ramp = Ramp()
        elif kw in ("rising waveform", "falling waveform"):
            self.waveform = Waveform()
            (model.rising_waveforms if kw.startswith("rising")
             else model.falling_waveforms).append(self.waveform)
        elif kw == "model spec":
            pass
        elif kw in UNSUPPORTED_MODEL_KEYWORDS:
            name = UNSUPPORTED_MODEL_KEYWORDS[kw]
            if name not in model.unsupported:
                model.unsupported.append(name)
            self.kw = None
            if kw in _BLOCK_END:
                self.skip_until = _BLOCK_END[kw]
        else:
            self.kw = None
            self._note_ignored(display)

    # -- data lines
    def _data(self, text: str) -> None:
        if self.skip_until is not None or self.skipping_scope:
            return
        if self.header_key is not None:
            cur = self.f.header.get(self.header_key, "")
            self.f.header[self.header_key] = (cur + "\n" + text) if cur else text
            return
        kw = self.kw
        if kw is None:
            return
        try:
            if kw == "model selector" and self.selector is not None:
                name, _, desc = text.partition(" ")
                self.f.model_selectors[self.selector].append(
                    (name, desc.strip().strip('"')))
            elif self.component is not None:
                self._component_data(kw, text)
            elif self.model is not None:
                self._model_data(kw, text)
        except IbisError as exc:
            self._warn(f"under [{kw}]: {exc}")

    def _component_data(self, kw: str, text: str) -> None:
        comp = self.component
        assert comp is not None
        toks = text.split()
        if kw == "package":
            key = toks[0].lower()
            if key in ("r_pkg", "l_pkg", "c_pkg"):
                comp.package[key] = TypMinMax.from_tokens(toks[1:])
        elif kw == "pin":
            if len(toks) < 3:
                msg = f"[Pin] row needs pin, signal, model: {text!r}"
                raise IbisError(msg)
            pin = IbisPin(name=toks[0], signal=toks[1], model=toks[2])
            # Header is "signal_name model_name R_pin L_pin C_pin"; the R/L/C
            # columns are optional and may come in any order.
            for col, tok in zip(self.pin_cols[2:], toks[3:], strict=False):
                if col in ("r_pin", "l_pin", "c_pin"):
                    setattr(pin, col, parse_number(tok))
            if pin.name in comp.pins:
                self._warn(f"pin {pin.name} listed twice in [Component] "
                           f"{comp.name}")
            comp.pins[pin.name] = pin
        elif kw == "diff pin":
            row: dict = {"pin": toks[0]}
            for col, tok in zip(self.diff_cols, toks[1:], strict=False):
                row[col] = tok if col == "inv_pin" else parse_number(tok)
            comp.diff_pins.append(row)

    def _model_data(self, kw: str, text: str) -> None:
        model = self.model
        assert model is not None
        toks = text.split()
        if kw == "model":
            self._model_subparam(model, text)
        elif kw in _IV_KEYWORDS:
            v = parse_number(toks[0])
            if v is None:
                msg = f"NA voltage in I-V row: {text!r}"
                raise IbisError(msg)
            tmm = TypMinMax.from_tokens(toks[1:])
            model.iv[_IV_KEYWORDS[kw]].rows.append(
                (v, tmm.typ, tmm.min, tmm.max))
        elif kw == "ramp":
            assert model.ramp is not None
            self._ramp_row(model.ramp, text)
        elif kw in ("rising waveform", "falling waveform"):
            assert self.waveform is not None
            self._waveform_row(self.waveform, text)
        elif kw == "model spec":
            model.model_spec[toks[0]] = TypMinMax.from_tokens(toks[1:])

    def _model_subparam(self, model: IbisModel, text: str) -> None:
        """A line directly under ``[Model]``: ``Model_type``, ``C_comp`` …"""
        name, vals = _split_assign(text)
        key = name.lower()
        if key == "model_type":
            model.model_type = vals[0] if vals else None
        elif key == "c_comp":
            model.c_comp = TypMinMax.from_tokens(vals)
        elif key in _C_COMP_SPLIT:
            model.c_comp_split[key] = TypMinMax.from_tokens(vals)
        elif key in _MODEL_VALUE_PARAMS and vals:
            v = parse_number(vals[0])
            if v is not None:
                model.values[key] = v
        elif key in _MODEL_TEXT_PARAMS and vals:
            model.params[key] = vals[0]
        else:
            model.ignored.append(f"sub-parameter {name} (line {self.lineno})")

    @staticmethod
    def _ramp_row(ramp: Ramp, text: str) -> None:
        name, vals = _split_assign(text)
        key = name.lower()
        if key == "r_load":
            ramp.r_load = parse_number(vals[0])
        elif key in ("dv/dt_r", "dv/dt_f"):
            dv, dt = TypMinMax(), TypMinMax()
            for corner, tok in zip(CORNERS, vals, strict=False):
                if tok.upper() == "NA":
                    continue
                num, sep, den = tok.partition("/")
                if not sep:
                    msg = f"[Ramp] {name} wants dV/dt: {tok!r}"
                    raise IbisError(msg)
                setattr(dv, corner, parse_number(num))
                setattr(dt, corner, parse_number(den))
            if key.endswith("_r"):
                ramp.dv_r, ramp.dt_r = dv, dt
            else:
                ramp.dv_f, ramp.dt_f = dv, dt

    @staticmethod
    def _waveform_row(waveform: Waveform, text: str) -> None:
        toks = text.split()
        if "=" in text or not _is_number(toks[0]):
            name, vals = _split_assign(text)
            key = name.lower()
            if key in _WAVEFORM_FIXTURE and vals:
                v = parse_number(vals[0])
                if v is not None:
                    waveform.fixture[key] = v
            return
        t = parse_number(toks[0])
        if t is None:
            msg = f"NA time in waveform row: {text!r}"
            raise IbisError(msg)
        tmm = TypMinMax.from_tokens(toks[1:])
        waveform.rows.append((t, tmm.typ, tmm.min, tmm.max))


def parse_ibis_text(text: str, path: str | None = None) -> IbisFile:
    """Parse the text of an ``.ibs`` file. See the module docstring for what
    is read; raises :class:`IbisError` when it is not an IBIS file at all."""
    p = _Parser(path)
    for raw in text.splitlines():
        p.feed(raw)
    f = p.f
    if "ibis_ver" not in f.header:
        msg = "no [IBIS Ver] keyword — not an IBIS file"
        raise IbisError(msg)
    if not f.ended:
        f.warnings.append("no [End] keyword — the file may be truncated")
    f.warnings.extend(conformance_warnings(f))
    selectors = f.model_selectors
    for comp in f.components:
        for pin in comp.pins.values():
            if pin.model.upper() in ("POWER", "GND", "NC"):
                continue
            if pin.model not in f.models and pin.model not in selectors:
                f.warnings.append(
                    f"[Component] {comp.name} pin {pin.name} names model "
                    f"{pin.model!r}, which the file does not define")
    for sel, entries in selectors.items():
        for name, _ in entries:
            if name not in f.models:
                f.warnings.append(
                    f"[Model Selector] {sel} lists {name!r}, which the file "
                    "does not define")
    return f


def parse_ibis(path: str | Path) -> IbisFile:
    """Read and parse an ``.ibs`` file (latin-1 tolerant: vendor files carry
    stray non-ASCII bytes in their notes)."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        msg = f"cannot read {p}: {exc}"
        raise IbisError(msg) from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return parse_ibis_text(text, path=str(p))


# --- writer ---------------------------------------------------------------

def _fmt(v: float | None) -> str:
    return "NA" if v is None else repr(float(v))


def _fmt3(t: TypMinMax) -> str:
    return f"{_fmt(t.typ)} {_fmt(t.min)} {_fmt(t.max)}"


def _table_rows(rows: Iterable[tuple]) -> list[str]:
    return [" ".join(_fmt(x) for x in r) for r in rows]


_RANGE_DISPLAY = {
    "voltage_range": "Voltage Range",
    "temperature_range": "Temperature Range",
    "pullup_reference": "Pullup Reference",
    "pulldown_reference": "Pulldown Reference",
    "power_clamp_reference": "POWER Clamp Reference",
    "gnd_clamp_reference": "GND Clamp Reference",
}
_IV_DISPLAY = {"pulldown": "Pulldown", "pullup": "Pullup",
               "gnd_clamp": "GND Clamp", "power_clamp": "POWER Clamp"}
_HEADER_DISPLAY = {
    "ibis_ver": "IBIS Ver", "file_name": "File Name", "file_rev": "File Rev",
    "date": "Date", "source": "Source", "notes": "Notes",
    "disclaimer": "Disclaimer", "copyright": "Copyright",
}


def _dump_component(comp: IbisComponent) -> list[str]:
    out = [f"[Component] {comp.name}",
           f"[Manufacturer] {comp.manufacturer}",
           "[Package]"]
    out.extend(f"{key[0].upper()}{key[1:]} {_fmt3(comp.package[key])}"
               for key in ("r_pkg", "l_pkg", "c_pkg") if key in comp.package)
    with_rlc = any(p.r_pin is not None or p.l_pin is not None
                   or p.c_pin is not None for p in comp.pins.values())
    out.append("[Pin] signal_name model_name"
               + (" R_pin L_pin C_pin" if with_rlc else ""))
    for p in comp.pins.values():
        row = f"{p.name} {p.signal} {p.model}"
        if with_rlc:
            row += f" {_fmt(p.r_pin)} {_fmt(p.l_pin)} {_fmt(p.c_pin)}"
        out.append(row)
    if comp.diff_pins:
        cols = [c for c in comp.diff_pins[0] if c != "pin"]
        out.append("[Diff Pin] " + " ".join(cols))
        out.extend(
            " ".join([d["pin"]] + [d[c] if c == "inv_pin" else _fmt(d.get(c))
                                   for c in cols])
            for d in comp.diff_pins)
    return out


def _dump_model_head(m: IbisModel) -> list[str]:
    out = [f"[Model] {m.name}"]
    out.extend(f"\0 not written (unsupported): {kw}" for kw in m.unsupported)
    if m.model_type:
        out.append(f"Model_type {m.model_type}")
    out.extend(f"{key.capitalize()} {val}" for key, val in m.params.items())
    out.extend(f"{key.capitalize()} = {_fmt(v)}"
               for key, v in m.values.items())
    if m.c_comp:
        out.append(f"C_comp {_fmt3(m.c_comp)}")
    out.extend(f"C{key[1:]} {_fmt3(t)}" for key, t in m.c_comp_split.items())
    if m.model_spec:
        out.append("[Model Spec]")
        out.extend(f"{k} {_fmt3(t)}" for k, t in m.model_spec.items())
    out.extend(f"[{shown}] {_fmt3(m.ranges[key])}"
               for key, shown in _RANGE_DISPLAY.items() if key in m.ranges)
    return out


def _dump_model_tables(m: IbisModel) -> list[str]:
    out: list[str] = []
    for key, shown in _IV_DISPLAY.items():
        if key in m.iv:
            out.append(f"[{shown}]")
            out.extend(_table_rows(m.iv[key].rows))
    out.extend(f"[{key.capitalize()}] {_fmt3(t)}"
               for key, t in m.terminator.items())
    if m.ramp:
        r = m.ramp
        out.append("[Ramp]")
        for tag, dv, dt in (("r", r.dv_r, r.dt_r), ("f", r.dv_f, r.dt_f)):
            cells = []
            for c in CORNERS:
                a, b = dv.get(c), dt.get(c)
                cells.append("NA" if a is None or b is None
                             else f"{_fmt(a)}/{_fmt(b)}")
            out.append(f"dV/dt_{tag} " + " ".join(cells))
        if r.r_load is not None:
            out.append(f"R_load = {_fmt(r.r_load)}")
    for shown, waves in (("Rising Waveform", m.rising_waveforms),
                         ("Falling Waveform", m.falling_waveforms)):
        for w in waves:
            out.append(f"[{shown}]")
            out.extend(f"{key[0].upper()}{key[1:]} = {_fmt(v)}"
                       for key, v in w.fixture.items())
            out.extend(_table_rows(w.rows))
    return out


def dump_ibis(f: IbisFile) -> str:
    """Write back what :func:`parse_ibis` read, so that
    ``parse_ibis_text(dump_ibis(f))`` equals ``f`` on every supported keyword
    (:func:`supported_view` is the comparison).

    It is the round-trip half of the parser's test, **not** an IBIS authoring
    tool: keywords the reader does not model are not written (each model's
    are listed in a comment), numbers are written unscaled at full precision,
    and nothing checks the 120-column rule. A ``[Comment Char]`` line is
    written when the default ``|`` occurs in the file's own text.
    """
    out: list[str] = []
    for key, shown in _HEADER_DISPLAY.items():
        if key in f.header:
            lines = f.header[key].split("\n")
            out.append(f"[{shown}] {lines[0]}".rstrip())
            out.extend(lines[1:])
    for comp in f.components:
        out.extend(_dump_component(comp))
    for sel, entries in f.model_selectors.items():
        out.append(f"[Model Selector] {sel}")
        out.extend(f'{name} "{desc}"' for name, desc in entries)
    for m in f.models.values():
        out.extend(_dump_model_head(m))
        out.extend(_dump_model_tables(m))
    out.append("[End]")
    body = "\n".join(out) + "\n"
    # The comment character must not occur in the text being written (a
    # [Notes] line may contain "|"), so pick one that does not and declare it.
    cc = next(c for c in "|!#$%&*+;~^`@" if c not in body)
    body = body.replace("\0", cc)
    if cc == "|":
        return body
    # [IBIS Ver] must be the first keyword (ibischk E0050), so the
    # [Comment Char] that changes the character goes straight after it.
    head, sep, rest = body.partition("\n")
    return f"{head}{sep}[Comment Char] {cc}_char\n{rest}"


def supported_view(f: IbisFile) -> dict:
    """The parsed file reduced to the keywords this module supports — what a
    round trip through :func:`dump_ibis` must preserve. Drops the bookkeeping
    that depends on the source text (line numbers, ignored / unsupported
    lists, warnings, the comment character)."""
    d = f.to_dict(tables=True)
    for key in ("ignored", "warnings", "comment_char"):
        d.pop(key)
    for comp in d["components"]:
        comp.pop("ignored")
    for model in d["models"].values():
        model.pop("ignored")
        model.pop("unsupported")
    return d
