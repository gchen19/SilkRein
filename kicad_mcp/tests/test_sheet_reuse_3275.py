"""SR-3275 — keep a drawn sheet, or rebuild its recorded lever combo, when the sheet's
inputs are unchanged (``silkrein.schematic.authoring.sch.sheet_reuse``).

The bar is the bytes a full search writes for the same inputs, so every test here
compares against a second directory built with ``reuse_schematic="search"``, step for
step (a rebuild under ``preserve_edits`` reads what the previous build left, so the
reference is rebuilt the same number of times).

* a repeat build is ``kept`` or ``pinned`` and writes the full search's ``.kicad_sch``
  and ``.kicad_pcb``;
* every class of key change forces a search — a spec field that reaches the drawing
  (a value, one part's ``at_mm``, a ``rotation_deg``), an option, a lever default, the
  package version, an environment switch, the hash seed;
* a change to the ``board`` block or to the board pose (``pcb_at_mm`` /
  ``pcb_rotation_deg``) alone does not, and nothing in the schematic package reads
  either;
* a hand edit is preserved exactly as a full search preserves it; a hierarchy is
  recorded per sheet; ``preserve_edits=False`` leaves the record in place; a direct
  ``build_sch`` call is untouched.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import warnings
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch import sheet_reuse
from silkrein.schematic.authoring.sch_gd import registry, run_stats, selection

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.entry import build_sch
from tests.util.product_tree import product_files

_DATA = Path(__file__).parent / "data" / "build_latency_3260"
pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


def _spec(name: str = "rc_filter_masked") -> dict:
    return json.loads((_DATA / f"{name}.json").read_text())["spec"]


def _build(spec, out, **kw) -> dict:
    kw.setdefault("sheet_layout", "search")      # #366: the cache of the search engine
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t", **kw)


def _files(out: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(out.iterdir())
            if p.suffix in (".kicad_sch", ".kicad_pcb")}


def _passes(spec, out, **kw) -> tuple[dict, int]:
    """The build and how many times the sch_gd pipeline ran for it."""
    with run_stats.collecting() as stats:
        res = _build(spec, out, **kw)
    return res, int(stats.get("pipeline_runs", 0))


def _how(res: dict) -> str:
    return res["schematic_reuse"]["how"]


def _settled(tmp_path, spec=None, **kw) -> Path:
    """A directory whose next identical build is ``kept``."""
    out = tmp_path / "auto"
    for _ in range(3):
        res = _build(spec or _spec(), out, **kw)
    assert _how(res) == "kept"
    return out


# -- the bar: byte-identical to a full search ------------------------------------------

@pytest.mark.parametrize("name", ["rc_filter_masked", "oos_reroute"])
@pytest.mark.parametrize("preserve_edits", [False, True])
def test_a_repeat_build_writes_the_full_searchs_bytes(tmp_path, name, preserve_edits):
    spec, auto, ref = _spec(name), tmp_path / "auto", tmp_path / "ref"
    hows = []
    for _ in range(3):
        res = _build(spec, auto, preserve_edits=preserve_edits)
        full = _build(spec, ref, preserve_edits=preserve_edits, reuse_schematic="search")
        assert _how(full) == "searched"
        assert _files(auto) == _files(ref)
        hows.append(_how(res))
    # A lock appears after the first preserve_edits build, which changes the inputs of
    # the second (the pins), so that one is the recorded combo and the third is kept.
    assert hows == (["searched", "pinned", "kept"] if preserve_edits
                    else ["searched", "kept", "kept"])
    assert _passes(spec, auto, preserve_edits=preserve_edits)[1] == 0    # kept runs nothing


def test_a_sheet_that_is_not_the_recorded_one_is_rebuilt_from_the_combo(tmp_path):
    spec, ref = _spec("oos_reroute"), tmp_path / "ref"
    out = _settled(tmp_path, spec, preserve_edits=False)
    shutil.rmtree(ref, ignore_errors=True)
    for memo in (m for n, m in vars(registry).items() if "CACHE" in n):
        memo.clear()                                    # a cold search, as a new server's
    searched, full_passes = _passes(spec, ref, preserve_edits=False,
                                    reuse_schematic="search")
    sheet = out / "t.kicad_sch"
    sheet.write_text(sheet.read_text() + "\n")          # same parts, not the same file
    res, passes = _passes(spec, out, preserve_edits=False)
    assert _how(res) == "pinned"
    assert "not the recorded one" in res["schematic_reuse"]["reason"]
    assert _files(out) == _files(ref)
    assert passes == 1 < full_passes
    assert res["lever_selection"] == searched["lever_selection"]


# -- every class of key change forces a search ------------------------------------------

def _value(spec):
    spec["parts"][1]["value"] = "9k9"


def _one_part_moved(spec):
    spec["parts"][1]["at_mm"] = [85.0, 50.0]
    # SR-3447: ``at_mm`` is also that part's BOARD pose when it has no ``pcb_at_mm``, and
    # (85, 50) is off the 30 x 20 mm outline — a build refused before the schematic is
    # drawn, so there would be no sheet to reuse. Keep the board pose on the board; the
    # board pose is not in the reuse key (``PART_KEYS_NOT_READ``), so the move still
    # reaches the drawing exactly as before.
    spec["parts"][1]["pcb_at_mm"] = [15.0, 10.0]


def _one_part_turned(spec):
    spec["parts"][1]["rotation_deg"] = 90


def _net_renamed(spec):
    spec["nets"][0]["name"] = "IN_X"


@pytest.mark.parametrize("change", [_value, _one_part_moved, _one_part_turned, _net_renamed])
def test_a_spec_field_that_reaches_the_drawing_forces_a_search(tmp_path, change):
    out = _settled(tmp_path, preserve_edits=False)
    spec = _spec()
    change(spec)
    res = _build(spec, out, preserve_edits=False)
    assert _how(res) == "searched"
    _build(spec, tmp_path / "ref", preserve_edits=False, reuse_schematic="search")
    assert _files(out) == _files(tmp_path / "ref")


@pytest.mark.parametrize("option", [{"lever_budget_seconds": 600.0},
                                    {"single_sheet_global_labels": "all"},
                                    {"sch_gd_levers": {"port_labels": True}}])
def test_an_option_forces_a_search(tmp_path, option):
    out = _settled(tmp_path, preserve_edits=False)
    assert _how(_build(_spec(), out, preserve_edits=False, **option)) == "searched"


def test_a_lever_default_forces_a_search(tmp_path, monkeypatch):
    out = _settled(tmp_path, preserve_edits=False)
    monkeypatch.setattr(selection, "_AUTO_LEVER_MAX_PARTS", 29)
    assert _how(_build(_spec(), out, preserve_edits=False)) == "searched"


def test_a_run_once_default_is_in_the_key(monkeypatch):
    from silkrein.schematic.authoring.sch_gd import glue
    before = sheet_reuse.run_key(_spec(), {}, {})
    name = next(iter(glue._run_once.__kwdefaults__))
    monkeypatch.setitem(glue._run_once.__kwdefaults__, name, "changed")
    assert sheet_reuse.run_key(_spec(), {}, {}) != before


def test_the_package_version_forces_a_search(tmp_path, monkeypatch):
    out = _settled(tmp_path, preserve_edits=False)
    bumped = {**sheet_reuse.code_fingerprint(),
              "versions": {"silkrein-schematic": "99.0.0"}}
    monkeypatch.setattr(sheet_reuse, "_CODE", bumped)
    assert _how(_build(_spec(), out, preserve_edits=False)) == "searched"


def test_the_source_is_in_the_fingerprint_not_only_the_version():
    code = sheet_reuse.code_fingerprint()
    assert code["versions"].get("silkrein-schematic")
    assert len(code["source"]) == 64


@pytest.mark.parametrize("patch", ["env", "seed"])
def test_an_environment_switch_or_another_hash_seed_forces_a_search(
        tmp_path, monkeypatch, patch):
    out = _settled(tmp_path, preserve_edits=False)
    if patch == "env":
        monkeypatch.setenv("KICAD_MCP_SCORE_INPUT_SHADOW", "1")
    else:
        monkeypatch.setattr(sheet_reuse, "_hash_seed", lambda: 12345)
    assert _how(_build(_spec(), out, preserve_edits=False)) == "searched"


# -- what is NOT in the key --------------------------------------------------------------

def _board_block(spec):
    spec["board"] = {"size_mm": [60, 45]}


def _board_pose(spec):
    # SR-3447: every pose inside the 40 x 30 mm outline — a pose off it is refused before
    # the schematic is drawn, and this test is about the sheet being kept.
    for i, part in enumerate(spec["parts"]):
        part["pcb_at_mm"] = [6.0 + 9 * i, 20.0 - 2 * i]
        part["pcb_rotation_deg"] = 90.0 * (i % 4)


@pytest.mark.parametrize("change", [_board_block, _board_pose])
def test_a_board_only_change_keeps_the_sheet_and_rebuilds_the_board(tmp_path, change):
    spec = _spec()
    spec["board"] = {"size_mm": [40, 30]}
    out = _settled(tmp_path, spec, preserve_edits=False)
    sheet, board = (out / "t.kicad_sch").read_bytes(), (out / "t.kicad_pcb").read_bytes()
    change(spec)
    res = _build(spec, out, preserve_edits=False)
    assert _how(res) == "kept"
    assert (out / "t.kicad_sch").read_bytes() == sheet
    assert (out / "t.kicad_pcb").read_bytes() != board    # the board followed the spec
    _build(spec, tmp_path / "ref", preserve_edits=False, reuse_schematic="search")
    assert _files(out) == _files(tmp_path / "ref")


def test_nothing_in_the_schematic_package_reads_the_keys_left_out():
    """``board`` and the board pose are the keys left out of the hash. If a read of one
    appears in this package, take it off ``sheet_reuse``'s lists.

    One reader is no part of that hash: the rule layout labels the nets the ``board`` block
    names, and ``rule_sheet_stage`` puts those names in the key of the sheets it draws
    (#366; ``test_a_board_block_that_names_a_net_redraws_a_rule_drawn_sheet`` holds it).
    ``<name>.kicad_mcp.board.json`` is the build's record, not the spec's block.

    ``compose_sheets`` has a store of its own (#719) and leaves the same two keys out of it."""
    root = Path(sheet_reuse.__file__).resolve().parents[2]      # silkrein/schematic
    pattern = re.compile(
        r"""\.board\b(?!\.json)|\[["']board["']\]|\.get\(["']board["']|pcb_at_mm|pcb_rotation_deg""")
    hits = [(str(p.relative_to(root)), line.strip()) for p in product_files().values()  # SR-3087
            if root in p.parents and p.name != "sheet_reuse.py"
            for line in p.read_text().splitlines()
            if pattern.search(line) and not line.lstrip().startswith("#")]
    assert hits == [("authoring/block_sheets/same_circuit.py",
                     ('_PLACED = {"ref", "sheet", "subsystem", "at_mm", "rotation_deg", '
                      '"pcb_at_mm", "pcb_rotation_deg"}')),
                    ("authoring/rule_layout/board_names.py",
                     'said = set(_texts(spec.get("board") or {}))')]
    assert sheet_reuse.SPEC_KEYS_NOT_READ == ("board",)
    assert sheet_reuse.PART_KEYS_NOT_READ == ("pcb_at_mm", "pcb_rotation_deg")


# -- the caller's override, and what a direct call sees ------------------------------------

def test_a_caller_can_force_the_full_search(tmp_path):
    out = _settled(tmp_path, preserve_edits=False)
    res = _build(_spec(), out, preserve_edits=False, reuse_schematic="search")
    assert res["schematic_reuse"] == {"how": "searched",
                                      "reason": "a full search was asked for"}
    assert "schematic_reused" not in res                 # not the SR-1231 report
    assert _how(_build(_spec(), out, preserve_edits=False)) == "kept"   # and it recorded
    with pytest.raises(ValueError, match="reuse_schematic must be"):
        _build(_spec(), out, reuse_schematic="always")


def test_a_direct_build_sch_reads_and_writes_no_record(tmp_path):
    sch = tmp_path / "s.kicad_sch"
    first = build_sch(_spec(), sch, preserve_edits=False)
    again = build_sch(_spec(), sch, preserve_edits=False)
    assert "schematic_reuse" not in first and "schematic_reuse" not in again
    assert not sheet_reuse.record_path(sch).exists()
    with sheet_reuse.policy("auto"):
        assert build_sch(_spec(), sch, preserve_edits=False)["schematic_reuse"]["how"] \
            == "searched"
        assert build_sch(_spec(), sch, preserve_edits=False)["schematic_reuse"]["how"] \
            == "kept"
    assert sheet_reuse.record_path(sch).name == "s.kicad_mcp.reuse.json"


def test_an_unreadable_record_costs_a_search_and_nothing_else(tmp_path):
    out = _settled(tmp_path, preserve_edits=False)
    before = _files(out)
    sheet_reuse.record_path(out / "t.kicad_sch").write_text("{not json")
    res = _build(_spec(), out, preserve_edits=False)
    assert _how(res) == "searched" and _files(out) == before
    sheet_reuse.record_path(out / "t.kicad_sch").unlink()
    assert _how(_build(_spec(), out, preserve_edits=False)) == "searched"


# -- edit preservation -------------------------------------------------------------------

def _move_part_in_file(sch: Path, ref: str, dx: float, dy: float) -> None:
    text = sch.read_text()
    for m in re.finditer(r"\n\t\(symbol\n(.*?)\n\t\)", text, re.DOTALL):
        if f'(property "Reference" "{ref}"' not in m.group(1):
            continue
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)", m.group(1))
        moved = m.group(0).replace(
            at.group(0), f"(at {float(at.group(1)) + dx:.4f} {float(at.group(2)) + dy:.4f} "
                         f"{at.group(3)})", 1)
        sch.write_text(text[:m.start()] + moved + text[m.end():])
        return
    raise AssertionError(ref)


def _outcome(spec, out, **kw):
    """The build's files, or the refusal it raised."""
    try:
        _build(spec, out, **kw)
    except ValueError as exc:
        return type(exc).__name__, str(exc)[:80]
    return _files(out)


def test_a_hand_edit_is_preserved_exactly_as_a_full_search_preserves_it(tmp_path):
    spec, auto, ref = _spec("oos_reroute"), tmp_path / "auto", tmp_path / "ref"
    for _ in range(3):
        last = _build(spec, auto)
        _build(spec, ref, reuse_schematic="search")
    assert _how(last) == "kept"
    for out in (auto, ref):
        _move_part_in_file(out / "t.kicad_sch", "C1", 7.62, 5.08)
    # SR-3659: this move used to leave J1 (stacked on C1) unwired; the rebuild now wires
    # J1 back and ships under the default strict_net_merge on both paths.
    res = _build(spec, auto)
    full = _build(spec, ref, reuse_schematic="search")
    assert _how(res) == "pinned"                         # the combo holds; the pins moved
    assert "C1" in res["preserved_refs"] and res["preserved_refs"] == full["preserved_refs"]
    assert res["netlist_partition"]["split"] == full["netlist_partition"]["split"] == []
    assert _files(auto) == _files(ref)
    assert _build(spec, auto)["preserved_refs"] == \
        _build(spec, ref, reuse_schematic="search")["preserved_refs"]
    assert _files(auto) == _files(ref)


@pytest.mark.parametrize("change", [_one_part_moved, _one_part_turned])
def test_a_new_pose_into_a_locked_directory_ends_as_the_full_search_ends(tmp_path, change):
    """A pose change over an existing lock re-poses parts to the previous build's pose
    and can end in a net-merge refusal. Whatever it does, reuse does the same."""
    spec, auto, ref = _spec("oos_reroute"), tmp_path / "auto", tmp_path / "ref"
    for _ in range(2):
        _build(spec, auto)
        _build(spec, ref, reuse_schematic="search")
    change(spec)
    assert _outcome(spec, auto) == _outcome(spec, ref, reuse_schematic="search")
    assert _outcome(spec, auto) == _outcome(spec, ref, reuse_schematic="search")


def test_the_record_survives_a_preserve_edits_false_build(tmp_path):
    out = tmp_path / "auto"
    assert _how(_build(_spec(), out)) == "searched"      # writes the lock and the record
    assert _how(_build(_spec(), out, preserve_edits=False)) == "pinned"
    assert sheet_reuse.record_path(out / "t.kicad_sch").is_file()
    assert _how(_build(_spec(), out, preserve_edits=False)) == "kept"


# -- hierarchy ---------------------------------------------------------------------------

def _two_sheets() -> dict:
    spec = _spec("oos_reroute")
    half = len(spec["parts"]) // 2
    for i, part in enumerate(spec["parts"]):
        part["sheet"] = "front" if i < half else "back"
        part.pop("decouples", None)          # its target may be on the other sheet
    return spec


def test_a_hierarchy_is_recorded_and_reused_per_sheet(tmp_path):
    spec, auto, ref = _two_sheets(), tmp_path / "auto", tmp_path / "ref"
    first = _build(spec, auto, preserve_edits=False, auto_split=False)
    _build(spec, ref, preserve_edits=False, auto_split=False, reuse_schematic="search")
    names = sorted(s["name"] for s in first["sub_sheets"])
    assert names == ["back", "front"]
    assert first["schematic_reuse"]["sheets"] == dict.fromkeys(names, "searched")
    assert all(sheet_reuse.record_path(auto / f"{n}.kicad_sch").is_file() for n in names)
    again = _build(spec, auto, preserve_edits=False, auto_split=False)
    assert again["schematic_reuse"]["how"] == "kept"
    assert again["schematic_reuse"]["sheets"] == dict.fromkeys(names, "kept")
    assert _files(auto) == _files(ref)
    # Change one sheet only: the other is still kept.
    changed = copy.deepcopy(spec)
    next(p for p in changed["parts"] if p["sheet"] == "back")["value"] = "changed"
    res = _build(changed, auto, preserve_edits=False, auto_split=False)
    _build(changed, ref, preserve_edits=False, auto_split=False, reuse_schematic="search")
    assert res["schematic_reuse"]["sheets"] == {"back": "searched", "front": "kept"}
    assert res["schematic_reuse"]["how"] == "searched"
    assert _files(auto) == _files(ref)


# -- the MCP seam ------------------------------------------------------------------------

def test_the_mcp_tool_reports_the_verdict_and_takes_the_override(tmp_path):
    from kicad_mcp.tools import authoring
    case = json.loads((_DATA / "rc_filter_masked.json").read_text())
    out = str(tmp_path / "tool")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        kw = {**case["kwargs"], "sheet_layout": "search"}               # #366, as in _build
        hows = [authoring.build_project(case["spec"], out, **kw,
                                        preserve_edits=False)["schematic_reuse"]["how"]
                for _ in range(2)]
        forced = authoring.build_project(case["spec"], out, **kw,
                                         preserve_edits=False, reuse_schematic="search")
    assert hows == ["searched", "kept"]
    assert forced["schematic_reuse"]["how"] == "searched" and forced["pipeline_runs"] >= 1
