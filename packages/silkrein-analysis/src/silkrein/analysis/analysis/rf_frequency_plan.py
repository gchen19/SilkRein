"""Radio bands by name: where each radio transmits, where it listens, and how well.

The table behind :mod:`.rf_system` (which signals land in which receiver) and
:mod:`.rf_link_budget` (TRP, TIS, range). A radio is a preset name such as
``"BLE"`` or ``"LTE B13"``, a preset with some figures replaced, or explicit
frequency ranges.

Two kinds of figure live here and are not worth the same:

* **Band edges and channel centres** are the standard's own and exact. Each row
  names the document it comes from.
* **TX power, noise figure, sensitivity and blocker tolerance** are planning
  values of a typical part. Every one that a result rests on is listed in that
  radio's ``assumed``; a datasheet figure replaces it.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, fields, replace
from typing import Any

__all__ = [
    "BAND_SOURCES", "PRESETS", "Radio", "RfInputError", "ktb_dbm", "number",
    "power_sum_dbm", "preset_names", "refuse_unknown", "resolve_radio",
]

_BOLTZMANN = 1.380649e-23
_T0_K = 290.0
MHZ = 1e6

_LTE = "3GPP TS 36.101 table 5.5-1"
_WIFI = "IEEE 802.11 annex E channel plan; FCC 47 CFR 15.247 / 15.407 band edges"
_IEEE154 = "IEEE 802.15.4 2450 MHz channel page 0"
BAND_SOURCES = {
    "2.4 GHz ISM": "ITU ISM band edges (no radio figures: give tx_dbm, nf_db, ...)",
    "BLE": "Bluetooth Core Specification vol. 6 part A (2402 + 2k MHz); ITU ISM band edges",
    "Wi-Fi 2.4 GHz": _WIFI, "Wi-Fi 5 GHz": _WIFI, "Wi-Fi 6 GHz": _WIFI,
    "Zigbee": _IEEE154, "Thread": _IEEE154,
    "GNSS L1": "ITU RNSS allocation 1559-1610 MHz; IS-GPS-200, Galileo OS SIS ICD, "
               "BeiDou B1I ICD, GLONASS ICD L1",
    "GNSS L5": "ITU RNSS allocation 1164-1215 MHz; IS-GPS-705, Galileo OS SIS ICD",
    "UWB": "IEEE 802.15.4 HRP UWB channels 5 and 9; FCC 47 CFR 15.519 (-41.3 dBm/MHz)",
    "LoRa": "LoRaWAN regional parameters RP002 (EU863-870, US902-928)",
    "NFC": "ISO/IEC 14443-2 (13.56 MHz carrier, 847.5 kHz subcarrier); ITU ISM edges",
    "LTE": _LTE,
    "NB-IoT": _LTE + "; TS 36.101 NB1/NB2 reference sensitivity",
}

#: Uplink (the device transmits), downlink (the device receives), in MHz.
_LTE_BANDS = {
    1: (1920, 1980, 2110, 2170), 2: (1850, 1910, 1930, 1990),
    3: (1710, 1785, 1805, 1880), 4: (1710, 1755, 2110, 2155),
    5: (824, 849, 869, 894), 7: (2500, 2570, 2620, 2690),
    8: (880, 915, 925, 960), 12: (699, 716, 729, 746),
    13: (777, 787, 746, 756), 14: (788, 798, 758, 768),
    17: (704, 716, 734, 746), 20: (832, 862, 791, 821),
    28: (703, 748, 758, 803), 66: (1710, 1780, 2110, 2200),
    71: (663, 698, 617, 652),
}

#: Largest signal at a receiver's port before it desenses. One generic pair for
#: every preset, because parts differ by 20 dB and a preset cannot know.
OUT_OF_BAND_BLOCKER_DBM = -30.0
IN_BAND_BLOCKER_DBM = -40.0

_PLANNING = ("tx_dbm", "nf_db", "bandwidth_hz", "sensitivity_dbm", "max_blocker_dbm",
             "max_inband_blocker_dbm")
_USER_KEYS = ("preset", "name", "tx_hz", "rx_hz", "tx_dbm", "nf_db", "bandwidth_hz",
              "sensitivity_dbm", "group", "full_duplex", "max_blocker_dbm",
              "max_inband_blocker_dbm", "rx_filter_db", "tx_noise_dbm_hz",
              "harmonic_dbm_mhz")


class RfInputError(ValueError):
    """An input the arithmetic cannot take. The tools return its text as ``error``."""


@dataclass(frozen=True)
class Radio:
    """One radio. Ranges are ``((lo_hz, hi_hz), ...)``; ``None`` means not known."""

    name: str
    tx_hz: tuple = ()
    rx_hz: tuple = ()
    channels: tuple = ()                 # (label, lo_hz, hi_hz) of each RX channel
    tx_dbm: float | None = None
    nf_db: float | None = None
    bandwidth_hz: float | None = None
    sensitivity_dbm: float | None = None
    max_blocker_dbm: float = OUT_OF_BAND_BLOCKER_DBM
    max_inband_blocker_dbm: float = IN_BAND_BLOCKER_DBM
    rx_filter_db: float = 0.0
    tx_noise_dbm_hz: float | None = None
    harmonic_dbm_mhz: float | dict | None = None
    group: str | None = None             # members never run at the same time
    full_duplex: bool = False
    near_field: bool = False
    preset: str | None = None
    source: str = "given"
    assumed: tuple = ()

    def noise_dbm(self) -> float | None:
        """The receiver's own noise in its bandwidth, at 290 K."""
        if self.nf_db is None or self.bandwidth_hz is None:
            return None
        return ktb_dbm(self.bandwidth_hz) + self.nf_db

    def as_dict(self) -> dict:
        """The figures used, JSON-able, without the channel list."""
        out = {f.name: getattr(self, f.name) for f in fields(self)
               if f.name not in {"channels", "near_field"}}
        out["tx_hz"] = [list(r) for r in self.tx_hz]
        out["rx_hz"] = [list(r) for r in self.rx_hz]
        out["assumed"] = list(self.assumed)
        noise = self.noise_dbm()
        out["noise_dbm"] = None if noise is None else round(noise, 2)
        return {k: v for k, v in out.items() if v is not None}


def ktb_dbm(bandwidth_hz: float) -> float:
    """Thermal noise power at 290 K: -173.98 dBm in 1 Hz."""
    return 10 * math.log10(_BOLTZMANN * _T0_K * bandwidth_hz * 1e3)


def power_sum_dbm(levels: Iterable[float]) -> float | None:
    """Uncorrelated powers added; ``None`` for none."""
    total = sum(10 ** (v / 10) for v in levels)
    return 10 * math.log10(total) if total > 0 else None


def number(value: Any, what: str, lo: float | None = None, hi: float | None = None,
           why: str = "") -> float:
    """``value`` as a finite float inside ``[lo, hi]``, or a refusal naming it."""
    if (isinstance(value, bool) or not isinstance(value, int | float)
            or abs(value) > 1e300 or not math.isfinite(value)):
        msg = f"{what} must be a finite number, got {value!r}"
        raise RfInputError(msg)
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        span = f"{'-inf' if lo is None else lo:} .. {'inf' if hi is None else hi:}"
        msg = f"{what} = {value} is outside {span}" + (f": {why}" if why else "")
        raise RfInputError(msg)
    return float(value)


def refuse_unknown(given: dict, known: Iterable[str], what: str) -> None:
    """Refuse keys the reader would otherwise drop in silence."""
    known = list(known)
    extra = sorted(str(k) for k in given if k not in known)
    if extra:
        msg = f"{what}: unknown key(s) {', '.join(extra)}; known: {', '.join(known)}"
        raise RfInputError(msg)


def _mhz(*pairs: tuple[float, float]) -> tuple:
    return tuple((round(lo * MHZ), round(hi * MHZ)) for lo, hi in pairs)


def _channels(rows: Iterable[tuple[str, float, float]]) -> tuple:
    """``(label, centre_mhz, width_mhz)`` rows as ``(label, lo_hz, hi_hz)``."""
    return tuple((label, round((c - w / 2) * MHZ), round((c + w / 2) * MHZ))
                 for label, c, w in rows)


def _ble_channels() -> tuple:
    """RF channel k sits at 2402 + 2k MHz; 37, 38 and 39 are the advertising ones."""
    adv = {0: "37 (adv)", 12: "38 (adv)", 39: "39 (adv)"}
    rows = []
    data = 0
    for k in range(40):
        label = adv.get(k)
        if label is None:
            label, data = str(data), data + 1
        rows.append((label, 2402 + 2 * k, 1))
    return _channels(rows)


_ISM24 = _mhz((2400, 2483.5))
_WIFI5_CH = (*range(36, 65, 4), *range(100, 145, 4), *range(149, 166, 4))


def _short_range() -> list[Radio]:
    wifi = {"bandwidth_hz": 20e6, "nf_db": 6.0}
    u5 = _mhz((5150, 5350), (5470, 5850))
    u6 = _mhz((5925, 7125))
    rows = [
        Radio("BLE", _ISM24, _ISM24, _ble_channels(), tx_dbm=4.0, nf_db=8.0,
              bandwidth_hz=1e6, sensitivity_dbm=-96.0),
        Radio("Wi-Fi 2.4 GHz", _ISM24, _ISM24,
              _channels((str(n), 2407 + 5 * n, 20) for n in range(1, 14)),
              tx_dbm=18.0, sensitivity_dbm=-92.0, **wifi),
        Radio("Wi-Fi 5 GHz", u5, u5, _channels((str(n), 5000 + 5 * n, 20) for n in _WIFI5_CH),
              tx_dbm=17.0, sensitivity_dbm=-92.0, **wifi),
        Radio("Wi-Fi 6 GHz", u6, u6,
              _channels((str(n), 5950 + 5 * n, 20) for n in range(1, 234, 4)),
              tx_dbm=15.0, sensitivity_dbm=-91.0, **wifi),
    ]
    rows += [Radio(n, _ISM24, _ISM24,
                   _channels((str(k), 2405 + 5 * (k - 11), 2) for k in range(11, 27)),
                   tx_dbm=10.0, nf_db=8.0, bandwidth_hz=2e6, sensitivity_dbm=-100.0)
             for n in ("Zigbee", "Thread")]
    for ch, centre in ((5, 6489.6), (9, 7987.2)):
        band = _mhz((centre - 249.6, centre + 249.6))
        rows.append(Radio(f"UWB ch{ch}", band, band, tx_dbm=-14.3, nf_db=7.0,
                          bandwidth_hz=499.2e6, sensitivity_dbm=-93.0))
    for name, band, p in (("LoRa EU868", (863, 870), 14.0), ("LoRa US915", (902, 928), 20.0)):
        rows.append(Radio(name, _mhz(band), _mhz(band), tx_dbm=p, nf_db=6.0,
                          bandwidth_hz=125e3, sensitivity_dbm=-124.0))
    rows.append(Radio("2.4 GHz ISM", _ISM24, _ISM24))
    rows.append(Radio("NFC", _mhz((13.553, 13.567)), _mhz((12.7125, 14.4075)), near_field=True))
    return rows


def _gnss() -> list[Radio]:
    rx = {"nf_db": 2.0, "bandwidth_hz": 2.046e6, "sensitivity_dbm": -148.0}
    l1 = _channels([("BeiDou B1I", 1561.098, 4.092), ("GPS L1 C/A", 1575.42, 2.046),
                    ("Galileo E1", 1575.42, 4.092), ("GLONASS L1OF", 1601.71875, 8.3345)])
    l5 = _channels([("GPS L5 / Galileo E5a", 1176.45, 20.46), ("Galileo E5b", 1207.14, 20.46)])
    return [Radio("GNSS L1", (), _mhz((1559, 1610)), l1, **rx),
            Radio("GNSS L5", (), _mhz((1164, 1215)), l5,
                  **{**rx, "bandwidth_hz": 20.46e6})]


def _cellular() -> list[Radio]:
    rows = []
    for n, (ul, uh, dl, dh) in _LTE_BANDS.items():
        rows += [Radio(f"LTE B{n}", _mhz((ul, uh)), _mhz((dl, dh)), tx_dbm=23.0, nf_db=9.0,
                       bandwidth_hz=10e6, sensitivity_dbm=-94.0, group="cellular",
                       full_duplex=True),
                 Radio(f"NB-IoT B{n}", _mhz((ul, uh)), _mhz((dl, dh)), tx_dbm=23.0, nf_db=9.0,
                       bandwidth_hz=180e3, sensitivity_dbm=-108.2, group="cellular")]
    return rows


def _source_of(name: str) -> str:
    return BAND_SOURCES.get(name) or BAND_SOURCES[name.split()[0]]


#: Every preset by its canonical name.
PRESETS: dict[str, Radio] = {
    r.name: replace(r, preset=r.name, source=_source_of(r.name),
                    assumed=tuple(k for k in _PLANNING if getattr(r, k) is not None))
    for r in (*_short_range(), *_gnss(), *_cellular())}


def _key(name: str) -> str:
    """Letters and digits only, and "band 13" the same as "B13"."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\bband\s*(?=\d)", "b", name.lower()))


_ALIASES = {_key(n): n for n in PRESETS} | {
    "bluetooth": "BLE", "bluetoothle": "BLE", "24ism": "2.4 GHz ISM",
    "wifi24": "Wi-Fi 2.4 GHz", "wifi5": "Wi-Fi 5 GHz", "wifi6e": "Wi-Fi 6 GHz",
    "gpsl1": "GNSS L1", "gnssl1": "GNSS L1", "gpsl5": "GNSS L5",
    "eu868": "LoRa EU868", "us915": "LoRa US915",
    "loraeu868": "LoRa EU868", "lorawaneu868": "LoRa EU868", "lorawanus915": "LoRa US915",
    "uwb5": "UWB ch5", "uwb9": "UWB ch9"}
_VAGUE = {
    "wifi6": "'Wi-Fi 6' is a generation (802.11ax), not a band; say 'Wi-Fi 2.4 GHz', "
             "'Wi-Fi 5 GHz' or 'Wi-Fi 6 GHz'",
    "wifi": "name the band: 'Wi-Fi 2.4 GHz', 'Wi-Fi 5 GHz' or 'Wi-Fi 6 GHz'",
    "gnss": "name the band: 'GNSS L1' or 'GNSS L5'", "gps": "name the band: 'GNSS L1' or "
    "'GNSS L5'", "lte": "name the band, e.g. 'LTE B13'", "nbiot": "name the band, e.g. "
    "'NB-IoT B8'", "lora": "name the region: 'LoRa EU868' or 'LoRa US915'",
    "uwb": "name the channel: 'UWB ch5' or 'UWB ch9'"}


def preset_names() -> list[str]:
    """Canonical preset names, the LTE and NB-IoT bands folded into one entry each."""
    bands = "/".join(f"B{n}" for n in _LTE_BANDS)
    short = [n for n in PRESETS if not n.startswith(("LTE", "NB-IoT"))]
    return [*short, f"LTE {bands}", f"NB-IoT {bands}"]


def _preset(name: Any) -> Radio:
    if not isinstance(name, str):
        msg = f"a radio preset must be a string, got {name!r}"
        raise RfInputError(msg)
    key = _key(name)
    if key in _VAGUE:
        msg = f"radio {name!r} is ambiguous: {_VAGUE[key]}"
        raise RfInputError(msg)
    if key not in _ALIASES:
        msg = (f"unknown radio preset {name!r}; known: {', '.join(preset_names())}. "
               "Any other radio: {'name': ..., 'tx_hz': [lo, hi], 'rx_hz': [lo, hi]}")
        raise RfInputError(msg)
    return PRESETS[_ALIASES[key]]


def _ranges(value: Any, what: str) -> tuple:
    """``[lo, hi]`` or ``[[lo, hi], ...]`` in Hz; ``None`` or ``[]`` for no range."""
    if value is None or value == []:
        return ()
    rows = value if isinstance(value, list | tuple) else [value]
    if rows and not isinstance(rows[0], list | tuple):
        rows = [rows]
    out = []
    for row in rows:
        if not isinstance(row, list | tuple) or len(row) != 2:
            msg = f"{what} must be [lo_hz, hi_hz] or a list of such pairs, got {value!r}"
            raise RfInputError(msg)
        lo, hi = (number(v, what, 1e4, 3e11, "the unit is Hz, not MHz") for v in row)
        if lo >= hi:
            msg = f"{what}: {row!r} runs backwards or has no width"
            raise RfInputError(msg)
        out.append((lo, hi))
    return _merged(out)


def _merged(ranges: list) -> tuple:
    """Sorted, touching ranges joined, so one frequency is in one range."""
    out: list = []
    for lo, hi in sorted(ranges):
        if out and lo <= out[-1][1]:
            out[-1] = (out[-1][0], max(hi, out[-1][1]))
        else:
            out.append((lo, hi))
    return tuple(out)


_LIMITS = {"tx_dbm": (-60, 60), "nf_db": (0, 40), "bandwidth_hz": (1, 1e10),
           "sensitivity_dbm": (-190, -20), "max_blocker_dbm": (-120, 40),
           "max_inband_blocker_dbm": (-120, 40), "rx_filter_db": (0, 120),
           "tx_noise_dbm_hz": (-200, 0)}


def _harmonic_levels(value: Any, who: str) -> float | dict | None:
    what = f"{who}: harmonic_dbm_mhz"
    if not isinstance(value, dict):
        return None if value is None else number(value, what, -200, 30)
    out = {}
    for k, v in value.items():
        if not str(k).isdecimal() or int(k) < 2:
            msg = f"{what}: key {k!r} is not a harmonic order of 2 or more"
            raise RfInputError(msg)
        out[str(int(k))] = number(v, what, -200, 30)
    return out


def _overrides(spec: dict, name: str) -> dict:
    """The fields ``spec`` sets, checked."""
    out: dict[str, Any] = {k: number(spec[k], f"{name}: {k}", *_LIMITS[k])
                           for k in _LIMITS if spec.get(k) is not None}
    out |= {k: _ranges(spec[k], f"{name}: {k}") for k in ("tx_hz", "rx_hz") if k in spec}
    if "harmonic_dbm_mhz" in spec:
        out["harmonic_dbm_mhz"] = _harmonic_levels(spec["harmonic_dbm_mhz"], name)
    if "group" in spec:
        if spec["group"] is not None and not isinstance(spec["group"], str):
            msg = f"{name}: group must be a string or null, got {spec['group']!r}"
            raise RfInputError(msg)
        out["group"] = spec["group"] or None
    if "full_duplex" in spec:
        if not isinstance(spec["full_duplex"], bool):
            msg = f"{name}: full_duplex must be true or false, got {spec['full_duplex']!r}"
            raise RfInputError(msg)
        out["full_duplex"] = spec["full_duplex"]
    return out


def resolve_radio(spec: Any) -> Radio:
    """A :class:`Radio` from a preset name, ``{"preset": ..., overrides}`` or explicit
    ranges. Raises :class:`RfInputError` on anything it does not understand."""
    if isinstance(spec, str):
        return _preset(spec)
    if not isinstance(spec, dict):
        msg = f"a radio is a preset name or a dict, got {spec!r}"
        raise RfInputError(msg)
    base = _preset(spec["preset"]) if spec.get("preset") is not None else None
    name = spec.get("name") or (base.name if base else None)
    if not isinstance(name, str) or not name or "|" in name:
        msg = f"radio {spec!r} needs a name (a string without '|') or a preset"
        raise RfInputError(msg)
    refuse_unknown(spec, _USER_KEYS, f"radio {name!r}")
    given = _overrides(spec, name)
    if base is None:
        base = Radio(name, assumed=("max_blocker_dbm", "max_inband_blocker_dbm"))
    radio = replace(base, **{**given, "name": name},
                    assumed=tuple(k for k in base.assumed if k not in given))
    if not radio.tx_hz and not radio.rx_hz:
        hint = f"; for the built-in one give 'preset': {name!r}" if _key(name) in _ALIASES else ""
        msg = f"radio {name!r} has neither tx_hz nor rx_hz{hint}"
        raise RfInputError(msg)
    if "rx_hz" in given:
        kept = tuple(c for c in base.channels
                     if any(c[1] < hi and c[2] > lo for lo, hi in radio.rx_hz))
        radio = replace(radio, channels=kept)
    return radio
