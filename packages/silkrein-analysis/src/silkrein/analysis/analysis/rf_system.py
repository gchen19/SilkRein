"""Will the radios on one board hear each other, or the board's own clocks?

A gate on |S11| passes an antenna whose receiver is then deafened by a 32 MHz
crystal or by the cellular transmitter next to it. Most of that is arithmetic
that can be done before layout: where harmonics and mixing products fall, and
how much of them a receiver tolerates. :func:`check_rf_coexistence` does it for
a named set of radios and noise sources. No field solve.

What is exact and what is not:

* **Frequencies are exact**: harmonic ``n`` of a clock, ``n`` times a transmit
  band, ``m*f1 +/- n*f2`` of two of them, against the bands and channels of
  :mod:`.rf_frequency_plan`.
* **Levels are estimates**, and only as good as the isolation or coupling given.
  With neither, the result is the isolation *needed*, not a verdict.

Isolation is antenna port to antenna port, in dB, as a two-port solve or a VNA
gives it. Coupling is S21 from a net to an antenna port. The received power is
taken as ``(V/sqrt(2))**2 / 50`` scaled by S21, which assumes the net's voltage
is the incident wave: up to 6 dB pessimistic for a high-impedance net, and no
bound at all for a net the port sees as a short.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from silkrein.analysis.analysis.rf_frequency_plan import (
    MHZ,
    Radio,
    RfInputError,
    number,
    power_sum_dbm,
    refuse_unknown,
    resolve_radio,
)

__all__ = ["Source", "check_rf_coexistence", "desense_db", "trapezoid_harmonic"]

#: 3GPP TS 36.101 table 6.6.3.1-2, general spurious limit: -36 dBm in 100 kHz
#: below 1 GHz, -30 dBm in 1 MHz above. As dBm/MHz.
SPURIOUS_LIMIT_DBM_MHZ = (-26.0, -30.0)
_NEAR_HZ = 2 * MHZ              # a channel this close to a product is named too
_CLOSE_IN = 0.02                # fractional gap no ordinary front-end filter spans
_MAX_LINES = 12
_FAINT_ORDER = 1000             # a harmonic this high is a finding only with a level
_RANK = {"error": 0, "warning": 1, "info": 2}
_KIND_RANK = ("in_band_transmitter", "source_harmonic", "tx_harmonic", "tx_noise",
              "intermodulation", "blocking")
_SOURCE_KEYS = ("name", "kind", "f0_hz", "amplitude_v", "rise_s", "duty", "spread_pct",
                "spread_mode")
_KINDS = ("clock", "switcher", "pwm", "data")
_NOT_CHECKED = (
    "three-tone mixing, and mixing between a transmitter and a clock",
    "rectification of a transmitter in the board's circuits, and its supply current pulses",
    "receiver spurious responses: image, LO harmonics, half-IF",
    "data-dependent spectra: a 'data' source is graded as its worst toggling pattern",
    "isolation varying with frequency: one figure per pair is used at every frequency",
)


@dataclass(frozen=True)
class Source:
    """A periodic noise source. ``amplitude_v`` is the peak-to-peak swing."""

    name: str
    f0_hz: float
    kind: str = "clock"
    amplitude_v: float | None = None
    rise_s: float | None = None
    duty: float = 0.5
    spread: float = 0.0
    center_spread: bool = False

    def line(self, n: int) -> tuple[float, float]:
        """The span harmonic ``n`` covers; a point without spread spectrum."""
        f = n * self.f0_hz
        if self.center_spread:
            return f * (1 - self.spread / 2), f * (1 + self.spread / 2)
        return f * (1 - self.spread), f

    def orders_in(self, lo: float, hi: float) -> range:
        """The harmonics touching ``[lo, hi]``, edges included."""
        low, high = self.line(1)
        return range(max(1, math.ceil(lo / high - 1e-9)), math.floor(hi / low + 1e-9) + 1)


def trapezoid_harmonic(amplitude_v: float, duty: float, rise_s: float, f0_hz: float,
                       n: int) -> tuple[float, float]:
    """``(exact, envelope)`` peak volts of harmonic ``n`` of a trapezoid whose rise
    and fall both take ``rise_s``: ``2*A*d*sinc(n*d)*sinc(n*f0*tr)``.

    The envelope takes each ``|sin|`` as 1 once its argument allows it. It is the
    one to grade on: a 50.0 % duty has no even harmonics, and no real clock has a
    50.0 % duty."""
    def sinc(x: float) -> float:
        return 1.0 if x == 0 else abs(math.sin(math.pi * x) / (math.pi * x))

    def bound(x: float) -> float:
        return 1.0 if x == 0 else min(1.0, 1 / (math.pi * x))

    d, edge = min(duty, 1 - duty), n * f0_hz * rise_s
    peak = 2 * amplitude_v * d
    return peak * sinc(n * d) * sinc(edge), peak * bound(n * d) * bound(edge)


def desense_db(interference_dbm: float, noise_dbm: float) -> float:
    """Loss of sensitivity from noise-like interference: ``10*log10(1 + I/N)``."""
    return 10 * math.log10(1 + 10 ** ((interference_dbm - noise_dbm) / 10))


def _allowed_i_over_n(limit_db: float) -> float:
    return 10 * math.log10(10 ** (limit_db / 10) - 1)


def _resolve_source(spec: Any) -> Source:
    if not isinstance(spec, dict):
        msg = f"a source is a dict with name and f0_hz, got {spec!r}"
        raise RfInputError(msg)
    name = spec.get("name")
    if not isinstance(name, str) or not name or "|" in name:
        msg = f"source {spec!r} needs a name (a string without '|')"
        raise RfInputError(msg)
    who = f"source {name!r}"
    refuse_unknown(spec, _SOURCE_KEYS, who)
    f0 = number(spec.get("f0_hz"), f"{who}: f0_hz", 1e3, 1e11, "the unit is Hz, not MHz")
    kind = spec.get("kind", "clock")
    if kind not in _KINDS:
        msg = f"{who}: kind must be one of {', '.join(_KINDS)}, got {kind!r}"
        raise RfInputError(msg)
    mode = spec.get("spread_mode", "down")
    if mode not in ("down", "center"):  # a tuple: a list is not hashable
        msg = f"{who}: spread_mode must be 'down' or 'center', got {mode!r}"
        raise RfInputError(msg)
    amp, rise = spec.get("amplitude_v"), spec.get("rise_s")
    duty = number(spec.get("duty", 0.5), f"{who}: duty", 1e-4, 1 - 1e-4, "a fraction of the period")
    if amp is not None:
        amp = number(amp, f"{who}: amplitude_v", 1e-6, 1000)
    if rise is not None:
        rise = number(rise, f"{who}: rise_s", 0, min(duty, 1 - duty) / f0,
                      "the edge must fit inside the pulse; the unit is seconds")
    spread = number(spec.get("spread_pct", 0), f"{who}: spread_pct", 0, 10, "percent of f0")
    return Source(name, f0, kind, amp, rise, duty, spread / 100, mode == "center")


def _pair_table(value: Any, what: str, names: list[str], sources: list[str] | None,
                lo: float, hi: float, why: str) -> dict:
    """``value`` as ``{frozenset-or-tuple key: dB}``; a bare number is the ``None`` key."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        return {None: number(value, what, lo, hi, why)}
    out = {}
    for key, v in value.items():
        parts = [p.strip() for p in str(key).split("|")]
        if sources is None:
            good = len(parts) == 2 and set(parts) <= set(names) and parts[0] != parts[1]
            entry: Any = frozenset(parts)
        else:
            good = parts[0] in sources and (len(parts) == 1 or
                                            (len(parts) == 2 and parts[1] in names))
            entry = tuple(parts)
        if not good:
            form = "'radio|radio'" if sources is None else "'source' or 'source|radio'"
            pool = names if sources is None else [*sources, *names]
            msg = f"{what}: key {key!r} is not {form}; names here: {', '.join(pool)}"
            raise RfInputError(msg)
        if entry in out:
            msg = f"{what}: {key!r} names a pair given twice"
            raise RfInputError(msg)
        out[entry] = number(v, f"{what}[{key!r}]", lo, hi, why)
    return out


@dataclass(frozen=True)
class _Plan:
    """The checked inputs, and the two lookups every finding needs."""

    radios: list
    sources: list
    isolation: dict
    coupling: dict
    max_order: int
    limit_db: float

    def isolation_between(self, a: Radio, b: Radio) -> float | None:
        return self.isolation.get(frozenset((a.name, b.name)), self.isolation.get(None))

    def coupling_to(self, s: Source, v: Radio) -> float | None:
        for key in ((s.name, v.name), (s.name,), None):
            if key in self.coupling:
                return self.coupling[key]
        return None

    def ceiling_dbm(self, v: Radio) -> float | None:
        """The interference in ``v``'s bandwidth that costs exactly ``limit_db``."""
        noise = v.noise_dbm()
        return None if noise is None else noise + _allowed_i_over_n(self.limit_db)


def _r(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _need(value: float | None) -> float | None:
    """A required figure rounded up, so meeting the printed one passes."""
    return None if value is None else max(0.0, math.ceil(value * 10 - 1e-6) / 10)


def _exclusive(a: Radio, b: Radio) -> bool:
    """Two different radios that never run at the same moment."""
    return a.name != b.name and a.group is not None and a.group == b.group


def _overlap(ranges: Any, lo: float, hi: float) -> list:
    """The parts of ``ranges`` inside ``(lo, hi)`` that have a width."""
    return [(max(lo, a), min(hi, b)) for a, b in ranges if min(hi, b) > max(lo, a)]


def _channels_hit(v: Radio, spans: list) -> tuple[list, dict]:
    """Labels of the channels a span touches, and ``{label: gap_mhz}`` of near misses."""
    hit, near = [], {}
    for label, lo, hi in v.channels:
        gap = min(max(a - hi, lo - b, 0) for a, b in spans)
        if gap == 0:
            hit.append(label)
        elif gap <= _NEAR_HZ:
            near[label] = round(gap / MHZ, 3)
    return hit, near


def _grade(plan: _Plan, v: Radio, level_dbm: float | None, *, assumed: bool = False) -> dict:
    """The verdict fields of an interference level in ``v``'s bandwidth."""
    noise = v.noise_dbm()
    if level_dbm is None or noise is None:
        return {"resolved": False, "missing": f"{v.name}: nf_db and bandwidth_hz"
                if noise is None else f"isolation to {v.name}"}
    loss = desense_db(level_dbm, noise)
    ok = loss <= plan.limit_db + 1e-6
    return {"interference_dbm": _r(level_dbm), "noise_dbm": _r(noise),
            "desense_db": _r(loss, 2), "resolved": ok or not assumed,
            "severity": "info" if ok else "warning" if assumed else "error"}


def _between_channels(v: Radio, hit: list, level_dbm: float | None = None) -> dict:
    """What a product no channel of ``v`` sees amounts to; ``{}`` when one does, or
    when the channels are not known. It still overloads a front end if strong enough."""
    if not v.channels or hit:
        return {}
    if level_dbm is not None and level_dbm > v.max_inband_blocker_dbm:
        return {**_over_limit(v, "max_inband_blocker_dbm"), "level_at_victim_dbm": _r(level_dbm),
                "max_blocker_dbm": v.max_inband_blocker_dbm,
                "note": "between the channels, but strong enough to overload the receiver"}
    return {"severity": "info", "resolved": True, "note": "in the band, between its channels"}


def _in_channel_dbm(s: Source, v: Radio, n: int, coupling_db: float) -> float | None:
    """Harmonic ``n`` and the neighbours sharing ``v``'s bandwidth, at its port."""
    if s.amplitude_v is None or v.bandwidth_hz is None:
        return None
    _, volts = trapezoid_harmonic(s.amplitude_v, s.duty, s.rise_s or 0.0, s.f0_hz, n)
    width = n * s.f0_hz * s.spread
    share = min(1.0, v.bandwidth_hz / width) if width > 0 else 1.0
    lines = math.floor((v.bandwidth_hz + width) / s.f0_hz) + 1
    return 10 * math.log10(volts ** 2 / 100 * 1e3 * share * lines) + coupling_db


def _clock_finding(plan: _Plan, s: Source, v: Radio) -> dict | None:
    orders = [n for lo, hi in v.rx_hz for n in s.orders_in(lo, hi)[:_MAX_LINES]]
    if not orders:
        return None
    count = sum(len(s.orders_in(lo, hi)) for lo, hi in v.rx_hz)
    on = {label: s.orders_in(lo, hi) for label, lo, hi in v.channels if s.orders_in(lo, hi)}
    hit, worst = list(on), min((r[0] for r in on.values()), default=orders[0])
    coupling = plan.coupling_to(s, v)
    at_net = _in_channel_dbm(s, v, worst, 0.0)
    level = None if at_net is None or coupling is None else at_net + coupling
    ceiling = plan.ceiling_dbm(v)
    need = None if at_net is None or ceiling is None else ceiling - at_net
    faint = orders[0] > _FAINT_ORDER
    out = {"severity": "info" if faint else "warning", "kind": "source_harmonic",
           "source": s.name, "victim": v.name, "lowest_order": orders[0],
           "lines_in_band": count,
           "lines": [{"order": n, "hz": round(n * s.f0_hz)} for n in orders[:_MAX_LINES]],
           "channels_hit": hit, "channels_total": len(v.channels),
           "level_at_net_dbm": _r(at_net), "coupling_db": coupling,
           "max_coupling_db":
           None if need is None else min(0.0, math.floor(need * 10 + 1e-6) / 10),
           **(_between_channels(v, hit, level) or _grade(plan, v, level))}
    where = f"{count} harmonic(s) from order {orders[0]} ({orders[0] * s.f0_hz / MHZ:.6g} MHz)"
    chans = f", on {len(hit)} of {len(v.channels)} channels" if v.channels else ""
    out["summary"] = f"{s.name}: {where} in {v.name}'s receive band{chans}"
    if not out["resolved"] and "limit_basis" not in out:
        out["missing"] = (f"{s.name}: amplitude_v" if s.amplitude_v is None else
                          f"coupling (S21) from {s.name} to {v.name}'s antenna"
                          if coupling is None else f"{v.name}: nf_db and bandwidth_hz")
    out["fix"] = ("move f0 so no harmonic lands on a used channel, slow the edge (rise_s), or "
                  "cut the coupling: shield can, short return, distance to the antenna")
    return out


def _spurious_level(a: Radio, order: int, f_hz: float) -> tuple[float, bool]:
    """``(dBm/MHz at a's port, is it only the legal limit)``."""
    given = a.harmonic_dbm_mhz
    level = given.get(str(order)) if isinstance(given, dict) else given
    if level is not None:
        return level, False
    return SPURIOUS_LIMIT_DBM_MHZ[f_hz >= 1e9], True


def _tx_harmonics(plan: _Plan, a: Radio, v: Radio) -> list[dict]:
    """``n`` times ``a``'s band on ``v``'s. One that stops just short is graded too, at
    its full level and as assumed: a modulated harmonic does not end at a band edge."""
    out = []
    iso, ceiling = plan.isolation_between(a, v), plan.ceiling_dbm(v)
    for n in range(2, plan.max_order + 1):
        spans = [s for lo, hi in a.tx_hz for s in _overlap(v.rx_hz, n * lo, n * hi)]
        short = not spans
        if short:
            spans = [s for lo, hi in a.tx_hz
                     for s in _overlap(v.rx_hz, n * lo - _NEAR_HZ, n * hi + _NEAR_HZ)]
        if not spans:
            continue
        hit, near = _channels_hit(v, spans)
        density, assumed = _spurious_level(a, n, spans[0][0])
        basis = ("assumed at the 3GPP spurious limit" if assumed else
                 "upper bound: the in-band level of a harmonic that stops short" if short
                 else "given")
        port = (None if v.bandwidth_hz is None
                else density + 10 * math.log10(v.bandwidth_hz / MHZ))
        level = None if iso is None or port is None else port - iso
        need = None if port is None or ceiling is None else port - ceiling
        lo, hi = spans[0][0], spans[-1][1]
        out.append({
            "severity": "warning", "kind": "tx_harmonic", "source": a.name, "victim": v.name,
            "order": n, "overlap_mhz": [[_r(p / MHZ, 3), _r(q / MHZ, 3)] for p, q in spans],
            "channels_hit": hit, "channels_near_mhz": near,
            "channels_total": len(v.channels), "harmonic_dbm_mhz": density,
            "level_basis": basis, "stops_short": short or None,
            "isolation_db": iso, "required_isolation_db": _need(need),
            **(_between_channels(v, hit, level)
               or _grade(plan, v, level, assumed=assumed or short)),
            "summary": f"{a.name} transmit x{n} "
                       + (f"stops within {_NEAR_HZ / MHZ:g} MHz of" if short else
                          f"covers {lo / MHZ:.6g}-{hi / MHZ:.6g} MHz of")
                       + f" {v.name}'s receive band",
            "fix": f"low-pass or notch at {a.name}'s output (the victim cannot filter its own "
                   "band), or more isolation"})
    return out


def _products(a: Radio, b: Radio, v: Radio, max_order: int) -> list[dict]:
    """Every ``m*a +/- n*b`` band overlapping ``v``, lowest order first."""
    rows = []
    for order in range(2, max_order + 1):
        for m in range(1, order):
            n = order - m
            for alo, ahi in a.tx_hz:
                for blo, bhi in b.tx_hz:
                    sums = (m * alo + n * blo, m * ahi + n * bhi)
                    diff = (m * alo - n * bhi, m * ahi - n * blo)
                    if diff[0] < 0:          # a difference has no sign: fold it at 0 Hz
                        diff = (max(0.0, -diff[1]), max(diff[1], -diff[0]))
                    for sign, (lo, hi) in (("+", sums), ("-", diff)):
                        spans = _overlap(v.rx_hz, lo, hi)
                        if spans:
                            rows.append({"order": order, "m": m, "n": n, "sign": sign,
                                         "spans": spans})
    return rows


def _imd_finding(plan: _Plan, a: Radio, b: Radio, v: Radio) -> dict | None:
    rows = _products(a, b, v, plan.max_order)
    if not rows:
        return None
    hits = [_channels_hit(v, r["spans"])[0] for r in rows]
    low = next((r for r, h in zip(rows, hits, strict=True) if h), rows[0])
    hit = [c[0] for c in v.channels if any(c[0] in h for h in hits)]
    ceiling = plan.ceiling_dbm(v)
    allowed = (None if ceiling is None or v.bandwidth_hz is None
               else ceiling - 10 * math.log10(v.bandwidth_hz / MHZ))

    def label(row: dict) -> str:
        m, n = ("" if row[k] == 1 else f"{row[k]}*" for k in ("m", "n"))
        return f"{m}{a.name} {row['sign']} {n}{b.name}"

    return {"severity": "warning" if low["order"] <= 3 else "info", "kind": "intermodulation",
            "source": f"{a.name} + {b.name}", "victim": v.name, "order": low["order"],
            "products": [{"order": r["order"], "product": label(r), "overlap_mhz":
                          [[_r(p / MHZ, 3), _r(q / MHZ, 3)] for p, q in r["spans"]]}
                         for r in rows[:_MAX_LINES]],
            "channels_hit": hit, "max_product_at_victim_dbm_mhz": _r(allowed),
            "resolved": False,
            "missing": "the IP2/IP3 of the parts both signals reach: the level is not predicted",
            **_between_channels(v, hit),
            "summary": f"order {low['order']} product {label(low)} falls in {v.name}'s receive "
                       "band when both transmit",
            "fix": "keep each transmitter out of the other's output stage and out of shared "
                   "switches, or never key both while the victim listens"}


def _over_limit(v: Radio, key: str) -> dict:
    """The verdict on a carrier above ``v``'s tolerance. It fails a design only when
    the tolerance is the part's own: parts differ by 20 dB from the planning value."""
    guessed = key in v.assumed
    return {"severity": "warning" if guessed else "error", "resolved": not guessed,
            "limit_basis": "planning value: give the part's" if guessed else "given"}


def _in_band(plan: _Plan, a: Radio, v: Radio, spans: list) -> dict:
    """``a`` transmits inside the band ``v`` listens to: no filter separates them."""
    iso, ceiling = plan.isolation_between(a, v), plan.ceiling_dbm(v)
    level = None if iso is None or a.tx_dbm is None else a.tx_dbm - iso
    over = level is not None and level > v.max_inband_blocker_dbm
    wide = (0.0 if a.bandwidth_hz is None or v.bandwidth_hz is None
            else 10 * math.log10(max(1.0, a.bandwidth_hz / v.bandwidth_hz)))
    return {"severity": "warning", "kind": "in_band_transmitter",
            "source": a.name, "victim": v.name, "resolved": False,
            **(_over_limit(v, "max_inband_blocker_dbm") if over else {}),
            "overlap_mhz": [[_r(p / MHZ, 3), _r(q / MHZ, 3)] for p, q in spans],
            "channels_hit": _channels_hit(v, spans)[0], "isolation_db": iso,
            "level_at_victim_dbm": _r(level), "max_blocker_dbm": v.max_inband_blocker_dbm,
            "required_isolation_db": None if a.tx_dbm is None
            else _need(a.tx_dbm - v.max_inband_blocker_dbm),
            "co_channel_isolation_db": None if a.tx_dbm is None or ceiling is None
            else _need(a.tx_dbm - wide - ceiling),
            "missing": f"{a.name}: tx_dbm" if a.tx_dbm is None else None,
            "summary": f"{a.name} transmits inside {v.name}'s receive band",
            "fix": "arbitrate in time (PTA / coexistence pins, same 'group' here), or use separate "
                   "channels and meet required_isolation_db; co_channel_isolation_db is "
                   "what one shared channel would need"}


def _blocking(plan: _Plan, a: Radio, v: Radio) -> dict:
    """``a``'s carrier overloading ``v``'s front end from outside its band."""
    gaps = [(max(tlo - rhi, rlo - thi), max(rlo, tlo))
            for tlo, thi in a.tx_hz for rlo, rhi in v.rx_hz]
    gap, ref = min(gaps)
    iso = plan.isolation_between(a, v)
    base = {"kind": "blocking", "source": a.name, "victim": v.name, "gap_mhz": _r(gap / MHZ, 2),
            "isolation_db": iso, "victim_filter_db": v.rx_filter_db,
            "max_blocker_dbm": v.max_blocker_dbm}
    close = gap < _CLOSE_IN * ref
    fix = (f"the {gap / MHZ:.3g} MHz gap is too narrow for an ordinary filter: isolation or a "
           "SAW/BAW part" if close else
           f"front-end filter at {v.name} (rx_filter_db), more isolation, or time sharing")
    if a.tx_dbm is None:
        return {**base, "severity": "warning" if close else "info", "resolved": False,
                "missing": f"{a.name}: tx_dbm", "fix": fix,
                "summary": f"{a.name}'s carrier at {v.name}'s input is unknown"}
    need = a.tx_dbm - v.rx_filter_db - v.max_blocker_dbm
    out = {**base, "required_isolation_db": _need(need), "fix": fix}
    if iso is None and need > 0:
        return {**out, "severity": "warning" if close else "info", "resolved": False,
                "missing": f"isolation {a.name}|{v.name}",
                "summary": f"{v.name} needs {need:.1f} dB from {a.name} (isolation plus filter) "
                           "to stay out of overload"}
    level = a.tx_dbm - v.rx_filter_db - (iso or 0.0)
    over = level > v.max_blocker_dbm
    verdict = _over_limit(v, "max_blocker_dbm") if over else {"severity": "info", "resolved": True}
    return {**out, **verdict,
            "level_at_victim_dbm": _r(level),
            "summary": f"{a.name} reaches {v.name} at {level:.1f} dBm, "
                       f"{'over' if over else 'within'} the {v.max_blocker_dbm:g} dBm it takes"}


def _tx_noise(plan: _Plan, a: Radio, v: Radio) -> dict | None:
    if a.tx_noise_dbm_hz is None or v.bandwidth_hz is None:
        return None
    iso, ceiling = plan.isolation_between(a, v), plan.ceiling_dbm(v)
    port = a.tx_noise_dbm_hz + 10 * math.log10(v.bandwidth_hz)
    need = None if ceiling is None else port - ceiling
    return {"severity": "warning", "kind": "tx_noise", "source": a.name, "victim": v.name,
            "isolation_db": iso, "required_isolation_db": _need(need),
            **_grade(plan, v, None if iso is None else port - iso),
            "summary": f"{a.name}'s wideband noise in {v.name}'s receive band",
            "fix": f"band-pass filter at {a.name}'s output, or more isolation"}


def _transmitter_findings(plan: _Plan) -> list[dict]:
    out: list[dict | None] = []
    talkers = [r for r in plan.radios if r.tx_hz]
    for v in (r for r in plan.radios if r.rx_hz):
        others = [a for a in talkers if a.name != v.name and not _exclusive(a, v)]
        for a in others:
            spans = [s for lo, hi in a.tx_hz for s in _overlap(v.rx_hz, lo, hi)]
            out.append(_in_band(plan, a, v, spans) if spans else _blocking(plan, a, v))
            out.append(_tx_noise(plan, a, v))
            out += _tx_harmonics(plan, a, v)
        pool = [*others, *([v] if v.tx_hz and v.full_duplex else [])]
        out += [_imd_finding(plan, a, b, v) for i, a in enumerate(pool) for b in pool[i + 1:]
                if not _exclusive(a, b)]
    return [f for f in out if f]


def _victim_rows(plan: _Plan, findings: list[dict]) -> list[dict]:
    """Per receiver: the desense of every given level added up, as if all fell on one
    channel, and the channels a source lands on. A level assumed at the legal limit
    is counted but not added: it would swamp the figure a link budget takes. With no
    given level it is 0 when every finding is settled, else ``None``: not known."""
    rows = []
    for v in (r for r in plan.radios if r.rx_hz):
        mine = [f for f in findings if f["victim"] == v.name]
        levelled = [f for f in mine if "interference_dbm" in f]
        given = [f["interference_dbm"] for f in levelled
                 if f.get("level_basis", "given") == "given"]
        total, noise = power_sum_dbm(given), v.noise_dbm()
        open_ = sum(1 for f in mine if not f["resolved"])
        desense = (_r(desense_db(total, noise), 2) if total is not None and noise is not None
                   else None if open_ else 0.0)
        lines = {c for f in mine if f["kind"] == "source_harmonic" for c in f["channels_hit"]}
        row = {"radio": v.name, "noise_dbm": _r(noise),
               "total_desense_db": desense,
               "interferers_counted": len(given),
               "interferers_at_an_assumed_level": len(levelled) - len(given),
               "unresolved_findings": open_}
        if v.channels:
            row["channels_hit_by_sources"] = [c[0] for c in v.channels if c[0] in lines]
            row["channels_clear_of_sources"] = len(v.channels) - len(lines)
        rows.append(row)
    return rows


def _assumptions(plan: _Plan) -> list[str]:
    out = [f"{r.name}: {', '.join(r.assumed)} are planning values, not your part's"
           for r in plan.radios if r.assumed]
    groups: dict[str, list[str]] = {}
    for r in plan.radios:
        if r.group:
            groups.setdefault(r.group, []).append(r.name)
    out += [f"{', '.join(names)} never run at the same time (group {g!r}); give one another "
            "group if they do" for g, names in groups.items() if len(names) > 1]
    out += [f"{s.name}: rise_s not given, so a zero-time edge: the level is an upper bound"
            for s in plan.sources if s.amplitude_v is not None and s.rise_s is None]
    if any(r.tx_hz and r.harmonic_dbm_mhz is None for r in plan.radios):
        out.append("a transmitter without harmonic_dbm_mhz is taken at the 3GPP spurious limit "
                   "(-30 dBm/MHz above 1 GHz, -26 below): a worst legal case, so it warns and "
                   "never fails")
    return out


def _not_checked(plan: _Plan) -> list[str]:
    quiet = [r.name for r in plan.radios if r.tx_hz and r.tx_noise_dbm_hz is None]
    return [*([f"wideband transmit noise of {', '.join(quiet)}: no tx_noise_dbm_hz given"]
              if quiet else []), *_NOT_CHECKED]


def _build_plan(radios: Any, sources: Any, isolation_db: Any, coupling: Any, max_order: Any,
                max_desense_db: Any) -> _Plan:
    if not isinstance(radios, list | tuple) or not radios:
        msg = "radios must be a non-empty list of preset names or dicts"
        raise RfInputError(msg)
    if not isinstance(sources, list | tuple | None):
        msg = f"sources must be a list of dicts, got {sources!r}"
        raise RfInputError(msg)
    rs, ss = [resolve_radio(r) for r in radios], [_resolve_source(s) for s in sources or []]
    names, snames = [r.name for r in rs], [s.name for s in ss]
    everyone = names + snames
    twice = sorted({n for n in everyone if everyone.count(n) > 1})
    if twice:
        msg = f"name(s) used twice: {', '.join(twice)}; give each radio and source its own 'name'"
        raise RfInputError(msg)
    victims = {r.name for r in rs if r.rx_hz}
    if not victims or not (ss or any(victims - {r.name} for r in rs if r.tx_hz)):
        msg = ("nothing to compare: give a receiver (rx_hz) and at least one source or "
               "transmitter beside it")
        raise RfInputError(msg)
    order = number(max_order, "max_order", 2, 15)
    if order != int(order):
        msg = f"max_order must be a whole number, got {max_order!r}"
        raise RfInputError(msg)
    iso = _pair_table(isolation_db, "isolation_db", names, None, 0, 200,
                      "isolation is a positive loss; an S21 of -20 dB is 20 dB isolation")
    cpl = _pair_table(coupling, "coupling", names, snames, -250, 0,
                      "coupling is an S21, negative in dB")
    return _Plan(rs, ss, iso, cpl, int(order),
                 number(max_desense_db, "max_desense_db", 0.01, 30))


def check_rf_coexistence(radios: list, sources: list | None = None,
                         isolation_db: float | dict | None = None,
                         coupling: float | dict | None = None, max_order: int = 5,
                         max_desense_db: float = 1.0, max_findings: int = 25) -> dict:
    """Check whether a product's radios jam each other, or its clocks land in a receive band.

    Arithmetic, no solver. Frequencies are exact, levels are estimates.

    radios: preset names ("BLE", "Wi-Fi 2.4 GHz", "GNSS L1", "LTE B13", "NB-IoT B8",
    "LoRa US915", "Zigbee", "UWB ch5", "NFC"; an unknown name lists all) or dicts:
    {"preset" or "name", "tx_hz": [lo, hi], "rx_hz": [lo, hi], "tx_dbm", "nf_db",
    "bandwidth_hz", "sensitivity_dbm", "rx_filter_db", "max_blocker_dbm",
    "harmonic_dbm_mhz", "tx_noise_dbm_hz", "group"}. Radios sharing a "group" never
    run at once; cellular bands share one.
    sources: [{"name", "f0_hz", "kind": clock|switcher|pwm|data, "amplitude_v" (peak
    to peak), "rise_s", "duty", "spread_pct", "spread_mode": down|center}]; for data,
    f0_hz is half the bit rate.
    isolation_db: antenna to antenna, positive dB; a number or {"BLE|GNSS L1": 18}.
    coupling: S21 from a source's net to an antenna, negative dB; a number,
    {"xtal": -70} or {"xtal|BLE": -70}.
    max_order: highest transmit harmonic and mixing order searched, up to 15.

    Returns coexistence_ok (true, false, or null when it hangs on a level you did not
    give or a blocker limit left at its planning value; true says nothing about what
    not_checked lists), findings ranked worst first (severity, kind, source, victim,
    channels hit, desense_db or the isolation / coupling needed, fix), one row per
    victim with total_desense_db (feed it to rf_link_budget as desense_db), assumptions
    and not_checked.
    Without isolation or coupling it says what is required, not whether it passes."""
    try:
        plan = _build_plan(radios, sources, isolation_db, coupling, max_order, max_desense_db)
        keep = int(number(max_findings, "max_findings", 1, 500))
    except RfInputError as exc:
        return {"ok": False, "error": str(exc)}
    clocks = [_clock_finding(plan, s, v) for s in plan.sources for v in plan.radios if v.rx_hz]
    findings = [f for f in clocks if f] + _transmitter_findings(plan)
    findings.sort(key=lambda f: (_RANK[f["severity"]], -f.get("desense_db", 0.0),
                                 _KIND_RANK.index(f["kind"]),
                                 f.get("order", f.get("lowest_order", 1))))
    unresolved = sum(1 for f in findings if not f["resolved"])
    errors = sum(1 for f in findings if f["severity"] == "error")
    return {
        "ok": True, "coexistence_ok": False if errors else None if unresolved else True,
        "counts": {k: sum(1 for f in findings if f["severity"] == k) for k in _RANK},
        "unresolved": unresolved, "max_desense_db": plan.limit_db, "max_order": plan.max_order,
        "findings": [{k: v for k, v in f.items() if v is not None} for f in findings[:keep]],
        "findings_dropped": max(0, len(findings) - keep),
        "victims": _victim_rows(plan, findings),
        "radios": [r.as_dict() for r in plan.radios],
        "assumptions": _assumptions(plan), "not_checked": _not_checked(plan)}
