"""Datasheet truth for the live parts (#570) as extractor output, plus a
rotation-only comparison of the copper built from it (#573).

``tests/datasets/live_parts/<part>/truth.json`` was transcribed from each
manufacturer's PDF. Feeding it through the builder answers one question the
corpus cannot: given a perfect reading of the datasheet, is the footprint right?
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

from silkrein.parts.extraction.models import (
    BodyDimensions,
    ExposedPad,
    FootprintExtraction,
    Keepout,
    Pad,
    Pin,
)

ROOT = Path(__file__).parent / "datasets" / "live_parts"

# (package family as the extractor names it, body width, body length) in mm. The
# truth files name packages by the vendor's drawing code.
PACKAGES: dict[str, tuple[str, float, float]] = {
    "AO3400A": ("SOT-23", 1.6, 2.9),
    "DRV8825PWPR": ("HTSSOP-28-1EP", 4.4, 9.7),
    "ESP32-S3-WROOM-1": ("MODULE-41", 18.0, 25.5),
    "LM358DR": ("SOIC-8", 3.9, 4.9),
    "LM393DR": ("SOIC-8", 3.9, 4.9),
    "LMR33630ADDAR": ("HSOIC-8-1EP", 3.9, 4.9),
    "MCP73831T-2ACI-MC": ("DFN-8-1EP", 2.0, 3.0),
    "MCP73831T-2ACI-OT": ("SOT-23-5", 1.6, 2.9),
    "MMBT3904": ("SOT-23", 1.3, 2.9),
    "NE555DR": ("SOIC-8", 3.9, 4.9),
    "NTD20P06LT4G": ("TO-252", 6.1, 6.54),
    "SN74HC595PWR": ("TSSOP-16", 4.4, 5.0),
    "STM32F407VET6": ("LQFP-100", 14.0, 14.0),
    "TAS5731MPHPR": ("HTQFP-48-1EP", 7.0, 7.0),
    "TLV803SDBZR": ("SOT-23", 1.3, 2.92),
    "TPS3839G33DBZR": ("SOT-23", 1.3, 2.92),
    "TPS54331DDAR": ("HSOIC-8-1EP", 3.9, 4.9),
    "TPS54331DR": ("SOIC-8", 3.9, 4.9),
    "TPS546D24ARVFR": ("LQFN-40-1EP", 5.0, 7.0),
    "TPS563201DDCR": ("SOT-23-6", 1.6, 2.9),
    "TPS61088RHLR": ("VQFN-20-1EP", 3.5, 4.5),
    "TPS62130RGTR": ("VQFN-16-1EP", 3.0, 3.0),
    "TPS7A4700RGWR": ("VQFN-20-1EP", 5.0, 5.0),
}

_FUNCTION = {
    "input": "digital_in", "output": "digital_out", "bidirectional": "digital_io",
    "tri_state": "tri_state", "passive": "passive", "power_in": "power_in",
    "power_out": "power_out", "open_collector": "open_drain", "no_connect": "nc",
}


@dataclass(frozen=True)
class Land:
    """One copper land: number, centre and size, in mm."""
    number: str
    x: float
    y: float
    w: float
    h: float


def load_truth(part: str) -> dict:
    return json.loads((ROOT / part / "truth.json").read_text())


def _exposed_number(truth: dict) -> str | None:
    ep = truth["land_pattern"].get("exposed_pad") or {}
    return ep.get("number")


# TPS61088's RHL0020A exposed pad is a 2.05 x 3.05 body with four 0.2 mm fingers
# out to |y| = 2.45 between the end leads (``derivation`` in its truth.json).
# ``pads`` holds only the box around all of it, which covers those leads.
_FINGERED = {
    "TPS61088RHLR": [
        Land("21", 0.0, 0.0, 2.05, 3.05),
        *(Land("21", x, y, 0.2, 0.925)
          for x in (-0.275, 0.275) for y in (-1.9875, 1.9875)),
    ],
}


def truth_lands(part: str) -> list[Land]:
    """Every land the datasheet prints, exposed pad included."""
    split = _FINGERED.get(part, [])
    return split + [
        Land(str(p["number"]), p["x"], p["y"], p["w"], p["h"])
        for p in load_truth(part)["land_pattern"]["pads"]
        if not split or str(p["number"]) != split[0].number
    ]


# Centre to centre of neighbouring leads, where consecutive numbers skip a position
# and their pads are two pitches apart.
_PITCH = {"SOT-23": 0.95, "TO-252": 2.29}


def _pitch(leads: list[Land]) -> float | None:
    gaps = [
        math.hypot(a.x - b.x, a.y - b.y)
        for a, b in zip(leads, leads[1:], strict=False)
    ]
    return round(min(gaps), 3) if gaps else None


def _function(pin: dict) -> str:
    if pin["type"] == "power_in" and any(g in pin["name"].upper() for g in ("GND", "VSS")):
        return "ground"
    return _FUNCTION[pin["type"]]


def truth_extraction(part: str) -> FootprintExtraction:
    """What a perfect extractor would return for ``part``."""
    truth = load_truth(part)
    family, width, length = PACKAGES[part]
    ep_number = _exposed_number(truth)
    lands = truth_lands(part)
    leads = [land for land in lands if land.number != ep_number]
    pin_count = len({land.number for land in leads})
    ep_lands = [land for land in lands if land.number == ep_number]
    shapes = {str(p["number"]): p["shape"] for p in truth["land_pattern"]["pads"]}
    exposed = None
    if len(ep_lands) == 1:
        ep = ep_lands[0]
        connects = (truth.get("exposed_pad_connection") or {}).get("must_connect_to")
        exposed = ExposedPad(
            size_mm=[ep.w, ep.h], position_mm=[ep.x, ep.y],
            number=ep.number, net_hint=connects,
        )
    elif ep_lands:
        leads = lands  # a split thermal pad: several lands share one number
        if part not in _FINGERED:       # the module counts its pad 41 as a pin
            pin_count += 1
    keepouts = [
        Keepout(
            name=k["type"],
            polygon_mm=[
                [k["x"] - k["w"] / 2, k["y"] - k["h"] / 2],
                [k["x"] + k["w"] / 2, k["y"] - k["h"] / 2],
                [k["x"] + k["w"] / 2, k["y"] + k["h"] / 2],
                [k["x"] - k["w"] / 2, k["y"] + k["h"] / 2],
            ],
        )
        for k in truth.get("keepouts") or []
        if k["type"] == "antenna keepout"
    ]
    pins = [
        Pin(number=str(p["number"]), name=p["name"], function=_function(p))
        for p in truth["pins"]
        if exposed is None or str(p["number"]) != ep_number
    ]
    return FootprintExtraction(
        part_number=truth["order_code"], package_family=family,
        pin_count=pin_count,
        body_mm=BodyDimensions(width=width, length=length),
        pitch_mm=_PITCH.get(family) or _pitch(leads),
        pads=[
            Pad(
                number=land.number, position_mm=[land.x, land.y],
                size_mm=[land.w, land.h],
                shape="roundrect" if shapes[land.number] == "custom" else shapes[land.number],
            )
            for land in leads
        ],
        exposed_pad=exposed, keepouts=keepouts, pins=pins,
    )


def _turn(land: Land, quarter: int) -> Land:
    x, y, w, h = land.x, land.y, land.w, land.h
    for _ in range(quarter):
        x, y, w, h = -y, x, h, w
    return Land(land.number, x, y, w, h)


def worst_error_mm(built: list[Land], truth: list[Land]) -> float:
    """Largest position or size error over all lands, in the best of the four
    rotations. A mirrored set never fits; a missing or extra land is ``inf``."""
    if sorted(a.number for a in built) != sorted(b.number for b in truth):
        return math.inf
    best = math.inf
    for quarter in range(4):
        left = [_turn(t, quarter) for t in truth]
        worst = 0.0
        for land in built:
            same = [t for t in left if t.number == land.number]
            errors = [
                max(abs(land.x - t.x), abs(land.y - t.y), abs(land.w - t.w), abs(land.h - t.h))
                for t in same
            ]
            nearest = min(range(len(same)), key=errors.__getitem__)
            worst = max(worst, errors[nearest])
            left.remove(same[nearest])
        best = min(best, worst)
    return best


def truth_groundtruth(part: str) -> dict:
    """``part`` as a ground truth of the extraction bench (#680): a perfect reading,
    with the KiCad type of every pin so that names and types are graded too."""
    out = truth_extraction(part).model_dump()
    types = {str(p["number"]): p["type"] for p in load_truth(part)["pins"]}
    for pin in out["pins"]:
        pin["electrical_type"] = types[pin["number"]]
    return out
