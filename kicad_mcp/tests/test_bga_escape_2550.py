"""SR-2550 — BGA escape feasibility: the arithmetic, and KiCad DRC as its oracle.

Three layers of evidence:

* the pitch x rule-set table of the issue, reproduced from
  :func:`bga_escape.escape_table` (no board, no KiCad);
* **coupons**: a stock ``Package_BGA:`` footprint on a board-only build, one
  dogbone via stamped where the tool says the best site is, two via-in-pads on
  adjacent balls and one track between two outer balls — then ``kicad-cli pcb
  drc``. The tool's verdict for each method has to be KiCad's. The first eight
  rows are the SR-2549 bench table
  (``design/router_bench/2026-11-09-2549-bga-baseline.md``); 0.65 mm and 0.4 mm
  complete the issue's table; the last row is the hole-clearance floor the JLC
  profiles now record (0.20 mm) confirmed on the land it matters for;
* the three SR-2549 fixtures (board-only builds): the verdict, the located
  warning, the net class each ball's rule was read from, and the summary on
  ``check_placement`` / ``describe_placement_context`` / the MCP tool.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring import symbol_lib
from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.authoring.pcb import bga_escape
from kicad_mcp.authoring.pcb.bga_escape import (
    channel_fit,
    dogbone_fit,
    escape_table,
    report_bga_escape,
    tracks_between_vias,
    via_in_pad_fit,
)
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.cli import KiCadCli, find_kicad_cli

REPO = Path(__file__).resolve().parents[2]
_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"


# --- 1. the issue's table, from the tool ------------------------------------------

def _row(table, pitch, pad, profile, at):
    (row,) = [r for r in table["rows"] if (r["pitch_mm"], r["pad_mm"], r["fab_profile"],
                                           r["rules_at"]) == (pitch, pad, profile, at)]
    return row


def _gap(row, check="via_to_ball_copper"):
    (c,) = [c for c in row["dogbone"]["checks"] if c["check"] == check]
    return c["actual_mm"]


def test_the_issue_table_is_reproduced_from_the_tool():
    cases = [(0.8, 0.40), (0.8, 0.32), (0.65, 0.30), (0.65, 0.275), (0.5, 0.25), (0.4, 0.225)]
    table = escape_table(cases)
    assert table["ok"]
    # Default net class / generic: via 0.60/0.30, clearance 0.15 - fails everywhere
    for profile in ("generic_2layer", "jlcpcb_4layer"):
        assert _row(table, 0.8, 0.40, profile, "defaults")["rules"]["via"] == 0.6
        assert _gap(_row(table, 0.8, 0.40, profile, "defaults")) == pytest.approx(0.0657, abs=1e-4)
        assert _gap(_row(table, 0.8, 0.32, profile, "defaults")) == pytest.approx(0.1057, abs=1e-4)
        for pitch, pad in cases:
            assert not _row(table, pitch, pad, profile, "defaults")["dogbone"]["fits"]
    # JLC standard floor: via 0.56, clearance 0.127 - 0.086 / 0.126, fails everywhere
    floor = _row(table, 0.8, 0.40, "jlcpcb_4layer", "floors")
    assert (floor["rules"]["via"], floor["rules"]["clearance"]) == (0.56, 0.127)
    assert _gap(floor) == pytest.approx(0.0857, abs=1e-4)
    assert _gap(_row(table, 0.8, 0.32, "jlcpcb_4layer", "floors")) == pytest.approx(
        0.1257, abs=1e-4)
    for pitch, pad in cases:
        assert not _row(table, pitch, pad, "jlcpcb_4layer", "floors")["dogbone"]["fits"]
    # HDI: via 0.30/0.15, clearance 0.10
    for pad in (0.40, 0.32):
        row = _row(table, 0.8, pad, "jlcpcb_hdi_6layer", "defaults")
        assert row["dogbone"]["fits"] and _gap(row) >= 0.2157 - 1e-4
    for pad, hole in ((0.30, 0.2346), (0.275, 0.2471)):
        row = _row(table, 0.65, pad, "jlcpcb_hdi_6layer", "defaults")
        assert _gap(row) >= 0.1596 - 1e-4                     # copper 0.16 passes
        assert _gap(row, "via_hole_to_ball") == pytest.approx(hole, abs=1e-4)
        # SR-2956: the build's via-only rule is JLC's 0.20, not the board-wide 0.25
        assert row["rules"]["hole_clearance"] == 0.2
        assert row["dogbone"]["fits"]
        # the same hole fails a profile that publishes no via-hole floor
        pcbway = _row(table, 0.65, pad, "pcbway_hdi_multilayer", "defaults")
        assert pcbway["rules"]["hole_clearance"] == 0.25
    half = _row(table, 0.5, 0.25, "jlcpcb_hdi_6layer", "defaults")
    assert _gap(half) == pytest.approx(0.0786, abs=1e-4) and not half["dogbone"]["fits"]
    assert not _row(table, 0.4, 0.225, "jlcpcb_hdi_6layer", "defaults")["dogbone"]["fits"]
    # at 0.5 mm and below nothing listed fits a dogbone; via-in-pad is what is left
    for pitch in (0.5, 0.4):
        rows = [r for r in table["rows"] if r["pitch_mm"] == pitch]
        assert rows and not any(r["dogbone"]["fits"] for r in rows)
    assert half["via_in_pad"]["fits"] and half["via_in_pad"]["permitted"] is True


def test_each_check_shows_its_arithmetic_and_the_binding_rule():
    got = dogbone_fit(0.8, 0.32, via=0.6, drill=0.3, clearance=0.15, hole_clearance=0.25,
                      hole_to_hole=0.5)
    assert not got["fits"] and got["margin_mm"] == pytest.approx(-0.0443, abs=1e-4)
    assert got["binding"] == {"check": "via_to_ball_copper", "rule": "clearance",
                              "need_mm": 0.15, "actual_mm": 0.1057}
    assert "pitch/sqrt2 - pad/2 - via/2 = 0.5657 - 0.1600 - 0.3000" in got["checks"][0]["formula"]
    # 0.8 - 0.3 = 0.5 against a 0.5 hole-to-hole floor is a pass, not a float accident
    (h2h,) = [c for c in got["checks"] if c["check"] == "via_hole_to_next_hole"]
    assert h2h["margin_mm"] == 0.0 and h2h["array"]
    # one via's own failure is named before the next via's
    both = dogbone_fit(0.5, 0.25, via=0.6, drill=0.3, clearance=0.15, hole_clearance=0.25,
                       hole_to_hole=0.5)
    assert both["binding"]["check"] == "via_to_ball_copper"
    # a via no larger than its land adds no copper check of its own
    small = via_in_pad_fit(0.8, 0.5, via=0.3, drill=0.15, clearance=0.1, hole_clearance=0.25)
    assert small["fits"] and {c["check"] for c in small["checks"]} == {
        "via_hole_to_next_ball", "via_hole_to_next_hole"}
    big = via_in_pad_fit(0.5, 0.25, via=0.6, drill=0.3, clearance=0.15, hole_clearance=0.25)
    assert not big["fits"] and big["binding"]["check"] == "via_to_next_ball_copper"


def test_no_track_passes_between_two_lfbga100_lands_at_the_jlc_floors():
    p = FAB_PROFILES["jlcpcb_4layer"]
    got = channel_fit(0.8, 0.50, track=p.min_track_width_mm, clearance=p.min_clearance_mm)
    assert (got["gap_mm"], got["need_mm"], got["tracks"], got["fits"]) == (0.3, 0.381, 0, False)
    assert got["binding"]["rule"] == "track_width + 2 x clearance"
    assert channel_fit(0.8, 0.40, track=0.1, clearance=0.1)["tracks"] == 1
    assert channel_fit(1.0, 0.40, track=0.1, clearance=0.1)["tracks"] == 2
    # a track between two through vias also has to clear both holes
    assert tracks_between_vias(0.8, via=0.3, drill=0.15, track=0.1, clearance=0.1,
                               hole_clearance=0.25) == 1
    assert tracks_between_vias(0.5, via=0.3, drill=0.15, track=0.1, clearance=0.1,
                               hole_clearance=0.25) == 0
    assert tracks_between_vias(0.8, via=0.6, drill=0.3, track=0.2, clearance=0.15,
                               hole_clearance=0.25) == 0


def test_table_refuses_what_it_cannot_answer():
    assert escape_table([(0.8, 0.9)])["ok"] is False
    bad = escape_table([(0.8, 0.4)], ["nope"])
    assert bad["ok"] is False and "jlcpcb_4layer" in bad["reason"]


def test_the_jlc_profiles_record_the_published_hole_floor_and_emit_the_old_rule():
    """Item 3: the floor is decided from the fab's page; the board-wide rule stays
    0.25 (SR-2956 emits the 0.20 as a via-only .kicad_dru rule instead)."""
    from kicad_mcp.authoring.board_spec import list_fab_profiles
    rows = {r["key"]: r for r in list_fab_profiles()}
    for key in ("jlcpcb_2layer", "jlcpcb_4layer", "jlcpcb_6layer", "jlcpcb_hdi_6layer"):
        assert FAB_PROFILES[key].min_hole_clearance_floor_mm == 0.20
        assert FAB_PROFILES[key].min_hole_clearance_mm == 0.25
        assert rows[key]["min_hole_clearance_floor_mm"] == 0.20
    assert FAB_PROFILES["pcbway_hdi_multilayer"].min_hole_clearance_floor_mm is None
    assert FAB_PROFILES["generic_2layer"].min_hole_clearance_floor_mm is None


def test_a_spec_may_declare_the_published_hole_floor_and_no_less():
    from kicad_mcp.authoring.board_spec import parse_board_spec
    from kicad_mcp.authoring.board_spec_rules import board_design_rules

    def board(profile, value):
        return parse_board_spec({"layers": 6, "fab_profile": profile,
                                 "design_rules": {"min_hole_clearance_mm": value}})
    assert board_design_rules(board("jlcpcb_hdi_6layer", 0.20))["min_hole_clearance"] == 0.20
    assert board_design_rules(parse_board_spec(
        {"layers": 6, "fab_profile": "jlcpcb_hdi_6layer"}))["min_hole_clearance"] == 0.25
    with pytest.raises(ValueError, match=r"min hole clearance < 0\.2mm fab minimum"):
        board("jlcpcb_hdi_6layer", 0.19)
    # a profile with no published number recorded keeps the emitted rule as its floor
    with pytest.raises(ValueError, match=r"min hole clearance < 0\.25mm fab minimum"):
        board("pcbway_hdi_multilayer", 0.24)


# --- 2. coupons: KiCad DRC is the oracle ------------------------------------------

def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    try:
        symbol_lib.extract_symbol_block("MCU_ST_STM32F1:STM32F103VBHx")
        find_kicad_cli()
    except Exception:
        return False
    return resolve_library_footprint_path(_LFBGA100)[0] is not None


_BGA256 = "Package_BGA:BGA-256_14.0x14.0mm_Layout16x16_P0.8mm_Ball0.45mm_Pad0.32mm_NSMD"
_TFBGA216 = "Package_BGA:TFBGA-216_13x13mm_Layout15x15_P0.8mm"
_LFBGA100 = "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm"
_UFBGA81 = "Package_BGA:ST_UFBGA-81_5x5mm_Layout9x9_P0.5mm"
_VFBGA100 = "Package_BGA:VFBGA-100_7.0x7.0mm_Layout10x10_P0.65mm"
_DSBGA64 = "Package_BGA:Texas_DSBGA-64_3.415x3.535mm_Layout8x8_P0.4mm"
_SYMBOL = {_BGA256: "CPLD_Altera:EPM570F256", _TFBGA216: "MCU_ST_STM32F4:STM32F429NIHx",
           _LFBGA100: "MCU_ST_STM32F1:STM32F103VBHx", _UFBGA81: "MCU_ST_STM32U0:STM32U073MCIx",
           _VFBGA100: "MCU_Microchip_ATmega:ATxmega128A1U-C7",
           _DSBGA64: "MCU_Texas_MSP430:MSP430F5229IYFF"}

# (id, footprint, profile, layers, design_rules,
#  dogbone fits, the DRC kinds a stamped dogbone must raise, via-in-pad fits, track fits)
# Rows 1-8 are the SR-2549 bench table, verdict for verdict.
COUPONS = [
    ("bga256_p0.8_pad0.32-4l", _BGA256, "jlcpcb_4layer", 4, None,
     False, {"clearance"}, True, False),
    ("bga256_p0.8_pad0.32-hdi", _BGA256, "jlcpcb_hdi_6layer", 6, None,
     True, set(), True, True),
    ("tfbga216_p0.8_pad0.40-4l", _TFBGA216, "jlcpcb_4layer", 4, None,
     False, {"clearance"}, True, False),
    ("tfbga216_p0.8_pad0.40-hdi", _TFBGA216, "jlcpcb_hdi_6layer", 6, None,
     True, set(), True, True),
    ("lfbga100_p0.8_pad0.50-4l", _LFBGA100, "jlcpcb_4layer", 4, None,
     False, {"clearance", "hole_clearance"}, True, False),
    # SR-2956: the build's via-only DRU rule (JLC's 0.20 via-hole floor) lets the
    # HDI dogbone in with no spec opt-in — the acceptance case
    ("lfbga100_p0.8_pad0.50-hdi", _LFBGA100, "jlcpcb_hdi_6layer", 6, None,
     True, set(), True, True),
    ("ufbga81_p0.5_pad0.25-4l", _UFBGA81, "jlcpcb_4layer", 4, None,
     False, {"clearance", "hole_clearance"}, False, False),
    ("ufbga81_p0.5_pad0.25-hdi", _UFBGA81, "jlcpcb_hdi_6layer", 6, None,
     False, {"clearance", "hole_clearance"}, True, False),
    # two 0.30 mm drills 0.65 mm apart are 0.35 from each other: JLC's 0.5 hole-to-hole
    ("vfbga100_p0.65_pad0.30-4l", _VFBGA100, "jlcpcb_4layer", 4, None,
     False, {"clearance", "hole_clearance"}, False, False),
    ("vfbga100_p0.65_pad0.30-hdi", _VFBGA100, "jlcpcb_hdi_6layer", 6, None,
     True, set(), True, True),
    ("dsbga64_p0.4_pad0.225-4l", _DSBGA64, "jlcpcb_4layer", 4, None,
     False, {"clearance", "hole_clearance"}, False, False),
    # SR-2956: a via hole 0.2125 from the next 0.225 land clears the 0.20 via rule, but
    # the next via-in-pad's copper is 0.175 from it (via_hole_to_next_via_copper)
    ("dsbga64_p0.4_pad0.225-hdi", _DSBGA64, "jlcpcb_hdi_6layer", 6, None,
     False, {"clearance"}, False, False),
    # item 3: with the hole floor JLC publishes, the 0.50 mm land takes an HDI dogbone
    ("lfbga100_p0.8_pad0.50-hdi-hole0.20", _LFBGA100, "jlcpcb_hdi_6layer", 6,
     {"min_hole_clearance_mm": 0.20}, True, set(), True, True),
]

_ROWS = "ABCDEFGHJKLMNPRTUVWY"


def _coupon_spec(footprint: str, profile: str, layers: int, design_rules) -> tuple[dict, dict]:
    """The part with three balls netted to a header: one interior ball for the
    dogbone and an adjacent pair, well away from it, for the two via-in-pads."""
    symbol = _SYMBOL[footprint]
    pins = {p["number"] for p in symbol_lib.parse_pins_from_symbol_block(
        symbol_lib.extract_symbol_block(symbol))}
    dog = "C3"
    pair = next((f"{r}{c}", f"{r}{c + 1}") for r in _ROWS[5:8] for c in (5, 6, 7)
                if {f"{r}{c}", f"{r}{c + 1}"} <= pins)
    assert dog in pins
    balls = {"N0": dog, "N1": pair[0], "N2": pair[1]}
    board = {"layers": layers, "fab_profile": profile}
    if design_rules:
        board["design_rules"] = design_rules
    spec = {"board": board,
            "parts": [
                {"ref": "U1", "value": "DUT", "symbol": symbol, "footprint": footprint},
                {"ref": "J1", "value": "HDR", "symbol": "Connector_Generic:Conn_01x04",
                 "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
                 "role": "connector"}],
            "nets": [{"name": n, "nodes": [["U1", b], ["J1", str(i + 1)]]}
                     for i, (n, b) in enumerate(balls.items())]}
    return spec, balls


def _via(at, size, drill, net) -> str:
    return (f'\t(via (at {at[0]:.6f} {at[1]:.6f}) (size {size}) (drill {drill}) '
            f'(layers "F.Cu" "B.Cu") (net "{net}"))\n')


def _seg(a, b, width, net) -> str:
    return (f'\t(segment (start {a[0]:.6f} {a[1]:.6f}) (end {b[0]:.6f} {b[1]:.6f}) '
            f'(width {width}) (layer "F.Cu") (net "{net}"))\n')


def _errors(report: dict, *needles: str) -> list[dict]:
    out = []
    for v in report.get("violations", []):
        if v["severity"] != "error":
            continue
        items = [i.get("description", "") for i in v.get("items", [])]
        if any(i.startswith(n) for i in items for n in needles):
            m = re.search(r"actual (-?[\d.]+) mm", v.get("description", ""))
            out.append({"type": v["type"], "items": items,
                        "actual": float(m.group(1)) if m else None})
    return out


@pytest.mark.skipif(not _stock(), reason="KiCad stock libraries / kicad-cli not installed")
@pytest.mark.parametrize("case", COUPONS, ids=[c[0] for c in COUPONS])
def test_coupon_verdicts_are_kicad_drcs(case, tmp_path):
    _id, footprint, profile, layers, design_rules, dog_fits, dog_kinds, vip_fits, chan_fits = case
    spec, balls = _coupon_spec(footprint, profile, layers, design_rules)
    res = pb.build_project(spec, tmp_path, project_name="coupon", schematic=False,
                           place_board=True)
    assert res["ok"], res.get("error")
    pcb = Path(res["files"]["pcb"])

    rep = report_bga_escape(pcb, spec=spec)
    assert rep["ok"] and rep["fab_profile"] == profile and rep["fab_profile_source"] == "spec"
    (part,) = rep["parts"]
    rows = {r["pad"]: r for r in part["rows"]}
    nominal = part["nominal"]["Default"]
    rules = nominal["rules"]
    dog, vip_a, vip_b = rows[balls["N0"]], rows[balls["N1"]], rows[balls["N2"]]
    assert {r["net_class"] for r in (dog, vip_a, vip_b)} == {"Default"}

    # stamp: the dogbone where the tool says its best site is, two via-in-pads, one track
    board = read_placed_board(pcb)
    u1 = board.parts["U1"]
    pad = {p.num: p for p in u1.pads}
    # row A is the footprint's top edge: come in from 1 mm outside, between A1 and A2
    (x1, y1), (x2, _y2) = pad["A1"].local_at, pad["A2"].local_at
    mid, out = u1.to_world((x1 + x2) / 2, y1), u1.to_world((x1 + x2) / 2, y1 - 1.0)
    copper = (_seg(dog["at"], dog["dogbone"]["site"], rules["track"], "N0")
              + _via(dog["dogbone"]["site"], rules["via"], rules["drill"], "N0")
              + _via(vip_a["at"], rules["via"], rules["drill"], "N1")
              + _via(vip_b["at"], rules["via"], rules["drill"], "N2")
              + _seg(out, mid, rules["track"], "N1"))
    text = pcb.read_text()
    pcb.write_text(text[:text.rstrip().rfind(")")] + copper + ")\n")
    drc = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False).report

    on_dog = _errors(drc, "Via [N0]", "Track [N0]")
    on_vip = _errors(drc, "Via [N1]", "Via [N2]")
    on_track = _errors(drc, "Track [N1]")
    # the tool's verdicts are the table's
    assert nominal["dogbone"]["fits"] is dog_fits
    assert dog["dogbone"]["fits"] is dog_fits
    assert nominal["via_in_pad"]["fits"] is vip_fits
    assert vip_a["via_in_pad"]["fits"] is vip_fits and vip_b["via_in_pad"]["fits"] is vip_fits
    assert nominal["channel"]["fits"] is chan_fits
    assert (not on_dog) is dog_fits, on_dog
    assert dog_kinds <= {e["type"] for e in on_dog}, on_dog
    assert (not on_vip) is vip_fits, on_vip
    assert (not on_track) is chan_fits, on_track

    # ... and so are its numbers: KiCad's measured distance is the arithmetic's
    checks = {c["check"]: c for c in nominal["dogbone"]["checks"]}
    holes = [e["actual"] for e in on_dog if e["type"] == "hole_clearance"]
    if holes:
        assert min(holes) == pytest.approx(checks["via_hole_to_ball"]["actual_mm"], abs=2e-4)
        assert checks["via_hole_to_ball"]["margin_mm"] < 0
    gaps = [e["actual"] for e in on_dog if e["type"] == "clearance"
            and any(i.startswith("Via [N0]") for i in e["items"])]
    if gaps:
        assert min(gaps) == pytest.approx(checks["via_to_ball_copper"]["actual_mm"], abs=2e-4)
    if not dog_fits:
        rule = {"clearance": {"clearance", "shorting_items"},
                "min_hole_clearance": {"hole_clearance"}}[nominal["dogbone"]["binding"]["rule"]]
        assert rule & {e["type"] for e in on_dog}
        assert nominal["dogbone"]["fix"]["what"]


# --- 3. the SR-2549 fixtures ---------------------------------------------------------

_fixtures = pytest.mark.skipif(not _stock(),
                               reason="KiCad stock libraries / kicad-cli not installed")


def _fixture(name: str, tmp: Path) -> tuple[dict, Path]:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    res = pb.build_project(spec, tmp, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return spec, Path(res["files"]["pcb"])


@_fixtures
def test_lfbga100_on_the_default_profile_gets_a_located_warning(tmp_path):
    spec, pcb = _fixture("bga100_stm32f103", tmp_path)
    rep = report_bga_escape(pcb, spec=spec)
    (u1,) = rep["parts"]
    assert (u1["ref"], u1["pitch_mm"], u1["pad_mm"], u1["lattice"]) == ("U1", 0.8, 0.5, [10, 10])
    assert u1["verdict"] == "needs_via_in_pad" and not u1["blocked"]
    assert u1["by_method"] == {"top_layer": 15, "via_in_pad": 20}
    assert rep["counts"] == {"area_arrays": 1, "blocked_parts": 0,
                             "needs_via_in_pad_parts": 1, "blocked_balls": 0}
    nom = u1["nominal"]["Default"]
    # SR-2956: a via's hole is held to the build's via-only DRU rule (JLC's 0.20)
    assert nom["rules"] == {"via": 0.6, "drill": 0.3, "track": 0.2, "clearance": 0.15,
                            "hole_clearance": 0.2, "hole_to_hole": 0.5}
    assert rep["board"]["rules"]["min_hole_clearance"] == 0.25
    assert rep["board"]["rules"]["via_hole_clearance"] == 0.2
    assert rep["board"]["rules_source"] == "project+dru"
    assert nom["dogbone"]["binding"] == {"check": "via_to_ball_copper", "rule": "clearance",
                                         "need_mm": 0.15, "actual_mm": 0.0157}
    # no track passes between two lands at the board's class, nor at the fab's floors
    assert (nom["channel"]["tracks"], nom["channel"]["gap_mm"]) == (0, 0.3)
    assert nom["tracks_between_vias"] == 0
    # the warning is located, names the rule, and the profile that would not block it
    w = next(w for w in rep["warnings"] if w.get("net_class") == "Default")
    assert w["ref"] == "U1" and w["at"] == u1["at"] and w["pads"]
    assert (w["rule"], w["need_mm"], w["actual_mm"], w["short_by_mm"]) == (
        "clearance", 0.15, 0.0157, 0.1343)
    assert w["fix"]["kind"] == "fab_profile" and w["fix"]["fab_profile"] == "jlcpcb_hdi_6layer"
    assert "clearance needs 0.15" in w["message"] and "jlcpcb_hdi_6layer" in w["message"]
    assert "supports_via_in_pad" in w["message"] and "estimate_process_cost_delta" in w["message"]
    assert w["via_in_pad"] == {"fits": True, "permitted": True, "fix": None}
    # every ball row is located and says which class its rule came from
    rows = {r["pad"]: r for r in u1["rows"]}
    assert len(rows) == 35 == u1["balls_to_escape"]
    pads = {p.num: p for p in read_placed_board(pcb).parts["U1"].pads}
    for num, r in rows.items():
        assert r["at"] == pytest.approx(list(pads[num].at), abs=1e-3)
        assert r["net"] == pads[num].net and r["net_class"] in rep["net_classes"]
    assert {r["net_class"] for r in rows.values()} >= {"Default", "Ground", "Power"}
    assert all(r["method"] == "top_layer" for r in rows.values() if r["ring"] == 0)
    # layers: 20 balls take a through via; the walls of vias still pass the signals behind
    lay = u1["layers"]
    assert (lay["balls_per_side"], lay["need_a_via"], lay["tracks_per_channel"]) == (
        [10, 10], 20, 0)
    assert lay["signal_layers_needed"] == 2 and lay["board_layers"] == 4 and lay["fits"]
    assert "no inner layer is poured" in lay["note"]
    assert rep["via_in_pad_cost"]["price_with"] == "estimate_process_cost_delta"
    json.dumps(rep)


@_fixtures
def test_tfbga216_dogbones_only_where_the_actual_neighbours_allow(tmp_path):
    spec, pcb = _fixture("bga216_stm32f429_sdram", tmp_path)
    rep = report_bga_escape(pcb, spec=spec)
    (u1,) = rep["parts"]
    assert (u1["pitch_mm"], u1["pad_mm"], u1["lattice"]) == (0.8, 0.4, [15, 15])
    assert u1["verdict"] == "needs_via_in_pad"
    assert not u1["nominal"]["Default"]["dogbone"]["fits"]
    assert u1["nominal"]["Default"]["dogbone"]["fix"]["fab_profile"] == "jlcpcb_hdi_6layer"
    assert u1["nominal"]["Default"]["dogbone"]["fix"]["rules_at"] == "defaults"
    # the full-cell arithmetic says no; a cell of one net, or a depopulated site, says yes
    dogs = [r for r in u1["rows"] if r["method"] == "dogbone"]
    assert dogs and all(r["dogbone"]["fits"] and r["dogbone"]["site"] for r in dogs)
    pads = {p.num: p for p in read_placed_board(pcb).parts["U1"].pads}
    for r in dogs:
        sx, sy = r["dogbone"]["site"]
        near = [p for p in pads.values() if math.hypot(p.at[0] - sx, p.at[1] - sy) < 0.6]
        assert len(near) < 4 or all(p.net == r["net"] for p in near), (r["pad"], near)
    assert u1["layers"]["board_layers"] == 6 and u1["layers"]["fits"]


@_fixtures
def test_ufbga81_hdi_classes_follow_the_profile_and_escape_by_via_in_pad(tmp_path):
    """SR-2565: this fixture was BLOCKED because only Default followed the HDI
    profile — Ground / Power kept 0.60/0.30 vias no 0.5 mm ball could take.
    The supply classes now follow the profile's Default, so every class has a
    via that fits in the pad and nothing is blocked. The check still reports
    the rule it read for each class."""
    spec, pcb = _fixture("ufbga81_stm32u073_hdi", tmp_path)
    rep = report_bga_escape(pcb, spec=spec)
    (u1,) = rep["parts"]
    assert (u1["pitch_mm"], u1["pad_mm"], u1["verdict"]) == (0.5, 0.25, "needs_via_in_pad")
    assert rep["net_classes"]["Default"]["via"] == [0.3, 0.15]
    assert rep["net_classes"]["Ground"]["via"] == [0.3, 0.15]
    nom = u1["nominal"]
    assert not nom["Default"]["dogbone"]["fits"]
    assert nom["Default"]["dogbone"]["binding"]["rule"] == "min_hole_clearance"
    assert nom["Default"]["dogbone"]["fix"]["kind"] == "none"       # 0.5 mm: nothing fits
    for cname in ("Default", "Ground", "Power", "DiffPair_USB"):
        assert nom[cname]["rules"]["via"] == 0.3, cname
        assert nom[cname]["via_in_pad"]["fits"] and nom[cname]["via_in_pad"]["permitted"]
    assert not u1["blocked"]
    rows = {r["pad"]: r for r in u1["rows"]}
    assert {r["method"] for r in rows.values()} <= {"top_layer", "via_in_pad"}


@_fixtures
def test_the_summary_rides_on_check_placement_and_the_spec_description(tmp_path):
    from kicad_mcp.authoring.pcb.placement_check import check_placement
    from kicad_mcp.authoring.pcb.placement_context import describe_placement_context
    spec, pcb = _fixture("bga100_stm32f103", tmp_path)
    full = report_bga_escape(pcb, spec=spec)
    chk = check_placement(pcb, spec=spec, run_drc=False)
    esc = chk["bga_escape"]
    assert esc["fab_profile"] == "jlcpcb_4layer" and esc["detail"] == "report_bga_escape"
    assert esc["warnings"] == full["warnings"] and len(esc["warnings"]) == 3
    assert chk["counts"]["bga_escape_warnings"] == 3
    # SR-2564: each declared decoupler far from its ball is a warning too
    assert chk["warnings"] == (3 + int(chk["ratsnest"]["warning"])
                               + chk["counts"]["decouplers_far"])
    assert chk["errors"] == 0                       # a placement is not illegal for it
    assert "rows" not in esc["parts"][0] and esc["parts"][0]["verdict"] == "needs_via_in_pad"
    # without the spec the geometry is still judged; only the fab's say-so is missing
    bare = check_placement(pcb, run_drc=False)["bga_escape"]
    assert bare["fab_profile"] is None and bare["parts"][0]["verdict"] == "needs_via_in_pad"
    assert "the fab profile is not known" in bare["warnings"][0]["message"]

    ctx = describe_placement_context(spec)
    assert ctx["ok"]
    sp = ctx["bga_escape"]["parts"][0]
    bp = esc["parts"][0]
    assert sp["at"] is None
    for key in ("ref", "pitch_mm", "pad_mm", "verdict", "by_method", "via_in_pad_only",
                "dogbone"):
        assert sp[key] == bp[key], key
    msgs = [w["message"] for w in ctx["bga_escape"]["warnings"]]
    assert msgs and all(m in ctx["consequences"] for m in msgs)
    assert any("clearance needs 0.15" in m and "jlcpcb_hdi_6layer" in m for m in msgs)


def test_a_board_without_an_area_array_says_nothing(tmp_path):
    from kicad_mcp.authoring.pcb.placement_check import check_placement
    from kicad_mcp.authoring.pcb.placement_context import describe_placement_context
    from kicad_mcp.authoring.pcb.toys import spec_buck
    spec = spec_buck()
    assert "bga_escape" not in describe_placement_context(spec)
    res = pb.build_project(spec, tmp_path, project_name="toy", schematic=False)
    assert res["ok"], res.get("error")
    rep = report_bga_escape(res["files"]["pcb"])
    assert rep["ok"] and rep["parts"] == [] and rep["warnings"] == []
    assert rep["fab_profile"] is None and rep["fab_profile_source"] == "not given"
    assert "bga_escape" not in check_placement(res["files"]["pcb"], run_drc=False)


def test_unreadable_board_and_unknown_profile_are_not_ok(tmp_path):
    gone = report_bga_escape(tmp_path / "missing.kicad_pcb")
    assert gone["ok"] is False and "no such board file" in gone["reason"]
    bad = report_bga_escape(tmp_path / "missing.kicad_pcb", fab_profile="nope")
    assert bad["ok"] is False and "not known" in bad["reason"]


# --- 4. the MCP seam ----------------------------------------------------------------

def _call(name, args):
    import kicad_mcp.server as server
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


@_fixtures
def test_mcp_seam_returns_the_library_result(tmp_path):
    spec, pcb = _fixture("ufbga81_stm32u073_hdi", tmp_path)
    res = _call("report_bga_escape", {"pcb_path": str(pcb), "fab_profile": "jlcpcb_hdi_6layer"})
    # the server adds how much was judged (#846)
    assert res.pop("assessment") == {"verdict": "clean", "judged": 1, "not_judged": 0,
                                     "unit": "area arrays"}
    assert res == report_bga_escape(pcb, fab_profile="jlcpcb_hdi_6layer")
    assert res["fab_profile_source"] == "argument"
    assert res["parts"][0]["verdict"] == "needs_via_in_pad"      # SR-2565: was blocked
    cut = _call("report_bga_escape", {"pcb_path": str(pcb), "spec": spec, "max_rows": 5})
    assert len(cut["parts"][0]["rows"]) == 5 and cut["truncated"] == {"U1.rows": 36}
    assert cut["counts"] == res["counts"]
    json.dumps(res)


def test_mcp_seam_table_mode_and_refusals(tmp_path):
    res = _call("report_bga_escape", {"pitch_mm": 0.8, "pad_mm": 0.32,
                                      "fab_profile": "jlcpcb_4layer"})
    # a table of pitches is no board: nothing in it can be called clean (#846)
    assert res.pop("assessment")["verdict"] == "incomplete"
    assert res == escape_table([(0.8, 0.32)], ["jlcpcb_4layer"])
    assert [r["rules_at"] for r in res["rows"]] == ["defaults", "floors"]
    assert not res["rows"][0]["dogbone"]["fits"]
    assert len(_call("report_bga_escape", {"pitch_mm": 0.8, "pad_mm": 0.32})["rows"]) == \
        2 * len(FAB_PROFILES)
    assert _call("report_bga_escape", {})["ok"] is False
    assert _call("report_bga_escape", {"pitch_mm": 0.8})["ok"] is False
    gone = _call("report_bga_escape", {"pcb_path": str(tmp_path / "nope.kicad_pcb")})
    assert gone["ok"] is False and gone["reason"]


def test_tool_is_registered_grouped_and_its_description_fits():
    import kicad_mcp.server as server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["report_bga_escape"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    assert set(tool.inputSchema["properties"]) == {
        "pcb_path", "fab_profile", "spec", "pitch_mm", "pad_mm", "max_rows"}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "report_bga_escape" in {t for g in groups.values() for t in g["tools"]}
    assert bga_escape.MIN_PADS == 8                 # report_board_craft's escape_min_pads
