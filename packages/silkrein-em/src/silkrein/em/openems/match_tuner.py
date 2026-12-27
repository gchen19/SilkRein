"""Which parts go in the matching slots of an antenna whose ``Z(f)`` is known.

A u.FL antenna, a chip or a printed one arrives with a measured or solved
impedance, and the board has a pi (or T, or L) of 0402 slots between it and the
radio. :mod:`.ifa_lumped_match` answers one L section at one frequency with
ideal parts; this module searches the whole footprint, over one or more bands,
with real parts.

**What is ranked.** The power that reaches the antenna, worst point of the
worst band: mismatch and the parts' own dissipation together. |S11| alone
rewards a lossy network, which reads as a good match while it heats. For a
source ``z0`` and a load ``Z_ant`` carrying 1 A, walking (V, I) from the
antenna to the source gives ``P_antenna / P_available =
4·z0·Re(Z_ant) / |V + z0·I|²``. What the antenna radiates of that power is
its efficiency, which no impedance shows.

**How.** That denominator is linear in the last slot's impedance (or
admittance), so every combination of catalog values in three slots, 10⁵ to 10⁶
of them, is evaluated and not sampled: on every ``_COARSE_STEP``-th grid frequency first,
which can only read a network better than it is, then the leaders of each
arrangement on the full grid until no unread one can still win.

**Parts.** :mod:`.ifa_real_part`'s 0402 models, a pad capacitance for every pad
the footprint has (a DNP slot still has pads) and a via in series with each
shunt part. A slot that is not needed takes a 0R (series) or nothing (shunt),
so one pi footprint also stands for an L, a single part, or no match at all.
"""
from __future__ import annotations

import itertools
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from silkrein.analysis.authoring.filter_synth_values import e_series_values
from silkrein.core.analysis.line_models import microstrip_eps_eff_hj, microstrip_z0_hj

from .ifa_real_part import PAD_SIDE_MM, SRF_MARGIN, part_srf_hz, part_z
from .match_part_data import PartData

__all__ = [
    "DNP",
    "JUMPER",
    "LAYOUTS",
    "Part",
    "Rig",
    "antenna_q",
    "band_grid",
    "bode_fano_s11_db",
    "catalog_parts",
    "clear_of_resonance",
    "evaluate",
    "low_srf",
    "make_part",
    "pad_capacitance_pf",
    "parse_part",
    "read_value",
    "remove_network",
    "search",
    "slot_role",
    "tolerance_run",
]

#: Slot names of each footprint, source (radio) → antenna. ``l`` is two of them:
#: which side the shunt sits on is part of the answer.
LAYOUTS = {
    "pi": (("shunt_source", "series", "shunt_antenna"),),
    "t": (("series_source", "shunt", "series_antenna"),),
    "l": (("series", "shunt_antenna"), ("shunt_source", "series")),
}
#: A 0402 jumper: the body inductance of the 0402 capacitor model, 30 mΩ.
JUMPER_L_NH = 0.32
JUMPER_R_OHM = 0.03
_PAD_COPPER_MM = 0.035
_GRID_N = 41            # points per band; every _COARSE_STEP-th one is the search's first pass
_COARSE_STEP = 5
_TOL_STEPS = 21


class Part(NamedTuple):
    """What a slot holds: ``kind`` L / C / 0R / DNP. With ``data`` it is one named
    part with its own curve, and the rig's model says nothing about it."""
    kind: str
    value_si: float
    label: str
    data: PartData | None = None

    @property
    def counts(self) -> bool:
        """A tuned part, as against a jumper or an empty slot."""
        return self.kind in ("L", "C")


DNP = Part("DNP", 0.0, "DNP")
JUMPER = Part("0R", 0.0, "0R")


@dataclass(frozen=True)
class Rig:
    """What the parts sit in: the model, the footprint's parasitics, z0."""
    model: str = "typical_0402"
    pad_pf: float = 0.0
    via_nh: float = 0.0
    z0_ohm: float = 50.0
    inductor_q: float | None = None


def slot_role(slot: str) -> str:
    return slot.split("_", maxsplit=1)[0]


def pad_capacitance_pf(h_mm: float, eps_r: float) -> float:
    """One 0.6 mm square 0402 pad over its plane, as that length of microstrip.

    0.04 pF on 1.0 mm FR4, as :func:`~.ifa_real_part.parasitics_for_stack` has
    it. That one scales the parallel plate by a fringe factor fitted on 1.0 mm,
    which reads 2.3 times this on the 0.1 mm prepreg of a 4-layer board."""
    line = (PAD_SIDE_MM, h_mm, _PAD_COPPER_MM, eps_r)
    per_m = math.sqrt(microstrip_eps_eff_hj(*line)) / (299792458.0 * microstrip_z0_hj(*line))
    return round(per_m * PAD_SIDE_MM * 1e-3 * 1e12, 4)


# ---------------------------------------------------------------------------
# values
# ---------------------------------------------------------------------------

#: What the text of a Value says (#636). One value with nothing but separators beside it
#: is looked for first, then what the rest of the text makes of it:
#:
#: =============================================  =====================================
#: ``3nH``, ``3,0 nH``, ``3n0``, ``3nH Q=30``,     the value: the rest holds no second
#: ``0402 3nH 5%``, ``3nH LQG15HS3N0S02D``        one, digits in a part number are none
#: ``0R``, ``0 ohm 0402``, ``0R jumper``          a jumper, by the same rule
#: ``DNP``, ``NC``, ``3nH NC``, ``10k (DNS)``     not fitted
#: ``LQW15AN3N0B00D``, ``744 784 030``            a part number: no value is read off it
#: blank, ``TBD``, ``IND``, ``10R``, ``8.2``,     refused: it names no part, or a value that
#: ``3nH/8.2nH``, ``3nH or DNP``, ``8.2nHJ``      is not cleanly one L or C
#: =============================================  =====================================
_NUM = r"(?:\d+(?:\.\d+|,\d{1,2})?|\.\d+)"       # '1,000' could be either: it is refused
_END = r"(?=$|[\s/,;:()\[\]_|@±+-])"
#: After a dash only with its unit: '0402-8.2nH' is a value, 'HK1005-3N3' a part number.
_VALUE = re.compile(
    rf"(?:(?<![^\s/,;:()\[\]_|@=])(?<!\d,)|(?<=[A-Z0-9]-)(?={_NUM}\s*[PNU][FH]))"
    rf"(?P<whole>{_NUM}(?:E[+-]?\d+)?)\s*(?P<prefix>[PNU])(?P<frac>\d{{0,3}})\s*"
    rf"(?P<unit>[FH]?){_END}", re.IGNORECASE)
_ZERO = re.compile(rf"0+(?:[.,]0+)?(?![.,]?\d)[\s-]*(?:R0*|OHMS?|Ω)?{_END}", re.IGNORECASE)
_TOLERANCE = re.compile(r"(?:±|\+/?-)\s*[\d.,]+\s*[PNU]?[FH]?", re.IGNORECASE)
#: Any other number with a unit of a part: '8.2nHJ', '8n2', '12n', '10R'; not the '10NH' or
#: '3N0' inside a part number (LQG15HS10NH02D, 0402CS-3N0XJLW), nor the size '1005M'.
_ANY_VALUE = (r"(?<![A-Z0-9.])(?<!\d,)(?:[LC]?\.?\d[\d.,]*[\s-]*(?:[PNU][FH]|NANO|PICO|MICRO)|"
              r"(?<![A-Z0-9]-)[LC]?\d{1,3}[PNU]\d{0,3}[A-Z]?(?![A-Z0-9])|"
              r"(?!\d{4}M(?![A-Z0-9]))\d+\s*(?:[RKM]|OHMS?|Ω|M?[FH])(?![A-Z0-9]))")
#: … or a number that shares the value's unit: '3.0/8.2nH', '3nH/8.2'; '/0402' is a size.
_BARE = r"(?:\d{1,2}|\d*\.\d+)"
_SECOND = re.compile(rf"{_ANY_VALUE}|^{_BARE}\s*[/-]\s*$|^\s*/\s*{_BARE}\s*$", re.IGNORECASE)
#: No part number: no digit in it, a short or a decimal number, or a value.
_NO_PART = re.compile(rf"^\D*$|^\d{{1,3}}$|\d[.,]\d|{_ANY_VALUE}", re.IGNORECASE)
_NOT_FITTED = re.compile(
    r"(?<![A-Z0-9])(?:DN[FILMPS]|D\.N\.P\.?|N[./]?C\.?|N[FMPS]|OPEN|EMPTY|NONE|REMOVED|"
    r"(?:DO[ _-]?NOT|NOT?|UN)[ _-]?(?:ASSEMBLED?|FIT(?:TED)?|INSTALL(?:ED)?|LOAD(?:ED)?|"
    r"MOUNT(?:ED)?|PLACED?|POP(?:ULATED?)?|STUFF(?:ED)?|USED?))(?![A-Z0-9])", re.IGNORECASE)
_UNDECIDED = re.compile(r"\?|(?<![A-Z0-9])(?:TB[ACD]|N/?A|XX+|TUNE|SELECT|VAL(?:UE)?|OR|WAS|"
                        r"NOT DN[FILMPS])(?![A-Z0-9])", re.IGNORECASE)
_SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6}


def make_part(kind: str, value_si: float) -> Part:
    scale, unit = (1e12, "pF") if kind == "C" else (1e9, "nH")
    shown = np.format_float_positional(float(f"{value_si * scale:.4g}"), trim="-")
    return Part(kind, value_si, f"{shown}{unit}")


def read_value(text: object, *, hint: str | None = None) -> Part | None:
    """What a footprint's Value says, by the table above: a :class:`Part`, or
    ``None`` for a part number. ``hint`` (``L`` / ``C``, a reference designator's
    letter) settles a value written without F or H. ``ValueError`` for the rest."""
    raw = unicodedata.normalize("NFKC", str(text)).replace("μ", "u").strip()
    found = _VALUE.search(raw) or _ZERO.match(raw)        # before the words: '3 NF' is 3 nF
    rest = f"{raw[:found.start()]} {raw[found.end():]}" if found else raw
    rest = _TOLERANCE.sub(" ", rest)
    if not _UNDECIDED.search(rest):
        if _NOT_FITTED.search(rest):
            return DNP
        if found and not _SECOND.search(rest):
            return _value_part(found, text, hint) if found.re is _VALUE else JUMPER
        if not found and not _NO_PART.search(raw):
            return None
    msg = (f"cannot read part value {str(text)!r}; write one value, e.g. '2.7nH' or '1.2pF', "
           "'0R' or 'DNP'")
    raise ValueError(msg)


def parse_part(text: object, *, hint: str | None = None) -> Part:
    """``"2.7nH"``, ``"2n7"``, ``"1.2 pF C0G"``, ``"0R"``, ``"DNP"`` → a
    :class:`Part`: :func:`read_value` for a value somebody passes, where a part
    number, or a value that is said not to be fitted, is refused as well."""
    part = read_value(text, hint=hint)
    if part is None:
        msg = (f"cannot read part value {str(text)!r}; write e.g. '2.7nH', '1.2pF', "
               "'0R' or 'DNP'")
        raise ValueError(msg)
    if part is DNP and re.search(r"\d", str(text)):
        msg = (f"part value {str(text)!r} names a value and says it is not fitted: write one, "
               "'DNP' or the value")
        raise ValueError(msg)
    return part


def _value_part(m: re.Match, text: object, hint: str | None) -> Part:
    prefix, whole, frac = m["prefix"].lower(), m["whole"].replace(",", "."), m["frac"]
    if frac and not whole.isdigit():
        msg = f"cannot read part value {str(text)!r}: it has two decimal points"
        raise ValueError(msg)
    kind = {"F": "C", "H": "L"}.get(m["unit"].upper()) or ("C" if prefix == "p" else hint)
    if kind not in ("L", "C"):
        msg = f"part value {str(text)!r} has no unit: is it F or H?"
        raise ValueError(msg)
    value = float(f"{whole}.{frac}" if frac else whole)
    if not value > 0:
        msg = f"part value {str(text)!r} is zero; use '0R' for a jumper or 'DNP' for none"
        raise ValueError(msg)
    return make_part(kind, float(f"{value * _SCALE[prefix]:.6g}"))


def _stock_values() -> tuple[list[float], list[float]]:
    """pF and nH of a stock 0402 range: 0.1 pF steps under 1 pF, E24 above."""
    decades = [m * d for d in (1.0, 10.0) for m in e_series_values("E24")] + [100.0]
    return ([round(0.1 * k, 1) for k in range(2, 10)] + decades,
            [*decades, 110.0, 120.0])


def low_srf(parts: list | tuple, f_hz: float, rig: Rig) -> list:
    """The parts whose self-resonance is under ``f_hz``."""
    srf = [None if not p.counts else p.data.srf_hz if p.data
           else part_srf_hz(p._asdict(), rig.model) for p in parts]
    return [p for p, f in zip(parts, srf, strict=True) if f is not None and f < f_hz]


def clear_of_resonance(parts: list, f_tops_hz, rig: Rig) -> list:
    """The parts whose self-resonance clears ``SRF_MARGIN`` × the top of the lowest
    band and, bare, the top of the highest."""
    tops = np.atleast_1d(f_tops_hz)
    out = {id(p) for p in low_srf(parts, max(SRF_MARGIN * tops.min(), tops.max()), rig)}
    return [p for p in parts if id(p) not in out]


def catalog_parts(f_tops_hz: float | list, rig: Rig,
                  kit: dict | None = None) -> tuple[list, list]:
    """``(parts, warnings)``: the stock range whose self-resonance clears
    ``SRF_MARGIN`` × the top of the band (of the lowest band and, bare, the
    top of the highest, when there are several: a part sized for 900 MHz never
    has that margin at 5.8 GHz), or every value of ``kit``
    (``{"C_pf": [...], "L_nh": [...]}``) with the low-SRF ones named."""
    tops = np.atleast_1d(f_tops_hz)
    c_pf, l_nh = ((kit.get("C_pf") or [], kit.get("L_nh") or []) if kit is not None
                  else _stock_values())
    parts = [make_part("C", float(f"{v:.6g}") * 1e-12) for v in sorted(set(c_pf))]
    parts += [make_part("L", float(f"{v:.6g}") * 1e-9) for v in sorted(set(l_nh))]
    if kit is None:
        return clear_of_resonance(parts, tops, rig), []
    low = low_srf(parts, SRF_MARGIN * tops.max(), rig)
    more = f" and {len(low) - 8} more" if len(low) > 8 else ""
    note = (f"kit parts with a self-resonance under {SRF_MARGIN:g} x the top frequency, "
            f"where the value printed on the reel no longer describes them: "
            f"{', '.join(p.label for p in low[:8])}{more}")
    return parts, [note] if low else []


# ---------------------------------------------------------------------------
# one network
# ---------------------------------------------------------------------------

def _omega(f) -> np.ndarray:
    return 2.0 * np.pi * np.asarray(f, dtype=float)


def _impedance(p: Part, f, rig: Rig) -> np.ndarray:
    w = _omega(f)
    if p.kind == "0R":
        ideal = rig.model == "ideal"
        return (np.zeros_like(w, dtype=complex) if ideal
                else JUMPER_R_OHM + 1j * w * JUMPER_L_NH * 1e-9)
    if p.data is not None:
        return p.data.curve(f, p.value_si)
    z = part_z(p._asdict(), f, rig.model)
    if p.kind == "L" and rig.inductor_q:
        z = np.abs(z.imag) / rig.inductor_q + 1j * z.imag
    return z


def _immittance(slot: str, p: Part, f, rig: Rig) -> np.ndarray:
    """A series slot's impedance, a shunt slot's admittance (via included)."""
    if slot_role(slot) == "series":
        return _impedance(p, f, rig)
    if p.kind == "DNP":
        return np.zeros_like(_omega(f), dtype=complex)
    return 1.0 / (_impedance(p, f, rig) + 1j * _omega(f) * rig.via_nh * 1e-9)


def _pad_admittance(slots: tuple, f, rig: Rig) -> list[np.ndarray]:
    """The pads' admittance at each node, antenna side first: a series slot
    puts one pad on each of its two nodes, a shunt slot one on its own."""
    counts = [0]
    for slot in reversed(slots):
        counts[-1] += 1
        if slot_role(slot) == "series":
            counts.append(1)
    return [1j * _omega(f) * rig.pad_pf * 1e-12 * n for n in counts]


def _walk(slots: tuple, immittances: list, f, z_ant, rig: Rig) -> tuple:
    """(V, I) at the source for 1 A in the antenna. ``immittances`` follow
    ``slots`` and may carry leading axes, which broadcast."""
    pads = _pad_admittance(slots, f, rig)
    v = np.asarray(z_ant, dtype=complex)
    i = np.ones_like(v)
    node = 0
    for slot, imm in zip(reversed(slots), reversed(immittances), strict=True):
        if slot_role(slot) == "shunt":
            i = i + v * imm
        else:
            i = i + v * pads[node]
            v = v + i * imm
            node += 1
    return v, i + v * pads[node]


def _figures(v, i, z_ant, z0: float) -> dict:
    """Delivered power, |S11| and network loss (dB) from the source's (V, I)."""
    fwd = v + z0 * i
    r = np.real(z_ant)
    return {
        "delivered_db": 10.0 * np.log10(4.0 * z0 * r / np.abs(fwd) ** 2),
        "s11_db": 20.0 * np.log10(np.maximum(np.abs((v - z0 * i) / fwd), 1e-6)),
        "loss_db": 10.0 * np.log10(np.maximum(np.real(v * np.conj(i)) / r, 1.0)),
    }


def evaluate(f, z_ant, slots: tuple, parts: tuple | list, rig: Rig) -> dict:
    """One populated footprint over ``f``: ``z_in_ohm`` and, per frequency,
    ``delivered_db`` (power into the antenna over the source's available),
    ``s11_db`` and ``loss_db`` (dissipated in the parts). ``slots=()`` is the
    antenna straight on the source."""
    v, i = _walk(slots, [_immittance(s, p, f, rig) for s, p in zip(slots, parts, strict=True)],
                 f, z_ant, rig)
    return {"z_in_ohm": v / i, **_figures(v, i, z_ant, rig.z0_ohm)}


def remove_network(f, z_measured, slots: tuple, parts: tuple | list, rig: Rig) -> np.ndarray:
    """The antenna's impedance behind a network of known parts: the exact
    inverse of :func:`evaluate`'s ``z_in_ohm``, pads and vias included."""
    pads = _pad_admittance(slots, f, rig)
    node = len(pads) - 1
    z = 1.0 / (1.0 / np.asarray(z_measured, dtype=complex) - pads[node])
    for slot, p in zip(slots, parts, strict=True):
        imm = _immittance(slot, p, f, rig)
        if slot_role(slot) == "shunt":
            z = 1.0 / (1.0 / z - imm)
        else:
            node -= 1
            z = 1.0 / (1.0 / (z - imm) - pads[node])
    return z


# ---------------------------------------------------------------------------
# the search
# ---------------------------------------------------------------------------

def band_grid(bands: list) -> np.ndarray:
    """The search frequencies, ``_GRID_N`` across each band."""
    return np.concatenate([np.linspace(lo, hi, _GRID_N) for lo, hi in bands])


def _coarse_index(n: int) -> np.ndarray:
    """Every ``_COARSE_STEP``-th point of each band: both edges are in it."""
    if n % _GRID_N:
        return np.arange(n)
    return np.asarray([k for k in range(n) if (k % _GRID_N) % _COARSE_STEP == 0])


def _states(slot: str, parts: list) -> list:
    return [(JUMPER if slot_role(slot) == "series" else DNP), *parts]


def _worst_everywhere(slots: tuple, options: list, f, z_ant, rig: Rig) -> np.ndarray:
    """Worst delivered power ratio of every combination, shaped like the
    options of ``slots``. The source slot is the loop: the rest broadcasts."""
    n_inner = len(options) - 1
    tables = []
    for k, (slot, opts) in enumerate(zip(slots, options, strict=True)):
        table = np.stack([_immittance(slot, p, f, rig) for p in opts])
        shape = [1] * n_inner + [table.shape[1]]
        if k:
            shape[k - 1] = table.shape[0]
            table = table.reshape(shape)
        tables.append(table)
    z0, r4 = rig.z0_ohm, 4.0 * rig.z0_ohm * np.real(z_ant)
    v, i = _walk(slots[1:], tables[1:], f, z_ant, rig)
    # The source slot's pads: one on the node that walk ended at and, past a
    # series slot, one more on the source's own node.
    one_pad = 1j * _omega(f) * rig.pad_pf * 1e-12
    i = i + v * one_pad
    if slot_role(slots[0]) == "shunt":
        base, slope = v + z0 * i, z0 * v
    else:
        base, slope = v * (1.0 + z0 * one_pad) + z0 * i, i * (1.0 + z0 * one_pad)
    out = np.empty([len(o) for o in options], dtype=np.float32)
    for k, imm in enumerate(tables[0]):
        d = base + slope * imm
        out[k] = np.min(r4 / (d.real ** 2 + d.imag ** 2), axis=-1)
    return out


def _leaders(coarse: np.ndarray, block: tuple, slots, options, f, z_ant, rig) -> list:
    """The best networks of one arrangement (``block`` = an index slice per
    slot) on the full grid, read in coarse order until the next unread one's
    coarse figure, an upper bound, is under the best full one."""
    sub = coarse[block].ravel()
    order = np.argsort(sub)[::-1]
    shape = coarse[block].shape
    offsets = [b.start for b in block]
    found: list = []
    best = -math.inf
    for start in range(0, order.size, 256):
        take = order[start:start + 256]
        if found and 10.0 * math.log10(max(float(sub[take[0]]), 1e-30)) < best + 1e-5:
            break
        index = [ix + off for ix, off in
                 zip(np.unravel_index(take, shape), offsets, strict=True)]
        imm = []
        for slot, opts, ix in zip(slots, options, index, strict=True):
            table = {k: _immittance(slot, opts[k], f, rig) for k in set(ix.tolist())}
            imm.append(np.stack([table[k] for k in ix.tolist()]))
        v, i = _walk(slots, imm, f, z_ant, rig)
        worst = _figures(v, i, z_ant, rig.z0_ohm)["delivered_db"].min(axis=-1)
        found += [(float(w), tuple(opts[ix[n]] for opts, ix in zip(options, index, strict=True)))
                  for n, w in enumerate(worst)]
        best = max(best, float(worst.max()))
    found.sort(key=lambda t: -t[0])
    return found


def _kind_ranges(opts: list) -> list[slice]:
    """The runs of one kind in an option list (bypass, all C, all L)."""
    runs, start = [], 0
    for _kind, group in itertools.groupby(opts, key=lambda p: p.kind):
        n = len(list(group))
        runs.append(slice(start, start + n))
        start += n
    return runs


def search(f, z_ant, layouts: list | tuple, parts: list, rig: Rig, *,
           keep_per_arrangement: int = 12,
           held: dict[str, Part] | None = None) -> tuple[list[dict], int]:
    """Every combination of ``parts`` (and bypass) in each layout; a slot in ``held``
    takes that part only. Returns ``(networks, number evaluated)``: the best
    ``keep_per_arrangement`` of each arrangement of L, C and bypass, each ``{slots,
    parts, n_parts, delivered_worst_db}``, best delivered power first."""
    f = np.asarray(f, dtype=float)
    z_ant = np.asarray(z_ant, dtype=complex)
    ci = _coarse_index(f.size)
    out: list[dict] = []
    total = 0
    for slots in layouts:
        options = [[held[s]] if held and s in held else _states(s, parts) for s in slots]
        coarse = _worst_everywhere(slots, options, f[ci], z_ant[ci], rig)
        total += coarse.size
        for block in itertools.product(*[_kind_ranges(o) for o in options]):
            rows = _leaders(coarse, block, slots, options, f, z_ant, rig)
            out += [{"slots": slots, "parts": ps, "n_parts": sum(p.counts for p in ps),
                     "delivered_worst_db": w} for w, ps in rows[:keep_per_arrangement]]
    out.sort(key=lambda c: -c["delivered_worst_db"])
    return out, total


# ---------------------------------------------------------------------------
# tolerance
# ---------------------------------------------------------------------------

def tolerance_run(f, z_ant, slots: tuple, parts: tuple, rig: Rig, tolerance: dict, *,
                  bar_db: float, n: int, seed: int) -> dict:
    """``n`` boards with each part drawn uniformly inside its own tolerance, else the
    one given (the larger of the percentage and the absolute one): the fraction whose |S11|
    holds ``bar_db`` over every band, and the 5th percentile and the minimum of
    the worst delivered power."""
    rng = np.random.default_rng(seed)
    imm = []
    for slot, p in zip(slots, parts, strict=True):
        if not p.counts:
            imm.append(_immittance(slot, p, f, rig))
            continue
        pct, absolute = ((p.data.tolerance if p.data else None) or
                         ((tolerance["c_pct"], tolerance["c_pf"] * 1e-12) if p.kind == "C"
                          else (tolerance["l_pct"], tolerance["l_nh"] * 1e-9)))
        spread = min(max(p.value_si * pct / 100.0, absolute), 0.95 * p.value_si)
        table = np.stack([_immittance(slot, p._replace(value_si=p.value_si + d), f, rig)
                          for d in np.linspace(-spread, spread, _TOL_STEPS)])
        imm.append(table[rng.integers(0, _TOL_STEPS, n)])
    v, i = _walk(slots, imm, f, z_ant, rig)
    fig = _figures(v, i, z_ant, rig.z0_ohm)
    worst = np.atleast_1d(fig["delivered_db"].min(axis=-1))
    s11 = np.atleast_1d(fig["s11_db"].max(axis=-1))
    return {"yield_at_bar": round(float(np.mean(s11 <= bar_db)), 3),
            "delivered_worst_db_p5": round(float(np.percentile(worst, 5)), 3),
            "delivered_worst_db_min": round(float(worst.min()), 3)}


# ---------------------------------------------------------------------------
# what no network can beat
# ---------------------------------------------------------------------------

def antenna_q(f, z, f0_hz: float, half_width_hz: float) -> float | None:
    """The antenna's Q at ``f0_hz`` from its impedance slope (Yaghjian and
    Best): ``ω|Z′ + j|X|/ω| / 2R``. A quadratic fitted over ± the larger of the
    half width and 2.5 % of f0 gives the slope; ``None`` under four samples."""
    f = np.asarray(f, dtype=float)
    z = np.asarray(z, dtype=complex)
    half = max(half_width_hz, 0.025 * f0_hz)
    near = np.abs(f - f0_hz) <= half
    if near.sum() < 4:
        near = np.zeros(f.size, dtype=bool)
        near[np.argsort(np.abs(f - f0_hz))[:5]] = True
    if near.sum() < 4:
        return None
    x = (f[near] - f0_hz) / half
    fit = np.polyfit(x, np.stack([z[near].real, z[near].imag], axis=1), 2)
    r, react = fit[2]
    slope = fit[1] / half * f0_hz                # f·dZ/df = ω·dZ/dω
    if not r > 0:
        return None
    return float(math.hypot(slope[0], slope[1] + abs(react)) / (2.0 * r))


def bode_fano_s11_db(q: float, fractional_bw: float) -> float:
    """The best |S11| a lossless network of any order can hold across a band,
    for a single-resonance load: ``|Γ| = exp(-π / (Q·FBW))``."""
    return -20.0 * math.log10(math.e) * math.pi / (q * fractional_bw)
