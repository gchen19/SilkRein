"""Phase 17 session 6 — TPS25810 on the REAL part: T5a is N/A, T5b confirmed.

The session-6 ask was to prove the **T5a ground split** (AGND/PGND single-net copper
split) on three real parts. For the TPS25810 USB-C source controller the honest
answer, confirmed against the datasheet (SLVSCR1C §10) and the real ``RVC0020A``
footprint, is that **T5a does not apply**:

* The datasheet has a **single ground net** — pin 12 ("Power ground") + the thermal
  pad (pad 21, at GND potential). There is **no AGND/PGND distinction on the GND net**
  to split (grep the datasheet: zero AGND/PGND/DGND/SGND mentions).
* ``REF_RTN`` (pin 9) is a **distinct net**, not GND: "Precision signal reference
  return. Connect to REF pin via 100-kΩ, 1% resistor" — and §10.1 states *"The REF_RTN
  pin should be isolated from the GND plane"*. So the analog-reference isolation is
  achieved by ``REF_RTN`` being its **own net** (routed separately), not by slotting a
  shared ground plane. T5a splits *copper on one net*; here the nets are already split.

The relevant lever is **T5b (between-pins)**: the 100-kΩ current-set resistor bridges
REF (pin 10) and REF_RTN (pin 9) — and the real footprint confirms these are
**genuinely adjacent bottom-edge pins** (0.5 mm apart), the clean edge-collinear
showcase. That lever is already shipped in ``tps25810.json`` (the ``between`` companion)
and covered by ``test_tps25810_recipe`` / ``test_between_pins``.

This test pins those facts to the **real RVC0020A geometry** + the bound recipe, so the
"T5a N/A" finding is executable, not just prose.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.footprints.parse import parse_kicad_mod

# vendored from solar_charger/ul_TPS25810RVCR (the genuine UltraLibrarian export)
_FP_FILE = (Path(__file__).parent / "datasets" / "phase17_tps25810" /
            "footprints.pretty" / "RVC0020A.kicad_mod")

# reuse the recipe test's circuit (REF_RTN is wired as its own net, as the part demands)
from .test_tps25810_recipe import _SPEC


def _pads() -> dict[str, tuple[float, float]]:
    fp = parse_kicad_mod(_FP_FILE)
    from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
    entry, warns = footprint_to_catalog_entry(fp)
    assert not warns, warns
    return {num: (at[0], at[1]) for num, at, _sz in entry["pads"]}


def test_real_rvc0020a_geometry():
    """The genuine RVC0020A: 20 perimeter pins + a thermal pad (pad 21) at GND."""
    pads = _pads()
    assert len(pads) == 21, sorted(pads)            # 20 signal pins + thermal pad
    assert pads["21"] == (0.0, 0.0)                 # centre thermal pad (GND)
    assert "12" in pads                             # the single GND pin


def test_ref_and_ref_rtn_are_adjacent_bottom_edge_pins():
    """The T5b showcase, on REAL geometry: REF (10) and REF_RTN (9) are collinear on
    the bottom edge and 0.5 mm apart — the short between-pins routing the datasheet
    demands ("as short as possible … no coupling to switching signals")."""
    pads = _pads()
    ref, rtn = pads["10"], pads["9"]
    assert abs(ref[1] - rtn[1]) < 1e-3, (ref, rtn)          # same edge (same y)
    assert abs(abs(ref[0] - rtn[0]) - 0.5) < 1e-3, (ref, rtn)   # 0.5 mm pitch


def test_t5a_not_applicable_ref_rtn_is_its_own_net():
    """T5a N/A: REF_RTN binds to a DIFFERENT net than GND, so there is no single
    ground net whose copper could be split. The recipe binds the real pinmap with the
    between-pins (T5b) resistor instead."""
    circ = parse_spec(_SPEC, strict=False)
    bound = bind_recipe(circ, library_recipe("tps25810"))[0]
    assert bound.ic_value == "TPS25810RVC"
    gnd = bound.net_for_role.get("GND")
    rtn = bound.net_for_role.get("REF_RTN")
    assert gnd == "GND" and rtn == "REF_RTN" and gnd != rtn
    # no slot/split pour in the recipe — the isolation is net-level, not copper-split
    assert not any(p.shape in ("split", "slot")
                   for p in library_recipe("tps25810").pours)
    # …and the T5b between-pins resistor IS expressed (REF bridges to REF_RTN)
    assert any(c.between == "REF_RTN" for c in library_recipe("tps25810").companions)
