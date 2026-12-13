"""SR-1562 — the SR-1511 routability probe licenses a recipe per BOARD, not per name.

``scripts/probe_1511_routability.py`` is the guard that decides whether a
``loop_orient_trial`` opt-in costs routability. Its first cut measured each
recipe on **one** board — whatever its own ``spec.json`` declares — and printed
``placement-bound 0 -> 0`` with nothing naming that board. The gates build
*variants*: ``test_route_feedback.py`` builds a 2-layer 15x15 economy board,
``test_bq25622_genuine.py`` a 6-layer one, ``test_1326_placement_report.py`` a
2-layer one.

That gap is SR-1557, measured rather than argued. Re-run with the sweep this
module guards:

    mcu_decoupling_congestion @default  : placement_bound 0 -> 0  [2L auto economy]
    mcu_decoupling_congestion @2L-tight : placement_bound 0 -> 1  [2L 15x15 economy]

The probe said clean win on the point it measured, the recipe shipped opted-in,
and the gate went red on the board the probe never built. So the thing worth
gating is not "does the probe run" but **"is its coverage at least as wide as
the claim it licenses"** — a guard narrower than its claim is the failure mode.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts/probe_1511_routability.py"


@pytest.fixture(scope="module")
def probe():
    spec = importlib.util.spec_from_file_location("_probe_1511", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # importable: the sweep is under main()
    return mod


def test_the_sweep_covers_the_boards_the_gates_build(probe):
    """Coverage floor. Two copper-layer counts is the minimum (a placement that
    escapes on 4 layers can be boxed on 2), and at least one variant must
    constrain the OUTLINE — the tight board is where SR-1557 appeared, and a
    layer-only sweep would still have missed it."""
    variants = probe.BOARD_VARIANTS
    assert "default" in variants and variants["default"] is None, \
        "the recipe's own declaration must stay in the sweep as the SR-1511 point"
    layer_counts = {v["layers"] for v in variants.values() if v}
    assert {2, 4} <= layer_counts, f"2- and 4-layer are both built by gates: {variants}"
    sized = [k for k, v in variants.items() if v and v.get("size_mm")]
    assert sized, "no outline-constrained variant — this is the SR-1557 board"


def test_the_tight_variant_is_the_board_the_1557_gate_builds(probe):
    """Pinned concretely, because 'a tight 2-layer board' is not a spec.
    ``test_route_feedback.py`` overrides ``layers: 2, size_mm: [15, 15]`` onto a
    spec carrying economy rules; the sweep's variant must be that board."""
    tight = probe.BOARD_VARIANTS["2L-tight"]
    assert tight["layers"] == 2
    assert tight["size_mm"] == [15, 15]
    assert tight["design_rules"]["default_clearance_mm"] == 0.25
    assert tight["design_rules"]["default_track_width_mm"] == 0.3


def test_board_for_merges_onto_the_specs_own_declaration(probe):
    """An override is a merge, not a replacement: a spec's ``design_rules`` (or
    any other key the variant is silent about) must survive, or the sweep would
    be measuring a board no gate builds either."""
    spec = {"board": {"layers": 4, "fab_profile": "jlcpcb_4layer",
                      "design_rules": {"min_clearance_mm": 0.1}}}
    board = probe._board_for(spec, {"layers": 2, "fab_profile": "generic_2layer"})
    assert board["layers"] == 2 and board["fab_profile"] == "generic_2layer"
    assert board["design_rules"] == {"min_clearance_mm": 0.1}
    # and the default variant leaves the declaration exactly as written
    assert probe._board_for(spec, None) == spec["board"]


def test_every_verdict_line_can_name_its_board(probe):
    """SR-1511's write-up asserted 'placement-bound 0 -> 0' with no indication of
    which board. The label is what stops a one-point number from reading as
    board-independent, so it has to carry layers, outline and rules."""
    label = probe._board_label({"layers": 2, "size_mm": [15, 15],
                                "fab_profile": "generic_2layer",
                                "design_rules": {"min_clearance_mm": 0.2}})
    assert "2L" in label and "15x15" in label
    assert "generic_2layer" in label and "economy" in label
    assert "auto" in probe._board_label({"layers": 4})   # no outline declared


def _m(recipe, variant, off_pb, on_pb, available=True):
    return {"recipe": recipe, "variant": variant, "board": {}, "board_label": "x",
            "off": {"available": available, "n_placement_bound": off_pb,
                    "n_failed": off_pb, "placement_bound": [],
                    "probe_clearance_mm": 0.2},
            "on": {"available": available, "n_placement_bound": on_pb,
                   "n_failed": on_pb, "placement_bound": [],
                   "probe_clearance_mm": 0.2}}


def test_a_win_on_the_default_and_a_regression_on_a_variant_is_not_licensed(probe):
    """The SR-1557 shape itself, as the verdict function sees it."""
    variants = {"default": None, "2L-tight": {}}
    v = probe.verdicts([_m("mcu", "default", 0, 0), _m("mcu", "2L-tight", 0, 1)],
                       [], variants)
    assert v["worse"] == {"mcu": ["2L-tight"]}
    assert v["clean"] == [], "a regression on ANY variant withholds the licence"


def test_clean_on_every_variant_is_licensed(probe):
    variants = {"default": None, "2L-tight": {}}
    v = probe.verdicts([_m("lt8640", "default", 0, 0), _m("lt8640", "2L-tight", 2, 1)],
                       [], variants)
    assert v["clean"] == ["lt8640"] and v["better"] == {"lt8640": ["2L-tight"]}
    assert v["worse"] == {}


@pytest.mark.parametrize("gap", ["krt-unavailable", "build-threw"])
def test_an_unmeasured_variant_withholds_the_licence(probe, gap):
    """An absent measurement is not a passing one. Whether the variant threw or
    KRT could not grade it, the recipe stays unlicensed — otherwise the sweep
    silently degrades back to the one-point probe it replaced."""
    variants = {"default": None, "2L-tight": {}}
    if gap == "krt-unavailable":
        ms = [_m("lt8640", "default", 0, 0),
              _m("lt8640", "2L-tight", 0, 0, available=False)]
        failed = []
    else:
        ms = [_m("lt8640", "default", 0, 0)]
        failed = [{"recipe": "lt8640", "variant": "2L-tight", "error": "boom"}]
    v = probe.verdicts(ms, failed, variants)
    assert v["clean"] == [], v
    assert v["unmeasured"] == {"lt8640": ["2L-tight"]}


def test_variants_flag_narrows_the_sweep(probe):
    names, variants = probe.parse_args(["--variants", "default,2L-tight", "lt8640"])
    assert names == ["lt8640"] and list(variants) == ["default", "2L-tight"]
    names, variants = probe.parse_args([])
    assert names == probe.MOVED and list(variants) == list(probe.BOARD_VARIANTS)
    with pytest.raises(SystemExit):
        probe.parse_args(["--variants", "nope"])
