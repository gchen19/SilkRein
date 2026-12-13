"""SR-1197 — the net-merge detector could not see a T-junction.

`_detect_lethal_net_merge` is the gate for "two declared nets bonded on one
wire component". It unions **only wire endpoints**, so two wires that meet in
a T — one's endpoint landing on the other's interior — land in different
components and the merge is invisible.

That is not an edge case. MEASURED on the legacy engine's `solar_charger_pd`
build: `+3V0` shorted to `GND`, 66 spec nets emitted as 51 — and
`_scan_net_merge` reported **total = 0**. The gate was not quiet because the
board was clean. It was quiet because it could not see a T.

KiCad's rule is not in doubt and the repo already relies on it elsewhere
(`legacy_emit._route_bonds_foreign_wire`, confirmed against kicad-cli 10 in
SR-811): *a wire endpoint/vertex landing anywhere on another wire is a
T-junction and bonds; a bare perpendicular crossing does not.*

⚠ This is deliberately NOT the interior coincidence that `_infer_wire_nets`
documents as tried-and-reverted. That one is a *label or power-symbol anchor*
on a wire's interior, which is genuinely ambiguous — a glyph merely collinear
with a passing wire read as a bond ERC does not have. A *wire endpoint* on a
wire interior has no such ambiguity.

The flag is nonetheless OPT-IN, and these tests pin why: adjudicated against
kicad-cli over all 97 checked-in corpus schematics, it newly flags 12 files —
**7 real merges nobody had ever reported**, and 5 false positives, every one
an `initial.kicad_sch`. `_scan_net_merge` refuses by default on `sch_gd`
(SR-707), so default-on would fail builds on those five.

SR-1279 has since re-emitted six of the seven real ones from their own
`spec.json`, so the live list is **1 real + 5 false** — see `_ADJUDICATED`
for which stayed and why.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import ViolationKind as VK
from kicad_mcp.authoring.sch.boundary_score import score_schematic

CORPUS = Path(__file__).parent / "datasets" / "hand_authored_references"


def _merges(path, *, t_junctions):
    sc = score_schematic(path, detect_net_merge=True,
                         detect_net_merge_t_junctions=t_junctions)
    return [v.description for v in sc.lethal if v.kind == VK.NET_MERGE]


def _board(tmp_path: Path, *, tee: bool) -> Path:
    """Two different-net wires. ``tee``: GND's vertical runs PAST the VCC
    stub's endpoint, so the stub ends on its interior — the exact shape a
    power-symbol leg makes when the glyph is placed beyond the part's other
    pin. Otherwise the vertical stops short and nothing touches.
    """
    end_y = 120.0 if tee else 104.0
    text = f"""(kicad_sch
\t(version 20250114)
\t(generator "test")
\t(uuid "0e5e5a5e-0000-4000-8000-000000000001")
\t(paper "A4")
\t(wire (pts (xy 100.0 100.0) (xy 110.0 100.0))
\t\t(uuid "00000000-0000-4000-8000-00000000000a"))
\t(wire (pts (xy 110.0 100.0) (xy 110.0 {end_y}))
\t\t(uuid "00000000-0000-4000-8000-00000000000b"))
\t(wire (pts (xy 120.0 110.0) (xy 110.0 110.0))
\t\t(uuid "00000000-0000-4000-8000-00000000000c"))
\t(label "VCC" (at 100.0 100.0 0)
\t\t(effects (font (size 1.27 1.27)) (justify left bottom))
\t\t(uuid "00000000-0000-4000-8000-00000000000d"))
\t(label "GND" (at 120.0 110.0 0)
\t\t(effects (font (size 1.27 1.27)) (justify left bottom))
\t\t(uuid "00000000-0000-4000-8000-00000000000e"))
)
"""
    out = tmp_path / ("tee.kicad_sch" if tee else "clear.kicad_sch")
    out.write_text(text)
    return out


# --- the capability ---------------------------------------------------------

def test_a_t_junction_bonds_and_the_default_detector_cannot_see_it(tmp_path):
    """The whole issue in one fixture: VCC's wire ends at (110, 110), which is
    the interior of GND's vertical. KiCad joins them; the endpoint-only
    union-find does not."""
    pcb = _board(tmp_path, tee=True)
    assert _merges(pcb, t_junctions=False) == [], (
        "the endpoint-only detector is expected to MISS this — if it now sees "
        "it, the shared connectivity changed and this test is measuring "
        "something else")
    found = _merges(pcb, t_junctions=True)
    assert len(found) == 1, found
    assert "GND" in found[0] and "VCC" in found[0]


def test_a_wire_that_stops_short_is_not_a_bond(tmp_path):
    """The control. Same two nets, same labels, GND's vertical ending above
    the VCC stub instead of past it — nothing touches, and the T-junction pass
    must stay quiet. Without this the test above would pass for a detector
    that simply flags everything."""
    pcb = _board(tmp_path, tee=False)
    assert _merges(pcb, t_junctions=False) == []
    assert _merges(pcb, t_junctions=True) == []


def test_the_default_is_off_so_no_existing_score_moves():
    """`detect_net_merge_t_junctions` defaults False everywhere, so every
    consumer's lex is byte-identical. Pinned because the flag's whole safety
    argument is that turning it on is a deliberate act."""
    import inspect

    from kicad_mcp.authoring.sch.boundary_score import score_pool
    for fn in (score_schematic, score_pool):
        p = inspect.signature(fn).parameters["detect_net_merge_t_junctions"]
        assert p.default is False, f"{fn.__name__} must default OFF"


# --- what it finds on the tracked corpus ------------------------------------

#: Checked-in references the T-junction pass newly flags, each ADJUDICATED
#: against kicad-cli's own netlist. "real" = kicad-cli confirms the emitted
#: partition is smaller than the spec's, i.e. the schematic genuinely shorts.
_ADJUDICATED = {
    # --- REAL merges, invisible to every gate until now --------------------
    # SR-1279 re-emitted six of the original seven from their own `spec.json`
    # (they were generated scaffolds, so re-emitting replaces a throwaway with
    # a better artifact) and every one of them now emits merge-free AND
    # netlist-complete, so they are gone from this list:
    #
    #   tps546c23/good_placement_wip      1 -> 0   lex (23,44,35,60) -> (0,0,4,34)
    #   tps65263/good_placement_wip       1 -> 0   lex (26,51,48,85) -> (0,1,7,29)
    #   adp5052/good_placement_wip        1 -> 0   lex ( 9,48,39,71) -> (0,0,11,33)
    #   tps56a37/good_placement_wip       1 -> 0   lex (13,10,14,28) -> (0,0,1,12)
    #   mcu_decoupling_congestion/…_wip   2 -> 0   lex (19,20,17,35) -> (0,0,12,18)
    #   regulator_with_fb_and_indicator/initial
    #                                     3 -> 0   lex ( 9, 8,10,21) -> (0,0,4,3)
    #
    # `tps65263/good_placement` is the one that stays: it is the only
    # NON-`_wip` file in the set, i.e. a hand-authored gold layout. Re-emitting
    # it would discard whatever the human encoded, which is a different call
    # and does not ride the same commit.
    "tps65263/good_placement": "real",               # 26 spec nets -> 18
    # --- FALSE positives. Every one is an `initial.kicad_sch` — the
    # deliberately-naive pre-placement fixtures, where glyphs and stubs stack
    # within a fraction of a millimetre. kicad-cli says the netlist matches
    # the spec exactly. This list is why the flag is opt-in, and it is the
    # list to drive to zero before flipping the default.
    "bus_with_third_consumer/initial": "false",
    "dual_ldo_power_tree/initial": "false",
    "four_sided_chip/initial": "false",
    "mcu_quad_decoupling/initial": "false",
    "same_net_doubled_wire/initial": "false",
}


@pytest.mark.parametrize(
    "key", [k for k, v in _ADJUDICATED.items() if v == "real"])
def test_a_real_corpus_merge_is_seen_only_with_the_pass(key):
    """These references short nets and NOTHING reported it. The `is not seen
    without` half is the point: it is what makes the finding a gap in the
    gate rather than a new opinion about the board."""
    sch = CORPUS / f"{key}.kicad_sch"
    if not sch.exists():
        pytest.skip(f"{key} absent")
    assert _merges(sch, t_junctions=False) == [], (
        f"{key}: the default detector started seeing this on its own — "
        f"re-adjudicate, the connectivity changed")
    assert _merges(sch, t_junctions=True), f"{key}: expected a real merge"


@pytest.mark.parametrize(
    "key", [k for k, v in _ADJUDICATED.items() if v == "false"])
def test_the_known_false_positives_are_declared_and_can_only_shrink(key):
    """Pinned so the list cannot grow quietly and so a fix shows up as a
    failure here — which is the signal to delete the entry and, once the list
    is empty, flip the default."""
    sch = CORPUS / f"{key}.kicad_sch"
    if not sch.exists():
        pytest.skip(f"{key} absent")
    assert _merges(sch, t_junctions=True), (
        f"{key} no longer false-positives — drop it from _ADJUDICATED. When "
        f"the 'false' set is empty, `detect_net_merge_t_junctions` can "
        f"default ON.")


def test_the_false_positives_really_are_false():
    """Ground truth, not opinion: kicad-cli's own netlist for each declared
    false positive reproduces the spec partition exactly. If this fails, the
    entry was misclassified and is a real merge."""
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    for key, verdict in _ADJUDICATED.items():
        if verdict != "false":
            continue
        folder, stem = key.split("/")
        sch = CORPUS / folder / f"{stem}.kicad_sch"
        spec_p = CORPUS / folder / "spec.json"
        if not (sch.exists() and spec_p.exists()):
            continue
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            shutil.copy(sch, work / sch.name)
            pro = sch.with_suffix(".kicad_pro")
            if pro.exists():
                shutil.copy(pro, work / pro.name)
            text, _log, rc = NL._run_cli_netlist(work / sch.name)
        assert rc == 0 and text.strip(), f"{key}: netlist export failed"
        ok, diff = NL.compare(NL.parse_kicad_netlist(text),
                              NL.spec_netlist(json.loads(spec_p.read_text())))
        assert ok, (
            f"{key} is declared a FALSE positive but kicad-cli says the "
            f"schematic really does merge nets "
            f"({diff.get('spec_partition_size')} -> "
            f"{diff.get('emit_partition_size')}). Reclassify it as 'real'.")
