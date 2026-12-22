"""Touchstone 1.x one- and two-port files: read a VNA's ``.s1p``, write one back.

The bench hands an antenna over as a Touchstone file, and EM and matching
software read the same format, so this is the door between a measurement and
the tools that work on ``Z(f)``. Scope is the part of the 1.1 specification a
one- or two-port S-parameter file uses:

* frequency in Hz / kHz / MHz / GHz; data as RI, MA or DB (dB + degrees);
* any real positive reference resistance (``R 75``);
* ``!`` comments, whole-line or trailing, and rows wrapped over several lines
  between two S-parameters;
* the 2-port column order ``S11 S21 S12 S22``.

Refused by name rather than half-read: version 2 files (``[Version] 2.0``
keywords), Y / Z / H / G parameters, 2-port noise data after the S-parameters,
three ports and up, a file with no option line (its units would be a guess),
and frequencies that do not ascend.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

__all__ = [
    "TouchstoneError",
    "format_touchstone",
    "parse_touchstone",
    "read_touchstone",
    "s_to_z",
    "write_touchstone",
    "z_to_s",
]

_UNITS = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}
_FORMATS = ("RI", "MA", "DB")
_MAX_PORTS = 2
#: Magnitude written for a zero S-parameter in DB: the format has no -inf.
_DB_FLOOR = 1e-20


class TouchstoneError(ValueError):
    """A file this module does not read; the message says what it found."""


def _refuse(where: str, what: str) -> TouchstoneError:
    return TouchstoneError(f"{where}: {what}")


def _option_line(line: str, where: str) -> dict:
    """``# GHZ S MA R 50``: any order, any case, the spec's defaults for the
    tokens it leaves out."""
    opt = {"unit": "GHZ", "format": "MA", "z0_ohm": 50.0}
    tokens = line[1:].upper().split()
    k = 0
    while k < len(tokens):
        tok = tokens[k]
        if tok in _UNITS:
            opt["unit"] = tok
        elif tok in _FORMATS:
            opt["format"] = tok
        elif tok in ("Y", "Z", "H", "G"):
            raise _refuse(where, f"{tok}-parameters; only S-parameter files are read")
        elif tok == "R":
            k += 1
            try:
                opt["z0_ohm"] = float(tokens[k])
            except (IndexError, ValueError):
                raise _refuse(where, "the option line's R has no resistance after it") from None
            if not (opt["z0_ohm"] > 0 and math.isfinite(opt["z0_ohm"])):
                raise _refuse(where, f"reference resistance {tokens[k]} is not positive")
        elif tok != "S":
            raise _refuse(where, f"option line token {tok!r} is not Touchstone 1.x")
        k += 1
    return opt


def _numbers(line: str, where: str) -> list[float]:
    try:
        vals = [float(t) for t in line.split()]
    except ValueError:
        raise _refuse(where, f"not a data row: {line[:60]!r}") from None
    if not all(math.isfinite(v) for v in vals):
        raise _refuse(where, "a value is NaN or infinite")
    return vals


def _to_complex(a: np.ndarray, b: np.ndarray, fmt: str) -> np.ndarray:
    if fmt == "RI":
        return a + 1j * b
    mag = a if fmt == "MA" else 10.0 ** (a / 20.0)
    return mag * np.exp(1j * np.radians(b))


def _collect(text: str, n_ports: int, name: str) -> tuple[dict, list[list[float]], list[str]]:
    """The option line, one flat list of numbers per frequency, the comments."""
    per_row = 1 + 2 * n_ports * n_ports
    opt: dict | None = None
    rows: list[list[float]] = []
    comments: list[str] = []
    row: list[float] = []
    for i, raw in enumerate(text.splitlines(), 1):
        where = f"{name} line {i}"
        line, bang, comment = raw.partition("!")
        if bang and comment.strip():
            comments.append(comment.strip())
        line = line.strip()
        if not line:
            continue
        if line.startswith("["):
            raise _refuse(where, f"{line.split(']')[0]}] is a Touchstone 2 keyword; "
                                 "export the file as version 1.x")
        if line.startswith("#"):
            opt = opt or _option_line(line, where)     # the spec reads the first only
            continue
        if opt is None:
            raise _refuse(where, "data before any '#' option line, so the frequency "
                                 "unit and number format are unknown")
        vals = _numbers(line, where)
        if not row and rows and vals[0] <= rows[-1][0]:
            if n_ports == 2 and len(vals) == 5:
                raise _refuse(where, "2-port noise data follows the S-parameters; "
                                     "delete the noise block (5 columns) to read the file")
            raise _refuse(where, f"frequency {vals[0]:g} does not ascend from {rows[-1][0]:g}")
        if n_ports == 2 and len(vals) % 2 == bool(row):
            raise _refuse(where, f"{len(vals)} numbers do not end on a whole S-parameter; is this "
                                 "a 1-port file named .s2p?")
        row += vals
        if len(row) > per_row:
            raise _refuse(where, f"{len(row)} numbers for one frequency; a {n_ports}-port "
                                 f"file has {per_row}")
        if len(row) == per_row:
            rows.append(row)
            row = []
    if row:
        raise _refuse(name, f"the last frequency has {len(row)} of {per_row} numbers")
    if not rows or opt is None:
        raise _refuse(name, "no S-parameter data")
    return opt, rows, comments


def parse_touchstone(text: str, n_ports: int, *, name: str = "touchstone") -> dict:
    """``{freq_hz, s, z0_ohm, n_ports, format, freq_unit, comments}`` from the
    file's text; ``s`` is complex, shaped ``(n_freq, n_ports, n_ports)`` with
    ``s[k, i, j]`` = S(i+1)(j+1). Raises :class:`TouchstoneError`."""
    if n_ports not in range(1, _MAX_PORTS + 1):
        raise _refuse(name, f"{n_ports} ports; 1- and 2-port files are read")
    opt, rows, comments = _collect(text, n_ports, name)
    data = np.asarray(rows, dtype=float)
    cols = _to_complex(data[:, 1::2], data[:, 2::2], opt["format"])
    s = cols.reshape(-1, n_ports, n_ports)
    if n_ports == 2:
        s = s.transpose(0, 2, 1)                       # S11 S21 S12 S22 in the file
    if data[0, 0] < 0:
        raise _refuse(name, f"negative frequency {data[0, 0]:g}")
    return {"freq_hz": data[:, 0] * _UNITS[opt["unit"]], "s": s, "z0_ohm": opt["z0_ohm"],
            "n_ports": n_ports, "format": opt["format"], "freq_unit": opt["unit"],
            "comments": comments}


def read_touchstone(path: Path | str) -> dict:
    """:func:`parse_touchstone` of a file, the port count from its ``.sNp``
    extension. Raises :class:`TouchstoneError`, or ``OSError`` for a file that
    cannot be opened."""
    p = Path(path)
    m = re.fullmatch(r"\.s(\d+)p", p.suffix.lower())
    if m is None:
        what = ("a .ts file is Touchstone 2; export it as .s1p / .s2p"
                if p.suffix.lower() == ".ts" else
                f"extension {p.suffix!r} is not .s1p or .s2p")
        raise _refuse(p.name, what)
    return parse_touchstone(p.read_text(encoding="utf-8-sig", errors="replace"),
                            int(m.group(1)), name=p.name)


def _pair(z: complex, fmt: str) -> str:
    if fmt == "RI":
        return f"{z.real:.9e} {z.imag:.9e}"
    deg = math.degrees(math.atan2(z.imag, z.real))
    mag = abs(z)
    first = mag if fmt == "MA" else 20.0 * math.log10(max(mag, _DB_FLOOR))
    return f"{first:.9e} {deg:.9f}"


def format_touchstone(freq_hz, s, *, z0_ohm: float = 50.0, fmt: str = "RI",
                      unit: str = "HZ", comments: tuple | list = ()) -> str:
    """The Touchstone 1.1 text of ``s`` — ``(n,)`` or ``(n, 1, 1)`` for one
    port, ``(n, 2, 2)`` for two."""
    f = np.asarray(freq_hz, dtype=float)
    sm = np.asarray(s, dtype=complex)
    if sm.ndim == 1:
        sm = sm.reshape(-1, 1, 1)
    fmt, unit = fmt.upper(), unit.upper()
    problem = None
    if fmt not in _FORMATS or unit not in _UNITS:
        problem = f"format {fmt!r} / unit {unit!r}; use {_FORMATS} and {tuple(_UNITS)}"
    elif sm.ndim != 3 or sm.shape[1] != sm.shape[2] or sm.shape[1] > _MAX_PORTS:
        problem = f"S has shape {sm.shape}; expected (n,), (n, 1, 1) or (n, 2, 2)"
    elif f.ndim != 1 or f.size != sm.shape[0] or not f.size:
        problem = f"{f.size} frequencies for {sm.shape[0]} S-matrices"
    elif not (np.isfinite(f).all() and np.isfinite(sm).all()):
        problem = "a frequency or S-parameter is NaN or infinite"
    elif (np.diff(f) <= 0).any() or f[0] < 0:
        problem = "frequencies must ascend from zero or above"
    elif not (z0_ohm > 0 and math.isfinite(z0_ohm)):
        problem = f"reference resistance {z0_ohm!r} is not positive"
    if problem:
        raise _refuse("format_touchstone", problem)
    lines = [f"! {part}" for c in comments for part in str(c).splitlines()]
    lines.append(f"# {unit} S {fmt} R {z0_ohm:.12g}")
    order = [(0, 0)] if sm.shape[1] == 1 else [(0, 0), (1, 0), (0, 1), (1, 1)]
    lines += [f"{fk / _UNITS[unit]:.12g} " + " ".join(_pair(sk[i, j], fmt) for i, j in order)
              for fk, sk in zip(f, sm, strict=True)]
    return "\n".join(lines) + "\n"


def write_touchstone(path: Path | str, freq_hz, s, **options) -> Path:
    """:func:`format_touchstone` into ``path``, whose extension must be the
    port count's (``.s1p`` / ``.s2p``): a reader takes the count from it."""
    p = Path(path)
    text = format_touchstone(freq_hz, s, **options)
    n = 1 if np.asarray(s).ndim == 1 else np.asarray(s).shape[1]
    if p.suffix.lower() != f".s{n}p":
        raise _refuse(p.name, f"{n}-port data needs a .s{n}p extension")
    p.write_text(text, encoding="ascii", errors="replace")
    return p


def s_to_z(s11, z0_ohm: float) -> np.ndarray:
    """A one-port's impedance from its reflection against a real ``z0_ohm``."""
    s = np.asarray(s11, dtype=complex)
    if (s == 1.0).any():
        raise _refuse("s_to_z", "S11 = 1 exactly is an open circuit; it has no impedance")
    return z0_ohm * (1.0 + s) / (1.0 - s)


def z_to_s(z, z0_ohm: float) -> np.ndarray:
    """A one-port's reflection against a real ``z0_ohm``."""
    z = np.asarray(z, dtype=complex)
    return (z - z0_ohm) / (z + z0_ohm)
