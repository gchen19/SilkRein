"""SR-3663 — a lock rebuild after a hand move must not merge two spec nets.

The SR-3656/SR-3659 census (20 goldens x first 3 parts x 3 offsets) found 8 hand moves
whose rebuild ``strict_net_merge`` refused. In every one the user's own moved file
already netlists the two nets together; the rebuild reproduced the short.

* The moved part's pin lands on another net's WIRE (mcu_reset_supervisor C1,
  lmr33630 C1 / C2, opamp_buffer Cvn): ``lock_foreign_vertex`` cuts that wire back
  to the nearest clear grid point and redraws the net's other wires through the
  pin from there — an L clear of bodies, stubs and other nets, else (opamp_buffer,
  whose other pin sits inside the op-amp's outline) the straight run, provided it
  touches no other net.
* The moved part's pin lands on another part's PIN of another net (ams1117 U1 /
  C1, lm2662 C2, tlv70033 U1): no wire can part two coincident pins, so
  ``lock_stack_nudge`` steps the part the user did not move to the nearest clear
  grid spot (``lock_nudged`` + a warning), stitching back any same-net pin it
  stacked with (lm2662: C2 lands squarely on C3, GND on GND too).

The control: a rebuild with no hand move rewrites the same sheet and nudges nothing.
"""
from __future__ import annotations

import copy
import json
import shutil

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.test_rebuild_spec_pose_3278 import _move_in_file

needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

# case -> (fixture, moved ref, dx, dy, refs the rebuild must step aside)
_CASES = {
    # a pin on another net's wire corner; an L reaches the far pin
    "mcu_reset_supervisor_C1": ("mcu_reset_supervisor", "C1", 0.0, -10.16, None),
    # a pin on another net's wire corner; only the straight run reaches the far pin
    "opamp_buffer_Cvn": ("opamp_buffer", "Cvn", 0.0, -10.16, None),
    # a pin on another part's pin of another net
    "ams1117_U1": ("ams1117", "U1", -10.16, 5.08, ["C1"]),
    # ... squarely on it: a same-net pin stacks too, and a power stub is in the way
    "lm2662_C2": ("lm2662", "C2", 0.0, -10.16, ["C3"]),
}


def _load(fixture):
    combo = json.loads((gh.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    return gh.load_spec(fixture), {"sch_gd_levers": combo}


@needs_kicad
@pytest.mark.parametrize("case", sorted(_CASES))
def test_the_hand_move_rebuilds_with_no_merge(tmp_path, case):
    fixture, ref, dx, dy, nudged = _CASES[case]
    spec, kw = _load(fixture)
    build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    _move_in_file(tmp_path / "p.kicad_sch", ref, dx, dy)
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)  # refused before
    assert res["preserved_refs"] == [ref]                     # the lock path really ran
    assert res["strict_defaults"]["strict_net_merge"] is True
    part = res["netlist_partition"]
    assert part["checked"] is True
    assert part["merged"] == [] and part["split"] == [], part
    assert res.get("lock_nudged") == nudged
    assert any("lock_nudged" in w for w in res["warnings"]) is bool(nudged)


@needs_kicad
@pytest.mark.parametrize("fixture", sorted({c[0] for c in _CASES.values()}))
def test_a_rebuild_without_a_move_rewrites_the_same_sheet(tmp_path, fixture):
    spec, kw = _load(fixture)
    build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    first = (tmp_path / "p.kicad_sch").read_bytes()
    res = build_project(copy.deepcopy(spec), tmp_path, project_name="p", **kw)
    assert res["preserved_refs"] == []
    assert "lock_nudged" not in res
    assert (tmp_path / "p.kicad_sch").read_bytes() == first
