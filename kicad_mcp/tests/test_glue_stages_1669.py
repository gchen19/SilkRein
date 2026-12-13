"""SR-1669 — the ``_run_once`` construction stages, tested directly.

Two kinds of test:

* the DRIVER's contract — ``_run_once`` calls its twelve construction stages once each, in
  pipeline order, and each host stage calls its sub-stages; spies delegate, so the emit is
  byte-identical to an unspied run (the stage seam adds nothing);
* stages on synthetic inputs, no full build: pin geometry, block packing, the layout plan.

The byte gate for the extraction itself is ``scratchpad/characterize_1669.py`` (1,092 cases).
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec, parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd import (
    glue,
    glue_stages_hygiene,
    glue_stages_place,
    glue_stages_wire,
)
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue_options import _RunOptions
from kicad_mcp.authoring.sch_gd.glue_result import _BLOCK_GAP_MM
from kicad_mcp.authoring.sch_gd.glue_stages_place import (
    _stage_layout_plan,
    _stage_pack_blocks,
    _stage_pin_geometry,
)
from kicad_mcp.authoring.sch_gd.verification.golden import _serialize, load_spec


def _stage_modules():
    """Every ``glue_stages_*`` sibling, found by name so a later split is covered too."""
    import importlib
    import pkgutil

    from kicad_mcp.authoring.sch_gd import __path__ as pkg_path
    return tuple(importlib.import_module(f"kicad_mcp.authoring.sch_gd.{m.name}")
                 for m in sorted(pkgutil.iter_modules(pkg_path), key=lambda m: m.name)
                 if m.name.startswith("glue_stages_"))


STAGE_MODULES = _stage_modules()
# The driver's stage calls, in pipeline order (SR-1669 parts 1-3). Every one is called on every
# build; a lever's gate lives INSIDE its stage. test_the_driver_list_is_the_driver pins this
# list to _run_once's own source.
DRIVER_STAGES = [
    "_stage_prepare", "_stage_layout_plan", "_stage_place_parts", "_stage_pack_blocks",
    "_stage_pair_motifs", "_stage_pin_geometry", "_stage_center_on_sheet",
    "_stage_layer2_templates", "_stage_post_template_placement", "_stage_declash_seed",
    "_stage_classify_nets", "_stage_route_wire_nets", "_stage_complete_geometry",
    "_stage_label_slide", "_stage_guarded_label_slide", "_stage_crossing_reroute",
    "_stage_legibility_refine", "_stage_wire_hygiene", "_stage_port_labels",
    "_stage_power_glyph_pierce", "_stage_trunk_and_column_labels", "_stage_host_nudge",
    "_stage_glyph_label_refine", "_stage_group_pin_labels", "_stage_divider_restack",
    "_stage_derake_uncross", "_stage_convert_label_rescue", "_stage_interior_pin_leaders",
    "_stage_terminal_open_gate", "_stage_terminal_fuse_gate", "_stage_dangling_label_gate",
    "_stage_legibility_score", "_stage_pin_tip_declash", "_stage_result",
]
# host stage -> the sub-stages it ALWAYS calls (each looked up in the host's own module);
# wire hygiene is default ON, so its passes run on every default build
SUB_STAGES = {
    glue_stages_place: ["_stage_place_solve", "_stage_comb_orient_settle"],
    glue_stages_wire: ["_stage_route_hops", "_stage_net_glyphs", "_stage_place_power_glyphs"],
    glue_stages_hygiene: ["_stage_hygiene_scorers", "_stage_hygiene_first_pass",
                          "_stage_hygiene_uncross_pass", "_stage_hygiene_pin_text_pass",
                          "_stage_hygiene_pin_stub_pass", "_stage_flag_occupancy",
                          "_stage_flag_need", "_stage_flag_place"],
}


# --- the driver ----------------------------------------------------------------------------

def test_run_once_calls_every_stage_once_in_pipeline_order(monkeypatch):
    spec = load_spec("rc_lowpass")
    plain = _serialize(glue._run_once(copy.deepcopy(spec)))

    calls: list[str] = []

    def spy(name, fn):
        def wrapped(*a, **k):
            calls.append(name)
            return fn(*a, **k)
        return wrapped

    # the driver resolves its stages through glue's globals (the re-exports) ...
    for name in DRIVER_STAGES:
        monkeypatch.setattr(glue, name, spy(name, getattr(glue, name)))
    # ... and a host stage resolves its sub-stages through its own module
    for mod, names in SUB_STAGES.items():
        for name in names:
            monkeypatch.setattr(mod, name, spy(name, getattr(mod, name)))
    spied = _serialize(glue._run_once(copy.deepcopy(spec)))

    driver = [c for c in calls if c in DRIVER_STAGES]
    assert driver == DRIVER_STAGES
    for names in SUB_STAGES.values():
        for name in names:
            assert calls.count(name) == 1, (name, calls)
    assert spied == plain


def test_the_driver_list_is_the_driver():
    """DRIVER_STAGES is read off _run_once's own calls, in source order — so the order test
    above cannot drift from the driver it claims to describe."""
    import ast
    import inspect
    fn = ast.parse(inspect.getsource(glue._run_once)).body[0]
    calls = sorted((c for c in ast.walk(fn) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name) and c.func.id.startswith("_stage_")),
                   key=lambda c: c.lineno)
    assert [c.func.id for c in calls] == DRIVER_STAGES


def test_every_stage_takes_opts_first():
    for mod in STAGE_MODULES:
        for name, fn in vars(mod).items():
            if name.startswith("_stage_") and callable(fn):
                code = fn.__code__
                assert code.co_varnames[0] == "opts", name
                assert code.co_argcount == 1, f"{name}: everything but opts is keyword-only"


# --- synthetic stages ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def catalog():
    cat = SymbolCatalog()
    cat.ensure(_lib_id(PartSpec(ref="R1", value="", footprint="0402")))
    return cat


def _r(ref, at, rot=0.0):
    return PartSpec(ref=ref, value="", footprint="0402", at_mm=at, rotation_deg=rot)


def test_pin_xy_is_pin_world_position_and_none_for_the_unknown(catalog):
    parts = {"R1": _r("R1", (50.8, 50.8), 90.0)}
    pin_xy, _ = _stage_pin_geometry(_RunOptions(), parts=parts, catalog=catalog)
    for pad in ("1", "2"):
        assert pin_xy("R1", pad) == pin_world_position(parts["R1"], pad, catalog)
    assert pin_xy("R9", "1") is None                 # no such part
    assert pin_xy("R1", "7") is None                 # no such pad (the exception is swallowed)


def test_pin_xy_reads_the_live_parts_dict(catalog):
    """The closure binds the dict, not a snapshot: a later stage's re-placement is seen."""
    parts = {"R1": _r("R1", (0.0, 0.0))}
    pin_xy, _ = _stage_pin_geometry(_RunOptions(), parts=parts, catalog=catalog)
    before = pin_xy("R1", "1")
    parts["R1"] = _r("R1", (25.4, 0.0))
    after = pin_xy("R1", "1")
    assert after == (before[0] + 25.4, before[1])


@pytest.mark.parametrize("rot", [0.0, 90.0, 180.0, 270.0])
def test_pin_outward_is_an_axis_unit_vector_pointing_apart(catalog, rot):
    parts = {"R1": _r("R1", (0.0, 0.0), rot)}
    _, pin_outward = _stage_pin_geometry(_RunOptions(), parts=parts, catalog=catalog)
    a, b = pin_outward("R1", "1"), pin_outward("R1", "2")
    assert a in {(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)}
    assert (a[0] + b[0], a[1] + b[1]) == (0.0, 0.0)            # the two leads face apart
    assert pin_outward("R9", "1") == (0.0, 1.0)                # unknown part: the fallback


def _plan(*blocks):
    return SimpleNamespace(blocks=[SimpleNamespace(id=f"b{i}", member_refs=list(refs))
                                   for i, refs in enumerate(blocks)])


def test_pack_blocks_separates_two_coincident_blocks_by_the_gap():
    parts = {"R1": _r("R1", (100.0, 50.0)), "R2": _r("R2", (100.0, 50.0))}
    halves = {"R1": (5.0, 3.0), "R2": (5.0, 3.0)}
    diag = Diagnostics()
    _stage_pack_blocks(_RunOptions(), plan=_plan(["R1"], ["R2"]), parts=parts, halves=halves,
                       diag=diag)
    (x1, y1), (x2, y2) = parts["R1"].at_mm, parts["R2"].at_mm
    assert (y1, y2) == (50.0, 50.0)                            # one row: y untouched
    left, right = sorted([x1, x2])
    assert (right - 5.0) - (left + 5.0) == pytest.approx(_BLOCK_GAP_MM)
    assert [r.rule for r in diag.records] == ["block_pack"]


def test_pack_blocks_keeps_a_block_rigid():
    parts = {"R1": _r("R1", (0.0, 0.0)), "R2": _r("R2", (10.0, 4.0)), "R3": _r("R3", (0.0, 0.0))}
    halves = dict.fromkeys(parts, (2.0, 2.0))
    _stage_pack_blocks(_RunOptions(), plan=_plan(["R1", "R2"], ["R3"]), parts=parts,
                       halves=halves, diag=None)
    (a, b), (c, d) = parts["R1"].at_mm, parts["R2"].at_mm
    assert (c - a, d - b) == (10.0, 4.0)                       # intra-block layout kept


@pytest.mark.parametrize("plan", [None, _plan(["R1", "R2"])], ids=["no_plan", "one_block"])
def test_pack_blocks_is_a_no_op_below_two_blocks(plan):
    parts = {"R1": _r("R1", (1.0, 2.0)), "R2": _r("R2", (3.0, 4.0))}
    before = dict(parts)
    diag = Diagnostics()
    _stage_pack_blocks(_RunOptions(), plan=plan, parts=parts,
                       halves=dict.fromkeys(parts, (1.0, 1.0)), diag=diag)
    assert parts == before and diag.records == []


def test_pack_blocks_skips_a_block_with_no_placed_member():
    parts = {"R1": _r("R1", (0.0, 0.0))}
    _stage_pack_blocks(_RunOptions(), plan=_plan(["R1"], ["GONE"]), parts=parts,
                       halves={"R1": (1.0, 1.0)}, diag=None)
    # the empty block is skipped (it would have no bbox); the lone measured block is tiled
    # from x = 0 like any first block, so its left edge (x - half-width) lands there
    assert parts["R1"].at_mm == (1.0, 0.0)


def test_layout_plan_off_is_none_and_no_blocks():
    circuit = parse_spec(load_spec("rc_lowpass"), strict=False)
    assert _stage_layout_plan(_RunOptions(use_plan=False), circuit=circuit,
                              diag=Diagnostics()) == (None, {})


def test_layout_plan_block_of_inverts_the_plan():
    circuit = parse_spec(load_spec("signal_chain_3block"), strict=False)
    plan, block_of = _stage_layout_plan(_RunOptions(), circuit=circuit, diag=Diagnostics())
    assert plan is not None and len(plan.blocks) > 1
    assert block_of == {r: b.id for b in plan.blocks for r in b.member_refs}


def test_pack_blocks_wraps_a_row_that_would_pass_the_target_width():
    """Two 200-mm-wide blocks: the second would run past the A4-usable / aspect target, so it
    starts a new row BELOW the first (SR-279) instead of extending a ribbon."""
    parts = {"R1": _r("R1", (0.0, 0.0)), "R2": _r("R2", (0.0, 0.0))}
    halves = {"R1": (100.0, 5.0), "R2": (100.0, 5.0)}
    _stage_pack_blocks(_RunOptions(), plan=_plan(["R1"], ["R2"]), parts=parts, halves=halves,
                       diag=None)
    (x1, y1), (x2, y2) = parts["R1"].at_mm, parts["R2"].at_mm
    assert x1 == x2 == 100.0                                   # both rows start at x = 0
    assert y2 - y1 == pytest.approx(10.0 + _BLOCK_GAP_MM)      # one block height + the gap


def test_layout_plan_last_block_wins_a_shared_ref(monkeypatch):
    """``block_of`` is written block by block, so a ref two blocks list ends up in the LATER
    one. Real plans partition their refs; this pins the verbatim semantics anyway."""
    plan = _plan(["R1", "R2"], ["R2", "R3"])
    monkeypatch.setattr(glue_stages_place, "build_layout_plan", lambda *a, **k: plan)
    got_plan, block_of = _stage_layout_plan(_RunOptions(), circuit=None, diag=None)
    assert got_plan is plan
    assert block_of == {"R1": "b0", "R2": "b1", "R3": "b1"}
