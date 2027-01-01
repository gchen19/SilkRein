"""#966 — a plain crossing of two wires on a rule-drawn sheet is SOFT to a reader.

* what is plain: two wires and nothing else near; each thing that can mislead at the crossing
  keeps it LETHAL, and moved one grid step away it does not (the boundary, both ways);
* where: only on a sheet whose lock says that the rule layout drew it;
* who: the readers of a finished sheet, one by one; the scorer's own default, and so the search
  engine, is as it was.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring import project_builder
from silkrein.authoring.authoring.emit_scans import (
    _scan_lethal_wire_on_body,
    _scan_visual_shorts,
)
from silkrein.core.cli import KiCadCli
from silkrein.schematic import schematic_edit_verify, schematic_inspect
from silkrein.schematic.authoring.block_sheets.root import wired_root
from silkrein.schematic.authoring.lockfile import lock_path_for
from silkrein.schematic.authoring.sch import plain_crossing, rule_bridge
from silkrein.schematic.authoring.sch.boundary_score import (
    Tier,
    Violation,
    ViolationKind,
    score_schematic,
)
from silkrein.schematic.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_wire_obstacle,
)
from silkrein.schematic.authoring.sch_gd.verification.corpus_render import diagnose
from silkrein.server import design_review, verify_summary

from tests.util.product_tree import product_files

REPO = Path(__file__).resolve().parents[2]
CROSSING = "inter_net_wire_crossing"
AT = (50.8, 50.8)
GRID = 1.27


# --- what is plain --------------------------------------------------------------


def _crossing(*more: Obstacle, dots=()) -> tuple[Violation, ObstaclePool]:
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("h", "A", (40.64, 50.8), (60.96, 50.8)))
    pool.add(make_wire_obstacle("v", "B", (50.8, 40.64), (50.8, 60.96)))
    for ob in more:
        pool.add(ob)
    for dot in dots:
        pool.add_junction(dot)
    return Violation(tier=Tier.LETHAL, kind=ViolationKind.INTER_NET_WIRE_CROSSING,
                     items=("h", "v"), overlap_area_mm2=0.0, location=AT, description=""), pool


def _thing(kind: Kind, left: float) -> Obstacle:
    """A 2 x 2 mm thing whose left edge is ``left`` mm right of the crossing."""
    x, y = AT[0] + left, AT[1]
    return Obstacle(uuid="thing", kind=kind, name="X", anchor=(x, y),
                    bbox=(x, y - 1, x + 2, y + 1), mutability=Mutability.RIGID)


def test_two_wires_alone_are_plain():
    assert plain_crossing.is_plain(*_crossing())


@pytest.mark.parametrize("kind", [k for k in Kind if k != Kind.SUBSYSTEM_REGION])
def test_anything_drawn_at_the_crossing_keeps_it_lethal(kind):
    """A pin, its line and text, a label of any sort, a symbol body, a third wire..."""
    assert not plain_crossing.is_plain(*_crossing(_thing(kind, -1.0)))     # over it
    assert not plain_crossing.is_plain(*_crossing(_thing(kind, 0.49)))     # touching, to a reader
    assert plain_crossing.is_plain(*_crossing(_thing(kind, 0.51)))
    assert plain_crossing.is_plain(*_crossing(_thing(kind, GRID)))


def test_a_label_anchored_on_it_keeps_it_lethal():
    """Its text stands beside the anchor, clear of the crossing."""
    x, y = AT
    for off, plain in ((0.0, False), (GRID, True)):
        label = Obstacle(uuid="l", kind=Kind.LABEL, name="A", anchor=(x + off, y),
                         bbox=(x + off, y - 2.2, x + off + 2, y - 0.6),
                         mutability=Mutability.ANCHOR_LOCKED)
        assert plain_crossing.is_plain(*_crossing(label)) == plain


def test_a_junction_keeps_it_lethal():
    assert not plain_crossing.is_plain(*_crossing(dots=[AT]))
    assert not plain_crossing.is_plain(*_crossing(dots=[(AT[0] + 0.4, AT[1])]))
    assert plain_crossing.is_plain(*_crossing(dots=[(AT[0] + GRID, AT[1])]))


def test_the_frame_around_it_does_not_count():
    assert plain_crossing.is_plain(*_crossing(_thing(Kind.SUBSYSTEM_REGION, -1.0)))


def test_no_other_kind_is_ever_plain():
    _, pool = _crossing()
    for kind in ViolationKind:
        v = Violation(tier=Tier.LETHAL, kind=kind, items=("h", "v"), overlap_area_mm2=0.0,
                      location=AT, description="")
        assert plain_crossing.is_plain(v, pool) == (kind.value == CROSSING), kind


# --- on a sheet -----------------------------------------------------------------

_HEAD = """(kicad_sch (version 20250114) (generator "t")
 (uuid "00000000-0000-4000-8000-000000000000")
 (paper "A4") (lib_symbols
  (symbol "Device:R" (pin_numbers (hide yes)) (pin_names (offset 0))
   (property "Reference" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
   (property "Value" "R" (at 0 0 0) (effects (font (size 1.27 1.27))))
   (symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54)
     (stroke (width 0.254) (type default)) (fill (type none))))
   (symbol "R_1_1"
    (pin passive line (at 0 3.81 270) (length 1.27)
     (name "~" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
    (pin passive line (at 0 -3.81 90) (length 1.27)
     (name "~" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27))))))))
"""


def _wire(n, x0, y0, x1, y1):
    return (f'(wire (pts (xy {x0} {y0}) (xy {x1} {y1})) (stroke (width 0) (type default))'
            f' (uuid "00000000-0000-4000-8000-0000000001{n:02}"))\n')


def _label(n, name, x, y, rot=0):
    return (f'(label "{name}" (at {x} {y} {rot}) (effects (font (size 1.27 1.27)) (justify left '
            f'bottom)) (uuid "00000000-0000-4000-8000-0000000002{n:02}"))\n')


def _resistor(x, y):
    return (f'(symbol (lib_id "Device:R") (at {x} {y} 0) (unit 1)'
            ' (uuid "00000000-0000-4000-8000-000000000301")'
            f' (property "Reference" "R1" (at {x + 8} {y} 0) (effects (font (size 1.27 1.27))))'
            f' (property "Value" "1k" (at {x + 8} {y + 2.54} 0)'
            ' (effects (font (size 1.27 1.27)))))\n')


def _sheet(tmp_path: Path, *more: str, drawn_by: str | None = "rule") -> Path:
    """Net A crosses net B at (50.8, 50.8), their labels at the far ends."""
    sch = tmp_path / "p.kicad_sch"
    sch.write_text(_HEAD + _wire(1, 30.48, 50.8, 71.12, 50.8) + _wire(2, 50.8, 30.48, 50.8, 71.12)
                   + _label(1, "A", 30.48, 50.8) + _label(2, "B", 50.8, 30.48) + "".join(more)
                   + ")\n")
    if drawn_by:
        lock_path_for(sch).write_text("{}")
        rule_bridge.stamp_mark(sch, drawn_by, ())
    return sch


def _tier(sch: Path, **kw) -> str:
    rep = schematic_inspect.score_schematic_report(str(sch), **kw)
    assert rep["ok"], rep
    found = [t for t, rows in rep["violations"].items() for v in rows if v["kind"] == CROSSING]
    assert len(found) == 1, rep["violations"]
    return found[0]


@pytest.mark.parametrize("lens", schematic_inspect.LENSES)
@pytest.mark.parametrize(("drawn_by", "tier"), [
    ("rule", "soft"), ("search", "lethal"), (None, "lethal")])
def test_only_a_rule_drawn_sheet_has_it_soft(tmp_path, lens, drawn_by, tier):
    sch = _sheet(tmp_path, drawn_by=drawn_by)
    assert _tier(sch, lens=lens) == tier
    region = schematic_inspect.describe_schematic_region(str(sch), 50, 50, 52, 52, lens=lens)
    assert [v["tier"].lower() for v in region["violations"] if v["kind"] == CROSSING] == [tier]


@pytest.mark.parametrize(("generator", "tier"), [
    ("silkrein_compose", "soft"), ("eeschema", "lethal"), ("t", "lethal")])
def test_a_composed_page_has_it_soft_by_its_header(tmp_path, generator, tier):
    """#1164: ``compose_sheets`` draws by the rule layout and writes no lock."""
    sch = _sheet(tmp_path, drawn_by=None)
    sch.write_text(sch.read_text().replace('(generator "t")', f'(generator "{generator}")', 1))
    assert _tier(sch) == tier
    assert verify_summary.legibility(sch)["lethal"] == (tier == "lethal")


def test_the_wired_top_page_of_a_composed_project_has_it_soft(tmp_path):
    """#1164: ``compose_sheets`` keeps up to three crossings there; the root writer it uses for
    that page names another generator."""
    ways = [("a", "b"), ("d", "c"), ("a", "d"), ("c", "b"), ("d", "c")]
    sheets = [{"name": n, "filename": f"{n}.kicad_sch", "blocks": [n], "part_count": 1,
               "instance_uuid": f"00000000-0000-4000-8000-00000000050{k}",
               "pins": [(f"N{i}", "output" if n == out else "input")
                        for i, (out, into) in enumerate(ways) if n in (out, into)]}
              for k, n in enumerate("abcd")]
    top = tmp_path / "top.kicad_sch"
    got = wired_root(top, sheets, root_uuid="00000000-0000-4000-8000-000000000500", project="t")
    assert len(got["wire_crossings"]) == 1, "or this shows nothing"
    assert _tier(top) == "soft"
    assert verify_summary.legibility(top)["lethal"] == 0


def _composed(sch: Path) -> Path:
    sch.write_text(sch.read_text().replace('(generator "t")', '(generator "silkrein_compose")', 1))
    return sch


def test_the_header_goes_before_a_lock_that_the_search_engine_left(tmp_path):
    """#1220: ``compose_sheets`` leaves the lock of the sheet that it replaces."""
    assert _tier(_composed(_sheet(tmp_path, drawn_by="search"))) == "soft"


def _sheet_box(x: float, y: float) -> str:
    """A box of 25.4 x 25.4 mm with its corner there and a pin on its left edge, 10.16 mm down."""
    return (f'(sheet (at {x} {y}) (size 25.4 25.4) (uuid "00000000-0000-4000-8000-000000000601")'
            f' (property "Sheetname" "s" (at {x} {y - 0.7} 0))'
            f' (property "Sheetfile" "s.kicad_sch" (at {x} {y + 26} 0))'
            f' (pin "A" input (at {x} {y + 10.16} 180)'
            ' (uuid "00000000-0000-4000-8000-000000000602")))\n')


@pytest.mark.parametrize(("x", "y", "tier"), [
    (50.8, 40.64, "lethal"),
    (50.8, 45.72, "lethal"),
    (45.72, 45.72, "lethal"),
    (52.07, 40.64, "soft"),
], ids=["on its pin", "on its edge", "inside it", "one step beside it"])
def test_a_crossing_on_the_box_of_a_sheet_is_not_plain(tmp_path, x, y, tier):
    """#1220."""
    assert _tier(_composed(_sheet(tmp_path, _sheet_box(x, y), drawn_by=None))) == tier


def test_the_name_of_the_generator_in_a_text_is_no_header(tmp_path):
    sch = _sheet(tmp_path, _label(3, "silkrein_compose", 60.96, 50.8), drawn_by=None)
    assert _tier(sch) == "lethal"


_DOT = ('(junction (at 50.8 50.8) (diameter 0) (color 0 0 0 0)'
        ' (uuid "00000000-0000-4000-8000-000000000401"))\n')


@pytest.mark.parametrize("more", [
    _label(3, "A", 50.8, 50.8),                                       # a label over it
    _resistor(50.8, 46.99),                                           # a pin of R1 ends on it
    _resistor(50.8, 50.8),                                            # through a symbol body
    _DOT,
], ids=["label", "pin", "body", "junction"])
def test_a_misleading_crossing_is_lethal_on_a_rule_drawn_sheet_too(tmp_path, more):
    """The crossing itself, or, where the scorer has a worse name for it, that finding."""
    lethal = score_schematic(_sheet(tmp_path, more)).lethal
    assert lethal
    rep = schematic_inspect.score_schematic_report(str(tmp_path / "p.kicad_sch"))
    assert rep["summary"]["lethal"] == len(lethal)
    assert not [v for v in rep["violations"]["soft"] if v["kind"] == CROSSING]


def test_nothing_else_moves(tmp_path):
    """The total is the same, and so is every finding but the crossing."""
    sch = _sheet(tmp_path, _label(3, "C", 60.96, 50.8))
    before = score_schematic(sch)
    after = score_schematic(sch, plain_crossing_soft=True)

    def rest(sc):
        return sorted((v.tier.value, v.kind.value, v.location) for v in sc.all()
                      if v.kind.value != CROSSING)
    assert rest(before) == rest(after)
    assert len(list(before.all())) == len(list(after.all()))


# --- who reads it ---------------------------------------------------------------


def test_verify_and_the_design_review_count_it_apart(tmp_path):
    sch = _sheet(tmp_path)
    got = verify_summary.legibility(sch)
    assert got["lethal"] == 0
    assert got["plain_crossings"] == 1
    row = design_review._legibility(SimpleNamespace(sch=sch))
    assert (row["lethal"], row["plain_crossings"]) == (0, 1)
    _sheet(tmp_path, drawn_by="search")
    got = verify_summary.legibility(sch)
    assert got["lethal"] == 1
    assert "plain_crossings" not in got


def test_the_eval_grader_does_not_fail_a_sheet_for_it(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "evals"))
    import grade
    zero = {"max_lethal": 0}
    got = grade.grade_legibility(_sheet(tmp_path), zero)
    assert got["lex"][0] == 0
    assert got["kinds"][f"soft:{CROSSING}"] == 1
    got = grade.grade_legibility(_sheet(tmp_path, drawn_by="search"), zero)
    assert got["kinds"][f"lethal:{CROSSING}"] == 1
    assert not got["pass"]


def test_the_build_fields_count_it_apart(tmp_path):
    def fields():
        got = _scan_visual_shorts(tmp_path, False), _scan_lethal_wire_on_body(tmp_path, False)
        plain_crossing.set_plain_aside(tmp_path, (got[0], "crossing"), (got[1], "cross"))
        return got

    _sheet(tmp_path)
    for field, key in zip(fields(), ("crossing", "cross"), strict=True):
        assert (field[key], field["total"], field["items"]) == (0, 0, [])
        assert field["plain_crossings"] == 1
    with pytest.raises(ValueError, match="strict_visual_short"):     # the gate is as it was
        _scan_visual_shorts(tmp_path, True)
    _sheet(tmp_path, drawn_by="search")
    for field, key in zip(fields(), ("crossing", "cross"), strict=True):
        assert (field[key], field["total"]) == (1, 1)
        assert "plain_crossings" not in field


def test_an_edit_is_verified_with_the_tier_of_the_sheet(tmp_path, monkeypatch):
    """The edit tools score a copy of the project, which has no lock."""
    if not _has_kicad():
        pytest.skip("kicad-cli is not installed")
    monkeypatch.setattr(schematic_edit_verify, "_ORACLE_CACHE", {})
    sch = _sheet(tmp_path)
    text = sch.read_text()
    for drawn_by, lethal in (("rule", 0), ("search", 1)):
        rule_bridge.stamp_mark(sch, drawn_by, ())
        got = schematic_edit_verify.verify_edit(sch, text, text)["lex_delta"]
        assert (got["before"][0], got["after"][0]) == (lethal, lethal)


# --- who does not ---------------------------------------------------------------


def test_the_scorer_and_the_diagnosis_have_it_lethal_by_default(tmp_path):
    """The lock decides nothing by itself: a frame of the search engine must not depend on it."""
    sch = _sheet(tmp_path)
    assert [v.kind.value for v in score_schematic(sch).lethal] == [CROSSING]
    for ink in (True, False):
        assert diagnose(sch, None, ink_overlaps=ink)["lex"][0] == 1


def test_the_search_engine_never_asks_for_it():
    """Every product module that names the switch or the module. The scorer and the diagnosis hand
    it through; the others read a finished sheet. A new name here must not decide a drawing:
    ``schematic_edit_drawing`` (#1168) compares the sheet before and after an edit only to decide
    whether to re-place captions and what to say in ``warnings``; where it picks between two
    sheets they differ in captions alone, so their crossings are the same on both sides.
    ``schematic_refine`` (#1304) asks it whether a turn adds a LETHAL in the eyeball lens, as
    ``verify`` counts it: the wires stay, and a label turned onto a crossing is one more."""
    named = {p.name for p in product_files().values()
             if {"plain_crossing_soft", "plain_crossing"} & {
                 str(name).rpartition(".")[2]
                 for node in ast.walk(ast.parse(p.read_text(encoding="utf-8")))
                 for name in (getattr(node, "arg", None), getattr(node, "id", None),
                              getattr(node, "module", None), getattr(node, "value", None))
                 if isinstance(name, str)}}
    assert named == {"plain_crossing.py", "boundary_score_api.py", "corpus_render.py",
                     "schematic_inspect.py", "schematic_edit_verify.py",
                     "schematic_edit_drawing.py", "schematic_refine.py",
                     "schematic_rename_verify.py", "project_builder_stages.py"}


# --- the sheet it is about ------------------------------------------------------


def _has_kicad() -> bool:
    try:
        KiCadCli()
    except FileNotFoundError:
        return False
    return True


def _recorded_spec(run: str) -> dict:
    """The spec of the first ``build_project`` call of a recorded run."""
    log = next((REPO / "evals/examples/ne555_pwm_tht").glob(f"*{run}*/transcript.jsonl"))
    for line in log.read_text(encoding="utf-8").splitlines():
        content = (json.loads(line).get("message") or {}).get("content")
        for block in content if isinstance(content, list) else ():
            if block.get("type") == "tool_use" and block["name"].endswith("build_project"):
                spec = block["input"]["spec"]
                return json.loads(spec) if isinstance(spec, str) else spec
    pytest.fail(f"no build in {log}")


def test_the_555_of_the_eval_passes_its_legibility_layer(tmp_path, monkeypatch):
    if not _has_kicad():
        pytest.skip("kicad-cli is not installed")
    monkeypatch.syspath_prepend(str(REPO / "evals"))
    import grade
    built = project_builder.build_project(_recorded_spec("sonnet"), tmp_path, project_name="p")
    assert built["sheet_layout"]["drawn_by"] == "rule"
    n = built["lethal_visual_short"].get("plain_crossings", 0)
    assert n > 0, "the sheet has no crossing any more: this test needs another one"
    assert built["lethal_visual_short"]["total"] == 0
    rubric = json.loads((REPO / "evals/scenarios/ne555_pwm_tht.json").read_text())["rubric"]
    got = grade.grade_legibility(tmp_path / "p.kicad_sch", rubric["legibility"])
    assert got["pass"], got
    assert got["kinds"][f"soft:{CROSSING}"] == n
