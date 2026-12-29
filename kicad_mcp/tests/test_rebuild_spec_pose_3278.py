"""SR-3278 — a rebuild after a spec ``at_mm`` / ``rotation_deg`` change is not refused.

A part's ``at_mm`` and ``rotation_deg`` seed the schematic solve, so changing one
lays the whole sheet out again. The lock used to move every part back to the
previous build's pose afterwards, dragging wire endpoints across a sheet routed
for the new poses: on the 555 below, ``rotation_deg: 90`` on U1 bonded GND to OUT
and DIS to VCC, and ``build_project`` refused the second build into one directory
(``strict_net_merge``). Re-seeding U1 and R1 bonded THR to VCC.

The contract: a spec pose that changed since the lock was written is the author's
new intent, and the previous build's poses yield to it. A hand edit in the
``.kicad_sch`` still wins over a spec that did not change.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.lockfile import (
    Lock,
    LockEntry,
    load_lock,
    position_hash,
    save_lock,
    spec_pose_keys,
)
from kicad_mcp.authoring.sch.gd_bridge import _lock_pins_minus_respec

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_NE555 = {
    "parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [90, 50]},
        {"ref": "R2", "value": "47k", "footprint": "0603", "at_mm": [90, 55]},
        {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [110, 50]},
        {"ref": "C2", "value": "10n", "footprint": "0603", "at_mm": [110, 55]},
    ],
    "nets": [
        {"name": "VCC", "nodes": [["U1", "8"], ["U1", "4"], ["R1", "1"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"]]},
        {"name": "DIS", "nodes": [["U1", "7"], ["R1", "2"], ["R2", "1"]]},
        {"name": "THR", "nodes": [["U1", "6"], ["U1", "2"], ["R2", "2"], ["C2", "1"]]},
        {"name": "OUT", "nodes": [["U1", "3"]]},
    ],
}


def _with(**per_ref) -> dict:
    spec = copy.deepcopy(_NE555)
    for part in spec["parts"]:
        part.update(per_ref.get(part["ref"], {}))
    return spec


def _positions(sch: Path) -> dict[str, tuple[tuple[float, float], float]]:
    out: dict[str, tuple[tuple[float, float], float]] = {}
    for blk in re.findall(r"\n\t\(symbol\n(.*?)\n\t\)", sch.read_text(), re.DOTALL):
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)", blk)
        if ref and at and not ref.group(1).startswith("#"):
            out[ref.group(1)] = ((float(at.group(1)), float(at.group(2))),
                                 float(at.group(3)))
    return out


def _move_in_file(sch: Path, ref: str, dx: float, dy: float) -> tuple[float, float]:
    """A hand edit: translate ``ref``'s symbol block. Returns the new ``(x, y)``."""
    text = sch.read_text()
    for m in re.finditer(r"\n\t\(symbol\n(.*?)\n\t\)", text, re.DOTALL):
        if f'(property "Reference" "{ref}"' not in m.group(1):
            continue
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)", m.group(1))
        nx, ny = float(at.group(1)) + dx, float(at.group(2)) + dy
        block = m.group(0).replace(at.group(0), f"(at {nx:.4f} {ny:.4f} {at.group(3)})", 1)
        sch.write_text(text[:m.start()] + block + text[m.end():])
        return (nx, ny)
    msg = f"{ref} not found in {sch}"
    raise AssertionError(msg)


_CHANGES = {
    "rotation_deg": ({"U1": {"rotation_deg": 90}}, ["U1"]),
    "at_mm": ({"U1": {"at_mm": [120, 70]}, "R1": {"at_mm": [80, 40]}}, ["R1", "U1"]),
}


@needs_kicad
@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_a_rebuild_after_a_spec_pose_change_is_the_new_specs_sheet(tmp_path, change):
    """The issue's two reproductions. Before the fix both second builds raised
    ``ValueError: … NET-MERGE short(s)``; now each ships the sheet a build of the
    changed spec into an empty directory ships, byte for byte."""
    per_ref, changed = _CHANGES[change]
    spec = _with(**per_ref)
    fresh = tmp_path / "fresh"
    build_project(spec, fresh, project_name="p", sheet_layout="search")

    out = tmp_path / "rebuild"
    first = build_project(_NE555, out, project_name="p", sheet_layout="search")
    assert "lock_yielded_to_spec" not in first
    # refused before SR-3278
    second = build_project(spec, out, project_name="p", sheet_layout="search")

    assert second["netlist_partition"]["ok"] is True, second["netlist_partition"]
    assert second["lock_yielded_to_spec"]["changed"] == changed
    assert second["lock_yielded_to_spec"]["hand_edits_kept"] == []
    assert second["preserved_refs"] == []
    assert (out / "p.kicad_sch").read_bytes() == (fresh / "p.kicad_sch").read_bytes()

    # and the lock now records the new spec pose, so a third build holds the sheet
    third = build_project(spec, out, project_name="p", sheet_layout="search")
    assert "lock_yielded_to_spec" not in third
    assert (out / "p.kicad_sch").read_bytes() == (fresh / "p.kicad_sch").read_bytes()


@needs_kicad
def test_a_hand_edit_still_wins_over_an_unchanged_spec(tmp_path):
    """The other direction: the spec is the same, R2 was moved in the file, and the
    rebuild leaves it where the hand put it."""
    build_project(_NE555, tmp_path, project_name="p", sheet_layout="search")
    sch = tmp_path / "p.kicad_sch"
    before = _positions(sch)
    hand = _move_in_file(sch, "R2", -25.4, 0.0)

    second = build_project(_NE555, tmp_path, project_name="p", sheet_layout="search")

    assert "lock_yielded_to_spec" not in second
    after = _positions(sch)
    assert after["R2"][0] == pytest.approx(hand, abs=1e-3)
    for ref in ("U1", "R1", "C1", "C2"):                      # nobody touched these
        assert after[ref] == before[ref], ref
    assert second["netlist_partition"]["ok"] is True, second["netlist_partition"]


@needs_kicad
def test_a_hand_edit_survives_another_parts_spec_pose_change(tmp_path):
    """Both at once: R2 moved by hand, U1 rotated in the spec. U1 takes the spec's
    rotation, R2 stays where the hand put it, the rest is solved again."""
    build_project(_NE555, tmp_path, project_name="p", sheet_layout="search")
    sch = tmp_path / "p.kicad_sch"
    hand = _move_in_file(sch, "R2", -25.4, 0.0)

    second = build_project(_with(U1={"rotation_deg": 90}), tmp_path, project_name="p",
                           sheet_layout="search")

    report = second["lock_yielded_to_spec"]
    assert report["changed"] == ["U1"]
    assert report["hand_edits_kept"] == ["R2"]
    assert report["released"] == ["C1", "C2", "R1"]
    after = _positions(sch)
    assert after["R2"][0] == pytest.approx(hand, abs=1e-3)
    assert after["U1"][1] == 90.0
    assert second["netlist_partition"]["ok"] is True, second["netlist_partition"]


def _two_sheet_buck(u1_rotation=None) -> dict:
    from kicad_mcp.authoring.pcb.toys import spec_buck
    spec = spec_buck()
    for part in spec["parts"]:
        part.pop("decouples", None)              # a decouples target may not cross sheets
        part["sheet"] = "pwr" if part["ref"] in ("U1", "C1", "C3") else "out"
        if part["ref"] == "U1" and u1_rotation is not None:
            part["rotation_deg"] = u1_rotation
    return spec


@needs_kicad
def test_a_multi_sheet_rebuild_after_a_spec_pose_change_is_the_new_specs_sheets(tmp_path):
    """Each sub-sheet keeps its own lock and takes the same decision. Before the fix
    the rebuild pinned U1, C1 and C3 back and ``pwr`` shipped as neither build's
    sheet (netlist intact on this fixture); now every sheet is the fresh build's."""
    def build(out, spec):
        return build_project(spec, out, project_name="t", place_board=True)

    build(tmp_path / "fresh", _two_sheet_buck(u1_rotation=90))
    out = tmp_path / "rebuild"
    build(out, _two_sheet_buck())
    second = build(out, _two_sheet_buck(u1_rotation=90))

    assert second["preserved_refs"] == []
    assert second["netlist_partition"]["ok"] is True, second["netlist_partition"]
    sheets = sorted(p.name for p in out.glob("*.kicad_sch"))
    assert sheets == ["out.kicad_sch", "pwr.kicad_sch", "t.kicad_sch"]
    for name in sheets:
        assert (out / name).read_bytes() == (tmp_path / "fresh" / name).read_bytes(), name


# --- the decision itself, without a build -------------------------------------

def _part(ref, at, rot=0.0, asked=None):
    return SimpleNamespace(ref=ref, at_mm=at, rotation_deg=rot, sch_rotation_deg=asked)


def _lock(tmp_path: Path, parts, *, emitted, spec_pose=True) -> Path:
    keys = spec_pose_keys(parts)
    path = tmp_path / "p.kicad_mcp.lock.json"
    save_lock(path, Lock(parts={
        ref: LockEntry(at_mm=at, rotation_deg=rot, last_emitted_hash=position_hash(at, rot),
                       spec_pose=keys[ref] if spec_pose else None)
        for ref, (at, rot) in emitted.items()}))
    return path


_EMITTED = {"U1": ((150.0, 100.0), 0.0), "R1": ((125.0, 90.0), 0.0), "R2": ((125.0, 118.0), 0.0)}
_PARTS = [_part("U1", (100.0, 50.0)), _part("R1", (90.0, 50.0)), _part("R2", (90.0, 55.0))]


def test_an_unchanged_spec_keeps_every_pin(tmp_path):
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED)
    pins, report = _lock_pins_minus_respec(
        lock_p, SimpleNamespace(parts=_PARTS), dict(_EMITTED))
    assert (pins, report) == (_EMITTED, None)


def test_a_changed_spec_pose_releases_the_parts_nobody_hand_moved(tmp_path):
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED)
    now = [_part("U1", (100.0, 50.0), 90.0, asked=90.0), *_PARTS[1:]]
    pinned = {**_EMITTED, "R2": ((99.0, 118.0), 0.0)}         # R2: a hand edit
    pins, report = _lock_pins_minus_respec(lock_p, SimpleNamespace(parts=now), pinned)
    assert pins == {"R2": ((99.0, 118.0), 0.0)}
    assert report == {"changed": ["U1"], "released": ["R1"], "hand_edits_kept": ["R2"]}


def test_a_hand_mirror_counts_as_a_hand_edit(tmp_path):
    """SR-1537: the position hash cannot see a reflection, so the file's mirror is
    compared with the lock's — a part mirrored by hand is kept like a moved one."""
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED)
    now = [_part("U1", (100.0, 50.0), 90.0, asked=90.0), *_PARTS[1:]]
    pins, report = _lock_pins_minus_respec(
        lock_p, SimpleNamespace(parts=now), dict(_EMITTED),
        {"U1": None, "R1": "x", "R2": None})
    assert pins == {"R1": _EMITTED["R1"]}
    assert report["hand_edits_kept"] == ["R1"]


def test_a_spec_pose_change_outranks_a_hand_edit_of_the_same_part(tmp_path):
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED)
    now = [_part("U1", (120.0, 70.0)), *_PARTS[1:]]
    pinned = {**_EMITTED, "U1": ((160.0, 100.0), 0.0)}        # U1 moved by hand AND re-seeded
    pins, report = _lock_pins_minus_respec(lock_p, SimpleNamespace(parts=now), pinned)
    assert pins == {}
    assert report["changed"] == ["U1"]
    assert report["hand_edits_overridden"] == ["U1"]


def test_an_explicit_zero_rotation_is_a_pose_change(tmp_path):
    """SR-548: ``rotation_deg: 0`` is honoured, an absent one is the placer's to choose
    — two different solves, so two different spec poses."""
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED)
    now = [_part("U1", (100.0, 50.0), 0.0, asked=0.0), *_PARTS[1:]]
    _pins, report = _lock_pins_minus_respec(lock_p, SimpleNamespace(parts=now), dict(_EMITTED))
    assert report["changed"] == ["U1"]


def test_a_lock_written_before_3278_keeps_the_old_rule(tmp_path):
    """No recorded spec pose, nothing to compare: every pin is kept, and the file
    such a lock round-trips to carries no ``spec_pose`` key."""
    lock_p = _lock(tmp_path, _PARTS, emitted=_EMITTED, spec_pose=False)
    assert "spec_pose" not in lock_p.read_text()
    assert load_lock(lock_p).parts["U1"].spec_pose is None
    now = [_part("U1", (120.0, 70.0), 90.0, asked=90.0), *_PARTS[1:]]
    pins, report = _lock_pins_minus_respec(
        lock_p, SimpleNamespace(parts=now), dict(_EMITTED))
    assert (pins, report) == (_EMITTED, None)


@needs_kicad
def test_the_lock_records_each_parts_spec_pose(tmp_path):
    from kicad_mcp.authoring.sch_writer import build_sch
    res = build_sch(_NE555, tmp_path / "p.kicad_sch", engine="sch_gd")
    parts = json.loads(Path(res["lock_path"]).read_text())["parts"]
    assert parts["U1"]["spec_pose"] == "100.0000/50.0000/0.0"
    assert parts["R2"]["spec_pose"] == "90.0000/55.0000/0.0"
