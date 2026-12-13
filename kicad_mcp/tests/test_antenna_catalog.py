"""Issue SR-1100 (lane A1 of SR-584) — chip / ceramic antenna catalog.

Three things are gated here, in the order the issue asked for them:

1. **Every seed entry validates** — positive frequencies and dimensions, an
   http(s) datasheet URL, per-entry provenance, a ``verified_on`` date behind
   every ``verified: true``, supplier ids only with a note saying where they
   came from. The seed file is worth exactly what :func:`validate_entry`
   refuses, so the negative cases are pinned too.
2. **The query API filters** — band tokens (frequency, service alias,
   ``sub-ghz``), type aliases, length and keepout-area ceilings, MPN/alias
   lookup, deterministic ranking.
3. **Coverage** — the seed spans 2.4 GHz, sub-GHz and GNSS across several
   vendors, and includes both a chip and an FPC entry, so a consumer lane
   (A3 board-size ranking, B1 S-parameter ingest) has something to exercise.

The MCP seam is in ``test_antenna_catalog_mcp.py``.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.footprints.antenna_catalog import (
    ANTENNA_TYPES,
    CATALOG_PATH,
    ChipAntenna,
    find_antennas,
    load_catalog,
    validate_catalog,
    validate_entry,
)

_DOC = load_catalog()
_IDS = [e["id"] for e in _DOC["entries"]]


# --- 1. seed integrity -------------------------------------------------------

def test_catalog_file_loads_with_provenance():
    assert CATALOG_PATH.exists()
    assert _DOC["schema_version"] == 1
    assert _DOC["entries"]
    assert "2026-09-06" in _DOC["provenance"]      # the fetch date is part of the caveat


def test_catalog_has_no_file_level_problems():
    assert validate_catalog(_DOC) == []


@pytest.mark.parametrize("entry_id", _IDS)
def test_every_seed_entry_validates(entry_id):
    entry = next(e for e in _DOC["entries"] if e["id"] == entry_id)
    assert validate_entry(entry) == []
    # and the dataclass round-trips it
    a = ChipAntenna.from_dict(entry)
    assert a.id == entry_id and a.bands and a.package_mm.length > 0
    assert a.datasheet.url.startswith("http")
    # Two fetch campaigns so far: the SR-1100 seed and the SR-2190 cellular rows.
    assert a.verified and a.verified_on in ("2026-09-06", "2026-10-24")
    assert a.verified_on == entry["verified_on"]


@pytest.mark.parametrize("entry_id", _IDS)
def test_every_seed_entry_names_its_fetch_method(entry_id):
    """Provenance must say HOW the values were read, not just that they were.
    ``webfetch_fabricates_datasheet_pinouts`` is a known failure mode; the
    defence is a source string a reviewer can re-run."""
    entry = next(e for e in _DOC["entries"] if e["id"] == entry_id)
    src = entry["source"]
    # The fetch date in the source string is the entry's own `verified_on`
    # (2026-09-06 for the SR-1100 seed, 2026-10-24 for the SR-2190 cellular rows).
    assert entry["verified_on"] in src
    assert any(tok in src for tok in ("pdftotext", "curl", "raster"))


def test_ids_mpns_and_aliases_unique():
    assert len(_IDS) == len(set(_IDS))
    names = [e["mpn"] for e in _DOC["entries"]]
    names += [a for e in _DOC["entries"] for a in e.get("aliases", [])]
    folded = [n.lower() for n in names]
    assert len(folded) == len(set(folded))


def test_chip_entries_without_a_clearance_say_why():
    for e in _DOC["entries"]:
        if e["antenna_type"] == "chip" and e.get("ground_clearance_mm") is None:
            assert e.get("ground_clearance_note"), e["id"]


def test_supplier_ids_are_never_silent():
    """An LCSC number is either absent or carries a note naming where it came
    from — never a bare, unsourced C-number (SR-1100: 'do not fabricate')."""
    for e in _DOC["entries"]:
        sids = e.get("supplier_ids") or {}
        if any(sids.values()):
            assert e.get("supplier_ids_note"), e["id"]


def test_seed_coverage_spans_the_three_bands_and_both_types():
    assert len(_IDS) >= 8
    assert {e["antenna_type"] for e in _DOC["entries"]} == set(ANTENNA_TYPES)
    ids_24 = {m["id"] for m in find_antennas(band="2.4GHz", limit=50)["matches"]}
    ids_sub = {m["id"] for m in find_antennas(band="sub-ghz", limit=50)["matches"]}
    ids_gnss = {m["id"] for m in find_antennas(band="gnss", limit=50)["matches"]}
    assert len(ids_24) >= 5 and len(ids_sub) >= 3 and len(ids_gnss) >= 1
    assert not (ids_24 & ids_gnss)
    vendors = {e["manufacturer"].split()[0] for e in _DOC["entries"]}
    assert {"Johanson", "Abracon", "Taiyo", "Antenova", "Molex"} <= vendors


def test_cellular_lanes_have_at_least_two_parts_each():
    """SR-2190: the antenna eval asked for 1.710-2.170 GHz (LTE B1-B4) and
    698-960 MHz (B12/B13/B5/B8/B20) and got 0 and 1 matches. Each lane now
    has at least two parts whose datasheets were fetched, and a dual-lane
    part answers both; the catalog's one sub-GHz corner part (SR4C033,
    791-960) still does not reach 698."""
    def ids(**kw):
        return {m["id"] for m in find_antennas(limit=50, **kw)["matches"]}
    mid = ids(frequency_mhz=1800) & ids(frequency_mhz=2170)
    low = ids(frequency_mhz=698) & ids(frequency_mhz=960)
    assert len(mid) >= 2, mid
    assert len(low) >= 2, low
    assert {"taoglas-pa-710-a", "ignion-nn03-310"} <= (mid & low)
    assert "antenova-sr4c033" not in low
    # The LTE band tokens resolve to downlink centres and test containment.
    assert "taoglas-pa-710-a" in ids(band="LTE B20")
    assert "johanson-0830at54a2200001e" in ids(band="lte-b3")
    # The narrow 1965-2040 MHz part answers a frequency inside it and no
    # downlink-centre token (1960 for B2 and 2140 for B1 both fall outside).
    assert "johanson-2000at18a0075001e" in ids(frequency_mhz=2000) - ids(band="lte1800")
    assert "johanson-2000at18a0075001e" not in ids(band="LTE B1") | ids(band="LTE B2")
    # And the multi-band word matches on the band NAMES every cellular row carries.
    assert {"taoglas-pa-710-a", "ignion-nn03-310",
            "johanson-0830at54a2200001e"} <= ids(band="LTE")
    assert "johanson-2450at18a0100001e" not in ids(band="LTE")


# --- validate_entry negative cases --------------------------------------------

def _good() -> dict:
    return copy.deepcopy(_DOC["entries"][0])


def test_validate_rejects_missing_required_fields():
    for k in ("id", "mpn", "manufacturer", "antenna_type", "bands", "package_mm",
              "datasheet", "source", "verified"):
        e = _good()
        del e[k]
        probs = validate_entry(e)
        assert probs and k in probs[0], (k, probs)


def test_validate_rejects_non_positive_frequency_and_inverted_range():
    e = _good()
    e["bands"][0]["f_low_mhz"] = 0
    assert any("positive" in p for p in validate_entry(e))
    e = _good()
    e["bands"][0]["f_low_mhz"], e["bands"][0]["f_high_mhz"] = 2500, 2400
    assert any("<" in p for p in validate_entry(e))


def test_validate_rejects_non_positive_dimensions():
    for k in ("length", "width", "height"):
        e = _good()
        e["package_mm"][k] = -1
        assert any("package_mm" in p for p in validate_entry(e))
    e = _good()
    e["ground_clearance_mm"]["width_mm"] = 0
    assert any("ground_clearance_mm" in p for p in validate_entry(e))


def test_validate_rejects_bad_url_and_missing_provenance():
    e = _good()
    e["datasheet"]["url"] = "johansontechnology.com/x.pdf"
    assert any("http" in p for p in validate_entry(e))
    e = _good()
    e["source"] = "   "
    assert any("source" in p for p in validate_entry(e))
    e = _good()
    e["verified_on"] = None
    assert any("verified_on" in p for p in validate_entry(e))


def test_validate_rejects_unknown_type_and_bad_lcsc():
    e = _good()
    e["antenna_type"] = "patch"
    assert any("antenna_type" in p for p in validate_entry(e))
    e = _good()
    e["supplier_ids"]["lcsc"] = "12345"
    assert any("C-number" in p for p in validate_entry(e))


def test_validate_rejects_unexplained_missing_clearance_on_chip():
    e = _good()
    e["ground_clearance_mm"] = None
    e.pop("ground_clearance_note", None)
    assert any("ground_clearance_note" in p for p in validate_entry(e))


def test_validate_catalog_flags_duplicates(tmp_path: Path):
    doc = copy.deepcopy(_DOC)
    doc["entries"].append(copy.deepcopy(doc["entries"][0]))
    probs = validate_catalog(doc)
    assert any("duplicate id" in p for p in probs)


# --- 2. query API --------------------------------------------------------------

def test_band_frequency_tokens_test_containment():
    for tok in ("2.4GHz", "2450", "2.45 GHz", "2440MHz"):
        ids = {m["id"] for m in find_antennas(band=tok, limit=50)["matches"]}
        assert "johanson-2450at18b0100001e" in ids, tok
        assert "johanson-1575at43a0040001e" not in ids, tok
    ids_915 = {m["id"] for m in find_antennas(band="915", limit=50)["matches"]}
    assert {"johanson-0915at43a0026001e", "johanson-0900at43a0070", "antenova-sr4c033"} <= ids_915
    assert "johanson-0868at43a0020001e" not in ids_915          # 858-878 does not contain 915
    ids_868 = {m["id"] for m in find_antennas(band="868", limit=50)["matches"]}
    assert {"johanson-0868at43a0020001e", "johanson-0900at43a0070", "antenova-sr4c033"} <= ids_868


def test_band_service_aliases_and_subghz():
    ble = {m["id"] for m in find_antennas(band="BLE", limit=50)["matches"]}
    assert ble == {m["id"] for m in find_antennas(band="wifi", limit=50)["matches"]}
    assert "taiyo-yuden-tsa5na2k2g45ns001t" in ble
    gnss = {m["id"] for m in find_antennas(band="GPS", limit=50)["matches"]}
    assert gnss == {"johanson-1575at43a0040001e"}
    sub = {m["id"] for m in find_antennas(band="Sub-GHz", limit=50)["matches"]}
    assert "antenova-sr4c033" in sub and "pulse-w3006" not in sub
    five = {m["id"] for m in find_antennas(band="5GHz", limit=50)["matches"]}
    assert {"pulse-w3006", "molex-146153-0050"} <= five


def test_matched_bands_names_only_the_bands_that_hit():
    r = find_antennas(band="5GHz", mpn="W3006")
    assert r["count"] == 1
    assert r["matches"][0]["matched_bands"] == ["5 GHz WLAN"]
    r = find_antennas(mpn="W3006")
    assert len(r["matches"][0]["matched_bands"]) == 2


def test_frequency_mhz_filter_and_combination_with_band():
    r = find_antennas(frequency_mhz=1575.42, limit=50)
    assert {m["id"] for m in r["matches"]} == {"johanson-1575at43a0040001e"}
    # band and frequency must both hold
    assert find_antennas(band="2.4GHz", frequency_mhz=915)["count"] == 0
    assert find_antennas(band="sub-ghz", frequency_mhz=915)["count"] >= 3
    assert find_antennas(frequency_mhz=-5)["ok"] is False


def test_antenna_type_filter_and_aliases():
    chips = find_antennas(antenna_type="ceramic", limit=50)
    assert chips["ok"] and chips["query"]["antenna_type"] == "chip"
    assert all(m["antenna_type"] == "chip" for m in chips["matches"])
    flex = find_antennas(antenna_type="flex", limit=50)
    assert {m["id"] for m in flex["matches"]} == {"molex-146153-0050"}
    assert find_antennas(antenna_type="patch")["ok"] is False


def test_max_length_filter():
    r = find_antennas(antenna_type="chip", max_length_mm=3.5, limit=50)
    assert r["count"] >= 4
    assert all(m["package_mm"]["length"] <= 3.5 for m in r["matches"])
    assert all(m["package_mm"]["length"] == 3.2 for m in r["matches"])


def test_max_clearance_area_excludes_unknown_clearance():
    r = find_antennas(band="2.4GHz", max_clearance_area_mm2=30.0, limit=50)
    ids = {m["id"] for m in r["matches"]}
    assert "taiyo-yuden-tsa5na2k2g45ns001t" in ids              # 6 x 5 = 30
    assert "johanson-2450at18b0100001e" in ids                  # 6.5 x 4 = 26
    assert "abracon-acag0301-2450-t" not in ids                 # clearance unknown → excluded
    assert "molex-146153-0050" not in ids                       # no keepout (null) → excluded
    assert "johanson-2450at43b100e-aec" not in ids              # 48.7
    assert all(m["clearance_area_mm2"] <= 30.0 for m in r["matches"])


def test_mpn_lookup_matches_aliases_and_legacy_numbers():
    r = find_antennas(mpn="AH316M245001-T")
    assert [m["id"] for m in r["matches"]] == ["taiyo-yuden-tsa5na2k2g45ns001t"]
    r = find_antennas(mpn="2450at18a100")
    assert [m["id"] for m in r["matches"]] == ["johanson-2450at18a0100001e"]
    r = find_antennas(mpn="SR4C033-L")
    assert [m["id"] for m in r["matches"]] == ["antenova-sr4c033"]


def test_manufacturer_filter():
    r = find_antennas(manufacturer="johanson", limit=50)
    assert r["count"] == 10          # 8 from the SR-1100 seed + 2 cellular rows (SR-2190)
    assert all("Johanson" in m["manufacturer"] for m in r["matches"])


def test_ranking_is_deterministic_verified_then_smallest_keepout(tmp_path: Path):
    doc = copy.deepcopy(_DOC)
    e = copy.deepcopy(doc["entries"][0])
    e["id"], e["mpn"], e["aliases"], e["verified"] = "zzz-unverified", "ZZZ-1", [], False
    e["ground_clearance_mm"] = {"length_mm": 1.0, "width_mm": 1.0, "all_layers": None, "note": None}
    doc["entries"].insert(0, e)
    path = tmp_path / "cat.json"
    path.write_text(json.dumps(doc))
    r = find_antennas(band="2.4GHz", limit=50, catalog_path=path)
    ids = [m["id"] for m in r["matches"]]
    assert ids[-1] == "zzz-unverified"          # unverified sorts last despite the 1 mm² keepout
    areas = [m["clearance_area_mm2"] for m in r["matches"][:-1]]
    known = [a for a in areas if a is not None]
    assert known == sorted(known)
    assert areas.index(None) == len(known) if None in areas else True
    assert r["matches"] == find_antennas(band="2.4GHz", limit=50, catalog_path=path)["matches"]
    assert find_antennas(band="2.4GHz", verified_only=True, limit=50,
                         catalog_path=path)["count"] == len(ids) - 1


def test_limit_and_result_shape():
    r = find_antennas(limit=3)
    assert r["ok"] and r["count"] == len(_IDS) and len(r["matches"]) == 3
    assert r["catalog_size"] == len(_IDS)
    assert r["provenance"]
    m = r["matches"][0]
    for k in ("id", "mpn", "manufacturer", "antenna_type", "bands", "package_mm",
              "datasheet", "source", "verified", "matched_bands", "clearance_area_mm2"):
        assert k in m


def test_clearance_area_property_and_all_layers_recorded_only_when_stated():
    ant = {ChipAntenna.from_dict(e).id: ChipAntenna.from_dict(e) for e in _DOC["entries"]}
    assert ant["antenova-sr4c033"].clearance_area_mm2 == pytest.approx(220.0)
    assert ant["antenova-sr4c033"].ground_clearance.all_layers is True
    assert ant["johanson-2450at43b100e-aec"].ground_clearance.all_layers is None
    assert ant["molex-146153-0050"].clearance_area_mm2 is None
    assert ant["johanson-0900at43a0070"].covers(868) and ant["johanson-0900at43a0070"].covers(915)
