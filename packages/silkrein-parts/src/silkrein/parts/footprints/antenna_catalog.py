"""Chip / ceramic / flex antenna identification catalog (SR-1100 — lane A1 of SR-584).

A ceramic chip antenna is the one part where **selection and RF design are the
same decision**: the host PCB's ground plane is half the radiator, every
datasheet gain figure is quoted on the vendor's own evaluation board, and the
vendor's copper-free rectangle is the actual specification. None of that fits
the parametric-search shape ``footprints/triage.py`` uses for ordinary parts,
and none of it was recorded anywhere in this repo — ``grep -ri "chip antenna"``
over ``kicad_mcp/`` returned nothing when SR-1100 was filed.

This module is the *identification* layer only. It answers "which sourceable
chip antennas cover this band, fit this package length, and need at most this
much cleared copper" from a **curated, offline** seed file
(``data/chip_antennas.json``) whose every number was transcribed from a vendor
document fetched on the date the entry records. It does **not** assess the
antenna on a given board (lane B of SR-584, blocked on SR-593) and does not place
or enforce a keepout (lane C — :mod:`~..analysis.antenna_rules` /
:mod:`~..authoring.antenna_keepout` already own that mechanism and will consume
:attr:`ChipAntenna.ground_clearance` once a chip-antenna footprint exists).

Why its own schema, not ``wireless_modules.json``'s
---------------------------------------------------
SR-584 proposed reusing the wireless-module shape. Its fields are
``id, vendor, silicon, kind, protocols, band, dev_kits, ecosystems, modules``
plus one *file-level* ``provenance`` string — nothing a keepout rule can match
against and no per-entry citation. The failure mode that matters here is a
plausible, fabricated clearance rectangle silently passing
``antenna_keepout_matches_footprint`` and shipping, so provenance is
**per entry** (``source``, ``verified``, ``verified_on``, ``datasheet.url``),
and an unknown value is ``null``, never a guess. Same discipline as
``analysis/data/antenna_reference_substrates.json`` (SR-745).

Authoritative vs advisory
-------------------------
* **Authoritative** (a downstream rule may act on them): ``bands[].f_low_mhz`` /
  ``f_high_mhz``, ``package_mm``, ``ground_clearance_mm`` (``length_mm`` is
  measured parallel to the antenna body's long axis, ``width_mm`` perpendicular;
  ``all_layers`` is ``null`` unless the document states the layer scope),
  ``impedance_ohm``, ``feed``, ``mounting.locations``.
* **Advisory** (EVB-conditional, must never be compared across boards): every
  gain / efficiency / return-loss number, which is why each band row carries a
  note naming the EVB, and ``evb.board_mm`` records the plane it was measured
  on; ``matching.evb_values`` are starting points every vendor says to re-tune.
"""
from __future__ import annotations

import functools
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "ANTENNA_TYPES",
    "CATALOG_PATH",
    "Band",
    "ChipAntenna",
    "Clearance",
    "Datasheet",
    "Dims",
    "Matching",
    "find_antennas",
    "load_catalog",
    "validate_catalog",
    "validate_entry",
]

CATALOG_PATH = Path(__file__).parent / "data" / "chip_antennas.json"

#: ``chip`` — an LTCC / ceramic block soldered to the host PCB and radiating
#: against its ground plane (the SR-584 subject). ``fpc`` — a flexible printed
#: dipole on a cable, ground-plane independent, no host keepout.
ANTENNA_TYPES = ("chip", "fpc")

_TYPE_ALIASES = {
    "chip": "chip", "ceramic": "chip", "ceramicchip": "chip", "chipantenna": "chip",
    "ltcc": "chip", "smd": "chip",
    "fpc": "fpc", "flex": "fpc", "flexible": "fpc", "film": "fpc", "fpcantenna": "fpc",
}

#: Query tokens that name a service rather than a frequency, mapped to a
#: representative frequency (MHz) that is then tested for containment in an
#: entry's band ranges. Containment, not string matching, so ``"ble"`` finds a
#: part whose band is named "2.4 GHz ISM (Bluetooth / WLAN)" and ``"gps"``
#: finds the GNSS L1 entry without every author having to spell every alias.
_SERVICE_MHZ = {
    "ble": 2440, "bluetooth": 2440, "wifi": 2440, "wlan": 2440, "zigbee": 2440,
    "thread": 2440, "ism24": 2440, "24ghz": 2440,
    "wifi5": 5500, "wlan5": 5500, "5ghz": 5500,
    "gps": 1575.42, "gnss": 1575.42, "galileo": 1575.42, "beidou": 1561.098,
    "glonass": 1602.0, "l1": 1575.42,
    "lora": 915, "lorawan": 915, "sigfox": 868, "nbiot": 900,
    "ism868": 868, "ism915": 915, "868": 868, "915": 915,
    # SR-2190: cellular lanes. One representative DOWNLINK-centre frequency per
    # 3GPP band, so ``"LTE B20"`` / ``"lte800"`` test containment the same way
    # ``"ble"`` does. A multi-band word ("lte", "cellular") has no single
    # frequency and is deliberately absent — it falls through to the band-name
    # substring match, which every cellular entry's band names carry.
    "lteb12": 737, "lte700": 740, "lteb13": 751, "lteb28": 780,
    "lteb20": 806, "lte800": 806, "lteb5": 881, "lte850": 881,
    "lteb8": 942, "lte900": 942, "lteb3": 1842, "lte1800": 1842,
    "lteb2": 1960, "lte1900": 1960, "lteb25": 1962, "lteb4": 2132,
    "lteb66": 2155, "lteb1": 2140, "lte2100": 2140, "lteb7": 2655,
    "lte2600": 2655, "lteb40": 2350, "lteb41": 2593,
}
#: Tokens meaning "anything below 1 GHz".
_SUBGHZ_TOKENS = {"subghz", "sub1ghz", "sub1g", "lpwan", "below1ghz"}

_NUM_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*(ghz|mhz|g|m)?\s*$")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LCSC_RE = re.compile(r"^C\d+$")


def _norm(s: Any) -> str:
    """Fold a token for matching: lowercase alphanumerics only, so
    ``"Wi-Fi"``/``"wifi"``, ``"2.4 GHz"``/``"24ghz"`` compare equal."""
    return "".join(c for c in str(s).lower() if c.isalnum())


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Band:
    """One operating band with the vendor's EVB-conditional numbers."""
    name: str
    f_low_mhz: float
    f_high_mhz: float
    center_mhz: float | None = None
    peak_gain_dbi: float | None = None
    average_gain_dbi: float | None = None
    efficiency_pct: float | None = None
    return_loss_db_min: float | None = None
    vswr: float | None = None
    note: str | None = None

    def contains(self, f_mhz: float) -> bool:
        return self.f_low_mhz <= f_mhz <= self.f_high_mhz


@dataclass(frozen=True)
class Dims:
    length: float
    width: float
    height: float


@dataclass(frozen=True)
class Clearance:
    """The vendor's copper-free rectangle. ``length_mm`` runs parallel to the
    antenna body's long axis, ``width_mm`` perpendicular to it."""
    length_mm: float
    width_mm: float
    all_layers: bool | None = None
    note: str | None = None

    @property
    def area_mm2(self) -> float:
        return self.length_mm * self.width_mm


@dataclass(frozen=True)
class Matching:
    required: bool | None = None
    topology: str | None = None
    evb_values: str | None = None
    #: How ``evb_values`` is ordered: ``"source_to_antenna"`` (the default —
    #: as the datasheet draws it, feed line first) or ``"antenna_to_source"``.
    #: SR-2251 cascades the elements in this order; a reversed tee is a
    #: different network.
    evb_values_order: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class Datasheet:
    url: str
    title: str | None = None
    doc_id: str | None = None
    revision: str | None = None
    date: str | None = None


@dataclass(frozen=True)
class ChipAntenna:
    """One catalog entry. Required fields are the identification minimum;
    everything else defaults to "unknown" rather than a placeholder value."""
    id: str
    mpn: str
    manufacturer: str
    antenna_type: str
    bands: tuple[Band, ...]
    package_mm: Dims
    datasheet: Datasheet
    source: str
    verified: bool
    aliases: tuple[str, ...] = ()
    series: str | None = None
    description: str | None = None
    impedance_ohm: float | None = None
    ground_clearance: Clearance | None = None
    ground_clearance_note: str | None = None
    evb: dict | None = None
    matching: Matching | None = None
    feed: dict | None = None
    mounting: dict | None = None
    max_power_w: float | None = None
    operating_temp_c: tuple[float, float] | None = None
    supplier_ids: dict = field(default_factory=dict)
    lifecycle: str | None = None
    verified_on: str | None = None
    notes: tuple[str, ...] = ()
    raw: dict = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_dict(cls, d: dict) -> ChipAntenna:
        """Build from a seed-file dict. Validate with :func:`validate_entry`
        first — this constructor trusts its input."""
        gc = d.get("ground_clearance_mm")
        m = d.get("matching")
        temp = d.get("operating_temp_c")
        return cls(
            id=d["id"], mpn=d["mpn"], manufacturer=d["manufacturer"],
            antenna_type=d["antenna_type"],
            bands=tuple(Band(**{k: v for k, v in b.items() if k in Band.__dataclass_fields__})
                        for b in d["bands"]),
            package_mm=Dims(**d["package_mm"]),
            datasheet=Datasheet(**{k: v for k, v in d["datasheet"].items()
                                   if k in Datasheet.__dataclass_fields__}),
            source=d["source"], verified=bool(d["verified"]),
            aliases=tuple(d.get("aliases") or ()),
            series=d.get("series"), description=d.get("description"),
            impedance_ohm=d.get("impedance_ohm"),
            ground_clearance=Clearance(**gc) if gc else None,
            ground_clearance_note=d.get("ground_clearance_note"),
            evb=d.get("evb"),
            matching=Matching(**{k: v for k, v in m.items()
                                 if k in Matching.__dataclass_fields__}) if m else None,
            feed=d.get("feed"), mounting=d.get("mounting"),
            max_power_w=d.get("max_power_w"),
            operating_temp_c=tuple(temp) if temp else None,
            supplier_ids=dict(d.get("supplier_ids") or {}),
            lifecycle=d.get("lifecycle"), verified_on=d.get("verified_on"),
            notes=tuple(d.get("notes") or ()),
            raw=d,
        )

    @property
    def clearance_area_mm2(self) -> float | None:
        return self.ground_clearance.area_mm2 if self.ground_clearance else None

    @property
    def all_names(self) -> tuple[str, ...]:
        return (self.mpn, *self.aliases)

    def covers(self, f_mhz: float) -> bool:
        return any(b.contains(f_mhz) for b in self.bands)


# ---------------------------------------------------------------------------
# Validation — the seed file is only worth what this refuses
# ---------------------------------------------------------------------------

_REQUIRED = ("id", "mpn", "manufacturer", "antenna_type", "bands", "package_mm",
             "datasheet", "source", "verified")
_BAND_OPTIONAL_NUMERIC = ("center_mhz", "peak_gain_dbi", "average_gain_dbi",
                          "efficiency_pct", "return_loss_db_min", "vswr")


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pos(v: Any) -> bool:
    return _is_num(v) and v > 0


def _check_identity(d: dict, ident: str, p: list[str]) -> None:
    if not _ID_RE.match(d["id"]):
        p.append(f"{ident}: id must be a lowercase slug")
    if d["antenna_type"] not in ANTENNA_TYPES:
        p.append(f"{ident}: antenna_type {d['antenna_type']!r} not in {ANTENNA_TYPES}")
    p.extend(f"{ident}: {k} must be a non-empty string"
             for k in ("mpn", "manufacturer", "source")
             if not isinstance(d[k], str) or not d[k].strip())
    if not isinstance(d["verified"], bool):
        p.append(f"{ident}: verified must be a bool")
    vo = d.get("verified_on")
    if vo is not None and not (isinstance(vo, str) and _DATE_RE.match(vo)):
        p.append(f"{ident}: verified_on must be YYYY-MM-DD")
    if d["verified"] and not vo:
        p.append(f"{ident}: verified entries must record verified_on")
    if not isinstance(d.get("aliases", []), list):
        p.append(f"{ident}: aliases must be a list")


def _check_band(b: Any, tag: str, p: list[str]) -> None:
    if not isinstance(b, dict):
        p.append(f"{tag} must be an object")
        return
    if not isinstance(b.get("name"), str) or not b["name"].strip():
        p.append(f"{tag}: name required")
    lo, hi = b.get("f_low_mhz"), b.get("f_high_mhz")
    if not _pos(lo) or not _pos(hi):
        p.append(f"{tag}: f_low_mhz / f_high_mhz must be positive numbers")
    elif hi < lo:
        p.append(f"{tag}: f_high_mhz {hi} < f_low_mhz {lo}")
    for k in _BAND_OPTIONAL_NUMERIC:
        v = b.get(k)
        if v is not None and not _is_num(v):
            p.append(f"{tag}: {k} must be a number or null")
    c = b.get("center_mhz")
    if _is_num(c) and _pos(lo) and _pos(hi) and not (lo <= c <= hi):
        p.append(f"{tag}: center_mhz {c} outside [{lo}, {hi}]")
    e = b.get("efficiency_pct")
    if _is_num(e) and not (0 < e <= 100):
        p.append(f"{tag}: efficiency_pct {e} not in (0, 100]")
    v = b.get("vswr")
    if _is_num(v) and v < 1:
        p.append(f"{tag}: vswr {v} < 1")
    rl = b.get("return_loss_db_min")
    if _is_num(rl) and rl <= 0:
        p.append(f"{tag}: return_loss_db_min is a positive magnitude (dB), got {rl}")


def _check_bands(d: dict, ident: str, p: list[str]) -> None:
    bands = d["bands"]
    if not isinstance(bands, list) or not bands:
        p.append(f"{ident}: bands must be a non-empty list")
        return
    for i, b in enumerate(bands):
        _check_band(b, f"{ident}: bands[{i}]", p)


def _check_geometry(d: dict, ident: str, p: list[str]) -> None:
    pk = d["package_mm"]
    if not isinstance(pk, dict) or any(not _pos(pk.get(k)) for k in ("length", "width", "height")):
        p.append(f"{ident}: package_mm needs positive length / width / height")

    gc = d.get("ground_clearance_mm")
    if gc is not None:
        if (not isinstance(gc, dict) or not _pos(gc.get("length_mm"))
                or not _pos(gc.get("width_mm"))):
            p.append(f"{ident}: ground_clearance_mm needs positive length_mm / width_mm (or null)")
        elif gc.get("all_layers") not in (None, True, False):
            p.append(f"{ident}: ground_clearance_mm.all_layers must be true / false / null")
    elif d["antenna_type"] == "chip" and not d.get("ground_clearance_note"):
        p.append(f"{ident}: a chip antenna with no ground_clearance_mm must say why "
                 "in ground_clearance_note")


def _check_electrical(d: dict, ident: str, p: list[str]) -> None:
    ds = d["datasheet"]
    url = ds.get("url") if isinstance(ds, dict) else None
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        p.append(f"{ident}: datasheet.url must be an http(s) URL")

    imp = d.get("impedance_ohm")
    if imp is not None and not _pos(imp):
        p.append(f"{ident}: impedance_ohm must be positive or null")
    mp = d.get("max_power_w")
    if mp is not None and not _pos(mp):
        p.append(f"{ident}: max_power_w must be positive or null")
    temp = d.get("operating_temp_c")
    if temp is not None and not (isinstance(temp, list) and len(temp) == 2
                                 and all(_is_num(t) for t in temp) and temp[0] < temp[1]):
        p.append(f"{ident}: operating_temp_c must be [min, max] with min < max")

    m = d.get("matching")
    if m is not None:
        if not isinstance(m, dict):
            p.append(f"{ident}: matching must be an object or null")
        elif m.get("required") not in (None, True, False):
            p.append(f"{ident}: matching.required must be true / false / null")
        elif m.get("evb_values_order") not in (None, "source_to_antenna",
                                               "antenna_to_source"):
            p.append(f"{ident}: matching.evb_values_order must be "
                     f"'source_to_antenna' / 'antenna_to_source' / null")


def _check_supply(d: dict, ident: str, p: list[str]) -> None:
    sids = d.get("supplier_ids")
    if sids is None:
        return
    if not isinstance(sids, dict):
        p.append(f"{ident}: supplier_ids must be an object")
        return
    for k, v in sids.items():
        if v is not None and (not isinstance(v, str) or not v.strip()):
            p.append(f"{ident}: supplier_ids.{k} must be a non-empty string or null")
    lc = sids.get("lcsc")
    if isinstance(lc, str) and not _LCSC_RE.match(lc):
        p.append(f"{ident}: supplier_ids.lcsc {lc!r} is not a C-number")
    if any(v for v in sids.values()) and not d.get("supplier_ids_note"):
        p.append(f"{ident}: supplier ids present but supplier_ids_note "
                 "(their provenance) missing")


def validate_entry(d: dict) -> list[str]:
    """Every way a seed entry can be wrong, as a list of messages (empty ==
    valid). Deliberately strict about *shape* and *sign*, deliberately silent
    about *plausibility* — a 7.29 dBi chip antenna on a 90 x 50 mm plane is a
    real datasheet number, and the place to argue with it is the ``note``."""
    ident = d.get("id", "<no id>")
    p: list[str] = [f"{ident}: missing required field {k!r}"
                    for k in _REQUIRED if k not in d or d[k] in (None, "", [], {})]
    if p:
        return p
    for check in (_check_identity, _check_bands, _check_geometry,
                  _check_electrical, _check_supply):
        check(d, ident, p)
    return p


def validate_catalog(doc: dict) -> list[str]:
    """File-level checks on top of :func:`validate_entry` for every entry."""
    p: list[str] = []
    if doc.get("schema_version") != 1:
        p.append(f"schema_version must be 1, got {doc.get('schema_version')!r}")
    if not isinstance(doc.get("provenance"), str) or not doc["provenance"].strip():
        p.append("file-level provenance string required")
    entries = doc.get("entries")
    if not isinstance(entries, list) or not entries:
        return [*p, "entries must be a non-empty list"]
    seen_ids: dict[str, int] = {}
    seen_names: dict[str, str] = {}
    for i, e in enumerate(entries):
        if not isinstance(e, dict):
            p.append(f"entries[{i}] is not an object")
            continue
        p.extend(validate_entry(e))
        eid = e.get("id")
        if eid in seen_ids:
            p.append(f"duplicate id {eid!r} at entries[{seen_ids[eid]}] and entries[{i}]")
        seen_ids[eid] = i
        for name in [e.get("mpn"), *(e.get("aliases") or [])]:
            n = _norm(name)
            if n in seen_names and seen_names[n] != eid:
                p.append(f"{eid}: name {name!r} already used by {seen_names[n]}")
            seen_names[n] = eid
    return p


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def _default_catalog() -> dict:
    """The shipped seed file, parsed once per process (the cache is this)."""
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def load_catalog(path: Path | None = None) -> dict:
    """Load (and cache) the seed file. Passing ``path`` bypasses the cache —
    that is the test seam for synthetic catalogs."""
    if path is not None:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return _default_catalog()


def _entries(doc: dict) -> list[ChipAntenna]:
    return [ChipAntenna.from_dict(e) for e in doc.get("entries", [])]


# ---------------------------------------------------------------------------
# Query
# ---------------------------------------------------------------------------

def _token_to_mhz(token: str) -> float | None:
    """``"2.4GHz"`` → 2440, ``"915"`` → 915, ``"0.868"`` → 868, ``"ble"`` →
    2440, ``"5GHz"`` → 5500, else None.

    Service aliases are consulted **before** the numeric parse: ``"5GHz"``
    names the 5150–5850 MHz WLAN band, and a literal 5000 MHz is contained in
    no antenna's range, so a band-name token must win over its face value.
    Bare numbers below 30 are read as GHz — no antenna in scope lives below
    30 MHz and nobody writes 2.4 meaning 2.4 MHz."""
    alias = _SERVICE_MHZ.get(_norm(token))
    if alias is not None:
        return alias
    m = _NUM_RE.match(token.lower())
    if m:
        v = float(m.group(1))
        unit = m.group(2)
        if unit in ("ghz", "g") or (unit is None and v < 30):
            v *= 1000.0
        return v
    return None


def _band_hit(
    entry: ChipAntenna, band: str | None, f_mhz: float | None,
) -> list[str] | None:
    """Names of the entry's bands that satisfy the band / frequency criteria,
    or None when the entry is excluded. No criteria ⇒ every band."""
    if band is None and f_mhz is None:
        return [b.name for b in entry.bands]
    hits: list[str] = []
    if f_mhz is not None:
        hits = [b.name for b in entry.bands if b.contains(f_mhz)]
        if not hits:
            return None
    if band is not None:
        tok = _norm(band)
        if tok in _SUBGHZ_TOKENS:
            names = [b.name for b in entry.bands if b.f_high_mhz < 1000]
        else:
            mhz = _token_to_mhz(band)
            if mhz is not None:
                names = [b.name for b in entry.bands if b.contains(mhz)]
            else:
                names = [b.name for b in entry.bands if tok and tok in _norm(b.name)]
        if not names:
            return None
        hits = [n for n in hits if n in names] if hits else names
        if not hits:
            return None
    return hits


def find_antennas(
    *,
    band: str | None = None,
    frequency_mhz: float | None = None,
    antenna_type: str | None = None,
    manufacturer: str | None = None,
    mpn: str | None = None,
    max_length_mm: float | None = None,
    max_clearance_area_mm2: float | None = None,
    verified_only: bool = False,
    limit: int = 10,
    catalog_path: Path | None = None,
) -> dict:
    """Filter the seed catalog. AND semantics across the given criteria;
    omitted criteria are ignored.

    * ``band`` — a frequency token (``"2.4GHz"``, ``"915"``, ``"1575MHz"``), a
      service name (``"ble"``, ``"gnss"``, ``"lora"``), ``"sub-ghz"``, or a
      substring of a band name. Frequency tokens test containment in the
      entry's ``[f_low, f_high]``.
    * ``frequency_mhz`` — exact containment test; combine with ``band`` freely.
    * ``antenna_type`` — ``"chip"`` (aliases ``ceramic``, ``ltcc``) or
      ``"fpc"`` (``flex``).
    * ``manufacturer`` / ``mpn`` — case-insensitive substring; ``mpn`` also
      searches aliases (legacy and superseded part numbers).
    * ``max_length_mm`` — package length ceiling.
    * ``max_clearance_area_mm2`` — ceiling on the vendor keepout area. An entry
      with **unknown** clearance is excluded by this filter, because "fits" is
      a claim the catalog cannot make for it.
    * ``verified_only`` — drop entries whose ``verified`` is false.

    Ranking is deterministic: verified first, then smallest known clearance
    area (unknown last), then id. Each match is the seed dict plus
    ``matched_bands`` and ``clearance_area_mm2``.
    """
    doc = load_catalog(catalog_path)
    want_type = _TYPE_ALIASES.get(_norm(antenna_type)) if antenna_type else None
    if antenna_type and want_type is None:
        return {"ok": False, "error": f"unknown antenna_type {antenna_type!r}; "
                                      f"use one of {ANTENNA_TYPES}",
                "count": 0, "matches": [], "provenance": doc.get("provenance", "")}
    if frequency_mhz is not None and frequency_mhz <= 0:
        return {"ok": False, "error": "frequency_mhz must be positive",
                "count": 0, "matches": [], "provenance": doc.get("provenance", "")}

    out: list[tuple[tuple, dict]] = []
    for e in _entries(doc):
        if want_type and e.antenna_type != want_type:
            continue
        if manufacturer and _norm(manufacturer) not in _norm(e.manufacturer):
            continue
        if mpn and not any(_norm(mpn) in _norm(n) for n in e.all_names):
            continue
        if max_length_mm is not None and e.package_mm.length > max_length_mm:
            continue
        area = e.clearance_area_mm2
        if max_clearance_area_mm2 is not None and (area is None or area > max_clearance_area_mm2):
            continue
        if verified_only and not e.verified:
            continue
        hits = _band_hit(e, band, frequency_mhz)
        if hits is None:
            continue
        row = dict(e.raw)
        row["matched_bands"] = hits
        row["clearance_area_mm2"] = area
        out.append(((0 if e.verified else 1, area if area is not None else math.inf, e.id), row))

    out.sort(key=lambda t: t[0])
    matches = [r for _, r in out]
    return {
        "ok": True,
        "count": len(matches),
        "query": {"band": band, "frequency_mhz": frequency_mhz, "antenna_type": want_type,
                  "manufacturer": manufacturer, "mpn": mpn, "max_length_mm": max_length_mm,
                  "max_clearance_area_mm2": max_clearance_area_mm2,
                  "verified_only": verified_only},
        "matches": matches[: max(1, int(limit))],
        "catalog_size": len(doc.get("entries", [])),
        "provenance": doc.get("provenance", ""),
    }
