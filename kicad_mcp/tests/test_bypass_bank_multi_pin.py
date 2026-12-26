"""SR-838 case A — bypass banks on MULTI-PIN supply rails, behind an opt-in lever.

V1's ``detect_bypass_banks`` required a rail to carry **exactly one** multi-pin
(>=3 pad) consumer pin. Splitting a supply across several pins of ONE part is
routine — LMR33630 VIN on ``U1.2``+``U1.3``, an MCU's VDD on four pins,
ltm4644's four VIN/VOUT channels — and every one of those rails was invisible to
the detector, so the textbook bulk‖HF pair sitting on it could never be a bank.

``bypass_bank_multi_pin`` relaxes the count gate to "one or more multi-pin pins,
ALL on the SAME consumer ref". Default OFF ⇒ the corpus is byte-identical
(verified here on fixtures, and over the whole 33-fixture floor set against
origin/main in the PR body).

Two narrowings are load-bearing and are pinned below:

* **same ref** — dual_ldo's ``VDD_3V3`` carries U1's OUT pin and U2's IN pin. A
  rail feeding two different ICs is a distribution net, not one part's bypass
  bank (the case ``selection.py`` calls out), and no single pin band can own it.
* **one edge** — the row motif CLAIMS the supply net (``handled_nets``), so it
  must be able to draw every pin of it. ``four_sided_chip``'s VCC group straddles
  the body (3 pins right, 1 left); the motif declines it rather than drag a lead
  across the symbol. Detection still reports the bank — the pose for it is future
  work, not this lever.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.bypass_bank import SOURCE_IC, BypassBank, detect_bypass_banks
from kicad_mcp.authoring.sch_gd.glue import _catalog_for, _run_once

_BASE = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _circuit_and_catalog(fx):
    spec_path = _BASE / fx / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    circuit = parse_spec(spec, strict=False)
    return circuit, _catalog_for(circuit, spec.get("_lib_symbols", {}))


def _spec(fx) -> dict:
    p = _BASE / fx / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def _banks(fx, **kw):
    circuit, catalog = _circuit_and_catalog(fx)
    return detect_bypass_banks(circuit, catalog, **kw)


# --- the predicate -----------------------------------------------------------

def test_lmr33630_vin_is_invisible_off_and_a_bank_on():
    """The issue's origin case, asserted BOTH ways: VIN (U1.2+U1.3, C1‖C2) must be
    absent with the lever off and present with it on. A one-way assertion here
    would pass just as well if the lever did nothing."""
    off = {b.supply_net for b in _banks("lmr33630")}
    assert "VIN" not in off, f"VIN already a bank with the lever OFF: {off}"
    on = _banks("lmr33630", multi_pin_consumer=True)
    vin = [b for b in on if b.supply_net == "VIN"]
    assert len(vin) == 1, f"VIN not detected with the lever ON: {sorted(b.supply_net for b in on)}"
    b = vin[0]
    assert (b.consumer_ref, b.ic_pads, b.cap_refs) == ("U1", ("2", "3"), ("C1", "C2"))
    assert b.ic_pad == "2" and b.gnd_net == "GND" and b.source_kind == SOURCE_IC
    # The lever ADDS; it must never drop a V1 bank.
    assert off <= {x.supply_net for x in on}


def test_ltm4644_quad_module_gains_eight_banks():
    """The census's worst case: a quad µModule with four independent VIN/VOUT
    rails, each on a 3-4 pin group, and ZERO banks today. Pinned exactly — the
    pad groups are alphanumeric BGA pads, so this also fixes the ordering."""
    off = _banks("ltm4644")
    on = _banks("ltm4644", multi_pin_consumer=True)
    assert off == [], f"ltm4644 is expected to have no V1 banks, got {off}"
    got = {(b.supply_net, b.consumer_ref, b.ic_pads, b.cap_refs) for b in on}
    assert got == {
        ("VIN1", "U1", ("B3", "B4", "B5", "C6"), ("C1", "C5")),
        ("VIN2", "U1", ("E3", "E4", "E5", "F6"), ("C2",)),
        ("VIN3", "U1", ("H3", "H4", "H5", "J6"), ("C3",)),
        ("VIN4", "U1", ("K7", "L3", "L4", "L5"), ("C4",)),
        ("VOUT1", "U1", ("A1", "A2", "A3"), ("C6",)),
        ("VOUT2", "U1", ("C1", "D1", "D2"), ("C7",)),
        ("VOUT3", "U1", ("F1", "G1", "G2"), ("C8",)),
        ("VOUT4", "U1", ("J1", "K1", "K2"), ("C9",)),
    }, got


@pytest.mark.parametrize("fx,net,pads,ncaps", [
    ("mcu_quad_decoupling", "VDD", ("4", "12", "20", "28"), 5),
    ("mcu_decoupling_congestion", "+3V3", ("1", "8", "17", "24"), 12),
    ("four_sided_chip", "VCC", ("3", "6", "10", "15"), 4),
])
def test_mcu_quad_decoupling_family_is_the_bigger_miss(fx, net, pads, ncaps):
    """The most textbook decoupling shape in the corpus — one VDD rail on four IC
    pins — found ZERO banks under V1. Pads are numeric here, so the group must
    come back in NUMERIC order (``12`` before ``20``, not lexicographic)."""
    assert _banks(fx) == [], f"{fx}: expected no V1 banks"
    on = _banks(fx, multi_pin_consumer=True)
    assert len(on) == 1, on
    b = on[0]
    assert (b.supply_net, b.consumer_ref, b.ic_pads) == (net, "U1", pads)
    assert len(b.cap_refs) == ncaps


def test_rail_shared_by_two_consumers_stays_excluded():
    """The narrowing. dual_ldo's ``VDD_3V3`` is U1's OUT + U2's IN — two multi-pin
    pins, but on DIFFERENT refs. Relaxing the count alone would admit it and the
    row would collide with the second consumer (the very case
    ``bypass_rail_all_edges``'s docstring records as LETHAL)."""
    on = _banks("dual_ldo_power_tree", multi_pin_consumer=True)
    assert "VDD_3V3" not in {b.supply_net for b in on}, [
        (b.supply_net, b.consumer_ref, b.ic_pads) for b in on]
    # and the fixture's genuine single-pin banks are untouched
    assert {(b.supply_net, b.ic_pads) for b in on} == {
        ("VIN_5V", ("3",)), ("VDD_1V8", ("2",))}  # MCP1700 SOT-23: 2 = OUT


def test_synthetic_two_consumer_rail_vs_one_consumer_rail():
    """Same narrowing on a controlled spec, with a positive control in the SAME
    circuit so a predicate that silently stopped firing can't pass vacuously."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "PMIC", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "QFN"},
            {"ref": "U2", "value": "MCU", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "QFN"},
            {"ref": "C1", "value": "4.7uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C2", "value": "100nF", "symbol": "Device:C", "footprint": "0402"},
            {"ref": "C3", "value": "100nF", "symbol": "Device:C", "footprint": "0402"},
        ],
        "nets": [
            # SHARED rail: two pins, two DIFFERENT consumers — never a bank.
            {"name": "V3V3", "nodes": [["U1", "1"], ["U2", "1"], ["C1", "1"]]},
            # SPLIT rail: two pins of ONE consumer — the case-A shape.
            {"name": "VIN", "nodes": [["U1", "2"], ["U1", "3"], ["C2", "1"], ["C3", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["C3", "2"], ["U1", "4"]]},
        ],
    }
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    on = detect_bypass_banks(circuit, catalog, multi_pin_consumer=True)
    assert [(b.supply_net, b.consumer_ref, b.ic_pads, b.cap_refs) for b in on] == [
        ("VIN", "U1", ("2", "3"), ("C2", "C3"))]


def test_ic_pads_defaults_to_the_single_pad():
    """Back-compat: ``ic_pads`` is derived, so every V1 construction, comparison
    and hash is unchanged and ``ic_pad`` stays the group's first pad."""
    b = BypassBank("U1", "VBUS", "18", "GND", ("C1", "C2"))
    assert b.ic_pads == ("18",) and b.ic_pad == "18"
    assert b == BypassBank("U1", "VBUS", "18", "GND", ("C1", "C2"), SOURCE_IC, ("18",))
    assert {b} == {BypassBank("U1", "VBUS", "18", "GND", ("C1", "C2"))}
    for x in _banks("bq25622_charger"):
        assert x.ic_pads == (x.ic_pad,)


def test_v1_fixtures_unchanged_by_the_relaxation():
    """Fixtures whose rails are all single-pin must detect IDENTICALLY either way."""
    for fx in ("bq25622_charger", "crystal_load_caps", "tlv70033"):
        assert _banks(fx) == _banks(fx, multi_pin_consumer=True), fx


# --- the lever: OFF is byte-identical, ON reaches the sheet ------------------

def _ship_text(spec, **kw):
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    res = _run_once(spec, **kw)
    return serialize(res.geometry, res.parts, res.catalog,
                     driven_power_nets=res.driven_power_nets)


def test_lever_off_is_byte_identical_with_a_live_control():
    """Default OFF ⇒ the emit is the plain default emit, byte for byte. (The full
    evidence is the 33-fixture floor set hashed against origin/main in both
    frames — see the PR; this is the in-tree canary.)

    The second assertion is the CONTROL, and it is the point: these supply-pin
    groups sit on the LEFT edge, so case A only reaches the sheet paired with
    ``bypass_rail_all_edges``. Without the control this test would compare two
    arms that are inert for an unrelated reason and pass no matter what the
    lever did."""
    spec = _spec("mcu_quad_decoupling")
    base = _ship_text(spec)
    assert base == _ship_text(spec, bypass_bank_multi_pin=False)
    assert base != _ship_text(spec, bypass_bank_multi_pin=True,
                              bypass_rail_all_edges=True), (
        "the lever pair no longer moves mcu_quad_decoupling — the equality above "
        "has stopped proving anything")


def test_lever_defaults_off_and_is_not_auto_selected():
    """The enrollment guard. Every default in the chain must read False, and the
    lever must stay OUT of the auto-selector.

    ⚠ The rationale here was RE-MEASURED (SR-838). The numbers this docstring used
    to carry — "lmr33630 lethal 1→0, but mcu_decoupling_congestion 0→1 lethal and
    tps65263 0→8" — were taken with ``bypass_rail_all_edges`` ALSO on, which is
    the pairing the sibling control test uses and explains. They do not measure
    this lever. Three arms over the 19 affected fixtures say:

    * ``lmr33630`` 1→0 and ``tps65263`` 0→8 are the PAIR's effect; with
      ``bypass_bank_multi_pin`` alone both fixtures are byte-identical to
      baseline (``(1,8,3,12)`` and ``(0,35,8,22)``).
    * ``mcu_decoupling_congestion`` 0→1 lethal does not reproduce in ANY arm —
      lethal is 0 in all three.
    * **The real objection is ``ltm4644``: the lever ALONE takes lethal 0 → 21**
      ``(0,10,16,10)`` → ``(21,19,34,27)``. That is the fixture case A exists
      for (four VIN/VOUT channels, the corpus's largest case-A change, 0→8
      banks detected).

    Everywhere else the lever alone is INERT — 17 of 18 measured fixtures
    unchanged, including every fixture whose detected bank count moves
    (``lt3045`` 1→3, ``lt8640`` 2→3, ``tps546c23`` 3→5). The extra banks are
    detected and never posed, because ``bypass_rail`` only lays out right-edge
    clusters without ``bypass_rail_all_edges``.

    So the lever buys nothing on its own and regresses the one board it targets;
    enrollment needs a gate train AND an ``ltm4644`` fix, not a default flip.
    The pair is a separate question owned by ``bypass_rail_all_edges`` (net
    lethal −5 across 4 fixtures against +44 across 5)."""
    import inspect

    from kicad_mcp.authoring.sch_gd.bypass_bank import detect_bypass_banks as _d
    from kicad_mcp.authoring.sch_gd.glue import _AUTO_LEVER_CANDIDATES
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    assert inspect.signature(_run_once).parameters["bypass_bank_multi_pin"].default is False
    assert inspect.signature(_d).parameters["multi_pin_consumer"].default is False
    assert TemplateContext.__dataclass_fields__["bypass_bank_multi_pin"].default is False
    for combo in _AUTO_LEVER_CANDIDATES:
        assert "bypass_bank_multi_pin" not in combo, (
            "bypass_bank_multi_pin must stay lever-only until a gate train "
            "measures the 19 affected fixtures AND ltm4644's lever-alone "
            "lethal 0->21 is fixed (SR-838)")


def test_straddling_pad_group_is_detected_but_not_posed():
    """``four_sided_chip``'s VCC group has 3 pins right of the body and 1 left.
    The motif claims the net, so it may only pose a group it can wire from ONE
    row — it declines this one and the emit is unchanged even with both bypass
    levers on. Detection still sees the bank (asserted above)."""
    spec = _spec("four_sided_chip")
    base = _ship_text(spec)
    assert base == _ship_text(spec, bypass_bank_multi_pin=True,
                              bypass_rail_all_edges=True)


def _lex(spec, circuit, **kw):
    """Shipped lex tuple (lethal, hard, soft, cosmetic) for one lever arm."""
    import tempfile

    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    res = _run_once(spec, **kw)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, p, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        return tuple(diagnose(p, circuit)["lex"])


@pytest.mark.slow
def test_ltm4644_is_the_enrollment_blocker_and_it_is_the_lever_alone():
    """SR-838 — the measured reason case A cannot be enrolled, as a GATE.

    The docstring rationale this file used to carry cited three fixtures, all
    measured with ``bypass_rail_all_edges`` also on. Re-measured with the levers
    separated, the lever ALONE is inert on 17 of 18 affected fixtures — and
    takes ``ltm4644`` from 0 lethal to 21.

    ⚠ This test asserts the BLOCKER, so it fails when the blocker is FIXED. That
    is deliberate: a silent improvement is how an enrollment decision goes stale
    (the SR-986 canary shape). If this fails, ``ltm4644`` no longer regresses —
    re-run the three-arm sweep and revisit
    ``test_lever_defaults_off_and_is_not_auto_selected``.
    """
    spec = _spec("ltm4644")
    circuit = parse_spec(spec, strict=False)
    base = _lex(spec, circuit)
    lever = _lex(spec, circuit, bypass_bank_multi_pin=True)
    assert base[0] == 0, f"baseline ltm4644 is no longer lethal-free: {base}"
    assert lever[0] > base[0], (
        "ltm4644 no longer regresses under bypass_bank_multi_pin ALONE "
        f"(base={base}, lever={lever}) — the SR-838 enrollment blocker is gone; "
        "re-measure the three arms before enrolling.")


@pytest.mark.slow
def test_the_lever_alone_is_inert_where_it_only_adds_DETECTED_banks():
    """The other half of the SR-838 measurement: on fixtures whose detected bank
    count moves, the lever alone still changes NOTHING on the sheet, because
    ``bypass_rail`` poses only right-edge clusters without
    ``bypass_rail_all_edges``. This is why "17 affected fixtures" overstated the
    lever's reach — detection moved, the emit did not."""
    for fx in ("lt3045", "tps61088"):
        spec = _spec(fx)
        circuit = parse_spec(spec, strict=False)
        assert _lex(spec, circuit) == _lex(spec, circuit, bypass_bank_multi_pin=True), (
            f"{fx}: the lever alone now moves the lex — it used to be inert; "
            "the SR-838 'detected but never posed' finding needs re-measuring.")
