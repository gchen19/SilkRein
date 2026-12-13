"""Phase 16 Thread C — DSN SI-rule injection (crosstalk + switcher keep-out).

Validates :mod:`kicad_mcp.autorouter.dsn_si` (and the ``dsn.augment_dsn_file`` /
``orchestrator.autoroute`` wiring): the SI routing rules that the
``.kicad_dru`` enforces *post*-route are also injected into the Specctra DSN so
the Freerouting autorouter honours them *during* routing.

What's verified here (statically — no Freerouting run):

* **Default-off byte-identical.** No rules + no areas ⇒ output == input, on a
  synthetic sample *and* a real KiCad-exported DSN. (Phase-16 hard rule.)
* **Crosstalk → ``class`` + ``class_class``.** A per-net Specctra class for each
  aggressor/victim, plus a ``class_class`` clearance at the rule's
  ``min_spacing_mm`` converted to the DSN's unit (KiCad exports ``um`` ⇒
  ``mm × 1000``).
* **Keep-out → ``(keepout …)`` polygons** inside ``(structure …)`` on every
  copper layer, coordinates scaled to DSN units and y-negated (KiCad DSN
  convention).
* **Bracket integrity.** Augmentation introduces a net-zero change in
  paren-depth (round-trips against the real export's grammar).

The end-to-end "Freerouting actually keeps the injected clearance" round-trip
lives in ``test_dsn_si_roundtrip.py`` (``freerouting`` marker). That live check
is what proved the load-bearing structure asserted below: each ``si_`` class must
carry its OWN clearance rule and the net must be stripped from ``kicad_default``,
or Freerouting parses the ``class_class`` but the router ignores it. pcbnew is
not importable in this environment, so the "generate a fresh DSN via pcbnew"
oracle is replaced by a committed real KiCad export fixture.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.layout_rules import CrosstalkRule, SwitcherKeepoutArea
from kicad_mcp.autorouter import dsn as _dsn
from kicad_mcp.autorouter.dsn_si import (
    _detect_unit, _mm_to_unit, _sanitize_class_name, augment_dsn_text,
)


REAL_DSN = (
    Path(__file__).parent / "datasets" / "dsn_si_reference" / "real_kicad_export.dsn"
)

# A compact synthetic DSN with the same scope shape KiCad exports: a parser
# block (with the (string_quote ") quirk), resolution/unit, a structure scope
# (2 copper layers + a rule), a network scope (nets + a class). Used so the
# tests don't depend on the large real fixture for the structural assertions.
SAMPLE_DSN = """(pcb "sample.dsn"
  (parser
    (string_quote ")
    (host_cad "KiCad's Pcbnew")
  )
  (resolution um 10)
  (unit um)
  (structure
    (layer F.Cu
      (type signal)
    )
    (layer B.Cu
      (type signal)
    )
    (boundary
      (path pcb 0  0 0  10000 0  10000 -10000  0 -10000  0 0)
    )
    (rule
      (width 200)
      (clearance 150)
    )
  )
  (network
    (net CLK
      (pins U1-1 U2-1)
    )
    (net RST
      (pins U1-2 U3-1)
    )
    (class kicad_default CLK RST
      (rule
        (width 200)
        (clearance 150)
      )
    )
  )
  (wiring
  )
)
"""


def _crosstalk(aggr, vic, mm):
    return CrosstalkRule(aggressor=aggr, victim=vic, min_spacing_mm=mm,
                         rationale="crosstalk test")


def _area(name, ref, poly, nets):
    return SwitcherKeepoutArea(
        name=name, ref=ref, center=(0.0, 0.0), radius_mm=3.0,
        polygon=poly, sensitive_nets=nets)


def _paren_depth_delta(before: str, after: str) -> int:
    """Net change in '(' minus ')' counts. The DSN's lone (string_quote ")
    contributes one unmatched-looking quote to both strings equally, so a naive
    paren count (ignoring quote state) compares cleanly for the *delta*."""
    db = before.count("(") - before.count(")")
    da = after.count("(") - after.count(")")
    return da - db


# --- default-off identity ---------------------------------------------------


def test_no_rules_no_areas_is_byte_identical_sample():
    assert augment_dsn_text(SAMPLE_DSN) == SAMPLE_DSN
    assert augment_dsn_text(SAMPLE_DSN, crosstalk_rules=[], keepout_areas=[]) == SAMPLE_DSN
    assert augment_dsn_text(SAMPLE_DSN, crosstalk_rules=None, keepout_areas=None) == SAMPLE_DSN


def test_no_rules_no_areas_is_byte_identical_real_export():
    text = REAL_DSN.read_text()
    assert augment_dsn_text(text) == text


def test_augment_dsn_file_no_rules_does_not_rewrite(tmp_path):
    p = tmp_path / "x.dsn"
    p.write_text(SAMPLE_DSN)
    res = _dsn.augment_dsn_file(p)
    assert res["ok"] and res["changed"] is False
    assert p.read_text() == SAMPLE_DSN  # bytes on disk untouched


# --- unit handling ----------------------------------------------------------


def test_detect_unit_from_resolution():
    assert _detect_unit(SAMPLE_DSN) == "um"
    assert _detect_unit(REAL_DSN.read_text()) == "um"
    assert _detect_unit("(resolution mm 10)\n(unit mm)\n") == "mm"
    # falls back to (unit …) then um
    assert _detect_unit("(unit inch)\n") == "inch"
    assert _detect_unit("(no units here)") == "um"


def test_mm_to_um_scaling():
    assert _mm_to_unit(0.6, "um") == 600.0
    assert _mm_to_unit(0.6, "mm") == 0.6
    assert _mm_to_unit(1.0, "mil") == pytest.approx(1000.0 / 25.4)


# --- crosstalk → class + class_class ---------------------------------------


def test_crosstalk_emits_per_net_classes():
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    # The class header (now multi-line: it carries its own clearance rule).
    assert f"(class {_sanitize_class_name('CLK')} CLK\n" in out
    assert f"(class {_sanitize_class_name('RST')} RST\n" in out


def test_si_class_carries_own_clearance_rule():
    """Load-bearing: each si_ class must define a clearance rule so Freerouting
    assigns the net a dedicated clearance class — else the class_class is inert."""
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    # The sample's board default is width 200 / clearance 150.
    block = out[out.index("(class si_CLK CLK"):out.index("(class si_RST")]
    assert "(rule (width 200) (clearance 150))" in block


def test_crosstalk_strips_nets_from_default_class():
    """The aggressor/victim must leave kicad_default (one-class membership) or the
    router keeps them in the default clearance class and the class_class never
    binds."""
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    default_line = next(
        ln for ln in out.splitlines() if ln.strip().startswith("(class kicad_default"))
    assert "CLK" not in default_line.split() and "RST" not in default_line.split()


def test_si_class_uses_board_via_when_present():
    # The sample has no (via …) ⇒ no use_via; the real export does ⇒ use_via.
    sample_out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=[_crosstalk("CLK", "RST", 0.6)])
    assert "use_via" not in sample_out[sample_out.index("(class si_CLK"):]
    real_out = augment_dsn_text(REAL_DSN.read_text(),
                                crosstalk_rules=[_crosstalk("SW", "GP", 0.6)])
    si_block = real_out[real_out.index("(class si_SW SW"):real_out.index("(class_class")]
    assert '(circuit (use_via "Via[0-1]_600:300_um"))' in si_block


def test_crosstalk_emits_class_class_clearance_in_um():
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    # 0.6 mm -> 600 um, expressed as an integer.
    assert "(class_class (classes si_CLK si_RST)" in out
    assert "(clearance 600)" in out


def test_crosstalk_clearance_respects_unit_mm():
    mm_dsn = SAMPLE_DSN.replace("(resolution um 10)", "(resolution mm 10)").replace(
        "(unit um)", "(unit mm)")
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(mm_dsn, crosstalk_rules=rules)
    # In an mm-unit DSN the clearance stays 0.6, not 600.
    assert "(clearance 0.6)" in out
    assert "(clearance 600)" not in out


def test_crosstalk_dedupes_classes_across_pairs():
    rules = [_crosstalk("CLK", "RST", 0.6), _crosstalk("CLK", "FB", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    # The shared aggressor class appears exactly once.
    assert out.count("(class si_CLK CLK\n") == 1
    # But two distinct class_class clearances (one per victim).
    assert out.count("(class_class") == 2


def test_crosstalk_injected_inside_network_scope():
    rules = [_crosstalk("CLK", "RST", 0.6)]
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules)
    net_start = out.index("(network")
    wiring_start = out.index("(wiring")
    block = out[net_start:wiring_start]
    assert "class_class" in block  # lands between (network and (wiring


def test_sanitize_class_name_hierarchical_and_special():
    assert _sanitize_class_name("/sheet1/CLK") == "si_sheet1_CLK"
    assert _sanitize_class_name("+5V") == "si_5V"
    assert _sanitize_class_name("D+") == "si_D"


# --- keep-out → (keepout …) polygons ---------------------------------------


def test_keepout_emits_polygon_per_copper_layer():
    area = _area("switcher_ko_L1", "L1",
                 [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0), (1.0, -4.0)],
                 ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, keepout_areas=[area])
    # One keepout per copper layer (F.Cu, B.Cu in the sample).
    assert out.count('(keepout "switcher_ko_L1"') == 2
    assert "(polygon F.Cu 0 " in out
    assert "(polygon B.Cu 0 " in out


def test_keepout_coords_scaled_and_y_negated():
    # board point (1.0, -2.0) mm -> (1000, 2000) um (x*1000, -y*1000).
    area = _area("ko", "L1", [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0)], ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, keepout_areas=[area])
    assert "1000 2000 3000 2000 3000 4000" in out


def test_keepout_injected_inside_structure_scope():
    area = _area("ko", "L1", [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0)], ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, keepout_areas=[area])
    struct_start = out.index("(structure")
    placement_or_network = min(
        (out.index(t) for t in ("(placement", "(network") if t in out),
    )
    block = out[struct_start:placement_or_network]
    assert "(keepout" in block


def test_via_only_emits_via_keepout():
    """A ``via_only`` area emits ``(via_keepout …)`` (bars only vias, keeps the
    plane + tracks) — SR-65 SW-corridor stitch-via squeeze."""
    area = SwitcherKeepoutArea(
        name="sw_corridor", ref="L1", center=(0.0, 0.0), radius_mm=1.5,
        polygon=[(1.0, -2.0), (3.0, -2.0), (3.0, -4.0), (1.0, -4.0)],
        sensitive_nets=["GND"], via_only=True)
    out = augment_dsn_text(SAMPLE_DSN, keepout_areas=[area])
    assert out.count('(via_keepout "sw_corridor"') == 2     # one per copper layer
    assert '(keepout "sw_corridor"' not in out              # NOT a copper keepout


def test_keepout_accepts_dict_form():
    area = _area("ko", "L1", [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0)], ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, keepout_areas=[area.to_dict()])
    assert '(keepout "ko"' in out


# --- combined + integrity ---------------------------------------------------


def test_combined_crosstalk_and_keepout():
    rules = [_crosstalk("CLK", "RST", 0.6)]
    area = _area("ko", "L1", [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0)], ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules, keepout_areas=[area])
    assert "class_class" in out and "(keepout" in out


def test_augmentation_preserves_paren_balance_sample():
    rules = [_crosstalk("CLK", "RST", 0.6)]
    area = _area("ko", "L1", [(1.0, -2.0), (3.0, -2.0), (3.0, -4.0)], ["RST"])
    out = augment_dsn_text(SAMPLE_DSN, crosstalk_rules=rules, keepout_areas=[area])
    assert _paren_depth_delta(SAMPLE_DSN, out) == 0


def test_augmentation_round_trips_against_real_export():
    """Inject into a REAL KiCad-exported DSN and assert it parses cleanly:
    paren-balanced delta of 0, classes land in (network …), keepouts in
    (structure …). This is the static stand-in for the pcbnew round-trip
    (pcbnew isn't importable here)."""
    text = REAL_DSN.read_text()
    rules = [_crosstalk("SW", "GP", 0.6), _crosstalk("SW", "LEDK", 0.6)]
    area = _area("switcher_ko_L1", "L1",
                 [(14.0, -9.5), (11.0, -6.5), (8.0, -9.5), (11.0, -12.5)],
                 ["GP"])
    out = augment_dsn_text(text, crosstalk_rules=rules, keepout_areas=[area])

    assert _paren_depth_delta(text, out) == 0
    # crosstalk classes + clearance land in the network scope
    net_block = out[out.index("(network"):out.index("(wiring")]
    assert "(class si_SW SW\n" in net_block
    assert "(class_class (classes si_SW si_GP)" in net_block
    assert "(clearance 600)" in net_block
    # SW/GP/LEDK left the default class (one-class membership for the rule to bind)
    default_line = next(
        ln for ln in net_block.splitlines() if ln.strip().startswith("(class kicad_default"))
    for net in ("SW", "GP", "LEDK"):
        assert net not in default_line.split()
    # keepout lands in the structure scope, on both real copper layers
    struct_block = out[out.index("(structure"):out.index("(placement")]
    assert '(keepout "switcher_ko_L1" (polygon F.Cu 0 ' in struct_block
    assert '(keepout "switcher_ko_L1" (polygon B.Cu 0 ' in struct_block


def test_augment_dsn_file_writes_changes(tmp_path):
    p = tmp_path / "real.dsn"
    p.write_text(REAL_DSN.read_text())
    res = _dsn.augment_dsn_file(
        p, crosstalk_rules=[_crosstalk("SW", "GP", 0.6)])
    assert res["ok"] and res["changed"] is True
    assert "class_class" in p.read_text()
