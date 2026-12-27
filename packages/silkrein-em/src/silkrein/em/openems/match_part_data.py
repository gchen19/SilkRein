"""One named part in a matching slot: its impedance, and what that rests on.

:mod:`.match_tuner` searches values with one typical model. A part somebody can
order, or has in a drawer, is more than its value, so a :class:`~.match_tuner.Part`
may carry a :class:`PartData` with the part's own impedance curve. Its ``basis``
says how far to trust the curve:

``measured``
    the maker's two-port ``.s2p`` of that part (:func:`measured`);
``datasheet``
    its listed Q, self-resonance and DC resistance (:func:`from_figures`);
``typical``
    what its family usually does: the Coilcraft 0402HP circuit for a wire-wound
    inductor, :data:`LQG15HS` for a multilayer one, GJM15 for a capacitor.

At 1-3 nH, makers' files of the same nominal value differ by ±20 %
(``design/openems_real_part_match_2026-12-08.md``): each maker de-embeds to its
own plane. No basis takes that away; a measurement of the board does.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from silkrein.analysis.authoring.touchstone import read_touchstone

from .ifa_real_part import part_z

__all__ = ["BASES", "PartData", "from_figures", "measured", "multilayer_z", "srf_of", "typical"]

BASES = ("measured", "datasheet", "typical")

#: Murata LQG15HS as L ∥ C with R(f) = L·(a·√f + b·f²), f in GHz, L in nH: nominal nH →
#: (a, b, SRF GHz). Fitted to L, Q and SRF of its S2P files at 0.9, 1.94 and 5.5 GHz as the
#: study above tabulates them; Q comes back within 22 %.
LQG15HS = {
    1.0: (0.1526, 0.00695, 12.28), 1.8: (0.2103, 0.00354, 7.46), 3.0: (0.1561, 0.01149, 8.39),
    6.2: (0.1864, 0.00604, 5.23), 22.0: (0.1897, 0.02463, 2.50),
}
#: Self-capacitance taken for an inductor whose listing gives no self-resonance: the
#: middle of the 0402HP rows.
_TYPICAL_C_PF = 0.045
#: How far a two-port may be from S11 + S21 = 1 (series) or S21 − S11 = 1 (shunt).
_FIXTURE_TOL = 0.15
#: A file whose own value is this far off the stated one is taken for another part's.
_VALUE_FACTOR = 1.5
#: (f / self-resonance)² at a file's end from which the resonance beyond it is estimated.
_SEEN_BENDING = 0.05


@dataclass(frozen=True, eq=False)
class PartData:
    """``curve(f_hz, value_si)`` is the impedance in ohm: of the part itself at its
    nominal value, of its neighbours in tolerance around it."""
    kind: str
    value_si: float
    basis: str
    note: str
    curve: Callable[[np.ndarray, float], np.ndarray]
    srf_hz: float | None = None
    mpn: str | None = None
    tolerance: tuple[float, float] | None = None    # (percent, F or H), the larger counts
    row: dict | None = None                         # the supplier's listing
    f_range_hz: tuple[float, float] | None = None   # of a measured file


def _omega(f) -> np.ndarray:
    return 2.0 * np.pi * np.asarray(f, dtype=float)


def _ideal(kind: str, f, value_si: float) -> np.ndarray:
    w = _omega(f)
    return 1j * w * value_si if kind == "L" else 1.0 / (1j * w * value_si)


def multilayer_z(f, value_si: float, row_si: float | None = None) -> np.ndarray:
    """A multilayer 0402 inductor (:data:`LQG15HS`), the nearest row's loss and
    self-capacitance at this inductance. ``row_si`` as in :func:`.ifa_real_part.part_z`."""
    l_nh = value_si * 1e9
    row = min(LQG15HS, key=lambda k: abs(math.log(k / ((row_si or value_si) * 1e9))))
    a, b, srf = LQG15HS[row]
    c = 1.0 / ((2.0 * np.pi * srf * 1e9) ** 2 * row * 1e-9)
    g = np.asarray(f, dtype=float) / 1e9
    z = l_nh * (a * np.sqrt(g) + b * g * g) + 1j * _omega(f) * value_si
    return z / (1.0 + 1j * _omega(f) * c * z)


def srf_of(curve: Callable, value_si: float, *, f_lo: float = 1e6,
           f_hi: float = 40e9) -> float | None:
    """Where the reactance changes sign, or ``None`` when it does not in the range."""
    f = np.linspace(f_lo, f_hi, 4000)
    flip = np.where(np.diff(np.sign(curve(f, value_si).imag)) != 0)[0]
    return float(f[flip[0]]) if flip.size else None


def typical(kind: str, value_si: float, family: str | None = None, **about) -> PartData:
    """The usual behaviour of the part's family; wire-wound when none is named. The
    circuit is the nominal value's all through the part's tolerance."""
    if kind == "L" and family == "multilayer":
        def curve(f, v):
            return multilayer_z(f, v, value_si)
        what = "a multilayer 0402 inductor (Murata LQG15HS)"
    else:
        def curve(f, v):
            return part_z({"kind": kind, "value_si": v, "row_si": value_si}, f)
        what = ("a wire-wound 0402 inductor (Coilcraft 0402HP)" if kind == "L"
                else "a high-Q 0402 C0G capacitor (Murata GJM15)")
    return PartData(kind, value_si, "typical", f"modelled as {what}", curve,
                    srf_of(curve, value_si), **about)


def from_figures(value_si: float, *, q: float, q_hz: float, srf_hz: float | None = None,
                 dcr_ohm: float | None = None, **about) -> PartData:
    """An inductor from its listing: ``L ∥ C`` with C from the self-resonance, and
    a resistance that gives the stated Q at ``q_hz`` and rises as √f over the DC one.
    Listings state the lowest Q and self-resonance a maker guarantees, so most parts
    do better than this."""
    c = (1.0 / ((2.0 * math.pi * srf_hz) ** 2 * value_si) if srf_hz else _TYPICAL_C_PF * 1e-12)
    w_q = 2.0 * math.pi * q_hz
    under = 1.0 - w_q * w_q * value_si * c          # what C takes off the Q seen from outside
    if under <= 0:
        msg = f"a Q stated at {q_hz / 1e6:g} MHz is at or over the part's self-resonance"
        raise ValueError(msg)
    r_q = w_q * value_si * under / q
    r_dc = min(dcr_ohm or 0.0, r_q)

    def curve(f, v):
        root = np.sqrt(np.asarray(f, dtype=float) / q_hz)
        z = r_dc + (r_q - r_dc) * root + 1j * _omega(f) * v
        return z / (1.0 + 1j * _omega(f) * c * z)

    figures = [f"Q {q:g} at {q_hz / 1e6:g} MHz",
               f"self-resonance {srf_hz / 1e9:g} GHz" if srf_hz
               else "self-resonance not listed: a typical one taken",
               *([f"{dcr_ohm:g} ohm DC"] if dcr_ohm else [])]
    note = f"from the figures listed for it: {', '.join(figures)}"
    return PartData("L", value_si, "datasheet", note, curve, srf_of(curve, value_si), **about)


# ---------------------------------------------------------------------------
# a maker's file
# ---------------------------------------------------------------------------

def _two_terminal(s: np.ndarray, z0: float, name: str) -> tuple[np.ndarray, str]:
    """``(Z, "series" | "shunt")`` of a part measured as a two-port. A part between
    the ports has S11 + S21 = 1, one from the line to ground S21 − S11 = 1. Where the
    part hardly shows (S11 near 0) both hold, so that is read where it does. The part is
    then the two-port's ABCD ``B`` (series) or ``1 / C`` (to ground)."""
    s11, s21, s22 = s[:, 0, 0], s[:, 1, 0], s[:, 1, 1]
    refl = (s11 + s22) / 2.0
    seen = np.abs(refl) >= min(0.1, float(np.abs(refl).max()))
    off = {"series": float(np.median(np.abs(refl + s21 - 1.0)[seen])),
           "shunt": float(np.median(np.abs(s21 - refl - 1.0)[seen]))}
    how = min(off, key=off.get)
    if off[how] > _FIXTURE_TOL or max(off.values()) < 2.0 * off[how]:
        msg = (f"{name} is not one two-terminal part measured in series or to ground "
               "(S11 and S21 fit neither)")
        raise ValueError(msg)
    b = z0 * ((1.0 + s11) * (1.0 + s22) - s21 * s[:, 0, 1]) / (2.0 * s21)
    c = ((1.0 - s11) * (1.0 - s22) - s21 * s[:, 0, 1]) / (2.0 * s21 * z0)
    return (b if how == "series" else 1.0 / c), how


def measured(path: Path | str, *, kind: str | None = None, value_si: float | None = None,
             need_hz: tuple[float, float], **about) -> PartData:
    """A part from its maker's ``.s2p``. The kind and value are read off the low end
    of the file and checked against what the caller says. ``need_hz`` is the range the
    match is graded over: a file that does not reach across it is refused, since
    nothing is known outside it."""
    p = Path(path)
    ts = read_touchstone(p)
    if ts["n_ports"] != 2:
        msg = f"{p.name}: a part is read from a two-port .s2p"
        raise ValueError(msg)
    use = ts["freq_hz"] > 0
    f, s = ts["freq_hz"][use], ts["s"][use]
    if f.size < 3:
        msg = f"{p.name} has {f.size} usable frequencies"
        raise ValueError(msg)
    if f[0] > need_hz[0] or f[-1] < need_hz[1]:
        msg = (f"{p.name} covers {f[0] / 1e6:g}-{f[-1] / 1e6:g} MHz and not the "
               f"{need_hz[0] / 1e6:g}-{need_hz[1] / 1e6:g} MHz of the bands")
        raise ValueError(msg)
    if (s[:, 1, 0] == 0).any():
        msg = f"{p.name}: S21 is zero at some frequency"
        raise ValueError(msg)
    z, how = _two_terminal(s, ts["z0_ohm"], p.name)
    # The band and the samples around it: a band can be narrower than the file's step.
    inside = slice(max(int(np.searchsorted(f, need_hz[0], "right")) - 1, 0),
                   int(np.searchsorted(f, need_hz[1], "left")) + 1)
    if (z.real[inside] < -0.05 * np.abs(z[inside])).any():
        msg = f"{p.name}: the part's resistance reads negative in the band: a bad de-embedding"
        raise ValueError(msg)
    lossless = ("; its resistance reads slightly negative in the band and is taken as zero "
                "there") if (z.real[inside] < 0).any() else ""
    flip = np.where(np.diff(np.sign(z.imag)) != 0)[0]
    f_r = float(f[flip[0]]) if flip.size else None
    read_kind, read_value = _low_end(f, z, f_r, p.name)
    srf = f_r or _beyond(read_kind, read_value, f[-1], z.imag[-1])
    if kind is not None and kind != read_kind:
        msg = f"{p.name} measures {'a capacitor' if read_kind == 'C' else 'an inductor'}"
        raise ValueError(msg)
    if value_si and not 1 / _VALUE_FACTOR < read_value / value_si < _VALUE_FACTOR:
        unit, scale = ("pF", 1e12) if read_kind == "C" else ("nH", 1e9)
        msg = (f"{p.name} reads {read_value * scale:.3g} {unit} at its low end, not "
               f"{value_si * scale:.3g} {unit}: is it another part's file?")
        raise ValueError(msg)
    nominal = value_si or read_value

    def curve(fq, v):
        fq = np.asarray(fq, dtype=float)
        at = np.maximum(np.interp(fq, f, z.real), 0.0) + 1j * np.interp(fq, f, z.imag)
        if v == nominal:
            return at
        off = _ideal(read_kind, fq, v) - _ideal(read_kind, fq, nominal)
        if read_kind == "C" or srf is None:
            return at + off
        # The self-capacitance sits across the inductor that changed, not across the change.
        jwc = 1j * _omega(fq) / ((2.0 * np.pi * srf) ** 2 * read_value)
        return 1.0 / (1.0 / (1.0 / (1.0 / at - jwc) + off) + jwc)

    return PartData(read_kind, nominal, "measured",
                    f"{p.name}, measured {'in series' if how == 'series' else 'to ground'}"
                    f"{lossless}", curve,
                    srf,
                    f_range_hz=(float(f[0]), float(f[-1])), **about)


def _low_end(f: np.ndarray, z: np.ndarray, f_r: float | None, name: str) -> tuple[str, float]:
    """``(kind, value)`` from the lowest tenth of the file, under half the
    self-resonance ``f_r`` and with what that resonance adds taken out."""
    n = max(3, f.size // 10)
    if f_r:
        n = max(3, min(n, int(np.searchsorted(f, f_r / 2.0))))
    w, x = _omega(f[:n]), z.imag[:n]
    under = 1.0 - (f[:n] / f_r) ** 2 if f_r else 1.0
    if (x > 0).all() and np.all(under > 0):
        return "L", float(np.median(x / w * under))
    if (x < 0).all() and np.all(under > 0):
        return "C", float(np.median(-under / (w * x)))
    msg = f"{name}: the low end is neither inductive nor capacitive throughout"
    raise ValueError(msg)


def _beyond(kind: str, value_si: float, f_end: float, x_end: float) -> float | None:
    """The self-resonance of a file that ends before it, from how far the last
    reactance has left the ideal part's; ``None`` when it has hardly moved."""
    w = 2.0 * math.pi * f_end
    u = 1.0 - w * value_si / x_end if kind == "L" else 1.0 + w * value_si * x_end
    return float(f_end / math.sqrt(u)) if u > _SEEN_BENDING else None
