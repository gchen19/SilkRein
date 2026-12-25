"""Solar_charger regression check — TWO tiers, and you need both.

* **lex tier** (``test_solar_charger_lex_tuple_no_regression``) — legibility.
* **netlist tier** (``test_solar_charger_netlist_matches_spec``, SR-797) —
  correctness. Added 2026-08-01 after four real net MERGES were found shipping
  on this design behind a green lex gate: a switching node (L4/D3/Q1) shorted
  to GND, R6 shorted out, two display data pins tied together.

⚠ **The lex tier is structurally incapable of catching a merge.** Every wire in
a merge is individually legal — they just connect the wrong things — so the lex
stays flat. ERC cannot see it either: merging makes nets *more* driven, not
less. Only a whole-project netlist compare sees it, which is why this file grew
a second tier rather than a tighter ceiling.

The missing pre-submit gate. Builds each solar_charger sheet via the
cluster-architecture path and asserts the ``boundary_score`` lex tuple
stays at or below the documented baseline. **The right direction of
change is DOWN** for every counter; a baseline drop is a step
forward and the ceilings should be tightened with the commit.

Pattern mirrors ``test_dense_corpus_score.py``: ceilings are the
current floor, slack is intentional to absorb 1-2 violation
fluctuation, and a substantive regression (~5+ HARD, any LETHAL)
trips the assertion.

This is the test the developer should run before claiming a
"cluster + boundary work" improvement. It catches the cases the
optimizer's internal safety-net misses — specifically the
predictive divergence where the optimizer's L-route heuristic says
"these moves reduce WIRE_THROUGH_FOREIGN_PIN" but the live emitter
disagrees once it bails 2-pin nets to per-pin labels.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest


_REPO = Path(__file__).resolve().parents[2]
_PKG_ROOT = _REPO / "kicad_mcp"          # dir that makes ``import kicad_mcp`` work
_SOLAR_ROOT = _REPO / "solar_charger"
_ASSIGN = _SOLAR_ROOT / "cluster_assignments.json"
_HELPER = Path(__file__).parent / "_solar_score_subprocess.py"


# Baselines + ceilings. Ceiling = baseline rounded up with ~10% slack
# on LETHAL+HARD. **The right direction of change is DOWN** — tighten
# these when a commit improves a column.
#
# 2026-05-25 RE-BASELINE: the cluster-architecture umbrella now enables
# avoid_pin_raking + pin_aware_decouplers (column-raking rejection +
# pin-aware decoupler snap). This collapsed the LETHAL floor —
# mcu_touch_display 30->7, charger_and_usb_pd 26->0 — and dropped HARD
# (58->30, 121->72) as the snapped decouplers stop manufacturing
# overlaps/rakes. Locking the new, much tighter floor in. (Measured via
# the PYTHONHASHSEED=0 subprocess; deterministic across runs.)
_BASELINES: dict[str, tuple[int, int, int, int]] = {
    # (LETHAL, HARD, SOFT, COSMETIC)
    # SR-1547 (2026-09-12): POWER_SYMBOL x LABEL priced — LETHAL 7 -> 10, all real
    # ink on the legacy build_sch emit (crops eyeballed): GND triangles drawn on
    # the RESE label @(457.2,111.1) and on the tail of Net-(C28-Pad2)
    # @(447.0,98.6), and the +5V arrow into the VBUS label @(48.3,289.5).
    # HARD 30 -> 35 is NOT this change: pristine origin/main (cdb62cab) builds
    # this sheet at (7, 35, 76, 49) — SR-1559's text-zone re-tier, the same move
    # SR-1550 recorded on charger_and_usb_pd below — and 35 was already over the
    # 30 x 1.15 ceiling there. Recorded at the measured value.
    "mcu_touch_display":   (10, 35, 77, 49),
    # SR-1534-SR-1536 (2026-09-08): score_schematic now prices the overlay-short
    # family and ink by default, and this lane exists to surface exactly the
    # silently-shipped defects that turned up: LETHAL 0 -> 3, all real ink on
    # the legacy build_sch emit (render crops under
    # renders/schematic/2026-09-08/1534-scorer-rules/sc_lethal{12,13,14}.png):
    #   * power_glyph_on_body — the +3V0 PWR_FLAG diamond drawn on TPS25810's
    #     pin-5 (AUX) column wire at the body edge, 4.61 mm² @ (193.8, 161.0);
    #   * power_glyph_on_body — the +VSYS PWR_FLAG diamond on TPS61235's pin-3
    #     (VIN) lead at the body corner, 4.61 mm² @ (303.0, 105.2);
    #   * wire_over_power_glyph — a foreign vertical wire through the VBUS
    #     flag's diamond, 0.30 mm² @ (229.9, 148.3).
    # HARD 72 -> 76 is the ink re-tier (label text over part bodies); SOFT and
    # COSMETIC fall (205 -> 166, 133 -> 118) — pad-strip phantoms retired.
    # SR-1550 (2026-09-12): the three flag LETHALs above are fixed — a flag
    # anchored on a chip pin now goes PAST the net's label on its own stub
    # (``find_pwr_flag_position_past_label``). Measured on main just before
    # the fix: (4, 85, 157, 117) — the scorer had moved under the recorded
    # (3, 76, 166, 118) since it was written (a label_over_label LETHAL,
    # '+3V0' over 'Net-(R2-Pad1)' at (130.2, 99.7), and HARD 76 -> 85 from the
    # text-zone re-tier), and after it: (1, 85, 155, 117). The one LETHAL
    # left is that label pair, not a flag.
    # SR-1547: LETHAL 1 -> 3 — GND triangles drawn on +BATT @(312.9,65.6) and
    # +VDC @(114.3,314.5), 26 % and 52 % of the label text under the glyph.
    "charger_and_usb_pd":  (3, 85, 156, 117),
}

_CEILING_SLACK_LETHAL = 1.15
_CEILING_SLACK_HARD = 1.15


# ---------------------------------------------------------------------------
# netlist tier (SR-797) — the gate the lex tier structurally cannot be
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# hierarchical sch_gd tier (SR-796) — criterion 3, kept true nightly
# ---------------------------------------------------------------------------

@pytest.mark.slow
def test_solar_charger_hier_sch_gd_netlist_matches_spec(tmp_path):
    """SR-796 (flip criterion 3): the 115-part TWO-SHEET solar_charger build under
    ``engine="sch_gd"`` reproduces the spec's net partition through a
    whole-project kicad-cli netlist export.

    The hierarchical spec is the union of the two committed per-sheet corpus
    fixtures (ref-union == solar_charger_full's 115 parts exactly; 20 genuine
    cross-sheet nets — power rails + the BQ/TPS control signals — exercise the
    SR-706 cross-sheet machinery the flat ``test_netlist_equivalence_large``
    tier cannot). First measured 2026-08-25: sch_gd GREEN where the bare
    legacy engine merged 5 nets (114 -> 109); full ladder + renders recorded
    on SR-796, reproducible via ``scripts/solar_796_criterion3.py``.

    ⚠ COST: ~1 h 50 m. build_multi_sheet_project auto-splits the 47-part sheet
    into two sub-30 partitions, and the lever auto-selector runs a full sweep
    on each (the 68-part sheet stays size-gated). Slow-marked and pinned to
    its own nightly-heavy shard (``solar-hier``) so it can never blow the
    ``remainder`` shard's cap (SR-810).
    """
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    if not shutil.which(NL.KICAD_CLI) and not Path(NL.KICAD_CLI).exists():
        pytest.skip(f"kicad-cli not available ({NL.KICAD_CLI})")

    base = _PKG_ROOT / "tests/datasets/hand_authored_references"
    parts, nets, libs = [], {}, {}
    for sheet, fx in (("mcu_touch_display", "solar_mcu_display"),
                      ("charger_and_usb_pd", "solar_charger_pd")):
        s = json.loads((base / fx / "spec.json").read_text())
        parts.extend({**p, "sheet": sheet} for p in s["parts"])
        for n in s["nets"]:
            nets.setdefault(n["name"], []).extend(n["nodes"])
        libs.update(s.get("_lib_symbols", {}))
    spec = {"parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in sorted(nets.items())],
            "_lib_symbols": libs}
    assert len(spec["parts"]) == 115, "fixture drift — re-anchor this test"

    # strict_footprints=False: the TE/UL parts' footprints live in
    # solar_charger's project-local .pretty dirs; this tier is schematic-only.
    res = build_project(spec, tmp_path, project_name="solar_charger",
                        engine="sch_gd", strict_footprints=False)
    assert res.get("ok", True), f"hier sch_gd build failed: {res}"

    root = tmp_path / "solar_charger.kicad_sch"
    net_text, log, rc = NL._run_cli_netlist(root)
    assert rc == 0 and net_text.strip(), (
        f"kicad-cli netlist export failed (rc={rc}): {log[-500:]}")
    emitted = NL.parse_kicad_netlist(net_text)
    assert emitted, "kicad-cli returned no nets — export is vacuous"
    # #877: a part's ``pin_map`` renumbers its symbol onto its pads (SR-2282). The USB-C
    # shield pin S1 is pad SH (#693), so the sheet carries J1.SH where the spec says J1.S1.
    # Compare in the numbers the sheet carries, as the build's own partition check does.
    renumbered = {r["ref"]: r["pins"]
                  for r in (res.get("package_pin_numbers") or {}).get("renumbered", [])}
    assert renumbered.get("J1", {}).get("S1") == "SH", (
        f"the USB-C shield is no longer renumbered onto its pad — re-anchor this test: "
        f"{renumbered.get('J1')}")
    spec_nl = {name: frozenset((r, renumbered.get(r, {}).get(p, p)) for r, p in nodes)
               for name, nodes in NL.spec_netlist(spec).items()}
    ok, diff = NL.compare(emitted, spec_nl)
    assert ok, (
        f"hier sch_gd emit re-partitions the spec's nets "
        f"(spec {diff['spec_partition_size']} -> emitted "
        f"{diff['emit_partition_size']}): a SMALLER emitted partition means "
        f"nets were MERGED — an electrical short in the artifact (SR-797 class; "
        f"the bare legacy engine ships exactly that on this design). "
        f"spec_only={diff['spec_only'][:3]} emit_only={diff['emit_only'][:3]}")
