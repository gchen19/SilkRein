"""SR-550 — many same-net power pins on one IC: what the DEFAULT engine actually does.

The issue asks for a shared ground bus/rail so a module with 18 GND pins draws
one glyph instead of 18. Its measurements are **legacy-engine** and predate the
SR-710/SR-987 engine flip, so this file re-establishes the baseline on ``sch_gd``
before anyone builds a lever. Three measured facts, each pinned by a test:

1. **The pile is real on sch_gd, for a SINGLE-UNIT symbol.** The toy — one
   16-pin module with 8 GND pins among signals — emits one GND glyph per pin.
   That is the negative control; a zero here means the toy stopped exercising
   the class, so rebuild the fixture rather than weaken the test. Pad ORDER is
   not the discriminator: measured on this toy, GND on pads 1,3,5..15 and on a
   contiguous 1..8 both emit 13 glyphs (the contiguous run actually scores
   MORE overlaps, 4 vs 2).

2. **But the ruler cannot see it.** ``same_net_power_symbol_overlap`` is absent
   from ``KIND_TIER``, so ``tier_lex`` prices ANY number of instances at
   ``(0, 0, 0)`` — invisible to the legibility floor AND to the rescue ladder,
   whose rung accept demands a strict tier drop. **A lever gated on this kind
   could never be accepted.** Tiering it (the SR-325/SR-985 discipline: KIND_TIER +
   RESCUE_KINDS, deliberately NOT LEGIBILITY_KINDS so the floor baseline stays
   byte-stable) is therefore rung 0 of this issue, not an afterthought.

3. **The rail already exists — it just declines at 3+.**
   ``routing._rail_power_net`` rails only ``len(group) == 2`` on DISTINCT parts;
   an IC's own pin column falls through to per-pin symbols because railing it
   "weaves through intervening foreign pins and bridges nets (GND/VCC short)".
   That refusal is a measured correctness bound, so SR-550's lever has to beat it
   on shorts, not just on glyph count.

Measured 2026-08-23 at main@b8d5c55f. The engine flip already bought what SR-550
asked for on MULTI-UNIT symbols that carry a dedicated power unit. ``ltm4644``'s
U1 has 22 GND pins on such a unit:

  engine   GND glyphs           same_net_overlap  dense_anchor  lex
  legacy   35  (one per pin)    10                7             (16, 40, 4, 29)
  sch_gd   13  (U1's 22 -> 0)    0                0             ( 0,  9,16, 10)

sch_gd rails U1's whole column into the neighbouring parts' glyphs, so all 13
remaining glyphs belong to the caps/resistors — U1 draws none. Both engines are
netlist-exact under ``kicad-cli`` (``compare()`` True), so this is drawing, not
connectivity.

The residue SR-550 still owns is the SINGLE-UNIT symbol: ``tps546c23`` (U1 is a
41-pin ``Connector_Generic`` stand-in) emits 21 glyphs for 21 GND pins, none
collapsed, and the toy below reproduces that at 13-for-13. Which code path
performs the multi-unit collapse is NOT yet identified — ``_rail_power_net``
alone cannot explain it, since it rails only 2-pin groups (fact 3). Finding it
is the first task of the lever lane, because extending it may be cheaper than
building a new rung.
"""
from __future__ import annotations

import re
import tempfile
from collections import Counter
from pathlib import Path

import pytest

_KIND = "same_net_power_symbol_overlap"
_N_GND = 8
_N_PINS = 16


def _toy_spec(n_gnd: int = _N_GND) -> tuple[dict, list[str]]:
    """One module-like IC whose GND pins are INTERLEAVED among signal pins.

    Scattered on purpose: the contiguous case (a dedicated GND unit, ltm4644)
    already rails — see the module docstring. ``Connector_Generic:Conn_01x16``
    is the same stand-in the tps546c23 corpus fixture uses for a 41-pad QFN, so
    the toy exercises a real stock symbol rather than a synthetic one.
    """
    pads = [str(p) for p in range(1, _N_PINS + 1)]
    gpads = pads[::max(1, _N_PINS // n_gnd)][:n_gnd]
    spads = [p for p in pads if p not in gpads]
    parts = [{"ref": "U1", "value": "MODULE",
              "symbol": "Connector_Generic:Conn_01x16",
              "footprint": ("Connector_PinHeader_2.54mm:"
                            "PinHeader_1x16_P2.54mm_Vertical")}]
    parts += [{"ref": f"C{i}", "value": "100nF", "symbol": "Device:C",
               "footprint": "Capacitor_SMD:C_0402_1005Metric"} for i in (1, 2)]
    parts += [{"ref": f"R{i}", "value": "10k", "symbol": "Device:R",
               "footprint": "Resistor_SMD:R_0402_1005Metric"} for i in (1, 2, 3)]
    nets = [
        {"name": "GND", "nodes": [["U1", p] for p in gpads]
         + [["C1", "2"], ["C2", "2"], ["R1", "2"], ["R2", "2"], ["R3", "2"]]},
        {"name": "VCC", "nodes": [["U1", spads[0]], ["C1", "1"], ["C2", "1"]]},
    ]
    nets += [{"name": f"SIG{k}", "nodes": [["U1", p], [f"R{k + 1}", "1"]]}
             for k, p in enumerate(spads[1:4])]
    return {"parts": parts, "nets": nets}, gpads


def _build(spec: dict, **kw):
    """Single-pass build + SHIP-frame serialize + diagnose census.

    Ship kwargs, not the A4-basic default: serialize mutates power symbols in
    place and the two frames disagree (``sch_gd_two_emit_frames``).
    """
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    circuit = parse_spec(spec, strict=False)
    res = run_on_spec(spec, **kw)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "toy.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out,
                          paper="auto", horizontal_fields=True,
                          hide_placeholder_pin_numbers=True, pierce_clear=True,
                          driven_power_nets=getattr(res, "driven_power_nets",
                                                    frozenset()))
        text = out.read_text()
        diag = diagnose(out, circuit)
    counts = Counter(v.get("kind") for v in diag.get("violations", []))
    glyphs = len(re.findall(r'\(lib_id\s+"power:GND"\)', text))
    return tuple(diag["lex"]), counts, glyphs


def test_toy_carries_the_glyph_pile():
    """NEGATIVE CONTROL. Scattered same-net power pins get one glyph EACH.

    Measured at main@b8d5c55f: 8 GND pins on U1 plus 5 passive GND pins emit 13
    ``power:GND`` glyphs — i.e. no collapsing whatsoever — and the toy carries
    the ``same_net_power_symbol_overlap`` class. If this test starts failing
    because the counts DROPPED, something began collapsing scattered pins: that
    is SR-550 landing, so re-measure and re-record rather than relaxing it.
    """
    spec, gpads = _toy_spec()
    assert len(gpads) == _N_GND, "toy stopped scattering 8 GND pins"
    _lex, counts, glyphs = _build(spec)
    n_gnd_pins = _N_GND + 5  # U1's scattered pins + C1/C2/R1/R2/R3
    assert glyphs == n_gnd_pins, (
        f"expected one GND glyph per GND pin ({n_gnd_pins}), got {glyphs} — if "
        "this DROPPED, scattered-pin collapsing landed: re-record the row")
    assert counts.get(_KIND, 0) > 0, (
        f"toy no longer carries {_KIND} — rebuild the fixture, do not weaken "
        "the assertions that depend on it")


def test_the_ruler_cannot_see_the_kind():
    """RUNG 0 GATE. ``same_net_power_symbol_overlap`` is untiered, so the
    rescue ladder can never accept a rung gated on it and the floor can never
    ratchet it.

    This is a deliberate characterization of the CURRENT gap, not an assertion
    that the gap is desirable. When SR-550 tiers the kind — KIND_TIER +
    RESCUE_KINDS, and deliberately NOT LEGIBILITY_KINDS, per the SR-325/SR-985
    discipline — this test MUST be updated in the same commit, and that change
    needs a full-corpus tier_lex sweep because it moves the ladder's accept
    decisions on every carrier.
    """
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        KIND_TIER,
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
        tier_lex,
    )

    assert _KIND not in KIND_TIER, (
        f"{_KIND} is now tiered — that is SR-550 rung 0. Update this test, and "
        "sweep the corpus: the ladder's accept changes on every carrier")
    assert _KIND not in RESCUE_KINDS
    assert _KIND not in LEGIBILITY_KINDS
    assert tier_lex({_KIND: 25}) == (0, 0, 0), (
        "25 instances of the kind still price at zero — a lever gated on it "
        "cannot express the strict tier drop a rung's accept demands")


def test_the_rail_declines_three_or_more_on_one_part():
    """The rail exists but is bounded to a clean 2-pin pair on DISTINCT parts.

    ``routing._rail_power_net`` documents why: railing 3+ pins, or an IC's own
    pin column, weaves through intervening foreign pins and bridges nets
    (GND/VCC short). SR-550's lever must beat that on SHORTS, not glyph count —
    so pin the bound, and make anyone who loosens it say so out loud.
    """
    import inspect

    from kicad_mcp.authoring.sch_gd.layer1_geometry import routing

    src = inspect.getsource(routing._rail_power_net)
    assert "len(group) == 2 and group[0][0] != group[1][0]" in src, (
        "the 2-pin rail bound moved — if SR-550 loosened it, re-measure the "
        "GND/VCC short risk the comment cites and update this test")


@pytest.mark.slow
def test_scaling_the_pile_does_not_change_the_tier_score():
    """The gap, demonstrated end to end: doubling the pile changes the drawing
    and not the score the ladder reads. 4 vs 8 scattered GND pins emit 4 more
    glyphs, while ``tier_lex`` over the kind stays flat at zero."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import tier_lex

    small, _ = _toy_spec(4)
    big, _ = _toy_spec(8)
    _l1, c1, g1 = _build(small)
    _l2, c2, g2 = _build(big)
    assert g2 > g1, f"pile did not grow with the pin count ({g1} -> {g2})"
    assert tier_lex({_KIND: c1.get(_KIND, 0)}) == tier_lex({_KIND: c2.get(_KIND, 0)}) == (0, 0, 0)
