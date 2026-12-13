"""Issue SR-745 — the substrate an antenna footprint was drawn for.

Same two tiers as ``test_antenna_rules.py``:

* Synthetic boards built in-test, one fact at a time, so the reader can see
  exactly which stackup produces which verdict.
* A regression against the **real** board the rule was written for,
  ``experiments/asset_tag_ble_2026-07-25`` (tracked). It put TI's reference
  IFA — drawn on a 1.14 mm four-layer FR4 stack, per the CC2511 dongle readme
  SWRA117D §4.3 defers to — on a 0.58 mm two-layer stack, and measured
  **2.787 GHz against a 2.45 GHz target** (+13.8 %, i.e. UP) in
  ``design/pcb_antenna_verification_2026-07-28.md``. The rule must report that
  board as ``fail`` with ``resonance_shift == "up"``, and must report εr as a
  **match** — the whole point is naming *which* parameter was wrong, not
  raising a general alarm.

The other half of the suite is about what the rule must NOT do: it must never
produce a reference substrate it was not given (no back-solving from copper),
and an unrecorded reference must come back ``unverified`` **with a finding**,
never a silent pass.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.antenna_rules import (
    ANTENNA_RULES,
    antenna_keepout_report,
    antenna_substrate_report,
)
from kicad_mcp.analysis.antenna_substrate import (
    SEED_PATH,
    SUBSTRATE_KEYS,
    UNKNOWN_TOKENS,
    board_substrate,
    footprint_declarations,
    lookup_seed,
    parse_declaration,
    resolve_reference_substrate,
    seed_registry,
    stamp_reference_substrate,
)

REPO = Path(__file__).resolve().parents[2]
ASSET_TAG = (REPO / "experiments" / "asset_tag_ble_2026-07-25" / "boards"
             / "tag_pcb_antenna" / "tag_pcb_antenna.kicad_pcb")
SWRA117D = "RF_Antenna:Texas_SWRA117D_2.4GHz_Left"

# The measured defect this rule exists to have caught, from
# design/pcb_antenna_verification_2026-07-28.md.
MEASURED_HZ, TARGET_HZ = 2.787e9, 2.45e9


def _stackup(pairs) -> str:
    """``[(name, type, thickness, eps_r|None), …]`` -> a (stackup) block."""
    rows = []
    for name, kind, th, eps in pairs:
        eps_s = f"\n\t\t\t\t(epsilon_r {eps})" if eps is not None else ""
        rows.append(f'\t\t\t(layer "{name}"\n\t\t\t\t(type "{kind}")'
                    f"\n\t\t\t\t(thickness {th}){eps_s}\n\t\t\t)")
    return "\t\t(stackup\n" + "\n".join(rows) + "\n\t\t)"


#: Two-layer FR4 exactly at SWRA117D's declared reference: 1.00 mm dielectric
#: + 4 x 35 um copper == 1.14 mm board. (Layer *count* is not part of the
#: comparison -- the rule grades substrate, not stack topology.)
_MATCHING = [("F.Cu", "copper", 0.035, None),
             ("dielectric 1", "core", 1.0, 4.5),
             ("B.Cu", "copper", 0.035, None),
             ("In1.Cu", "copper", 0.035, None),
             ("In2.Cu", "copper", 0.035, None)]

#: The asset tag's stack, in the shape the synthetic boards use.
_THIN = [("F.Cu", "copper", 0.035, None),
         ("dielectric 1", "core", 0.510531, 4.5),
         ("B.Cu", "copper", 0.035, None)]

#: Deliberately over-thick: the direction must invert.
_THICK = [("F.Cu", "copper", 0.035, None),
          ("dielectric 1", "core", 1.51, 4.5),
          ("B.Cu", "copper", 0.035, None)]


def _board(tmp_path: Path, *, stack=_MATCHING, lib_id=SWRA117D, props=None,
           name="b.kicad_pcb") -> Path:
    prop_block = "".join(
        f'\n\t\t(property "{k}" "{v}"\n\t\t\t(at 0 0 0)\n'
        f'\t\t\t(layer "F.Fab")\n\t\t\t(uuid "p-{i}")\n\t\t)'
        for i, (k, v) in enumerate((props or {}).items()))
    text = f"""(kicad_pcb
\t(version 20241229)
\t(generator "test")
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(setup
{_stackup(stack) if stack else ""}
\t)
\t(net 0 "")
\t(footprint "{lib_id}"
\t\t(layer "F.Cu")
\t\t(at 0 0 0)
\t\t(property "Reference" "AE1"
\t\t\t(at 0 0 0)
\t\t\t(layer "F.SilkS")
\t\t\t(uuid "r1")
\t\t){prop_block}
\t)
)
"""
    p = tmp_path / name
    p.write_text(text)
    return p


def _rule(res: dict) -> dict:
    return res["rules"]["antenna_reference_substrate"]


# --- the seed table is data, so guard it like data --------------------------


def test_seed_table_is_wellformed():
    """Every seeded value is either a number or a DECLARED unknown, and every
    entry names its source. This is the guard that keeps a future entry from
    quietly carrying a guess: there is no third kind of value."""
    reg = seed_registry()
    assert reg, f"seed table {SEED_PATH} is empty"
    for fp_id, entry in reg.items():
        assert set(entry) <= set(SUBSTRATE_KEYS), \
            f"{fp_id} uses keys outside the convention: {set(entry) - set(SUBSTRATE_KEYS)}"
        assert entry.get("Antenna_Ref_Source", "").strip(), \
            f"{fp_id} has no Antenna_Ref_Source — an unciteable number is a guess"
        sub = lookup_seed(fp_id)
        assert sub is not None and sub.origin == "seed"
        assert not sub.warnings, f"{fp_id}: {sub.warnings}"


def test_seed_swra117d_matches_the_ti_readme():
    """The numbers sourced 2026-08-03 from TI SWRC062C's readme rev 1.3 —
    dielectrics 0.25 / 0.50 / 0.25 mm, 35 um Cu per layer, FR4 er 4.5 — and
    the design frequency printed in SWRA117D rev D §3."""
    sub = lookup_seed(SWRA117D)
    assert sub.dielectric_mm == pytest.approx(1.00)          # 0.25+0.50+0.25
    assert sub.board_mm == pytest.approx(1.14)               # + 4 x 0.035 Cu
    assert sub.eps_r == pytest.approx(4.5)
    assert sub.f0_hz == pytest.approx(2.45e9)
    assert "SWRC062C" in sub.source and "readme" in sub.source.lower()


def test_seed_records_a_declared_unknown_rather_than_guessing():
    """SWRA416 prints a 0.8 mm board thickness but never a permittivity, so εr
    and the dielectric breakdown are DECLARED unknown. That is the shape an
    honest partial entry has, and it must survive parsing as 'unknown' rather
    than as absent or as a number."""
    sub = lookup_seed("RF_Antenna:Texas_SWRA416_868MHz_915MHz")
    assert sub.board_mm == pytest.approx(0.8)
    assert sub.eps_r is None
    assert "Antenna_Ref_Eps_R" in sub.unknown
    assert "Antenna_Ref_Dielectric_mm" in sub.unknown


# --- parsing the convention -------------------------------------------------


def test_no_convention_key_is_undeclared_not_unknown():
    """Absence and declared-unknown are different facts and must stay so."""
    assert parse_declaration({"Reference": "AE1", "Value": "ANT"}) is None
    assert parse_declaration({}) is None


def test_empty_value_is_absence_not_a_declaration():
    """A blank property is a half-filled form, not a statement that the value
    is unknown. Treating it as declared-unknown would let an empty template
    masquerade as diligence."""
    assert parse_declaration({"Antenna_Ref_Board_mm": "   "}) is None


@pytest.mark.parametrize("token", UNKNOWN_TOKENS)
def test_unknown_tokens_declare_rather_than_omit(token):
    sub = parse_declaration({"Antenna_Ref_Board_mm": token.upper(),
                             "Antenna_Ref_Source": "looked, could not source"})
    assert sub is not None and sub.board_mm is None
    assert "Antenna_Ref_Board_mm" in sub.unknown


def test_malformed_number_warns_and_does_not_become_a_value():
    sub = parse_declaration({"Antenna_Ref_Board_mm": "about 1.6ish",
                             "Antenna_Ref_Source": "x"})
    assert sub.board_mm is None
    assert "Antenna_Ref_Board_mm" in sub.unknown
    assert any("neither a number nor" in w for w in sub.warnings)


def test_unit_suffixes_are_tolerated():
    sub = parse_declaration({"Antenna_Ref_Board_mm": "1.6 mm",
                             "Antenna_Design_F0_Hz": "2.45 GHz",
                             "Antenna_Ref_Source": "x"})
    assert sub.board_mm == pytest.approx(1.6)
    assert sub.f0_hz == pytest.approx(2.45e9)


def test_declaration_without_a_source_warns():
    sub = parse_declaration({"Antenna_Ref_Board_mm": "1.6"})
    assert any("Antenna_Ref_Source" in w for w in sub.warnings)


# --- the board side ---------------------------------------------------------


def test_board_substrate_sums_copper_and_dielectric(tmp_path):
    b = board_substrate(_board(tmp_path, stack=_THIN))
    assert b["dielectric_mm"] == pytest.approx(0.510531)
    assert b["copper_mm"] == pytest.approx(0.07)
    assert b["board_mm"] == pytest.approx(0.580531)
    assert b["eps_r"] == pytest.approx(4.5)
    assert b["copper_layers"] == 2


def test_board_substrate_weights_eps_r_by_thickness_and_keeps_the_range(tmp_path):
    """A mixed stack must not look uniform: the weighted mean is reported next
    to the raw spread, so a caller can see it was mixed."""
    mixed = [("F.Cu", "copper", 0.035, None),
             ("prepreg", "prepreg", 0.1, 3.0),
             ("core", "core", 0.9, 5.0),
             ("B.Cu", "copper", 0.035, None)]
    b = board_substrate(_board(tmp_path, stack=mixed))
    assert b["eps_r"] == pytest.approx((0.1 * 3.0 + 0.9 * 5.0) / 1.0)
    assert b["eps_r_range"] == [3.0, 5.0]


def test_board_without_a_stackup_reports_none_not_a_default(tmp_path):
    b = board_substrate(_board(tmp_path, stack=None))
    assert b["board_mm"] is None and b["eps_r"] is None


# --- precedence + stamping --------------------------------------------------


def test_footprint_property_beats_the_seed_table(tmp_path):
    """A designer who stamped a corrected reference onto their own copy of the
    footprint has said something more specific than our curated table."""
    pcb = _board(tmp_path, props={"Antenna_Ref_Board_mm": "0.6",
                                  "Antenna_Ref_Source": "hand-measured"})
    sub, lib = resolve_reference_substrate(pcb, "AE1")
    assert lib == SWRA117D
    assert sub.origin == "footprint_property"
    assert sub.board_mm == pytest.approx(0.6)   # not the seed's 1.14


def test_seed_is_used_when_the_footprint_declares_nothing(tmp_path):
    sub, _ = resolve_reference_substrate(_board(tmp_path), "AE1")
    assert sub.origin == "seed" and sub.board_mm == pytest.approx(1.14)


def test_stamp_round_trips_and_is_idempotent(tmp_path):
    """Stamping is the 'way to populate it' half of the convention, so what it
    writes must be what the parser reads back — including the unknowns."""
    src = tmp_path / "src.kicad_mod"
    src.write_text('(footprint "Test_IFA"\n\t(layer "F.Cu")\n'
                   '\t(property "Reference" "REF**"\n\t\t(at 0 0 0)\n'
                   '\t\t(effects (font (size 1 1)))\n\t)\n)\n')
    sub = lookup_seed("RF_Antenna:Texas_SWRA416_868MHz_915MHz")
    once = stamp_reference_substrate(src.read_text(), sub)
    twice = stamp_reference_substrate(once, sub)
    assert once == twice, "restamping must not churn the diff"

    out = tmp_path / "out.kicad_mod"
    out.write_text(once)
    props = next(iter(footprint_declarations(out).values()))["properties"]
    back = parse_declaration(props)
    assert back.board_mm == pytest.approx(sub.board_mm)
    assert back.f0_hz == pytest.approx(sub.f0_hz)
    assert set(back.unknown) == set(sub.unknown)
    assert back.source == sub.source


def test_stamp_preserves_the_footprints_own_geometry(tmp_path):
    """Stamping adds metadata; it must not disturb a single pad. Run against
    the real stock SWRA117D footprint when KiCad is installed."""
    from kicad_mcp.authoring.library_footprint import (
        resolve_library_footprint_path,
    )
    from kicad_mcp.footprints.parse import parse_kicad_mod
    src, _tried = resolve_library_footprint_path(SWRA117D)
    if src is None:
        pytest.skip("KiCad stock RF_Antenna library not installed")
    out = tmp_path / "stamped.kicad_mod"
    out.write_text(stamp_reference_substrate(src.read_text(),
                                             lookup_seed(SWRA117D)))
    before, after = parse_kicad_mod(src), parse_kicad_mod(out)
    assert [(p.number, p.position_mm, p.size_mm) for p in after.pads] == \
           [(p.number, p.position_mm, p.size_mm) for p in before.pads]


# --- the rule ---------------------------------------------------------------


def test_matching_substrate_passes(tmp_path):
    r = _rule(antenna_substrate_report(_board(tmp_path), antenna_ref="AE1"))
    assert r["status"] == "pass"
    assert r["resonance_shift"] is None
    assert all(a["status"] == "pass" for a in r["axes"])


def test_thinner_substrate_fails_with_resonance_up(tmp_path):
    r = _rule(antenna_substrate_report(_board(tmp_path, stack=_THIN),
                                       antenna_ref="AE1"))
    assert r["status"] == "fail"
    assert r["resonance_shift"] == "up"


def test_thicker_substrate_fails_with_resonance_down(tmp_path):
    """The direction is the load-bearing half of the report, so it has to
    invert — a rule that always says 'up' would have 'agreed' with the asset
    tag by luck."""
    r = _rule(antenna_substrate_report(_board(tmp_path, stack=_THICK),
                                       antenna_ref="AE1"))
    assert r["status"] == "fail"
    assert r["resonance_shift"] == "down"


def test_lower_eps_r_also_moves_resonance_up(tmp_path):
    """εr is an independent axis and loads the antenna the same way thickness
    does — an air-ish substrate at the reference thickness still detunes."""
    stack = [("F.Cu", "copper", 0.035, None),
             ("dielectric 1", "core", 1.0, 3.0),
             ("B.Cu", "copper", 0.035, None),
             ("In1.Cu", "copper", 0.035, None),
             ("In2.Cu", "copper", 0.035, None)]
    r = _rule(antenna_substrate_report(_board(tmp_path, stack=stack),
                                       antenna_ref="AE1"))
    assert r["status"] == "fail"
    assert r["resonance_shift"] == "up"
    assert [a["status"] for a in r["axes"]] == ["pass", "pass", "fail"]


def test_unrecorded_reference_is_unverified_not_a_pass(tmp_path):
    """The core of SR-745. An antenna nobody recorded a reference for must not
    come back clean, and must not come back with an invented reference."""
    res = antenna_substrate_report(
        _board(tmp_path, lib_id="RF_Antenna:Nobody_Ever_Sourced_This"),
        antenna_ref="AE1")
    r = _rule(res)
    assert r["status"] == "unverified"
    assert r["status"] != "pass"
    assert r["declared"] is None, "the rule must not invent a reference"
    assert res["counts"]["rules_unverified"] == 1
    assert res["counts"]["rules_pass"] == 0


def test_unverified_is_never_silent(tmp_path):
    """A rule that says nothing when it cannot check anything is
    indistinguishable from one that checked and was happy — which is exactly
    how the asset tag shipped. So `unverified` must reach `findings`."""
    res = antenna_substrate_report(
        _board(tmp_path, lib_id="RF_Antenna:Nobody_Ever_Sourced_This"),
        antenna_ref="AE1")
    assert len(res["findings"]) == 1
    msg = res["findings"][0]["message"]
    assert "unverified" in msg.lower() and "not a pass" in msg.lower()
    assert res["findings"][0]["severity"] == "unverified"


def test_declared_unknown_axis_is_reported_not_passed(tmp_path):
    """A reference with only a board thickness leaves εr unverified; the axis
    that WAS declared still grades, and the one that was not is named."""
    pcb = _board(tmp_path, lib_id="RF_Antenna:Partly_Sourced",
                 props={"Antenna_Ref_Board_mm": "1.14",
                        "Antenna_Ref_Eps_R": "unknown",
                        "Antenna_Ref_Source": "vendor note, thickness only"})
    res = antenna_substrate_report(pcb, antenna_ref="AE1")
    r = _rule(res)
    assert r["status"] == "pass"                      # the axis that graded
    assert "eps_r" in r["unverified_axes"]
    assert any(f.get("axis") == "eps_r" and f["kind"] == "unverified"
               for f in res["findings"])


def test_missing_footprint_skips_rather_than_failing(tmp_path):
    r = _rule(antenna_substrate_report(_board(tmp_path), antenna_ref="AE9"))
    assert r["status"] == "skipped"
    assert "AE9" in r["note"]


def test_board_without_a_stackup_is_unverified_on_every_axis(tmp_path):
    """No stackup means nothing to compare against, and that is not a pass
    even though the reference is perfectly well known."""
    r = _rule(antenna_substrate_report(_board(tmp_path, stack=None),
                                       antenna_ref="AE1"))
    assert r["status"] == "unverified"
    assert set(r["unverified_axes"]) == {
        "board_thickness_mm", "dielectric_thickness_mm", "eps_r"}


def test_tolerance_is_a_knob(tmp_path):
    """0.580531 vs 1.14 mm is −49 %; a 60 % allowance lets it through."""
    tight = _rule(antenna_substrate_report(_board(tmp_path, stack=_THIN),
                                           antenna_ref="AE1"))
    loose = _rule(antenna_substrate_report(_board(tmp_path, stack=_THIN),
                                           antenna_ref="AE1",
                                           tolerance_pct=60.0))
    assert tight["status"] == "fail" and loose["status"] == "pass"


# --- enrollment -------------------------------------------------------------


def test_enrolled_in_the_keepout_report(tmp_path):
    res = antenna_keepout_report(_board(tmp_path, stack=_THIN),
                                 antenna_ref="AE1")
    assert "antenna_reference_substrate" in res["rules"]
    assert res["rules"]["antenna_reference_substrate"]["status"] == "fail"
    assert "rules_unverified" in res["counts"]
    assert "antenna_reference_substrate" in ANTENNA_RULES


def test_enrolled_in_check_rf_structure_layout(tmp_path):
    from kicad_mcp.analysis.rf_rules import (
        RULES_WITH_ANTENNA,
        check_rf_structure_layout,
    )
    assert "antenna_reference_substrate" in RULES_WITH_ANTENNA
    res = check_rf_structure_layout(_board(tmp_path, stack=_THIN),
                                    f_max_hz=2.45e9, antenna_ref="AE1")
    assert res["rules"]["antenna_reference_substrate"]["status"] == "fail"
    assert res["counts"]["rules_unverified"] == 0


def test_not_enrolled_without_an_antenna_ref(tmp_path):
    """A board with no antenna must not grow a permanently-unverified row —
    the same enrollment convention SR-583 slice C settled on."""
    from kicad_mcp.analysis.rf_rules import check_rf_structure_layout
    res = check_rf_structure_layout(_board(tmp_path), f_max_hz=2.45e9)
    assert "antenna_reference_substrate" not in res["rules"]


# --- the real board ---------------------------------------------------------


@pytest.mark.skipif(not ASSET_TAG.is_file(), reason="asset-tag board not present")
def test_asset_tag_reproduces_the_measured_direction():
    """The regression that says this rule measures the thing that was measured.

    The board is TI's reference IFA on a stack ~49 % thinner than the one it
    was drawn for; the field solve found it resonating 13.8 % HIGH. The rule
    must reach the same direction from the stackup alone — and must NOT
    predict a frequency, which is why nothing here compares a number to
    2.787 GHz.
    """
    res = antenna_substrate_report(ASSET_TAG, antenna_ref="E1")
    r = _rule(res)
    assert r["library_id"] == SWRA117D
    assert r["status"] == "fail"
    assert r["resonance_shift"] == "up"
    assert MEASURED_HZ > TARGET_HZ, "the measurement this asserts against is UP"

    by_axis = {a["axis"]: a for a in r["axes"]}
    assert by_axis["board_thickness_mm"]["board"] == pytest.approx(0.580531)
    assert by_axis["board_thickness_mm"]["reference"] == pytest.approx(1.14)
    assert by_axis["board_thickness_mm"]["delta_pct"] == pytest.approx(-49.1,
                                                                      abs=0.1)
    assert by_axis["board_thickness_mm"]["direction"] == "up"
    # ... and the axis that was NOT the problem must say so. A rule that fails
    # every axis has not diagnosed anything.
    assert by_axis["eps_r"]["status"] == "pass"


@pytest.mark.skipif(not ASSET_TAG.is_file(), reason="asset-tag board not present")
def test_asset_tag_finding_names_the_source_document():
    """A finding that cannot be traced to a document is a finding nobody can
    act on — go and re-read the readme, or challenge it."""
    res = antenna_substrate_report(ASSET_TAG, antenna_ref="E1")
    msgs = " ".join(f["message"] for f in res["findings"])
    assert "SWRC062C" in msgs
    assert "UP" in msgs


@pytest.mark.skipif(not ASSET_TAG.is_file(), reason="asset-tag board not present")
def test_asset_tag_keepout_rules_are_unchanged_by_the_new_rule():
    """SR-583 slice C's three rules must return exactly what they did before —
    the hand-measured 1.45 mm shortfall and 5.05 mm overreach."""
    res = antenna_keepout_report(ASSET_TAG, antenna_ref="E1",
                                 rules=ANTENNA_RULES)
    m = res["rules"]["antenna_keepout_matches_footprint"]
    assert m["shortfall_mm"]["+x"] == pytest.approx(1.45, abs=0.01)
    assert m["overreach_mm"]["+y"] == pytest.approx(5.05, abs=0.01)


def test_seed_file_is_valid_json_and_documents_its_own_rules():
    raw = json.loads(SEED_PATH.read_text())
    assert "footprints" in raw
    readme = " ".join(raw["_readme"])
    assert "unknown" in readme and "back-solve" in readme
