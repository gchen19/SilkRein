"""#130 — redundant net naming (a name drawn twice on one wire run). Report-only."""
from __future__ import annotations

import itertools
import re
import subprocess
import uuid as uuidlib
from itertools import pairwise
from pathlib import Path

from silkroute.schematic.authoring.sch import redundant_names as RN
from silkroute.schematic.authoring.sch.obstacle_pool import (
    Kind,
    Obstacle,
    ObstaclePool,
    make_label_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)

REPO = Path(__file__).resolve().parents[2]
GOLDENS = REPO / "kicad_mcp/tests/goldens/sch_gd_emit"
SELF = "silkroute/schematic/authoring/sch/redundant_names.py"
_uid = itertools.count()


def _pool(*obs) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obs:
        p.add(ob)
    return p


def _wires(*pts):
    return [make_wire_obstacle(f"w{next(_uid)}", "", a, b) for a, b in pairwise(pts)]


def _box(p):
    return {0: (p[0], p[1] - 1.0, p[0] + 4.0, p[1])}


def _label(text, p, kind=Kind.LABEL):
    ob = make_label_obstacle(f"l{next(_uid)}", text, p, 0, _box(p))
    if kind is not Kind.LABEL:
        ob = Obstacle(uuid=ob.uuid, kind=kind, name=text, anchor=p, bbox=ob.bbox)
    return ob


def _power(net, p, lib_id=None):
    return make_power_symbol_obstacle(f"p{next(_uid)}", net, p, 0, _box(p),
                                      lib_id=lib_id or f"power:{net}")


def _tip(p):
    return make_pin_tip_obstacle(uuid=f"t{next(_uid)}", ref="R1", pin_number="1", tip=p)


def _found(pool, **kw):
    return [(r["subtype"], r["net"], r["path_mm"], r["flagged"])
            for r in RN.detect_redundant_names(pool, **kw)]


# --- (a) a label repeated on its own run ------------------------------------------------------

def test_second_label_on_the_same_run_is_flagged():
    a, b = (100.0, 100.0), (107.62, 100.0)
    pool = _pool(_tip(a), *_wires(a, b), _label("SCL", a), _label("SCL", b))
    assert _found(pool) == [("label_dup", "SCL", 7.62, True)]


def test_label_on_a_wire_interior_counts_as_on_the_run():
    """KiCad bonds a label anywhere along a wire, so a mid-wire repeat is on the run."""
    a, b = (100.0, 100.0), (120.32, 100.0)
    pool = _pool(*_wires(a, b), _label("OUT", a), _label("OUT", (107.62, 100.0)))
    assert _found(pool) == [("label_dup", "OUT", 7.62, True)]


def test_label_that_joins_two_runs_is_not_flagged():
    """Two runs, one name each: the labels ARE the connection, however close they sit."""
    a1, b1 = (100.0, 100.0), (110.0, 100.0)
    a2, b2 = (100.0, 102.54), (110.0, 102.54)
    pool = _pool(*_wires(a1, b1), *_wires(a2, b2), _label("SW", b1), _label("SW", b2))
    assert _found(pool) == []


def test_a_dotless_t_does_not_put_two_wires_on_one_run():
    """A wire end on another wire's interior bonds only at a junction dot."""
    trunk = _wires((100.0, 100.0), (120.0, 100.0))
    branch = _wires((110.0, 100.0), (110.0, 110.0))
    labels = (_label("EN", (100.0, 100.0)), _label("EN", (110.0, 110.0)))
    assert _found(_pool(*trunk, *branch, *labels)) == []
    dotted = _pool(*trunk, *branch, *labels)
    dotted.add_junction((110.0, 100.0))
    assert _found(dotted) == [("label_dup", "EN", 20.0, True)]


def test_global_and_hierarchical_labels_are_never_redundant():
    a, b = (100.0, 100.0), (105.08, 100.0)
    pool = _pool(*_wires(a, b), _label("SDA", a),
                 _label("SDA", b, kind=Kind.GLOBAL_LABEL))
    assert _found(pool) == []
    pool = _pool(*_wires(a, b), _label("SDA", a),
                 _label("SDA", b, kind=Kind.HIER_LABEL))
    assert _found(pool) == []


def test_a_far_repeat_is_reported_but_not_flagged():
    """One name on a long run, where a reader may need it twice."""
    a, c, b = (100.0, 100.0), (150.0, 100.0), (150.0, 130.0)
    pool = _pool(*_wires(a, c, b), _label("VIN", a), _label("VIN", b))
    assert _found(pool) == [("label_dup", "VIN", 80.0, False)]
    assert _found(pool, max_path_mm=80.0) == [("label_dup", "VIN", 80.0, True)]


# --- (b) a rail named twice ------------------------------------------------------------------

def test_second_glyph_of_one_rail_on_one_run_is_flagged():
    a, b = (100.0, 100.0), (106.35, 100.0)
    pool = _pool(*_wires(a, b), _power("GND", a), _power("GND", b))
    assert _found(pool) == [("power_dup", "GND", 6.35, True)]


def test_rail_label_beside_its_glyph_is_flagged_and_the_label_is_the_redundant_one():
    tip, g = (100.0, 100.0), (100.0, 102.54)
    label, glyph = _label("GND", tip), _power("GND", g)
    (r,) = RN.detect_redundant_names(_pool(_tip(tip), *_wires(tip, g), label, glyph))
    assert (r["subtype"], r["net"], r["path_mm"], r["flagged"]) == ("rail_label", "GND", 2.54, True)
    assert r["item"]["uuid"] == label.uuid
    assert r["kept"]["uuid"] == glyph.uuid


def test_label_stacked_on_a_glyph_with_no_wire_is_flagged():
    p = (100.0, 100.0)
    assert _found(_pool(_tip(p), _label("GND", p), _power("GND", p))) == [
        ("rail_label", "GND", 0.0, True)]


def test_pwr_flag_names_nothing():
    a, b = (100.0, 100.0), (102.54, 100.0)
    pool = _pool(*_wires(a, b), _power("GND", a),
                 _power("GND", b, lib_id="power:PWR_FLAG"))
    assert _found(pool) == []


def test_glyphs_of_two_rails_on_one_run_are_not_this_kind():
    """Two different names on one run is a short, not a repeat; another detector's job."""
    a, b = (100.0, 100.0), (102.54, 100.0)
    assert _found(_pool(*_wires(a, b), _power("GND", a), _power("+3V3", b))) == []


def test_n_items_on_one_run_give_n_minus_one_instances():
    pts = [(100.0 + 2.54 * i, 100.0) for i in range(4)]
    pool = _pool(*_wires(*pts), _power("GND", pts[0]), _power("GND", pts[3]),
                 _label("GND", pts[1]), _label("GND", pts[2]))
    found = RN.detect_redundant_names(pool)
    assert len(found) == 3
    kept_uuids = {r["kept"]["uuid"] for r in found}
    redundant = {r["item"]["uuid"] for r in found}
    assert len(redundant) == 3
    assert kept_uuids - redundant  # the tree's root is one of the glyphs, never flagged
    assert sorted(r["subtype"] for r in found) == ["power_dup", "rail_label", "rail_label"]
    assert all(r["item"]["kind"] == "label" for r in found if r["subtype"] == "rail_label")


# --- a real sheet, parsed from disk ----------------------------------------------------------

def _golden_sheet(stem: str, tmp_path: Path, extra: str = "") -> Path:
    text = (GOLDENS / f"{stem}.canon.sch").read_text()
    n = itertools.count()
    def fresh(_m):
        return str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, f"{stem}/{next(n)}"))
    text = re.sub("<UUID>", fresh, text)
    if extra:
        i = text.index("\t(sheet_instances")
        text = text[:i] + extra + text[i:]
    p = tmp_path / f"{stem}.kicad_sch"
    p.write_text(text)
    return p


def test_the_shipped_ldo_sheet_has_no_redundant_name(tmp_path):
    assert RN.redundant_names_of_sch(_golden_sheet("ldo_3v3_board", tmp_path)) == []


def test_ballot3_d30_gnd_label_beside_its_glyph_is_found_on_the_real_sheet(tmp_path):
    """Ballot 3 pair d30 ("GND netlabel is unnecessary"): the injected GND label at U1's
    GND pin wire, 2.54 mm above the GND glyph."""
    label = ('\t(label "GND"\n\t\t(at 139.7000 132.0800 180)\n'
             '\t\t(effects (font (size 1.27 1.27)) (justify right bottom))\n'
             '\t\t(uuid "0d300130-0000-4000-8000-000000000130")\n\t)\n')
    found = RN.redundant_names_of_sch(_golden_sheet("ldo_3v3_board", tmp_path, label))
    assert [(r["subtype"], r["net"], r["path_mm"], r["flagged"]) for r in found] == [
        ("rail_label", "GND", 2.54, True)]
    assert found[0]["item"]["uuid"] == "0d300130-0000-4000-8000-000000000130"


# --- phase 1 is report-only ------------------------------------------------------------------

def test_nothing_in_the_product_reads_the_detector():
    """#130 phase 1: no scorer, tier map, selector or emitter may consult this module
    until the census and the judge decide its tier (the module docstring's contract)."""
    out = subprocess.run(
        ["git", "grep", "--untracked", "-l", "redundant_names", "--",
         "packages", "kicad_mcp/kicad_mcp"],
        cwd=REPO, capture_output=True, text=True, check=False).stdout.split()
    assert out == [f"packages/silkroute-schematic/src/{SELF}"]
