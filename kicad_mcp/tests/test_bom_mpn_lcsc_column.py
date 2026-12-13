"""Issue SR-316 (MPN/LCSC half) — the BOM's Manufacturer/MPN/LCSC columns must fill.

The footprint half (SR-316) was closed by stamping a ``Footprint`` property onto
every symbol. The remaining gap: ``export_fab_package``'s ``jlcpcb`` / ``lcsc``
BOM variants shipped empty ``LCSC Part #`` / ``Manufacturer`` / ``MPN`` columns
even after a full part-sourcing resolve, because:

- ``resolve_circuit_mpns`` records the picked part's ``mpn`` / ``manufacturer``
  at the TOP LEVEL of each part dict, and nothing promoted those into the
  schematic symbol, so ``kicad-cli sch export bom`` had no field to read;
- ``annotate_lcsc_part_numbers`` already writes ``properties["LCSC"]`` (which
  DID flow to the BOM), but the two column families were never proven to fill
  together from the documented resolve → annotate → build → export chain.

The fix promotes the top-level sourcing keys into the KiCad-standard
``MPN`` / ``Manufacturer`` / ``Datasheet`` symbol properties in ``parse_spec``,
so the whole chain fills every vendor column. Tiers here mirror
``test_bom_footprint_column.py``:

1. unit — ``_promote_sourcing_props`` / ``parse_spec`` fold the keys, explicit
   ``properties`` win;
2. chain — real ``resolve_circuit_mpns`` (fake search) + real
   ``annotate_lcsc_part_numbers`` (fake backend) → ``build_project`` emits a
   ``.kicad_sch`` carrying MPN/Manufacturer/LCSC on each part;
3. end-to-end (needs kicad-cli) — the ``export_fab_package`` BOM path
   (``_export_bom_variant``) fills the ``lcsc`` and ``jlcpcb`` vendor columns.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.mpn_resolver import resolve_circuit_mpns
from kicad_mcp.authoring.pcb_writer import (
    _promote_sourcing_props,
    parse_spec,
)
from kicad_mcp.authoring.sch_extractor import _prop_value
from kicad_mcp.footprints.digikey import PartListing
from kicad_mcp.footprints.supply import annotate_lcsc_part_numbers


def _have_kicad_cli() -> bool:
    try:
        from kicad_mcp.cli import find_kicad_cli

        find_kicad_cli()
        return True
    except Exception:
        return False


need_kicad_cli = pytest.mark.skipif(
    not _have_kicad_cli(), reason="kicad-cli not found",
)


# --- fakes (real backend contracts, no network) -------------------------------

def _listing(mpn, *, manufacturer="Murata", unit_price=0.10, qty=1000,
             status="Active", package="0402"):
    """A real PartListing (the shape resolve_circuit_mpns consumes)."""
    return PartListing(
        mpn=mpn, digikey_pn=f"{mpn}-ND", manufacturer=manufacturer,
        description=f"{mpn} desc", unit_price=unit_price, currency="USD",
        quantity_available=qty, product_status=status,
        datasheet_url="http://ds/" + mpn,
        parameters={"Package / Case": package} if package else {},
    )


def _search_by_query(mapping):
    """Fake search_fn: keyword query -> a single deterministic listing."""
    def fn(keywords=None, *, limit=10, manufacturer=None):
        mpn, mfr = mapping.get(keywords, ("GEN-" + str(keywords), "ACME"))
        return ([_listing(mpn, manufacturer=mfr)], {"returned": 1})
    return fn


class _FakeLCSC:
    name = "lcsc"

    def __init__(self, mapping):
        self._mapping = mapping

    def available(self):
        return (True, "ok")

    def resolve_lcsc_id(self, query):
        code = self._mapping.get(query.part_number)
        if code:
            return code, {"source": "search", "matched_name": query.part_number}
        return None, {"source": "search", "hits": 0}


def _lcsc_factory(mapping):
    def make(name):
        assert name == "lcsc"
        return _FakeLCSC(mapping)
    return make


# --- a build_project-ready circuit that also carries resolver ``type`` keys ---

def _spec():
    return {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "type": "resistor"},
            {"ref": "C1", "value": "100nF", "footprint": "0805", "type": "capacitor"},
            {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "type": "NE555"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"], ["U1", "8"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["C1", "1"], ["U1", "2"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["U1", "1"]]},
        ],
    }


def _instance_prop(sch_path: Path, prop: str) -> dict[str, str]:
    """``{ref: <prop>-value}`` for every non-power symbol INSTANCE."""
    tree = sexpr.load(sch_path)
    out: dict[str, str] = {}
    for sym in tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        if sexpr.first(sym, "instances") is None:
            continue  # lib_symbols template, not an instance
        ref = _prop_value(sym, "Reference")
        if ref is None or ref.startswith("#"):
            continue
        out[ref] = _prop_value(sym, prop) or ""
    return out


# --- tier 1: unit ------------------------------------------------------------

def test_promote_folds_sourcing_keys():
    part = {"ref": "C1", "mpn": "GRM155", "manufacturer": "Murata",
            "datasheet_url": "http://ds"}
    merged = _promote_sourcing_props(part, {})
    assert merged == {"MPN": "GRM155", "Manufacturer": "Murata",
                      "Datasheet": "http://ds"}


def test_promote_does_not_mutate_input():
    props = {"Subsystem": "power"}
    merged = _promote_sourcing_props({"mpn": "X"}, props)
    assert props == {"Subsystem": "power"}          # untouched
    assert merged["MPN"] == "X" and merged["Subsystem"] == "power"


def test_explicit_property_wins_over_promotion():
    part = {"ref": "C1", "mpn": "AUTO", "manufacturer": "AutoCorp"}
    merged = _promote_sourcing_props(part, {"MPN": "HAND", "LCSC": "C1"})
    assert merged["MPN"] == "HAND"                   # hand-set field preserved
    assert merged["Manufacturer"] == "AutoCorp"      # unset one still promoted
    assert merged["LCSC"] == "C1"


def test_no_sourcing_keys_adds_nothing():
    assert _promote_sourcing_props({"ref": "R1"}, {"Role": "pullup"}) == {
        "Role": "pullup"}


def test_blank_sourcing_key_is_ignored():
    assert _promote_sourcing_props({"mpn": "  ", "manufacturer": ""}, {}) == {}


def test_parse_spec_promotes_into_partspec_properties():
    spec = _spec()
    spec["parts"][0]["mpn"] = "RC0603FR-0710KL"
    spec["parts"][0]["manufacturer"] = "Yageo"
    circuit = parse_spec(spec)
    r1 = next(p for p in circuit.parts if p.ref == "R1")
    assert r1.properties["MPN"] == "RC0603FR-0710KL"
    assert r1.properties["Manufacturer"] == "Yageo"
    # A part with no sourcing keys gets no phantom sourcing property.
    u1 = next(p for p in circuit.parts if p.ref == "U1")
    assert "MPN" not in u1.properties


# --- tier 2: full resolve -> annotate -> build chain -------------------------

@pytest.fixture(scope="module")
def built_from_chain(tmp_path_factory) -> dict:
    # 1. resolve MPNs (real resolver, fake search) -> top-level mpn/manufacturer
    annotated, mpn_rep = resolve_circuit_mpns(
        _spec(),
        search_fn=_search_by_query({
            "10k resistor": ("RC0603FR-0710KL", "Yageo"),
            "100nF capacitor": ("GRM155R71H104KE14D", "Murata"),
            "NE555": ("NE555DR", "Texas Instruments"),
        }),
    )
    # 2. annotate LCSC (real annotate, fake backend) -> properties["LCSC"]
    annotated, lcsc_rep = annotate_lcsc_part_numbers(
        annotated,
        backend_factory=_lcsc_factory({
            "RC0603FR-0710KL": "C25804",
            "GRM155R71H104KE14D": "C1525",
            "NE555DR": "C7593",
        }),
    )
    # 3. build the project from the annotated circuit
    out = tmp_path_factory.mktemp("mpn_bom") / "proj"
    result = build_project(annotated, out, project_name="mpn_bom")
    return {
        "out": out, "sch": out / "mpn_bom.kicad_sch", "result": result,
        "mpn_rep": mpn_rep, "lcsc_rep": lcsc_rep,
    }


def test_chain_resolvers_populated_the_circuit(built_from_chain):
    assert built_from_chain["mpn_rep"].resolved, "resolver found nothing"
    assert built_from_chain["lcsc_rep"]["resolved"], "LCSC annotate found nothing"


def test_emitted_sch_carries_mpn_manufacturer_lcsc(built_from_chain):
    sch = built_from_chain["sch"]
    assert _instance_prop(sch, "MPN") == {
        "R1": "RC0603FR-0710KL",
        "C1": "GRM155R71H104KE14D",
        "U1": "NE555DR",
    }
    assert _instance_prop(sch, "Manufacturer") == {
        "R1": "Yageo", "C1": "Murata", "U1": "Texas Instruments",
    }
    assert _instance_prop(sch, "LCSC") == {
        "R1": "C25804", "C1": "C1525", "U1": "C7593",
    }


# --- tier 3: end-to-end BOM export (needs kicad-cli) -------------------------

@need_kicad_cli
def test_lcsc_bom_variant_fills_vendor_columns(built_from_chain):
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.manufacturing import _BOM_VARIANT_SPECS, _export_bom_variant

    out = built_from_chain["out"]
    res = _export_bom_variant(KiCadCli(), built_from_chain["sch"], "lcsc", out)
    assert res.ok, f"lcsc bom export failed: {res.stderr}"
    bom_path = out / _BOM_VARIANT_SPECS["lcsc"]["filename"]
    rows = list(csv.DictReader(bom_path.read_text().splitlines()))
    assert rows, "BOM has no data rows"
    by_ref = {row["Reference"]: row for row in rows}
    assert by_ref["R1"]["Mfr Part Number"] == "RC0603FR-0710KL"
    assert by_ref["R1"]["Manufacturer"] == "Yageo"
    assert by_ref["R1"]["LCSC Part #"] == "C25804"
    assert by_ref["U1"]["Mfr Part Number"] == "NE555DR"
    assert by_ref["U1"]["LCSC Part #"] == "C7593"


@need_kicad_cli
def test_jlcpcb_bom_variant_fills_lcsc_column(built_from_chain):
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.manufacturing import _BOM_VARIANT_SPECS, _export_bom_variant

    out = built_from_chain["out"]
    res = _export_bom_variant(KiCadCli(), built_from_chain["sch"], "jlcpcb", out)
    assert res.ok, f"jlcpcb bom export failed: {res.stderr}"
    bom_path = out / _BOM_VARIANT_SPECS["jlcpcb"]["filename"]
    rows = list(csv.DictReader(bom_path.read_text().splitlines()))
    by_ref = {row["Designator"]: row["LCSC Part #"] for row in rows}
    assert by_ref == {"R1": "C25804", "C1": "C1525", "U1": "C7593"}, (
        f"jlcpcb LCSC column not filled from the resolve chain: {by_ref}"
    )
