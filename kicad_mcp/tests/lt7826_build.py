"""lt7826 build helper + held-out extraction tests (blind VLM read).

Item 6 follow-on (design/greenfield/kickoffs/6_datasheet_nogold_recipe.md):
LT7826 is the remaining named no-gold candidate OUTSIDE solar_charger
(kicad_mcp/tests/datasets/lt7826/). It is an ADI fully-integrated 17V/8A
SWITCHED-CAPACITOR 2:1 converter (configurable divider / doubler / inverter),
3mm x 3mm LFCSP, 500kHz. Unlike the inductor-based switchers in the corpus, the
power components are the FLYING CAPACITORS (CFLY, between the SWH/SWL switch
nodes) plus the VHIGH/VLOW reservoir caps and the bootstrap caps.

Carries the agent-as-VLM read of
``kicad_mcp/tests/datasets/lt7826/lt7826.pdf`` (``PAYLOAD``) + a datasheet-
faithful ``spec()`` that binds 0-unresolved. Stock catalog parts only (a generic
connector symbol stands in for the IC — binding resolves by net name, not
footprint). The held-out tests live HERE so the gate
(``pytest tests/lt7826_build.py -q``) exercises them.

The read (ADI LT7826 Rev 0, 2025):
  * Pin Configuration p7-8 (LFCSP, top view): 1=RUN, 2=MODE, 3=FAULT,
    4=INTVCC, 5=SGND, 6=BSTL, 7/8=PGND, 9=SWL, 10/11=VLOW, 12=SWH, 13/14=VHIGH,
    15=BSTH, 16=FLV; exposed pads 17=SWH, 18=VLOW, 19=SWL. VHIGH = high-side
    voltage pin ('connect high-side capacitors from VHIGH to PGND'); VLOW =
    low-side voltage pin ('connect low-side capacitors from VLOW to PGND');
    SWH/SWL = the switching nodes, the two terminals of the flying capacitors;
    BSTH/BSTL = bootstrapped supplies ('bootstrap capacitors connected from BSTL
    to SWL and BSTH to SWH'); FLV = floating bias ('0.1uF-1uF from FLV to VLOW');
    INTVCC = internal LDO output ('decoupled to power ground with min 1uF').
  * Typical Applications p1/p15 (Fig 1/13/14): CFLY (10uF x10 / 4.7uF x10) across
    SWH-SWL, CHIGH at VHIGH, CLOW at VLOW, BSTH cap (0.1uF) BSTH->SWH, BSTL cap
    (0.1uF) BSTL->SWL, FLV cap (0.1uF) FLV->VLOW, INTVCC cap (4.7uF) to ground,
    FAULT 100k pull-up to INTVCC.
  * Applications Information p13: 'large AC currents flow through the flying
    capacitors and input/output capacitors. Low ESR ceramic capacitors are
    highly recommended ... the input capacitor's RMS current is approximately
    half of the load current.'
  * PCB Layout Checklist p14 (TEXT — the datasheet prints NO placement figure;
    it 'refer[s] to the Evaluation board design for the PCB layout examples'):
    (1) exposed pad SWH/VLOW/SWL solidly to its pins; (2) all caps CFLY/CHIGH/
    CLOW close to the IC, wide traces; (3) INTVCC bypass close to the IC, between
    INTVCC and the ground plane; (4) bootstrap caps close, between BSTH-SWH and
    BSTL-SWL; (5) wide VHIGH/VLOW/PGND traces; (6) thermal vias on the VHIGH/
    VLOW/PGND plane. -> figure_type='none' (no placement figure), sides stripped.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes.recipe_extractor import (
    RecipeExtraction, grade_recipe, recipe_from_payload,
)

# --- the agent-as-VLM read of lt7826.pdf (LT7826) ---------------------------
PAYLOAD = {
    "part_value_regex": "LT7826",
    "pin_map": {
        "VHIGH": "13", "VLOW": "10", "SWH": "12", "SWL": "9",
        "BSTH": "15", "BSTL": "6", "FLV": "16", "INTVCC": "4",
        "PGND": "7", "SGND": "5", "RUN": "1", "MODE": "2", "FAULT": "3",
    },
    "companions": [
        # CFLY flying capacitor(s) across the SWH-SWL switch nodes — the
        # switched-cap charge-transfer element, "close to the IC ... wide traces"
        # (checklist 2). Bridges the switch nodes (not to ground).
        {"net_role": "SWH", "role": "decouple", "max_dist_mm": 1.5},
        # high-side reservoir caps CHIGH (VHIGH -> PGND).
        {"net_role": "VHIGH", "role": "bulk", "max_dist_mm": 2.0, "gnd_stitch": True},
        # low-side reservoir / output caps CLOW (VLOW -> PGND).
        {"net_role": "VLOW", "role": "output", "max_dist_mm": 2.0, "gnd_stitch": True},
        # bootstrap caps BSTH->SWH and BSTL->SWL (checklist 4).
        {"net_role": "BSTH", "role": "boot", "max_dist_mm": 1.0},
        {"net_role": "BSTL", "role": "boot", "max_dist_mm": 1.0},
        # FLV floating-bias cap (FLV -> VLOW).
        {"net_role": "FLV", "role": "decouple", "max_dist_mm": 1.0},
        # INTVCC LDO bypass, between INTVCC and the ground plane (checklist 3).
        {"net_role": "INTVCC", "role": "decouple", "max_dist_mm": 1.0, "gnd_stitch": True},
        # FAULT open-drain pull-up (100k to INTVCC).
        {"net_role": "FAULT", "role": "pullup", "max_dist_mm": 3.0},
    ],
    "keepout": None,          # open-loop converter, no sensitive high-Z FB tap
    "guard_ring": None,
    # checklist 5/6: VHIGH/VLOW/PGND are wide poured power/ground planes.
    "pours": [
        {"net_role": "PGND", "shape": "plane"},
        {"net_role": "VHIGH", "shape": "plane"},
        {"net_role": "VLOW", "shape": "plane"},
    ],
    # 8A output as a 2:1 divider; input RMS ~ half the load (p13).
    "currents": {"VLOW": 8.0, "VHIGH": 4.0},
    "figure_type": "none",
    "notes": ("Switched-capacitor 2:1 converter (17V/8A), LFCSP. Power components "
              "are the FLYING caps (CFLY across SWH-SWL) + VHIGH/VLOW reservoir "
              "caps + bootstrap caps (BSTH->SWH, BSTL->SWL) + FLV bias + INTVCC "
              "bypass. The datasheet prints NO placement figure (PCB Layout "
              "CHECKLIST text only; defers to the eval board, which is available "
              "as eval-lt7826-az but is a fixed sibling orientation -> sides NOT "
              "lifted) -> figure_type='none', side_hints stripped. VHIGH/VLOW/PGND "
              "are wide power planes. No sensitive FB tap (open-loop) -> no "
              "keepout. No sibling recipe + no gold board -> bind + held-out only, "
              "no true epsilon."),
}


def spec() -> dict:
    """A minimal typical-application LT7826 2:1 divider: flying caps + VHIGH/VLOW
    reservoirs + bootstrap/FLV/INTVCC caps + FAULT pull-up. Every recipe net_role
    a real IC net (binds 0-unresolved)."""
    U = "U1"
    parts = [{"ref": U, "value": "LT7826",
              "footprint": "LFCSP-19_LT7826", "symbol": "Connector_Generic:Conn_01x19"}]
    nets: dict[str, list] = {}

    def add(net, *nodes):
        nets.setdefault(net, []).extend(nodes)

    # IC pin -> net (the read). SGND tied to PGND on the PCB -> one ground net.
    add("RUN", [U, "1"]); add("MODE", [U, "2"]); add("FAULT", [U, "3"])
    add("INTVCC", [U, "4"]); add("PGND", [U, "5"])           # SGND -> PGND
    add("BSTL", [U, "6"]); add("PGND", [U, "7"]); add("PGND", [U, "8"])
    add("SWL", [U, "9"]); add("VLOW", [U, "10"]); add("VLOW", [U, "11"])
    add("SWH", [U, "12"]); add("VHIGH", [U, "13"]); add("VHIGH", [U, "14"])
    add("BSTH", [U, "15"]); add("FLV", [U, "16"])

    c = [0]
    def cap(a, b, value):
        c[0] += 1; r = f"C{c[0]}"
        parts.append({"ref": r, "value": value, "footprint": "0805"})
        add(a, [r, "1"]); add(b, [r, "2"])

    cap("SWH", "SWL", "10uF"); cap("SWH", "SWL", "10uF")   # CFLY flying bank
    cap("VHIGH", "PGND", "10uF")                            # CHIGH
    cap("VLOW", "PGND", "10uF"); cap("VLOW", "PGND", "10uF")  # CLOW
    cap("BSTH", "SWH", "0.1uF")                             # BSTH bootstrap
    cap("BSTL", "SWL", "0.1uF")                             # BSTL bootstrap
    cap("FLV", "VLOW", "0.1uF")                             # FLV bias
    cap("INTVCC", "PGND", "4.7uF")                          # INTVCC bypass

    parts.append({"ref": "R1", "value": "100k", "footprint": "0402"})
    add("FAULT", ["R1", "1"]); add("INTVCC", ["R1", "2"])  # FAULT pull-up

    return {"board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
            "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


# --- held-out tests (no gold board: bind + structural only) -----------------

def _draft():
    return recipe_from_payload(RecipeExtraction(**PAYLOAD), name="lt7826")


def test_heldout_lt7826_binds_zero_unresolved():
    """The blind-read LT7826 recipe binds with ZERO unresolved roles on a real
    typical-application 2:1 switched-capacitor circuit."""
    bound = bind_recipe(parse_spec(spec(), strict=True), _draft())
    assert bound, "LT7826 did not match part_match"
    assert bound[0].unresolved == [], bound[0].unresolved


def test_heldout_lt7826_none_figure_strips_sides():
    """The datasheet prints no placement figure (PCB Layout Checklist text only,
    defers to the eval board) -> figure_type='none' -> every side_hint stripped."""
    assert all(c.side_hint is None for c in _draft().companions)


def test_heldout_lt7826_switched_cap_companions_pins_pours():
    """The switched-cap mechanical fields: the flying cap (SWH), VHIGH/VLOW
    reservoirs, the two bootstrap caps, FLV, INTVCC, the FAULT pull-up; the
    LFCSP power-pin map; VHIGH/VLOW/PGND poured planes; and NO keepout."""
    d = _draft()
    assert {(c.net_role, c.role) for c in d.companions} == {
        ("SWH", "decouple"), ("VHIGH", "bulk"), ("VLOW", "output"),
        ("BSTH", "boot"), ("BSTL", "boot"), ("FLV", "decouple"),
        ("INTVCC", "decouple"), ("FAULT", "pullup")}
    assert d.pin_map["VHIGH"] == "13" and d.pin_map["VLOW"] == "10"
    assert d.pin_map["SWH"] == "12" and d.pin_map["SWL"] == "9"
    assert d.pin_map["BSTH"] == "15" and d.pin_map["BSTL"] == "6"
    assert d.keepout is None
    assert {p.net_role for p in d.pours} == {"PGND", "VHIGH", "VLOW"}


def test_heldout_lt7826_library_entry_equals_extraction():
    """library/lt7826.json is the extractor's output verbatim."""
    sc = grade_recipe(library_recipe("lt7826"), _draft())
    assert sc["pin_map"]["hit"] == sc["pin_map"]["total"]
    assert sc["companions"]["hit"] == sc["companions"]["total"]
    assert sc["companions"]["extra"] == [] and sc["companions"]["missed"] == []
    assert sc["side_hint"]["hit"] == sc["side_hint"]["total"]      # both 0 (no sides)
    assert sc["pours"]["hit"] == sc["pours"]["total"] == 3


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
