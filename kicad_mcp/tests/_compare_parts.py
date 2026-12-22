"""Five op-amps and the vendors' listings of them, for the tests of #597."""
from __future__ import annotations

from pathlib import Path

from silkroute.parts.footprints.supply import _candidate_from_listing, _merge_candidates

TABLES = Path(__file__).parent / "datasets" / "ec_bench_592"
AMPS = ("LM358B", "OPA2350", "OPA333", "TLV9001", "TLV9062")
DAY = "2026-12-20"


def q(value: float, unit: str) -> dict:
    return {"value": value, "unit": unit}


def listing(mpn: str, price: float | None = 1.0, stock: int | None = 5000, *,
            source: str = "digikey", day: str | None = DAY, package: str = "SOT-23-5",
            **params: str) -> dict:
    """One vendor's record of an op-amp."""
    return {"mpn": mpn, "manufacturer": "Texas Instruments", "source": source,
            "retrieved_at": f"{day}T09:00:00+00:00" if day else None, "unit_price": price,
            "currency": "USD", "quantity_available": stock, "product_status": "Active",
            "display_only": source == "mouser",
            "parameters": {"Supplier Device Package": package,
                           "Voltage - Supply Span (Min)": "1.8 V",
                           "Voltage - Supply Span (Max)": "5.5 V", **params}}


def merged(*listings: dict) -> dict:
    """The listings of one part as ``find_parts_all`` merges them."""
    [out] = _merge_candidates([_candidate_from_listing(x["source"], x) for x in listings],
                              ("digikey", "mouser", "lcsc"))
    return out


def amps() -> list[dict]:
    prices = {"LM358B": 0.2, "OPA2350": 4.4, "OPA333": 2.1, "TLV9001": 0.38, "TLV9062": 0.62}
    return [listing(m, prices[m], 1000 * (i + 1)) for i, m in enumerate(AMPS)]


def spec(*constraints: dict, **more: object) -> dict:
    return {"part_class": "opamp", "constraints": list(constraints) or [
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"},
        {"field": "input_offset_voltage", "op": "<=", "value": 2, "unit": "mV"}],
        "priorities": ["price"], "operating_point": {"supply": q(5, "V")}, **more}


def noise(mpn: str, flat: float = 10.0, *, supply: float | None = 5.0, reviewed: bool = False,
          label: str | None = None, unit: str = "nV/sqrtHz", **more: object) -> dict:
    """A part's noise curve as #593 stores one."""
    at = {"temperature": {"min": 25, "max": 25, "unit": "C"}}
    if supply is not None:
        at["vs"] = {"min": supply, "max": supply, "unit": "V"}
    scale = 1e-3 if unit == "uV/sqrtHz" else 1.0
    points = [[10.0 * 10 ** (i / 5), scale * flat * (1 + 900 / 10 ** (1 + i / 5)) ** 0.5]
              for i in range(21)]
    return {"format": "kicad_mcp.curves/1", "mpn": mpn, "plots": [{
        "id": "p8-1", "page": 8, "figure": "Figure 12", "title": "Noise density",
        "origin": "vector trace", "reviewed": reviewed,
        "x": {"title": "f", "unit": "Hz", "scale": "log", "min": 10, "max": 1e5,
              "quantity": "freq", "fit_residual_pct": 0.01},
        "y": {"title": "en", "unit": unit, "scale": "log", "min": scale, "max": 1000 * scale,
              "quantity": "input_noise_density_nv_sqrthz", "fit_residual_pct": 0.01},
        "series": [{"label": label, "points": points, "measured_at": at}]}], **more}
