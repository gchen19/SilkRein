"""Phase 17 session 6 — BQ25622 on the REAL part: pinmap verified, T5a is N/A.

The session-6 ask was to transcribe the **real WQFN-HR-18** pinout (the kickoff
assumed the recipe carried synthetic QFN-20 numbering with AGND/PGND pins to add) and,
if a usable AGND/PGND split exists, prove **T5a** on it. The honest outcome, verified
against the datasheet (SLUSEG2D Table 6-1 + §11) and the real
``WQFN-HR18__RYK_TEX`` footprint:

* The recipe's pin numbers were **already the real WQFN-HR-18 numbering** (VBUS=18,
  PMID=17, SYS=9, REGN=2, GND=15, SCL=13, SDA=12) — only the recipe ``_comment`` /
  fixture footprint *name* said "QFN-20". This test pins each number to the real
  footprint so the agreement is executable, and the pinmap is now completed with the
  real SW=16 / BAT=8 / BTST=1.
* **T5a does NOT apply.** The BQ25622 has a **single ground pin** (15, "Ground
  Return") + a thermal pad — there are no separate AGND/PGND device pins to anchor a
  single-net copper split. And §11.1 point 7 states a separate analog GND plane *"is
  not required if those components are placed away from the power components traces and
  planes."* The AGND/PGND in the layout figures are multi-LAYER pour concepts (all the
  internal ground layers return to the one GND pin through under-IC vias) — realized by
  the recipe's multi-layer plane stack (PGND on In2 + B.Cu), not a slotted single-layer
  split. So this part's grounding is the existing plane-stack recipe, not T5a.

(Of the three real parts: only the TPS61235 has both an AGND *and* a PGND pin on one
GND net — see ``test_tps61235_split`` for the 49% Z_t win. The TPS25810 and BQ25622
each have a single ground pin, so T5a is N/A for both.)
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.footprints.parse import parse_kicad_mod

# vendored from solar_charger/ul_BQ25622RYKR (the genuine UltraLibrarian export)
_FP_FILE = (Path(__file__).parent / "datasets" / "phase17_bq25622" /
            "footprints.pretty" / "WQFN-HR18__RYK_TEX.kicad_mod")

# the in-tree charger fixture wires the real pin numbers (synthetic footprint name)
_SPEC = (Path(__file__).parent / "datasets" / "hand_authored_references" /
         "bq25622_charger" / "spec.json")


def _real_pins() -> set[str]:
    from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FP_FILE))
    assert not warns, warns
    return {num for num, _at, _sz in entry["pads"]}


def test_recipe_pinmap_matches_real_wqfn_hr18():
    """Every pin the recipe maps exists on the real WQFN-HR-18 footprint, and the
    key power/signal roles sit on the datasheet pin numbers."""
    pins = _real_pins()
    assert pins == {str(n) for n in range(1, 19)}, sorted(pins)   # 18 pins, 1-18
    pm = library_recipe("bq25622").pin_map
    for role, pin in {"VBUS": "18", "PMID": "17", "SYS": "9", "REGN": "2",
                      "GND": "15", "SCL": "13", "SDA": "12",
                      "SW": "16", "BAT": "8", "BTST": "1"}.items():
        assert pm[role] == pin, (role, pm.get(role))
        assert pin in pins, (role, pin)


def test_single_ground_pin_so_t5a_not_applicable():
    """One GND pin (15) → no AGND/PGND pin pair to anchor a single-net copper split.
    PGND falls back to the GND net (alias), and the recipe carries NO slot/split pour
    — its ground strategy is the multi-layer plane stack."""
    rec = library_recipe("bq25622")
    # exactly one ground role in the pinmap (GND); no AGND/PGND/DGND pins
    ground_keys = {k for k in rec.pin_map if k in
                   {"GND", "AGND", "PGND", "DGND", "SGND"}}
    assert ground_keys == {"GND"}, ground_keys
    assert not any(p.shape in ("split", "slot") for p in rec.pours)
    # the plane stack IS present (PGND aliased to GND, on inner + bottom layers).
    # Route-flow fix 2026-06-16: PGND moved In2.Cu → In1.Cu (the layer directly
    # under the top, KiCad's "Internal Layer 2"), matching the golden 4-layer stack.
    assert any(p.net_role == "PGND" and set(p.layers) >= {"In1.Cu", "B.Cu"}
               for p in rec.pours)


def test_real_pinmap_binds_with_pgnd_aliased_to_gnd():
    """The completed pinmap binds the charger fixture: the recipe references PGND
    (not a separate GND role), and PGND — having no PGND pin — aliases to pin 15's GND
    net, confirming a single ground domain, not two."""
    import json
    circ = parse_spec(json.loads(_SPEC.read_text()), strict=False)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    assert library_recipe("bq25622").pin_map["GND"] == "15"
    assert bound.net_for_role["PGND"] == "GND"      # alias fallback, single domain
    # SW/BAT/BTST now have pins, but the simplified fixture lacks those nets →
    # still unresolved (graceful), never raising.
    unresolved = {u.role for u in bound.unresolved}
    assert {"SW", "BAT", "BTST"} <= unresolved
