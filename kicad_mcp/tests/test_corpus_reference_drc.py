"""Issue SR-1200 — every checked-in reference board's DRC state is declared.

`test_corpus_pipeline.test_every_corpus_gold_is_drc_clean` (SR-1195) holds the
**seven graded golds** to a hard zero: 0 errors, 0 unconnected. That scope was
deliberate — a blanket "every board under `hand_authored_references/` is
DRC-clean" cannot be written, because most of the others are unrouted
scaffolds whose unconnected items are the honest state of an unfinished board,
and asserting zero on them would be asserting something false.

But *not currently graded* is not the same as *fine*. Measuring all 32 boards
against their own `.kicad_pro` turned up three carrying real ERRORS, one of
them a **short**, sitting unmeasured in the tree with nothing to tell the next
author. This file closes that: a per-board ledger of the exact DRC state,
asserted both ways, so the state is recorded and cannot get worse — and a
drift test so a board added to the corpus must land in one gate or the other.

Three things the measurement found, recorded here rather than papered over:

* **`tps546c23/good_placement_wip` shorted, and no longer does.** Four corner
  pad pairs of U1's `LQFN-40_RVF` footprint overlapped by 0.075 mm — two across
  different nets (SW↔GND, GND↔VIN), which is what made it a short rather than a
  clearance nit. It was never a board defect: it was in the *footprint*, so
  **every** board built on `LQFN-40_RVF` carried it. SR-1275 declared it
  unfixable from the datasheet's callouts; SR-1463 measured the land off the
  drawing's vector art instead and found the callouts had simply been misread
  (`(4.8)`/`(6.8)` are centre-to-centre spans, not the outer envelope). U1's 40
  perimeter pads were restamped from the corrected catalog entry — placement,
  nets and the 52 unconnected items are untouched — and the board is now clean.
  **The corpus ships no shorting reference board**, which is what
  `test_no_reference_board_shorts` now holds.
* **`mcu_decoupling_congestion/good_placement_wip`'s 2 clearance errors are
  the fixture working as designed.** It ships economy 2-layer rules — 0.25 mm
  Default clearance — deliberately, because that is what makes it
  congestion-bound (its README's own measured table). A QFN-32 at 0.5 mm pitch
  has 0.2286 mm between its diagonal corner pads, so the rule is unsatisfiable
  by the package before a single track is routed. Loosening the clearance
  would delete the fixture's whole purpose; the two errors are the price and
  are declared here.
* **`four_sided_chip/hand_wired.kicad_pcb` is gone.** It was an empty
  KiCad-default board — no footprints, no copper, no `Edge.Cuts`, hence
  `invalid_outline` — committed incidentally in `e334ead1`. The fixture is
  schematic-only and its ~100 sibling schematic fixtures carry no `.kicad_pcb`
  at all; nothing read it (every reference to `four_sided_chip/hand_wired` in
  the suite reads the `.kicad_sch`).

DRC always runs with the board's own `.kicad_pro` staged beside it. Detached,
KiCad applies its built-in 0.2 mm default instead of the board's declared
netclasses and invents clearance violations — the SR-1195 measurement artifact,
and the reason `test_ships_its_own_project_rules` exists below.
"""
from __future__ import annotations

import collections

import pytest

from .test_corpus_pipeline import _DRC_GOLDS, CORPUS

#: ``"<dir>/<stem>"`` -> the exact DRC state of that board under its own rules.
#: Errors are declared, not assumed zero — three boards have them and the point
#: is that they are *recorded*. Asserted both ways: a new violation fails, and a
#: fixed one must be re-recorded, so the ledger cannot rot into a tolerance.
#:
#: The unconnected counts are the unrouted scaffolds' honest state. They are the
#: number to drive DOWN — a board that gains unconnected items has regressed,
#: and one that loses them should re-record here and say what routed.
_REFERENCE_DRC: dict[str, dict] = {
    # --- unrouted / partly-routed scaffolds, no errors -----------------------
    "adp5052/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 69},
    # Was the corpus's only shorting board until SR-1463 corrected the
    # LQFN-40_RVF land; U1's 40 perimeter pads were restamped in place, so the
    # 52 unconnected are the same scaffold state as before.
    "tps546c23/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 52},
    "lt8640/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 33},
    "lt8640/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 33},
    # 25 (was 26) GND stitching vias landing on one layer only + 4 silk pairs; the
    # only two scaffolds carrying substantial warning counts. Unconnected was
    # 66 / 40 until SR-3435: kicad-cli lists 6 unconnected items on each board
    # twice, byte-identical, and the DRC parse now collapses the repeats.
    # #100: 25 since the stitch via at (148.5, 107.5) went. It sat inside
    # switcher_ko_L1 (vias not_allowed): KiCad 10.0.4 on reports it, 10.0.0 did not.
    "lt8640s/good_placement":
        {"errors": {}, "warnings": {"silk_overlap": 4, "via_dangling": 25},
         "unconnected": 60},
    "lt8640s/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 34},
    "ltm4644/good_placement":
        {"errors": {}, "warnings": {"silk_overlap": 2, "via_dangling": 22},
         "unconnected": 89},
    "ltm4644/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 67},
    "tlv70033/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 7},
    "tlv70033/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 7},
    # 51 (was 56) since #1114 put TI's own land on U1: pins 10-15 (SW) are one piece of
    # metal in drawing 4229673/A, so the land closes the five links between them.
    "tps546c25/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 51},
    "tps546c25/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 51},
    "tps56a37/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 23},
    "tps56a37/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 23},
    "tps59124/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 50},
    "tps59124/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 50},
    "tps61088/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 35},
    "tps61088/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 35},
    "tps65263/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 67},
    "tps65263/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 67},
    "tps7h4012/good_placement":
        {"errors": {}, "warnings": {}, "unconnected": 50},
    "tps7h4012/good_placement_wip":
        {"errors": {}, "warnings": {}, "unconnected": 50},

    # --- fully routed, error-free, but read by no grader --------------------
    # Clean and unmeasured until now. The two silk_overlap warnings are a
    # reference-designator pair; cosmetic, recorded so they cannot grow.
    "lt3045/good_placement":
        {"errors": {}, "warnings": {"silk_overlap": 2}, "unconnected": 0},

    # --- boards carrying real ERRORS (see the module docstring) -------------
    # The fixture's own economy 0.25 mm Default clearance vs the QFN-32's
    # 0.2286 mm diagonal corner-pad gap. Two of U1's four corners. Not
    # fixable without changing either the package or the thing the fixture
    # exists to be.
    "mcu_decoupling_congestion/good_placement_wip":
        {"errors": {"clearance": 2}, "warnings": {}, "unconnected": 38},
}

#: The boards SR-1195's hard-zero gate already covers, as ledger keys.
_GOLD_KEYS = {f"{name}/good_placement" for name in _DRC_GOLDS}


def _board_keys() -> set[str]:
    return {f"{p.parent.name}/{p.stem}"
            for p in CORPUS.glob("*/*.kicad_pcb")}


def test_every_reference_board_is_graded_by_exactly_one_gate():
    """No board under `hand_authored_references/` may be unmeasured.

    The SR-1195 gold gate and this ledger must partition the corpus exactly. A
    board added without an entry lands here, which is the whole point: the
    three error-carrying boards sat in the tree for months because nothing
    forced a new board to declare itself.
    """
    on_disk = _board_keys()
    declared = set(_REFERENCE_DRC) | _GOLD_KEYS
    assert on_disk == declared, (
        f"corpus/ledger drift — on disk but ungraded: "
        f"{sorted(on_disk - declared)}; declared but absent: "
        f"{sorted(declared - on_disk)}. Measure the board with its own "
        f"`.kicad_pro` and add it to `_REFERENCE_DRC` (or to `_DRC_GOLDS` if a "
        f"grader reads it, in which case it must be DRC-clean).")
    assert not (set(_REFERENCE_DRC) & _GOLD_KEYS), (
        "a board is declared in both gates; the gold gate's hard zero is the "
        "stronger claim and must be the only one")


@pytest.mark.parametrize("key", sorted(_REFERENCE_DRC))
def test_reference_board_matches_its_declared_drc_state(key, tmp_path):
    """Exact DRC state, under the board's own design rules."""
    from kicad_mcp.cli import KiCadCli

    folder, stem = key.split("/")
    src = CORPUS / folder / f"{stem}.kicad_pcb"
    pro = src.with_suffix(".kicad_pro")
    work = tmp_path / folder
    work.mkdir()
    (work / src.name).write_bytes(src.read_bytes())
    (work / pro.name).write_bytes(pro.read_bytes())

    rep = KiCadCli().drc(work / src.name, report_path=tmp_path / "drc.json",
                         severity="all", schematic_parity=False).report
    assert rep is not None, f"{key}: DRC produced no report"
    viol = rep.get("violations", [])
    got = {
        "errors": dict(collections.Counter(
            v.get("type") for v in viol if v.get("severity") == "error")),
        "warnings": dict(collections.Counter(
            v.get("type") for v in viol if v.get("severity") == "warning")),
        "unconnected": len(rep.get("unconnected_items", [])),
    }
    want = _REFERENCE_DRC[key]
    assert got == want, (
        f"{key}: DRC state moved — measured {got}, declared {want}. If the "
        f"board improved (fewer unconnected, an error cleared), re-record the "
        f"entry and say what changed; if it grew, that is a regression in a "
        f"checked-in reference.\n"
        + "\n".join(f"  [{v.get('severity')}] {v.get('type')}: "
                    f"{v.get('description')}" for v in viol[:8]))


def test_ships_its_own_project_rules():
    """Every ledgered board must ship a `.kicad_pro`.

    Without one, DRC grades the board under KiCad's built-in 0.2 mm default
    instead of its own netclasses and invents clearance violations — the SR-1195
    measurement artifact. A board that loses its project file would silently
    start being measured against rules it was never authored against, and the
    ledger above would go red for a reason that has nothing to do with copper.
    """
    missing = [key for key in _REFERENCE_DRC
               if not (CORPUS / f"{key}.kicad_pro").exists()]
    assert not missing, f"reference boards with no .kicad_pro: {missing}"


def test_the_error_bearing_boards_are_named_and_bounded():
    """Exactly three states in the ledger carry errors, and each is explained
    in the module docstring. Pinned so a fourth cannot be added quietly: a new
    error-carrying reference is a decision someone should have to write down.
    """
    with_errors = {k for k, v in _REFERENCE_DRC.items() if v["errors"]}
    assert with_errors == {
        "mcu_decoupling_congestion/good_placement_wip",
    }, (f"the set of error-carrying references changed: {sorted(with_errors)}. "
        f"If a board was fixed, drop it here and re-record its entry. If a new "
        f"one appeared, it needs a root cause in this module's docstring "
        f"before it is declared — an undocumented declared error is the state "
        f"SR-1200 exists to end.")


def test_no_reference_board_shorts():
    """Zero, and it is a separate gate because a short is never scaffold noise.

    `tps546c23/good_placement_wip` was the one entry here — 2 `shorting_items`
    from the LQFN-40_RVF corner pads — from SR-1200 until SR-1463. The ledger above
    would happily record a short again as "the declared state"; this will not.
    A checked-in board that ties two nets together is a defect to fix, not a
    number to re-record.
    """
    shorts = {k: v["errors"].get("shorting_items", 0)
              for k, v in _REFERENCE_DRC.items()
              if v["errors"].get("shorting_items")}
    assert shorts == {}, (
        f"a reference board shorts two nets: {shorts}. Fix the board or the "
        f"footprint — do not re-record it here.")
