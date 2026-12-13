"""SR-604 — ``sch_gd/glue.py`` split: the helpers moved VERBATIM into ``glue_result`` /
``glue_occupancy`` / ``glue_divider``; ``_run_once``, its two re-entrant gates, the ship-frame
cost and the entry points stay in ``glue``.

Two kinds of test:

* the façade contract — every moved name is re-exported as the SAME object, the staying names
  still live in ``glue``, and (the hazard a pure move can hide) no sibling LOADS a name that the
  suite rebinds on ``glue``: a test that patches ``glue.X`` only reaches callers whose globals
  are ``glue``'s, so a caller that moved would make that patch pass vacuously;
* direct, hand-checkable tests of the moved helpers no test named before the split.
"""
from __future__ import annotations

import dis
import types

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd import glue, glue_divider, glue_occupancy, glue_result
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.glue_divider import _pad_world_map, _pose_tap_at, _pt_near
from kicad_mcp.authoring.sch_gd.glue_occupancy import (
    _collapse_label_run,
    _pinned_report,
    _power_out_pads,
    _to_pool,
)
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg

SIBLINGS = (glue_result, glue_occupancy, glue_divider)

MOVED = {
    glue_result: ["_BLOCK_GAP_MM", "_pack_block_offsets", "RunResult"],
    glue_occupancy: ["_power_out_pads", "_title_bboxes", "_faithful_title_bboxes",
                     "_pinned_report", "_DECLASH_MAX_ROUNDS", "_coincident_foreign_pin_tips",
                     "_declash_nudge", "_apply_terminal_fuse_gate", "_apply_dangling_label_gate",
                     "_nudge_pierced_hosts", "_collapse_label_run", "_group_same_net_pin_labels",
                     "_to_pool"],
    glue_divider: ["_pt_near", "_find_floater_dividers", "_pad_world_map", "_remap_part_rigid",
                   "_pose_tap_at", "_restack_divider", "_stack_divider_floaters"],
}

# _maybe_synth_ic_symbols moved with _stage_prepare into glue_stages_frame (SR-1669)
STAYING = ["_run_once", "_ship_frame_lex_cost",
           "_gate_legibility_refine_final_frame", "_gate_connection_aware_orient",
           "run_on_spec", "select_best_levers"]

# Every ``glue.<name>`` the suite rebinds, from ``scratchpad/facade_patch_audit_1667.py
# kicad_mcp.authoring.sch_gd.glue`` on the pre-split tree (22 rebinds over these 8 names).
REBOUND_ON_GLUE = ["_run_once", "_gate_connection_aware_orient", "_ship_frame_lex_cost",
                   "_gate_legibility_refine_final_frame", "segments_touch_foreign",
                   "run_on_spec", "_AUTO_LEVER_MAX_PARTS", "solve_layout"]


def _codes(code):
    yield code
    for c in code.co_consts:
        if isinstance(c, types.CodeType):
            yield from _codes(c)


def _global_loads(mod) -> dict[str, set[str]]:
    """``{function qualname: global names its code loads}`` for every function DEFINED in
    ``mod`` (nested code objects included)."""
    out = {}
    for obj in vars(mod).values():
        fns = []
        if isinstance(obj, types.FunctionType) and obj.__module__ == mod.__name__:
            fns = [obj]
        elif isinstance(obj, type) and obj.__module__ == mod.__name__:
            fns = [v for v in vars(obj).values() if isinstance(v, types.FunctionType)]
        for fn in fns:
            out[fn.__qualname__] = {i.argval for c in _codes(fn.__code__)
                                    for i in dis.get_instructions(c)
                                    if i.opname in ("LOAD_GLOBAL", "LOAD_NAME")}
    return out


# --- the façade contract -----------------------------------------------------

@pytest.mark.parametrize("sibling", SIBLINGS, ids=lambda m: m.__name__.rsplit(".", 1)[-1])
def test_every_moved_name_is_reexported_as_the_same_object(sibling):
    for name in MOVED[sibling]:
        assert getattr(glue, name) is getattr(sibling, name), name


def test_the_moved_table_is_what_the_siblings_define():
    """Every function/class a sibling defines is in the table, and every table name lives in
    its sibling — so the parametrized identity check above covers the whole move."""
    for sibling, names in MOVED.items():
        own = {n for n, v in vars(sibling).items()
               if isinstance(v, (types.FunctionType, type)) and v.__module__ == sibling.__name__}
        assert own <= set(names), own - set(names)
        assert all(n in vars(sibling) for n in names)


def test_the_run_and_its_gates_stay_in_glue():
    for name in STAYING:
        fn = getattr(glue, name)
        assert fn.__module__ == glue.__name__, name
        assert fn.__globals__ is vars(glue), name


@pytest.mark.parametrize("name", REBOUND_ON_GLUE)
def test_no_sibling_reads_a_name_the_suite_rebinds_on_glue(name):
    """A ``monkeypatch.setattr(glue, name, spy)`` reaches only code whose globals are glue's.
    If a function in a sibling loaded ``name``, that caller would silently keep the original."""
    for sibling in SIBLINGS:
        readers = [q for q, names in _global_loads(sibling).items() if name in names]
        assert not readers, f"{sibling.__name__}: {readers} read {name}"


# SR-1669 moved two callers of rebound names into the stage siblings; the tests that rebind those
# names now go through ``tests/util/rebind.rebind_everywhere`` and assert the sibling is covered
# (test_net_fuse_gate, test_sch_gd_track_touch, test_sheet_clamp_1579).
READ_IN_STAGES = {"solve_layout": "glue_stages_place", "segments_touch_foreign": "glue_stages_wire"}


def _stage_modules():
    """Every ``glue_stages_*`` sibling, found by name so a later stage split is covered too."""
    import importlib
    import pkgutil

    from kicad_mcp.authoring.sch_gd import __path__ as pkg_path
    names = sorted(m.name for m in pkgutil.iter_modules(pkg_path)
                   if m.name.startswith("glue_stages_"))
    assert len(names) >= 5, names
    return [importlib.import_module(f"kicad_mcp.authoring.sch_gd.{n}") for n in names]


def test_the_rebound_names_still_have_a_reader():
    """Non-vacuity for the test above: each rebound name that glue's code calls is still read —
    in glue itself, or (the two in ``READ_IN_STAGES``) in the stage sibling whose tests were
    retargeted. ``run_on_spec`` and ``_AUTO_LEVER_MAX_PARTS`` are rebound for OTHER modules'
    callers, so they are exempt."""
    stages = {m.__name__.rsplit(".", 1)[-1]: m for m in _stage_modules()}
    in_glue = set().union(*_global_loads(glue).values())
    for name in REBOUND_ON_GLUE:
        if name in ("run_on_spec", "_AUTO_LEVER_MAX_PARTS"):
            continue
        where = READ_IN_STAGES.get(name)
        loads = set().union(*_global_loads(stages[where]).values()) if where else in_glue
        assert name in loads, (name, where or "glue")


def test_a_stage_move_that_strands_another_rebind_fails_here():
    """The set of rebound names read by a stage sibling is EXACTLY ``READ_IN_STAGES``: a later
    stage extraction that pulls another rebound name's caller out of glue fails here, and the
    fix is to retarget that test through ``rebind_everywhere`` and add the name above."""
    found = {}
    for m in _stage_modules():
        loads = set().union(*_global_loads(m).values())
        for name in REBOUND_ON_GLUE:
            if name in loads:
                found[name] = m.__name__.rsplit(".", 1)[-1]
    assert found == READ_IN_STAGES


# --- glue_occupancy ----------------------------------------------------------

def test_power_out_pads_reads_only_power_out_pins():
    block = ('(symbol "X" (pin power_in line (at 0 0 0) (length 2.54) (number "1"))'
             ' (pin power_out line (at 0 0 0) (length 2.54) (number "2"))'
             ' (pin passive line (at 0 0 0) (length 2.54) (number "3"))'
             ' (pin  power_out line (at 0 0 0) (length 2.54) (number   "VO")))')
    assert _power_out_pads(block) == {"2", "VO"}
    assert _power_out_pads('(symbol "Y" (pin input line (number "1")))') == set()


def _part(ref, at, rot=0.0):
    return PartSpec(ref=ref, value="", footprint="0402", at_mm=at, rotation_deg=rot)


def test_pinned_report_is_empty_without_pins():
    assert _pinned_report({"R1": _part("R1", (0.0, 0.0))}, None) == {}
    assert _pinned_report({"R1": _part("R1", (0.0, 0.0))}, {}) == {}


def test_pinned_report_names_the_drift_and_skips_what_it_cannot_see():
    parts = {"R1": _part("R1", (10.0, 20.0), 90.0),        # honoured exactly
             "R2": _part("R2", (13.0, 24.0)),              # moved 3-4-5
             "R3": _part("R3", (5.0, 5.0), 180.0),         # rotated only
             "R4": PartSpec(ref="R4", value="", footprint="0402", at_mm=None)}   # no pose
    pinned = {"R1": ((10.0, 20.0), 90.0), "R2": ((10.0, 20.0), 0.0),
              "R3": ((5.0, 5.0), 0.0), "R4": ((1.0, 1.0), 0.0), "R9": ((0.0, 0.0), 0.0)}
    rep = _pinned_report(parts, pinned)
    assert rep["pinned"] == ["R1", "R2", "R3", "R4", "R9"]
    assert rep["honoured"] is False
    assert [m["ref"] for m in rep["moved"]] == ["R2", "R3"]
    r2, r3 = rep["moved"]
    assert r2["drift_mm"] == 5.0 and r2["ended_at"] == [13.0, 24.0]
    assert r3["drift_mm"] == 0.0 and (r3["pinned_rot"], r3["ended_rot"]) == (0.0, 180.0)


def test_pinned_report_rounds_the_drift_to_a_tenth_of_a_micron():
    rep = _pinned_report({"R1": _part("R1", (1.23456789, 0.0))}, {"R1": ((0.0, 0.0), 0.0)})
    assert rep["moved"][0]["drift_mm"] == 1.2346


def test_pinned_report_honoured_when_nothing_moved():
    rep = _pinned_report({"R1": _part("R1", (1.0, 2.0))}, {"R1": ((1.0, 2.0), 0.0)})
    assert rep == {"pinned": ["R1"], "moved": [], "honoured": True}


def test_collapse_label_run_wires_consecutive_tips_and_keeps_the_first():
    labs = [LabelGlyph(at=(0.0, 0.0), net="N"), LabelGlyph(at=(0.0, 2.54), net="N"),
            LabelGlyph(at=(0.0, 7.62), net="N"), LabelGlyph(at=(9.0, 9.0), net="N")]
    g = Geometry()
    drop: set = set()
    assert _collapse_label_run(g, labs, [0, 1, 2], drop, "N") == 2
    assert g.wires == [WireSeg(a=(0.0, 0.0), b=(0.0, 2.54), net="N"),
                       WireSeg(a=(0.0, 2.54), b=(0.0, 7.62), net="N")]
    assert drop == {id(labs[1]), id(labs[2])}


def test_collapse_label_run_of_one_is_a_no_op():
    g, drop = Geometry(), set()
    assert _collapse_label_run(g, [LabelGlyph(at=(0.0, 0.0), net="N")], [0], drop, "N") == 0
    assert g.wires == [] and drop == set()


def test_to_pool_registers_bodies_tips_wires_and_padded_regions():
    g = Geometry()
    g.wires.append(WireSeg(a=(0.0, 0.0), b=(5.0, 0.0), net="A"))
    bboxes = {"R1": (0.0, 0.0, 2.0, 4.0), "R2": (10.0, 1.0, 12.0, 6.0),
              "U1": (20.0, 0.0, 30.0, 9.0)}
    bboxes["R3"] = (40.0, 0.0, 41.0, 1.0)
    pool = _to_pool(bboxes, g, {"R1": "psu", "R2": "psu", "U1": None, "R3": ""},
                    pin_tips={("R1", "1"): (1.0, 0.0)})
    assert {o.uuid for o in pool.iter_kind(Kind.BODY)} == {"R1", "R2", "U1", "R3"}
    tip = pool.get("pin_R1_1")
    assert tip is not None and tip.anchor == (1.0, 0.0)
    wire = pool.get("wire_0")
    assert wire is not None and wire.name == "A"
    regions = list(pool.iter_kind(Kind.SUBSYSTEM_REGION))
    assert [r.name for r in regions] == ["psu"]      # U1 (None) and R3 ("") have no region
    assert regions[0].bbox == (-2.0, -2.0, 14.0, 8.0)    # union of R1+R2, padded by 2 mm
    assert regions[0].anchor == (6.0, 3.0)


def test_to_pool_without_tips():
    pool = _to_pool({"R1": (0.0, 0.0, 1.0, 1.0)}, Geometry(), {})
    assert len(pool) == 1


# --- glue_divider ------------------------------------------------------------

def test_pt_near_is_a_strict_per_axis_box():
    assert _pt_near((0.0, 0.0), (0.39, -0.39))
    assert not _pt_near((0.0, 0.0), (0.4, 0.0))           # strict
    assert not _pt_near((0.0, 0.0), (0.0, 0.41))
    assert _pt_near((0.0, 0.0), (1.0, 0.0), t=1.01)


@pytest.fixture(scope="module")
def resistor_catalog():
    cat = SymbolCatalog()
    cat.ensure(_lib_id(_part("R1", (0.0, 0.0))))
    return cat


def test_pad_world_map_is_pin_world_position_per_pad(resistor_catalog):
    p = _part("R1", (50.0, 60.0), 90.0)
    m = _pad_world_map(p, resistor_catalog)
    assert set(m) == {"1", "2"}
    for pad, xy in m.items():
        assert xy == pin_world_position(p, pad, resistor_catalog)


@pytest.mark.parametrize("away", [(0.0, 1.0), (0.0, -1.0), (1.0, 0.0), (-1.0, 0.0)])
def test_pose_tap_at_lands_the_tap_and_points_the_other_pad_away(resistor_catalog, away):
    parts = {"R1": _part("R1", (0.0, 0.0))}
    span = pin_world_position(parts["R1"], "1", resistor_catalog)
    other = pin_world_position(parts["R1"], "2", resistor_catalog)
    length = ((span[0] - other[0]) ** 2 + (span[1] - other[1]) ** 2) ** 0.5
    target = (100.0, 100.0)
    at, rot = _pose_tap_at(parts, resistor_catalog, "R1", "1", target, away)
    placed = PartSpec(ref="R1", value="", footprint="0402", at_mm=at, rotation_deg=rot)
    tap = pin_world_position(placed, "1", resistor_catalog)
    far = pin_world_position(placed, "2", resistor_catalog)
    assert tap == pytest.approx(target)
    assert far == pytest.approx((target[0] + away[0] * length, target[1] + away[1] * length))
