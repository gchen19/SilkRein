"""What the antenna's efficiency is worth: TRP, TIS, margin, range and exposure.

A field solve ends at a total efficiency. A product is judged on what that does
to the radio behind it, and the arithmetic is short: conducted power times
efficiency is TRP, conducted sensitivity over efficiency plus self-desense is
TIS, and the difference between two ends is the path they can bridge.
:func:`rf_link_budget` does it, with both directions of a two-way link.

TRP, TIS and free-space loss are exact in their inputs. A range is only as good
as the path model: ``log_distance`` and ``indoor`` are planning models with a
spread of 8 dB or more between buildings, which is what ``fade_margin_db`` is
for. The exposure figures are screening thresholds, never a compliance result.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from silkrein.analysis.analysis.rf_frequency_plan import (
    Radio,
    RfInputError,
    number,
    refuse_unknown,
    resolve_radio,
)

__all__ = ["exposure_screen", "free_space_loss_db", "rf_link_budget"]

_C0 = 299792458.0
_INDOOR_EXPONENT = 3.0          # ITU-R P.1238 distance coefficient 30 (2.4 GHz office)
_MODELS = ("free_space", "log_distance", "indoor")
_END_KEYS = ("radio", "tx_dbm", "sensitivity_dbm", "frequency_hz", "total_efficiency",
             "radiation_efficiency", "s11_db", "realized_gain_dbi", "directivity_dbi",
             "desense_db", "body_loss_db", "cable_loss_db")
_ISM24_HZ = (2400e6, 2483.5e6)


@dataclass(frozen=True)
class _End:
    """One end of a link, its antenna reduced to an average gain (the efficiency)
    and, when known, a peak gain. ``cable_loss_db`` sits between radio and feed."""

    radio: Radio | None
    tx_dbm: float | None
    sensitivity_dbm: float | None
    frequency_hz: float | None
    average_gain_db: float
    peak_gain_dbi: float | None
    desense_db: float
    body_loss_db: float
    cable_loss_db: float

    def centre_hz(self, transmit: bool) -> float | None:
        if self.frequency_hz is not None:
            return self.frequency_hz
        rows = () if self.radio is None else self.radio.tx_hz if transmit else self.radio.rx_hz
        return 0.5 * (rows[0][0] + rows[-1][1]) if rows else None

    def trp_dbm(self) -> float | None:
        if self.tx_dbm is None:
            return None
        return self.tx_dbm - self.cable_loss_db + self.average_gain_db - self.body_loss_db

    def tis_dbm(self) -> float | None:
        if self.sensitivity_dbm is None:
            return None
        return (self.sensitivity_dbm + self.cable_loss_db - self.average_gain_db
                + self.body_loss_db + self.desense_db)

    def eirp_dbm(self) -> float | None:
        if self.tx_dbm is None or self.peak_gain_dbi is None:
            return None
        return self.tx_dbm - self.cable_loss_db + self.peak_gain_dbi


def free_space_loss_db(distance_m: float, frequency_hz: float) -> float:
    """Friis loss between isotropic antennas: ``20*log10(4*pi*d*f/c)``."""
    return 20 * math.log10(4 * math.pi * distance_m * frequency_hz / _C0)


def _efficiency_db(spec: dict, who: str) -> float | None:
    """Total efficiency in dB from either form a solve or a chamber reports."""
    total, rad, s11 = (spec.get(k) for k in ("total_efficiency", "radiation_efficiency", "s11_db"))
    if total is None and rad is None:
        if s11 is not None:
            msg = f"{who}: s11_db alone says nothing about radiation; give an efficiency"
            raise RfInputError(msg)
        return None
    why = "a passive antenna radiates at most what it is given, as a fraction 0..1, not percent"
    if total is not None:
        total = number(total, f"{who}: total_efficiency", 1e-6, 1.0, why)
        if rad is not None and total > number(rad, f"{who}: radiation_efficiency", 1e-6, 1.0,
                                              why) + 1e-3:
            msg = (f"{who}: total_efficiency {total:g} is above radiation_efficiency {rad:g}; "
                   "mismatch only lowers it, so one of the two is wrong")
            raise RfInputError(msg)
        return 10 * math.log10(total)
    if s11 is None:
        msg = (f"{who}: radiation_efficiency leaves out the mismatch; add s11_db (or give "
              "total_efficiency)")
        raise RfInputError(msg)
    eta = number(rad, f"{who}: radiation_efficiency", 1e-6, 1.0, why)
    refl = 10 ** (number(s11, f"{who}: s11_db", -100, -0.001, "a return, negative in dB") / 10)
    return 10 * math.log10(eta * (1 - refl))


def _antenna(spec: dict, who: str) -> tuple[float, float | None]:
    """``(average gain dB, peak realized gain dBi or None)``."""
    eff = _efficiency_db(spec, who)
    gain, directivity = spec.get("realized_gain_dbi"), spec.get("directivity_dbi")
    if gain is not None:
        gain = number(gain, f"{who}: realized_gain_dbi", -60, 60)
    if directivity is not None:
        directivity = number(directivity, f"{who}: directivity_dbi", 0, 60,
                             "no pattern peaks below its own average")
    if gain is not None and directivity is not None:
        implied = gain - directivity
        if implied > 0.05:
            msg = (f"{who}: gain {gain:g} dBi above directivity {directivity:g} dBi is an "
                  "efficiency over 1")
            raise RfInputError(msg)
        if eff is not None and abs(implied - eff) > 0.5:
            msg = (f"{who}: gain minus directivity is {implied:.2f} dB but the efficiency is "
                   f"{eff:.2f} dB; realized_gain_dbi includes loss and mismatch, so they agree")
            raise RfInputError(msg)
        eff = implied if eff is None else eff
    if eff is None:
        msg = (f"{who}: no antenna efficiency. Give total_efficiency (0..1, as the field solve "
               "returns it), or realized_gain_dbi with directivity_dbi; 1.0 for an ideal one")
        raise RfInputError(msg)
    if gain is None and directivity is not None:
        gain = eff + directivity
    if gain is not None and gain < eff - 0.05:
        msg = (f"{who}: peak gain {gain:g} dBi is below the efficiency {eff:.2f} dB, so the "
              "pattern would peak below its average; one of the two is wrong")
        raise RfInputError(msg)
    return min(eff, 0.0), gain


def _resolve_end(spec: Any, who: str) -> _End:
    if not isinstance(spec, dict):
        msg = (f"{who} must be a dict, e.g. {{'radio': 'BLE', 'total_efficiency': 0.4}}, "
              f"got {spec!r}")
        raise RfInputError(msg)
    refuse_unknown(spec, _END_KEYS, who)
    radio = resolve_radio(spec["radio"]) if spec.get("radio") is not None else None
    if radio and radio.near_field:
        msg = f"{who}: {radio.name} couples by near field; TRP and path loss do not describe it"
        raise RfInputError(msg)

    def pick(key: str, lo: float, hi: float, why: str) -> float | None:
        if spec.get(key) is not None:
            return number(spec[key], f"{who}: {key}", lo, hi, why)
        return getattr(radio, key) if radio else None

    tx = pick("tx_dbm", -60, 60, "conducted power in dBm")
    if radio and not radio.tx_hz:
        if spec.get("tx_dbm") is not None:
            msg = f"{who}: {radio.name} is a receiver, it has no tx_dbm"
            raise RfInputError(msg)
        tx = None
    sens = pick("sensitivity_dbm", -190, -20, "a sensitivity is far below 0 dBm")
    f = spec.get("frequency_hz")
    if f is not None:
        f = number(f, f"{who}: frequency_hz", 1e6, 3e11, "the unit is Hz, not MHz")
        if radio and not any(lo <= f <= hi for lo, hi in (*radio.tx_hz, *radio.rx_hz)):
            msg = f"{who}: frequency_hz = {f / 1e6:g} MHz is outside {radio.name}'s bands"
            raise RfInputError(msg)
    if tx is None and sens is None:
        msg = f"{who}: give a radio, tx_dbm or sensitivity_dbm"
        raise RfInputError(msg)
    if "desense_db" in spec and spec["desense_db"] is None:
        msg = (f"{who}: desense_db is null, so not known (check_rf_coexistence had no level to "
               "grade); give a figure, or leave the key out to count none")
        raise RfInputError(msg)
    average, peak = _antenna(spec, who)
    losses = {k: number(spec.get(k, 0.0), f"{who}: {k}", 0, 100, "a loss, positive in dB")
              for k in ("desense_db", "body_loss_db", "cable_loss_db")}
    return _End(radio, tx, sens, f, average, peak, **losses)


@dataclass(frozen=True)
class _Path:
    """How loss grows with distance, or one given loss."""

    model: str
    exponent: float
    wall_loss_db: float
    distance_m: float | None
    given_loss_db: float | None

    def loss_db(self, d: float, f_hz: float) -> float:
        return (free_space_loss_db(1.0, f_hz) + 10 * self.exponent * math.log10(d)
                + self.wall_loss_db)

    def range_m(self, loss_db: float, f_hz: float) -> float:
        one = free_space_loss_db(1.0, f_hz) + self.wall_loss_db
        return 10 ** ((loss_db - one) / (10 * self.exponent))


def _resolve_path(model: Any, exponent: Any, wall_loss_db: Any, distance_m: Any,
                  path_loss_db: Any) -> _Path:
    if model not in _MODELS:
        msg = f"path_model must be one of {', '.join(_MODELS)}, got {model!r}"
        raise RfInputError(msg)
    if path_loss_db is not None and distance_m is not None:
        msg = "give distance_m or path_loss_db, not both"
        raise RfInputError(msg)
    if model == "free_space":
        if exponent is not None or wall_loss_db:
            msg = "free_space has no exponent and no walls; use path_model='log_distance'"
            raise RfInputError(msg)
        n = 2.0
    elif model == "log_distance":
        n = number(exponent, "path_exponent (needed by log_distance: 2 open, 3 indoor, "
                   "4 cluttered)", 1, 8)
    else:
        n = _INDOOR_EXPONENT if exponent is None else number(exponent, "path_exponent", 1, 8)
    if distance_m is not None:
        distance_m = number(distance_m, "distance_m", 1e-3, 5e7)
        if model != "free_space" and distance_m < 1:
            msg = f"{model} is referenced to 1 m; {distance_m:g} m is inside it"
            raise RfInputError(msg)
    if path_loss_db is not None:
        path_loss_db = number(path_loss_db, "path_loss_db", 0, 400)
        if wall_loss_db:
            msg = "path_loss_db is the whole loss: add the walls to it and leave wall_loss_db out"
            raise RfInputError(msg)
    return _Path(model, n, number(wall_loss_db, "wall_loss_db", 0, 200), distance_m, path_loss_db)


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(value, digits)


def _check_same_band(tx: _End, rx: _End, name: str) -> None:
    """Two presets must share spectrum. An LTE device does not hear another one."""
    if not (tx.radio and rx.radio and tx.radio.tx_hz and rx.radio.rx_hz):
        return
    if any(a < d and c < b for a, b in tx.radio.tx_hz for c, d in rx.radio.rx_hz):
        return
    msg = (f"{name}: {tx.radio.name} transmits outside {rx.radio.name}'s receive band. For a "
          "base station, gateway or satellite give the peer tx_dbm and sensitivity_dbm, no radio")
    raise RfInputError(msg)


def _direction(tx: _End, rx: _End, path: _Path, fade_db: float, name: str) -> dict:
    """One way of the link. Average gains at both ends, so an orientation that is
    neither the best nor the worst."""
    trp, tis = tx.trp_dbm(), rx.tis_dbm()
    if trp is None or tis is None:
        return {"direction": name, "closed": None,
                "missing": "tx_dbm" if trp is None else "sensitivity_dbm"}
    _check_same_band(tx, rx, name)
    f = tx.centre_hz(True) or rx.centre_hz(False)
    allowed = trp - tis - fade_db
    out: dict[str, Any] = {"direction": name, "frequency_hz": f,
                           "max_path_loss_db": _round(trp - tis),
                           "max_path_loss_after_fade_db": _round(allowed)}
    loss = path.given_loss_db
    if f is None and loss is None:
        return {**out, "closed": None, "missing": "frequency_hz"}
    if f is not None:
        reach = path.range_m(allowed, f)
        out["range_m"] = _round(reach, 1) if reach >= _C0 / f else 0.0
        if path.model != "free_space" and reach < 1:
            out["range_note"] = "under the model's 1 m reference: extrapolated"
        if path.distance_m is not None:
            if path.distance_m < _C0 / f:
                msg = (f"distance_m = {path.distance_m:g} is under one wavelength "
                      f"({_C0 / f:.3g} m): the far-field loss formula does not hold there")
                raise RfInputError(msg)
            loss = path.loss_db(path.distance_m, f)
    if loss is None:
        return {**out, "closed": None}
    margin = allowed - loss
    return {**out, "path_loss_db": _round(loss), "received_dbm": _round(trp - loss),
            "margin_db": _round(margin), "closed": margin >= 0}


def _exempt_power_mw(separation_mm: float, f_ghz: float) -> float | None:
    """47 CFR 1.1307(b)(3)(i)(B): the ERP or power below which no evaluation is due."""
    if not 0.3 <= f_ghz <= 6 or not 5 <= separation_mm <= 400:
        return None
    erp20 = 2040 * f_ghz if f_ghz < 1.5 else 3060.0
    if separation_mm > 200:
        return erp20
    x = -math.log10(60 / (erp20 * math.sqrt(f_ghz)))
    return erp20 * (separation_mm / 200) ** x


def exposure_screen(power_dbm: float, frequency_hz: float, separation_mm: float,
                    duty: float = 1.0, erp_dbm: float | None = None) -> dict:
    """The FCC's low-power exclusion arithmetic for a transmitter near a body.

    ``power_dbm`` is the maximum conducted power, tune-up tolerance included;
    ``duty`` makes it a time average. The 47 CFR 1.1307 test takes the larger of it and
    ``erp_dbm`` (EIRP less 2.15 dB). The KDB 447498 D01 v06 test is
    ``(mW / mm) * sqrt(GHz) <= 3.0`` for 1-g SAR and 7.5 for 10-g extremity SAR,
    both quantities rounded to whole mW and mm, for 100 MHz-6 GHz and 5-50 mm."""
    f_ghz = frequency_hz / 1e9
    mw = 10 ** (power_dbm / 10) * duty
    used_mm = max(5.0, separation_mm)
    out: dict[str, Any] = {
        "time_averaged_mw": round(mw, 3), "separation_mm": separation_mm,
        "separation_used_mm": used_mm, "below_1_mw": mw <= 1.0,
        "status": "screening figure from an old KDB and 47 CFR 1.1307: verify the text in "
                  "force; enter the maximum tune-up power"}
    if 0.1 <= f_ghz <= 6 and used_mm <= 50:
        ratio = math.floor(mw + 0.5) / math.floor(used_mm + 0.5) * math.sqrt(f_ghz)
        out["kdb_447498_d01_v06"] = {
            "ratio": round(ratio, 1), "limit_1g": 3.0, "limit_10g_extremity": 7.5,
            "excluded_1g": round(ratio, 1) <= 3.0,
            "excluded_10g_extremity": round(ratio, 1) <= 7.5,
            "max_power_mw_1g_before_rounding": round(3.0 * used_mm / math.sqrt(f_ghz), 1)}
    exempt = _exempt_power_mw(separation_mm, f_ghz)
    if exempt is not None:
        larger = mw if erp_dbm is None else max(mw, 10 ** (erp_dbm / 10) * duty)
        out["cfr_1_1307_b3"] = {"exempt_below_mw": round(exempt, 1),
                                "compared_mw": round(larger, 3), "erp_known": erp_dbm is not None,
                                "exempt": larger <= exempt}
    return out


def _power_limits(end: _End) -> list[dict]:
    """The 2.4 GHz ISM ceilings. Other bands carry conditions this cannot see."""
    f, eirp = end.centre_hz(True), end.eirp_dbm()
    if f is None or eirp is None or not _ISM24_HZ[0] <= f <= _ISM24_HZ[1]:
        return []
    fed = (end.tx_dbm or 0.0) - end.cable_loss_db
    rows = (("FCC 47 CFR 15.247, digital modulation, point to multipoint, EIRP", 36.0, eirp,
             "8 dBm in 3 kHz conducted also applies"),
            ("FCC 47 CFR 15.247, digital modulation, conducted", 30.0, fed,
             "less 1 dB for every dB of antenna gain over 6 dBi"),
            ("ETSI EN 300 328, wideband data, EIRP", 20.0, eirp,
             "10 dBm/MHz also applies to anything but frequency hopping"))
    return [{"rule": rule, "limit_dbm": limit, "level_dbm": round(level, 2),
             "margin_db": round(limit - level, 2), "also": also}
            for rule, limit, level, also in rows]


def _end_report(end: _End) -> dict:
    peak = end.eirp_dbm()
    return {k: v for k, v in {
        "conducted_dbm": end.tx_dbm, "conducted_sensitivity_dbm": end.sensitivity_dbm,
        "efficiency_db": _round(end.average_gain_db), "trp_dbm": _round(end.trp_dbm()),
        "tis_dbm": _round(end.tis_dbm()), "peak_eirp_dbm": _round(peak),
        "peak_gain_dbi": _round(end.peak_gain_dbi), "desense_db": end.desense_db,
        "body_loss_db": end.body_loss_db, "cable_loss_db": end.cable_loss_db,
        "power_limits": _power_limits(end)}.items() if v not in (None, [])}


def _losses(end: _End) -> list[dict]:
    """What the device's own design costs, largest first."""
    rows = [("antenna efficiency", -end.average_gain_db, "TRP and TIS"),
            ("body loss", end.body_loss_db, "TRP and TIS"),
            ("cable loss", end.cable_loss_db, "TRP and TIS"),
            ("self-desense", end.desense_db, "TIS")]
    return [{"loss": n, "db": round(db, 2), "hits": hits,
             "free_space_range_lost_pct": round(100 * (1 - 10 ** (-db / 20)), 1)}
            for n, db, hits in sorted(rows, key=lambda r: -r[1]) if db > 0]


def _findings(end: _End, links: list[dict], exposure: dict | None) -> list[dict]:
    out = [{"severity": "error" if m["margin_db"] < 0 else "info",
            "summary": f"{m['direction']}: {m['margin_db']:g} dB after the fade margin"}
           for m in links if "margin_db" in m]
    out += [{"severity": "warning", "summary":
             f"{m['direction']}: not graded, {m['missing']} is not known"}
            for m in links if "missing" in m]
    out += [{"severity": "error" if r["margin_db"] < 0 else "info",
             "summary": f"{r['level_dbm']:g} dBm against {r['limit_dbm']:g} dBm "
                        f"({r['rule']})"} for r in _power_limits(end)]
    tests = [] if exposure is None else [
        exposure[k][flag] for k, flag in (("kdb_447498_d01_v06", "excluded_1g"),
                                          ("cfr_1_1307_b3", "exempt")) if k in exposure]
    if exposure is not None and not exposure["below_1_mw"]:
        clear = bool(tests) and all(tests)
        out.append({"severity": "info" if clear else "warning", "summary":
                    f"{exposure['time_averaged_mw']:g} mW at {exposure['separation_mm']:g} mm "
                    + ("is under the SAR screening thresholds" if clear else
                       "is not cleared by the SAR screening thresholds: plan an evaluation")})
    if end.average_gain_db < -6:
        out.append({"severity": "warning", "summary":
                    f"the antenna loses {-end.average_gain_db:.1f} dB, the largest item a layout "
                    "can recover"})
    return sorted(out, key=lambda r: ("error", "warning", "info").index(r["severity"]))


def _assumed(end: _End, spec: dict, who: str) -> list[str]:
    keys = [k for k in ("tx_dbm", "sensitivity_dbm")
            if end.radio and k in end.radio.assumed and spec.get(k) is None]
    return [f"{who}: {', '.join(keys)} from the {end.radio.name} preset are planning values"
            ] if keys and end.radio else []


def _gaps(dev: _End, other: _End | None) -> list[str]:
    """What the result leaves out, or takes on trust."""
    out = []
    if dev.tx_dbm is not None and dev.peak_gain_dbi is None:
        out.append("device: no realized_gain_dbi or directivity_dbi, so no peak EIRP: no EIRP "
                   "limit is checked, and exposure uses the conducted power alone")
    a, b = dev.radio, other.radio if other else None
    if a and b and a.preset != b.preset:
        out.append(f"{a.name} and {b.name} share spectrum; whether they decode each other is "
                   "not checked")
    return out


def _budget(device: dict, peer: dict | None, path: _Path, fade: float,
            separation_mm: float | None, duty: float) -> dict:
    dev = _resolve_end(device, "device")
    assumptions = _assumed(dev, device, "device")
    links, other = [], None
    if peer is not None:
        other = _resolve_end(peer, "peer")
        assumptions += _assumed(other, peer, "peer")
        links = [_direction(dev, other, path, fade, "device to peer"),
                 _direction(other, dev, path, fade, "peer to device")]
    elif path.distance_m is not None or path.given_loss_db is not None:
        msg = ("a distance or path loss needs a peer: {'radio' or 'tx_dbm' + 'sensitivity_dbm', "
              "'total_efficiency'}")
        raise RfInputError(msg)
    exposure = None
    if separation_mm is not None:
        f = dev.centre_hz(True)
        if dev.tx_dbm is None or f is None:
            msg = "separation_mm needs the device's tx_dbm and a radio or frequency_hz"
            raise RfInputError(msg)
        eirp = dev.eirp_dbm()
        exposure = exposure_screen(dev.tx_dbm - dev.cable_loss_db, f, separation_mm, duty,
                                   None if eirp is None else eirp - 2.15)
    graded = [m["closed"] for m in links if m["closed"] is not None]
    reaches = [m["range_m"] for m in links if "range_m" in m]
    return {"ok": True, "link_closed": all(graded) if graded else None,
            "two_way_range_m": min(reaches) if len(reaches) == 2 else None,
            "device": _end_report(dev), "peer": _end_report(other) if other else None,
            "links": links, "device_losses": _losses(dev), "exposure": exposure,
            "findings": _findings(dev, links, exposure),
            "path": {"model": path.model, "exponent": path.exponent,
                     "wall_loss_db": path.wall_loss_db, "fade_margin_db": fade},
            "assumptions": assumptions + _gaps(dev, other)}


_BASIS = {
    "trp_dbm, tis_dbm, peak_eirp_dbm": "exact in the figures given",
    "free_space path loss": "exact, line of sight with nothing near the path",
    "log_distance, indoor, range_m": "planning estimate; buildings differ by 8 dB or more",
    "link gains": "orientation-averaged (the efficiency), not the peak: a fixed, aimed pair "
                  "does better, a null worse",
    "exposure": "screening threshold, not a compliance result",
}


def rf_link_budget(device: dict, peer: dict | None = None, distance_m: float | None = None,
                   path_model: str = "free_space", path_exponent: float | None = None,
                   wall_loss_db: float = 0.0, path_loss_db: float | None = None,
                   fade_margin_db: float = 10.0, separation_mm: float | None = None,
                   tx_duty: float = 1.0) -> dict:
    """Estimate the TRP, TIS, range and link margin an antenna efficiency gives the radio.

    Arithmetic, no solver.
    device, and peer for a link: {"radio": preset name or radio dict as in
    check_rf_coexistence (or "tx_dbm", "sensitivity_dbm", "frequency_hz"),
    "total_efficiency": 0..1 as a field solve returns it (or "radiation_efficiency" with
    "s11_db", or "realized_gain_dbi" with "directivity_dbi"), "desense_db", "body_loss_db",
    "cable_loss_db"}. Leave body_loss_db out when the efficiency was solved with the body
    in place.
    Path: distance_m with path_model free_space | log_distance (needs path_exponent) |
    indoor (exponent 3, plus wall_loss_db for all walls), or path_loss_db. Without either
    the range is still returned. fade_margin_db is kept in hand in both.
    separation_mm: distance to the body, adds the FCC low-power SAR exclusion arithmetic
    ((mW/mm)*sqrt(GHz) <= 3.0, an old-KDB screening figure to verify), at tx_duty.

    Returns device and peer {trp_dbm, tis_dbm, peak_eirp_dbm, power_limits (2.4 GHz only,
    and only with a gain)}, links (each way: max path loss, margin_db, range_m),
    two_way_range_m, device_losses ranked, exposure, findings ranked worst first,
    assumptions, and basis (which numbers are exact and which are estimates). NFC is
    refused: it is near field."""
    try:
        path = _resolve_path(path_model, path_exponent, wall_loss_db, distance_m, path_loss_db)
        fade = number(fade_margin_db, "fade_margin_db", 0, 60)
        duty = number(tx_duty, "tx_duty", 1e-6, 1, "a fraction of the time")
        if separation_mm is not None:
            separation_mm = number(separation_mm, "separation_mm", 0, 1e4)
        out = _budget(device, peer, path, fade, separation_mm, duty)
    except RfInputError as exc:
        return {"ok": False, "error": str(exc)}
    return {**{k: v for k, v in out.items() if v is not None or k == "link_closed"},
            "basis": dict(_BASIS)}
